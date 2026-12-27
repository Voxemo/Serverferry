"""Deployments run detached on the server; the backend only starts them and follows their log.

So a dropped connection or a restart of this app cannot leave one half done. The job folder on the
server (log, exit file) is the truth, and any later connection to that server can pick it up again.
"""

import asyncio
import json
import logging
import re
import time
from collections import OrderedDict
from collections.abc import Callable, Iterable
from contextlib import ExitStack, suppress
from dataclasses import dataclass, field
from datetime import UTC, datetime
from shlex import quote
from types import SimpleNamespace
from uuid import UUID, uuid4

from sqlalchemy import select, update
from sqlalchemy.orm import defer

from app.config import settings
from app.db import Db
from app.errors import AppError
from app.events import hub
from app.models import Deployment as Row
from app.schemas import (
    DeployChange,
    DeployEvent,
    DeployKind,
    DeployLog,
    DeployLogEvent,
    Deployment,
    DeployRequest,
    DeployState,
    DeployStep,
    ErrorCode,
    Project,
    ServiceActionRequest,
    ServicesChangedEvent,
    TagChange,
)
from app.services import audit, env_parser, registry_service
from app.services.compose_service import (
    ContainerState,
    Redactor,
    ServerState,
    ServiceState,
    containers_script,
    find_project,
    load_state,
    read_containers,
)
from app.services.env_service import (
    EMPTY,
    Plan,
    acquire_now,
    expect_unchanged,
    lock_file,
    plan_changes,
    refs_for,
    release,
    write_env_functions,
)
from app.services.shell import (
    CLEAN,
    EMIT,
    JOBS,
    MAKE_JOBS_DIR,
    Section,
    compose,
    default_env_path,
    parse_sections,
)
from app.ssh.coordinator import coordinator
from app.ssh.root_runner import CommandResult
from app.ssh.session_manager import InstanceConnection, sessions, spawn

log = logging.getLogger(__name__)

LOG_KEPT = 256 * 1024
LOG_TAIL = 30_000
CHUNK = 128 * 1024
STABLE_SECONDS = 6  # how long a container without a health check must stay up
CONTACT_ATTEMPTS = 8
ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")


# These act on containers as they are: no registry, no tags, nothing to roll back.
NOT_DEPLOYING = (DeployKind.compose_down, DeployKind.stop, DeployKind.start, DeployKind.restart)


class ContactLost(Exception):
    pass


# --- scripts -------------------------------------------------------------------


# Minutes each step may take, so that something that hangs does not keep the server locked.
LIMITS = {"build": 60, "pull": 30, "start": 10, "stop": 10, "down": 10}

# Stops what a step started: the processes of its session that also carry this deployment's id in their
# environment, so a reused process id can never hit somebody else's program. Needs $job.
STOP_STEP = """
ours() {  # ours SESSION ID
  sid=$1; id=$2
  for stat in /proc/[0-9]*/stat; do
    { read -r line <"$stat"; } 2>/dev/null || continue
    set -- ${line##*) }
    [ "$4" = "$sid" ] || continue
    pid=${stat#/proc/}; pid=${pid%/stat}
    tr '\\0' '\\n' 2>/dev/null <"/proc/$pid/environ" | grep -qxF "SERVERFERRY_JOB=$id" && echo "$pid"
  done 2>/dev/null
}
stop_step() {  # stop_step ID
  i=0; while [ ! -s "$job/step" ] && [ $i -lt 10 ]; do sleep 0.2; i=$((i+1)); done
  session=$(cat "$job/step" 2>/dev/null)
  [ -n "$session" ] || return 0
  i=0
  while pids=$(ours "$session" "$1"); [ -n "$pids" ] && [ $i -lt 50 ]; do
    if [ $i = 0 ]; then kill -TERM $pids; elif [ $i -ge 25 ]; then kill -KILL $pids; fi 2>/dev/null
    sleep 0.2; i=$((i+1))
  done
}
"""


def run_script(deployment_id: UUID, project: Project, kind: str, *, plan: Plan | None = None, old_sha: str = EMPTY,
               build: Iterable[str] = (), pull: Iterable[str] = (), up: Iterable[str] = (),
               existing: Iterable[str] = (), wakes: Iterable[str] = (), recreate: bool = False) -> str:
    """The whole deployment. Its last act is writing one line to the `exit` file: `ok`, or
    WORD [restored|kept|none|started [WHO]], where the second word says what became of the .env."""
    def step(limit: str, *words: str, names: Iterable[str] = ()) -> str:
        return f"limited {LIMITS[limit]} dc {' '.join([*words, *map(quote, names)])} || failed {limit}"

    env = quote(project.env_path)
    marked = f"""SERVERFERRY_JOB={deployment_id} setsid sh -c 'echo $$ >"$0"; exec "$@"' "$job/step\""""
    lines = [f"""job={JOBS}/{deployment_id}
cd "$job" || exit 1
trap '' HUP
trap 'ended=died' TERM INT
echo $$ >pid.new
ln pid.new pid || exit 1  # the app has given up waiting for this to start
exec >>log 2>&1 </dev/null
step() {{ echo "::serverferry {deployment_id} $1"; }}
finish() {{ cd "$job"; rm -f env.new env.old; printf '%s\\n' "$*" >exit.tmp; mv exit.tmp exit; exit 0; }}
exec 9>{lock_file(project)}
if command -v flock >/dev/null 2>&1; then flock -n 9 || finish locked; fi
umask 022
{CLEAN}dc() {{ {compose(project, prefix=marked)} "$@"; }}
{STOP_STEP}
seconds() {{ read -r up _ </proc/uptime; echo "${{up%%.*}}"; }}
ended=
limited() {{  # limited MINUTES COMMAND...
  end=$(($(seconds) + $1 * 60)); shift
  rm -f "$job/step" "$job/code"
  [ -e "$job/cancel" ] && ended=cancelled
  [ -z "$ended" ] || return 1
  {{ "$@"; echo $? >"$job/code"; }} 9>&- &
  child=$!
  while [ ! -s "$job/code" ] && kill -0 $child 2>/dev/null; do
    if [ -e "$job/cancel" ]; then ended=cancelled
    elif [ "$(seconds)" -ge $end ]; then ended=timeout; fi
    if [ -n "$ended" ]; then stop_step {deployment_id}; return 1; fi
    sleep 0.2
  done
  [ "$(cat "$job/code" 2>/dev/null)" = 0 ]
}}
undone=none
undo() {{ :; }}
failed() {{
  [ $undone = started ] || undo
  case $ended in
    cancelled) finish cancelled $undone "$(cat "$job/cancel")" ;;
    timeout) finish "$1_timeout" $undone ;;
    died) finish died $undone ;;
    *) finish "$1_failed" $undone ;;
  esac
}}
cd {quote(project.working_dir)} || finish env_failed
{write_env_functions()}"""]
    if plan and plan.changed:
        new_sha = plan.sha256
        lines.append(f"""step save
if [ -e {env} ]; then cat {env}; fi >"$job/env.old"
[ "$(sha "$job/env.old")" = {old_sha} ] || finish env_changed
write_env {env} {old_sha} {new_sha} backup <"$job/env.new"
case $? in 0) ;; 10) finish env_changed ;; *) finish env_failed ;; esac
echo "Saved the new tags in .env."
undo() {{
  undone=kept
  [ "$(env_sha {env})" = {new_sha} ] || {{ echo ".env was edited meanwhile, so it is left as it is."; return; }}
  if [ -s "$job/env.old" ]; then write_env {env} {new_sha} {old_sha} <"$job/env.old" || return
  else remove_env {env} {new_sha} || return; fi
  undone=restored
  echo "The previous tags are back in .env."
}}""")
    if kind in NOT_DEPLOYING:
        lines.append("undone=started")
    if kind == DeployKind.compose_down:
        lines.append(step("down", "down"))
    elif kind == DeployKind.stop:
        if existing := list(existing):
            lines.append(step("stop", "stop", names=existing))
    elif kind in (DeployKind.start, DeployKind.restart):
        lines.append("step start")
        if existing := list(existing):
            lines.append(step("start", kind, names=existing))
        if up := list(up):  # they have no container yet
            lines.append(step("start", "up -d --no-deps", names=up))
    else:
        if names := ", ".join(wakes):
            lines.append(f"echo {quote(f'Stopped until now, will be started: {names}')}")
        if build := list(build):
            lines.append("step build\n" + step("build", "build", names=build))
        if pull := list(pull):
            lines.append("step pull\n" + step("pull", "pull", names=pull))
        command = "up -d" + (" --force-recreate" if recreate else "")
        # A last look before containers change: from here on nothing is put back.
        lines.append('[ -e "$job/cancel" ] && ended=cancelled; [ -z "$ended" ] || failed start')
        lines.append("undone=started\nstep start\n" + (
            step("start", command) if kind == DeployKind.deploy_all else step("start", command, "--no-deps", names=up)))
    lines.append("finish ok")
    return "\n".join(lines) + "\n"


def start_script(deployment_id: UUID, script: str) -> str:
    """Safe to run twice: an answer may get lost with the connection. A failure means that nothing was started."""
    job = f"{JOBS}/{deployment_id}"
    return MAKE_JOBS_DIR + f"""
[ -s {job}/run.sh ] && exit 0
command -v setsid >/dev/null || {{ echo "setsid is not installed on this server" >&2; exit 92; }}
find {JOBS} -mindepth 1 -maxdepth 1 -type d -mtime +7 -exec rm -rf {{}} + 2>/dev/null
rm -rf {job}; mkdir -m 700 {job} && cd {job} || exit 1
cat >env.new && : >log && printf %s {quote(script)} >run.tmp && mv run.tmp run.sh || exit 1
setsid nohup sh run.sh {deployment_id} >/dev/null 2>&1 </dev/null &
exit 0
"""


START_MINUTES = 2  # how long a busy server may take to start the script


def follow_script(deployment_id: UUID, offset: int) -> str:
    """Waits up to 20 seconds for news. First line: the exit file, `running`, `died` or `never`. Then new log bytes.

    `never` is safe to report: taking the name `pid` keeps the script from starting later."""
    return f"""job={JOBS}/{deployment_id}
cd $job 2>/dev/null && [ -f run.sh ] || exit 44
{STOP_STEP}
i=0; end=
while :; do
  if [ -f exit ]; then end=$(cat exit); break; fi
  if [ ! -e pid ]; then
    if [ -n "$(find run.sh -mmin +{START_MINUTES - 1})" ] && echo 0 >pid.none && ln pid.none pid 2>/dev/null; then
      rm -f env.new; echo never >exit; continue
    fi
  elif ! grep -q {deployment_id} "/proc/$(cat pid)/cmdline" 2>/dev/null; then
    sleep 0.5; [ -f exit ] && end=$(cat exit) && break
    stop_step {deployment_id}  # what it had started may have survived it
    end=died; rm -f env.new env.old; break
  fi
  [ "$(wc -c <log)" -gt {offset} ] && sleep 0.4 && break
  i=$((i+1)); [ $i -ge 50 ] && break
  sleep 0.4
done
[ -z "$end" ] && [ -f exit ] && end=$(cat exit)
printf '%s\\n' "${{end:-running}}"  # echo would interpret a \\ in a name
tail -c +{offset + 1} log | head -c {CHUNK}
"""


def cancel_script(deployment_id: UUID, who: str) -> str:
    """The deployment's own script does the stopping. 0 cancelled, 3 too late, 44 not there, 45 no answer yet."""
    return f"""cd {JOBS}/{deployment_id} 2>/dev/null && [ -f run.sh ] || exit 44
done_yet() {{ [ -f exit ] || return 1; case $(cat exit) in cancelled*) exit 0 ;; *) exit 3 ;; esac; }}
done_yet
printf '%s\\n' {quote(who)} >cancel.$$ && ln cancel.$$ cancel 2>/dev/null; rm -f cancel.$$
i=0; while [ $i -lt 75 ]; do done_yet; sleep 0.2; i=$((i+1)); done
exit 45
"""


# --- health ----------------------------------------------------------------------


@dataclass
class HealthWatch:
    """Pure: fed with what `docker inspect` says, it decides whether the new containers are all right."""

    any_image: bool = False  # start and restart keep the image a container has
    first_restarts: dict[str, int] = field(default_factory=dict)
    exit_codes: dict[str, int] = field(default_factory=dict)  # last one that was not 0
    up_since: dict[str, tuple[str, float]] = field(default_factory=dict)
    problems: dict[str, str] = field(default_factory=dict)  # final, by container id or service name
    waiting: dict[str, str] = field(default_factory=dict)

    def look(self, items: Iterable[ServiceState], images: dict[str, str], now: float) -> bool:
        """True when it is decided: everything is fine, or something has failed for good."""
        self.waiting.clear()
        for item in items:
            name = item.service.name
            if not item.containers and not item.may_be_absent:
                self.waiting[name] = f"{name} has no container"
            for container in item.containers:
                self._container(name, item, container, images, now)
        return bool(self.problems) or not self.waiting

    def _container(self, name: str, item: ServiceState, container: ContainerState, images: dict[str, str],
                   now: float) -> None:
        restarts = container.restarts - self.first_restarts.setdefault(container.id, container.restarts)
        # Docker reports 0 while a container runs, also in the moments between two crashes.
        if container.exit_code:
            self.exit_codes[container.id] = container.exit_code
        code = self.exit_codes.get(container.id)
        keeps_restarting = f"{name} keeps restarting" + (f" (exit code {code})" if code else "")
        if not self.any_image and (registry_service.is_other_image(item, container.ref) or (
                item.ref in images and images[item.ref] != container.image_id)):
            self.waiting[container.id] = f"{name} still runs another image than {item.ref}"
        elif container.completed:
            pass
        elif restarts >= 3:
            self.problems[container.id] = keeps_restarting
        elif container.state == "restarting":
            self.waiting[container.id] = keeps_restarting
        elif container.state in ("exited", "dead"):
            self.problems[container.id] = f"{name} stopped with exit code {container.exit_code}"
        elif container.state != "running":
            self.waiting[container.id] = f"{name} is {container.state}"
        elif container.health == "unhealthy":
            self.problems[container.id] = f"{name} is unhealthy: its health check fails"
        elif container.health == "starting":
            self.waiting[container.id] = f"the health check of {name} has not passed yet"
        elif not container.health:
            started, since = self.up_since.get(container.id, ("", now))
            if started != container.started_at:
                since = now
            self.up_since[container.id] = container.started_at, since
            if now - since < STABLE_SECONDS:
                self.waiting[container.id] = f"{name} has only just started"


# --- following one deployment ------------------------------------------------------


OUTCOMES = {
    "env_changed": "The .env file was changed by someone else just before this deployment. Nothing was changed.",
    "env_failed": "The .env file could not be written. Nothing was changed.",
    "build_failed": "Building failed.",
    "pull_failed": "Pulling the images failed.",
    "start_failed": "Docker Compose could not start the containers.",
    "down_failed": "Docker Compose could not take the project down.",
    "stop_failed": "Docker Compose could not stop the services.",
    "locked": "Another deployment is running for this project on the server. Nothing was changed.",
    "build_timeout": f"Building took longer than {LIMITS['build']} minutes and was stopped.",
    "pull_timeout": f"Pulling the images took longer than {LIMITS['pull']} minutes and was stopped.",
    "start_timeout": f"Starting the containers took longer than {LIMITS['start']} minutes and was stopped.",
    "stop_timeout": f"Stopping the services took longer than {LIMITS['stop']} minutes and was given up.",
    "down_timeout": f"Taking the project down took longer than {LIMITS['down']} minutes and was given up.",
    "died": "The deployment was cut off on the server, for example by a reboot. Check which containers are running.",
    "never": f"The server did not start this deployment within {START_MINUTES} minutes. Nothing was changed.",
    "missing": "The server has no record of this deployment, so it probably never started.",
}
UNDONE = {
    "restored": " The previous tags are back in .env and nothing was restarted.",
    "kept": " The new tags are still in .env, because it was edited meanwhile. Nothing was restarted.",
    "none": " Nothing was restarted.",
}
HALF_DONE = " Some containers may already have been changed. Check which ones are running."
SAVED_TAGS = " The new tags may still be in .env. Roll back to restore the previous ones."


class Job:
    def __init__(self, row: Row, conn: InstanceConnection, redact: Callable[[str], str] = str,
                 project: Project | None = None, tries: int = 0):
        self.row = row
        self.conn = conn
        self.redact = redact
        self.project = project
        self.tries = tries  # how often it was picked up before without coming to an end
        self.owns_lock = True
        self.saved = False  # the script got as far as changing .env
        self.ended = asyncio.Event()
        self.read = 0  # bytes of the server's log
        self.pending = b""  # last, incomplete line
        self.dropped = 0  # bytes cut from the front of `log`
        self.log = bytearray()  # what users see: no markers, no colours, no secrets
        self._held = ExitStack()
        self._holding: InstanceConnection | None = None

    # --- telling people ---

    def schema(self) -> Deployment:
        return to_schema(self.row)

    def publish(self) -> None:
        deployment = self.schema()
        if self.owns_lock and self.row.state == DeployState.running:
            coordinator.active[self.row.host_key] = deployment
        hub.to_host(self.row.host_key, lambda cid: DeployEvent(connection_id=cid, deployment=deployment))

    def write(self, text: str) -> None:
        if not text:
            return
        data = text.encode()
        offset = self.dropped + len(self.log)
        self.log += data
        if len(self.log) > 4 * LOG_KEPT:
            self.dropped += len(self.log) - LOG_KEPT
            del self.log[:-LOG_KEPT]
        hub.to_host(self.row.host_key, lambda cid: DeployLogEvent(
            connection_id=cid, deployment_id=self.row.id, offset=offset, text=text))

    async def store(self, *, attempts: int = 1) -> bool:
        """The deployment goes on without the database, so failing to store is never fatal."""
        row = self.row
        values = {"state": row.state, "step": row.step, "error": row.error, "finished_at": row.finished_at,
                  "changes": row.changes}
        if row.finished_at:
            values["log"] = bytes(self.log[-LOG_KEPT:]).decode(errors="ignore")
        for attempt in range(attempts):
            if attempt:
                await asyncio.sleep(min(5 * attempt, 30))
            try:
                async with asyncio.timeout(10), Db() as db, db.begin():
                    await db.execute(update(Row).where(Row.id == row.id).values(**values))
                return True
            except Exception as exc:  # noqa: BLE001
                log.warning("deployment %s was not stored: %s", row.id, type(exc).__name__)
        return False

    # --- talking to the server ---

    def _pick(self, avoid: InstanceConnection | None) -> InstanceConnection | None:
        ready = sessions.ready_on(self.row.host_key)
        return min(ready, key=lambda conn: (conn is avoid, conn is not self.conn), default=None)

    async def call(self, script: str, *, input: bytes | None = None, timeout: float = 45) -> CommandResult:
        """Uses any live connection to this server, whoever it belongs to."""
        failed = None
        for attempt in range(CONTACT_ATTEMPTS):
            if attempt:
                await asyncio.sleep(min(attempt, 3))
            conn = self._pick(failed)
            if not conn:
                continue
            if conn is not self._holding:
                self._held.close()
                self._held.enter_context(conn.hold())
                self._holding = conn
            try:
                return await conn.runner.run(script, input=input, timeout=timeout)
            except AppError as exc:
                log.info("deployment %s: %s on %s", self.row.id, exc.info.code, conn.id)
                failed = conn
        raise ContactLost

    # --- the log ---

    def feed(self, data: bytes, *, final: bool = False) -> bool:
        """Adds raw output, whole lines only. True if the step changed."""
        self.read += len(data)
        *lines, self.pending = (self.pending + data).split(b"\n")
        if final and self.pending:
            lines.append(self.pending)
            self.pending = b""
        shown, moved = [], False
        marker = f"::serverferry {self.row.id} "
        for raw in lines:
            line = raw.decode(errors="replace").rstrip("\r")
            if line.startswith(marker):
                self.write("".join(shown))
                shown.clear()
                self.row.step, moved = DeployStep(line[len(marker) :]), True
                self.saved |= self.row.step == DeployStep.save
                self.publish()
            else:
                # A progress bar redraws its line with \r. Only the last state is worth keeping.
                line = ANSI.sub("", line).rpartition("\r")[2].replace("\x00", "")
                shown.append(self.redact(line) + "\n")
        self.write("".join(shown))
        return moved

    async def follow(self) -> str:
        """Until the script on the server has ended. Returns the line it left in its exit file."""
        while True:
            result = await self.call(follow_script(self.row.id, self.read))
            if result.exit_code == 44:
                return "missing"
            state, _, output = result.stdout.partition("\n")
            data = env_parser.encode(output)
            ended = state != "running" and len(data) < CHUNK
            if self.feed(data, final=ended):
                await self.store()
            if ended:
                return state

    # --- start to finish ---

    async def run(self, start: tuple[str, bytes] | None = None) -> None:
        """Without `start`: pick up a deployment that is, or was, running on the server."""
        try:
            if not start:
                self.row.state, self.row.error = DeployState.running, None
            self.publish()
            if not start:
                await self._learn_secrets()
            elif (result := await self.call(start[0], input=start[1], timeout=60)).exit_code:
                self.write(self.redact(result.stderr))
            outcome = await self.follow()
            if start and outcome == "missing":
                return self._end("The deployment could not be started on the server. Nothing was changed.")
            await self._conclude(outcome)
        except ContactLost:
            self.row.state = DeployState.unknown
            self.row.error = ("Contact with the server was lost. The deployment continues there, and its result is "
                              "read as soon as someone connects again.")
        except Exception:
            log.exception("following deployment %s failed", self.row.id)
            self.row.state = DeployState.unknown
            self.row.error = "This app could not follow the deployment. Connect again to read its result."
        finally:
            await self._close()

    def _end(self, error: str | None = None) -> None:
        self.row.state = DeployState.failed if error else DeployState.succeeded
        self.row.error = error
        self.row.finished_at = datetime.now(UTC)

    async def _close(self) -> None:
        row = self.row
        finished[row.id] = self
        while len(finished) > 20:
            finished.popitem(last=False)
        if self.owns_lock:
            coordinator.active.pop(row.host_key, None)
            release(row.host_key)
        self.publish()
        pid = self.project.id if self.project else None
        hub.to_host(row.host_key, lambda cid: ServicesChangedEvent(connection_id=cid, project_id=pid))
        self._held.close()
        stored = await self.store()
        jobs.pop(row.id, None)
        self.ended.set()
        if not row.finished_at:
            spawn(self._again())
        else:
            who = SimpleNamespace(host_key=row.host_key, nickname=row.nickname, username=row.ssh_user, source_ip=None)
            spawn(audit.record(who, f"{row.kind}.finished", row.project,
                               "ok" if row.state == DeployState.succeeded else "failed", deployment=str(row.id)))
            if not stored:
                spawn(self.store(attempts=30))

    async def _again(self) -> None:
        """Someone may have connected while this one was being closed, and only a new login looks by itself."""
        await asyncio.sleep(min(2 ** self.tries, 300))
        if conn := self._pick(None):
            await reconcile(conn)

    async def _conclude(self, outcome: str) -> None:
        word, undone, who = [*outcome.split(" ", 2), "", ""][:3]
        if word == "ok" and self.row.kind == DeployKind.compose_down:
            return self._end(await self._left_after_down())
        if word == "ok" and self.row.kind == DeployKind.stop:
            return self._end(await self._still_running())
        if word == "ok":
            return self._end(await self._wait_until_healthy())
        error = f"Cancelled by {who}." if word == "cancelled" else OUTCOMES.get(word, OUTCOMES["died"])
        error += UNDONE.get(undone, "")
        if undone == "started" and (word == "cancelled" or word.endswith("_timeout")):
            error += HALF_DONE
        cut_off = word == "died" and not undone and self.row.step in (DeployStep.save, DeployStep.build, DeployStep.pull)
        if self.saved and (undone == "kept" or cut_off):
            self.row.changes = [change | {"kept": True} for change in self.row.changes]
            error += SAVED_TAGS if cut_off else ""
        if word.endswith("_failed") and word != "env_failed" and (reason := self._reason()):
            error += f" {reason}"
        if word == "cancelled" or word.endswith("_timeout"):
            self.write(f"\n{error}\n")
        if word in ("start_failed", "start_timeout"):
            await self._explain_containers()
        self._end(error)

    def _reason(self) -> str:
        """The line of Docker's output that most likely says why."""
        lines = [line.strip() for line in self.log.decode(errors="replace").splitlines()]
        errors = [line for line in lines if re.search(r"\berror\b|failed|denied|unhealthy|cannot|no such", line, re.IGNORECASE)]
        return errors[-1][:300] if errors else ""

    async def _load(self) -> ServerState | None:
        """The project as it is now, which also refreshes what has to be hidden from the log."""
        for _ in range(3):
            if conn := self._pick(None):
                with suppress(AppError):
                    self.project = await find_project(
                        conn, self.row.project, self.row.working_dir, env_path_of(self.row), self.row.config_files)
                    state = await load_state(conn, self.project)
                    self.redact = state.redact
                    return state
            await asyncio.sleep(1)
        return None

    async def _learn_secrets(self) -> None:
        if not await self._load():
            # Without the project (taken down, or its files are broken) the plain .env tells what to hide.
            path = env_path_of(self.row) or default_env_path(self.row.working_dir)
            result = await self.call(f"cat {quote(path)} 2>/dev/null")
            self.redact = Redactor(env_parser.parse(result.stdout))

    async def _snapshot(self, items: list[ServiceState]) -> dict[str, str]:
        """Fills in the current containers and returns ref -> id of the local images."""
        script = EMIT + containers_script(self.row.project)
        for index, item in enumerate(items):
            script += f"docker image inspect --format '{{{{.Id}}}}' {quote(item.ref)} 2>/dev/null | emit image{index} 0\n"
        sections = parse_sections(await self.call(script))
        containers = read_containers(sections) if "ps" in sections else {}
        for item in items:
            item.containers = containers.get(item.service.name, [])
        return {item.ref: text for index, item in enumerate(items)
                if f"image{index}" in sections and (text := sections[f"image{index}"].text.strip())}

    async def _wait_until_healthy(self) -> str | None:
        self.row.step = DeployStep.health
        self.publish()
        await self.store()
        state = await self._load()
        if not state:
            if not sessions.ready_on(self.row.host_key):
                raise ContactLost
            return "The containers were started, but this app could not check whether they are healthy."
        items = [state.services[name] for name in self.row.services if name in state.services]
        gone = [name for name in self.row.services if name not in state.services]
        self.write("Waiting until the containers are up and healthy.\n")
        watch = HealthWatch(any_image=self.row.kind in (DeployKind.start, DeployKind.restart))
        deadline = time.monotonic() + settings.health_timeout_seconds
        while not watch.look(items, await self._snapshot(items), time.monotonic()):
            if time.monotonic() > deadline:
                watch.problems |= watch.waiting
                break
            await asyncio.sleep(1.5)
        if gone:  # somebody edited the compose file meanwhile
            watch.problems["gone"] = f"{', '.join(gone)}: no longer in the compose file, so it could not be checked"
        if not watch.problems:
            done = sorted({container.name for item in items for container in item.containers if container.completed})
            self.write("All containers are running.\n" if not done else
                       f"Everything is as it should be. Ran once and finished: {', '.join(done)}.\n")
            return None
        error = "; ".join(watch.problems.values())
        if watch.waiting.keys() & watch.problems.keys():
            error += f" (after {settings.health_timeout_seconds} seconds)"
        error = self.redact(re.sub("^the ", "The ", error) + ".")
        self.write(f"\n{error}\n")
        await self._show_logs([container for item in items for container in item.containers
                               if container.id in watch.problems])
        return error

    async def _still_running(self) -> str | None:
        state = await self._load()
        if not state:
            raise ContactLost
        left = [name for name in self.row.services if name in state.services and any(
            container.state in ("running", "restarting", "paused") for container in state.services[name].containers)]
        return f"Still running after the stop: {', '.join(left)}." if left else None

    async def _left_after_down(self) -> str | None:
        """Asks Docker only: the compose file may have been broken or removed, and that is no reason to guess."""
        sections = parse_sections(await self.call(EMIT + containers_script(self.row.project)))
        if "ps" not in sections or sections["ps"].code:
            return "Docker Compose reported success, but this app could not check whether the containers are gone."
        ours = set(self.row.config_files or [])
        # Another compose file may use the same project name. Its containers are meant to stay.
        left = [container.name for group in read_containers(sections).values() for container in group
                if not (ours and container.files) or ours & set(container.files)]
        return f"Still there after taking the project down: {', '.join(left)}." if left else None

    async def _explain_containers(self) -> None:
        if state := await self._load():
            await self._show_logs([
                container for name in self.row.services if name in state.services
                for container in state.services[name].containers
                if not container.completed and (container.state != "running" or container.health == "unhealthy")])

    async def _show_logs(self, containers: list[ContainerState]) -> None:
        for container in containers[:3]:
            result = await self.call(EMIT + f"""docker logs --tail 50 {quote(container.id)} 2>&1 | tail -c {LOG_TAIL} | emit log 0
docker inspect --format '{{{{json .Config.Env}}}}' {quote(container.id)} 2>/dev/null | emit env 0""")
            sections = parse_sections(result)
            data = sections["log"].data if "log" in sections else b""
            if len(data) == LOG_TAIL:  # the cut may have halved a secret, which would then not be recognised
                data = data.partition(b"\n")[2]
            redact = self._redactor_for(sections.get("env"))
            text = redact(ANSI.sub("", data.decode(errors="replace")).replace("\x00", "")).strip()
            self.write(f"\nLast log lines of {container.name}:\n{text or '(it printed nothing)'}\n")

    def _redactor_for(self, env: Section | None) -> Callable[[str], str]:
        """Containers also have variables that are not in .env: from env_file, compose.yml or the image."""
        with suppress(ValueError, TypeError):
            pairs = [item.partition("=") for item in json.loads(env.text if env else "") or []]
            if isinstance(self.redact, Redactor):
                return self.redact.with_container_env({key: value for key, _, value in pairs})
        return self.redact


jobs: dict[UUID, Job] = {}  # being followed right now
finished: OrderedDict[UUID, Job] = OrderedDict()  # recent ones, whose log offsets may still be asked for


# --- starting ----------------------------------------------------------------------


async def deploy(conn: InstanceConnection, project: Project, request: DeployRequest) -> Deployment:
    return await _start(conn, project, DeployKind(request.kind), services=request.services, changes=request.changes,
                        recreate=request.recreate, expected_sha256=request.expected_sha256, second_copy=request.second_copy)


async def service_action(conn: InstanceConnection, project: Project, request: ServiceActionRequest) -> Deployment:
    return await _start(conn, project, DeployKind(request.action), services=request.services)


async def compose_down(conn: InstanceConnection, project: Project, confirm: str) -> Deployment:
    if confirm != project.name:
        raise AppError(ErrorCode.invalid_request, "The name does not match the project.",
                       hint=f"Type {project.name} to confirm.")
    return await _start(conn, project, DeployKind.compose_down)


async def roll_back(conn: InstanceConnection, deployment_id: UUID) -> Deployment:
    row = await get_row(conn, deployment_id)
    original = to_schema(row)
    if not original.can_roll_back:
        raise AppError(ErrorCode.invalid_request, "There is nothing to roll back in this deployment.",
                       hint="It changed no tags, or its tags were already put back.")
    project = await find_project(conn, original.project, original.working_dir, env_path_of(row), row.config_files)
    return await _start(conn, project, DeployKind.rollback, original=original)


async def cancel(conn: InstanceConnection, deployment_id: UUID) -> Deployment:
    """Works from any connection to that server. Whoever follows the deployment sees it end."""
    row = await get_row(conn, deployment_id)
    too_late = AppError(ErrorCode.invalid_request, "This deployment can no longer be cancelled.",
                        hint="It has already finished, or its containers are started and only being checked.")
    if not to_schema(row).can_cancel:
        raise too_late
    who = conn.nickname or conn.username
    for _ in range(10):
        result = await conn.runner.run(cancel_script(deployment_id, who), timeout=45)
        if result.exit_code != 44 or deployment_id not in jobs:
            break
        await asyncio.sleep(1)  # it is only just being sent to the server
    if result.exit_code in (3, 44):
        raise too_late
    if result.exit_code not in (0, 45):
        raise AppError(ErrorCode.command_failed, "The deployment could not be cancelled.",
                       detail=result.stderr.strip()[-1000:] or None)
    if deployment_id not in jobs:
        await reconcile(conn)
    if job := jobs.get(deployment_id):
        with suppress(TimeoutError):
            await asyncio.wait_for(job.ended.wait(), 10)
    ended = to_schema(await get_row(conn, deployment_id))
    # 45: the script never answered, so only how the deployment ended tells whether this worked
    worked = result.exit_code == 0 or (ended.error or "").startswith("Cancelled by")
    await audit.record(conn, f"{row.kind}.cancelled", row.project, "ok" if worked else "failed",
                       deployment=str(deployment_id))
    return ended


async def _start(conn: InstanceConnection, project: Project, kind: DeployKind, *, services: Iterable[str] = (),
                 changes: Iterable[TagChange] = (), recreate: bool = False, expected_sha256: str | None = None,
                 original: Deployment | None = None, second_copy: bool = False) -> Deployment:
    acquire_now(conn, f"preparing a deployment of {project.name}")
    await coordinator.deploy_lock(conn.host_key).acquire()
    try:
        state = await load_state(conn, project)
        if expected_sha256 is not None:
            expect_unchanged(state, expected_sha256)
        if original:
            changes = _changes_to_undo(state, original)
            services = [name for change in original.changes for name in change.services if name in state.services]
        plan = plan_changes(state, changes)
        deploys = kind not in NOT_DEPLOYING
        if deploys and not state.info.exists and not plan.changed and project.env_path != default_env_path(project.working_dir):
            raise AppError(ErrorCode.env_invalid, f"There is no .env file at {project.env_path}. Nothing was changed.",
                           hint="Open the project with the right .env path, or pick tags to create the file.")
        names = [] if kind == DeployKind.compose_down else _affected(state, kind, list(services), plan)
        conflict = state.name_conflict
        creates = deploys or kind != DeployKind.stop and any(not state.services[name].containers for name in names)
        if conflict and conflict.second_copy and creates and not second_copy:
            raise AppError(ErrorCode.second_copy, f"{conflict.message} Nothing was started.",
                           hint=f"Open the project under the name {conflict.name} to work with the containers that are there.")
        if deploys:
            await registry_service.verify(conn, refs_for(state, names, plan.changed))
        row = Row(id=uuid4(), host_key=conn.host_key, project=project.name, working_dir=project.working_dir, kind=kind,
                  config_files=state.project.config_files,
                  state=DeployState.running, step=None, services=names, recreate=recreate, nickname=conn.nickname,
                  ssh_user=conn.username, started_at=datetime.now(UTC), rollback_of=original.id if original else None,
                  changes=[change.model_dump() | {"env_path": project.env_path}
                           for change in (_ledger(state, names, plan) if deploys else [])])
        existing = [name for name in names if state.services[name].containers]
        built = [name for name in names if state.services[name].build]
        script = run_script(row.id, project, kind, plan=plan, old_sha=state.info.sha256, build=built,
                            pull=[name for name in names if name not in built], existing=existing,
                            up=names if deploys else [name for name in names if name not in existing],
                            wakes=[name for name in names if state.services[name].stopped], recreate=recreate)
        # Before it is stored: a login at this moment must not take it for one that was left behind.
        job = jobs[row.id] = Job(row, conn, state.redact, state.project)
        try:
            async with Db() as db, db.begin():
                db.add(row)
        except BaseException:
            del jobs[row.id]
            raise
    except BaseException:
        release(conn.host_key)
        raise
    result = job.schema()
    spawn(job.run((start_script(row.id, script), plan.data)))
    spawn(audit.record(conn, f"{kind}.started", project.name, deployment=str(row.id), services=names,
                       changes={change.env_var: f"{change.from_tag} -> {change.to_tag}" for change in result.changes}))
    return result


def _changes_to_undo(state: ServerState, original: Deployment) -> list[TagChange]:
    undo = []
    for change in original.changes:
        if not _is_tag(change.from_tag) or change.env_var not in state.tag_vars:
            continue
        running = {state.services[name].service.running_tag for name in change.services if name in state.services}
        if state.tag_of(change.env_var) != change.from_tag or running - {change.from_tag, None}:
            undo.append(TagChange(env_var=change.env_var, tag=change.from_tag))
    if not undo:
        raise AppError(ErrorCode.invalid_request, "There is nothing to roll back: the previous tags are already in use.")
    return undo


def _is_tag(tag: str | None) -> bool:
    """An image pinned by digest had no tag to go back to."""
    return bool(tag) and not tag.startswith("sha256:")


def _affected(state: ServerState, kind: DeployKind, requested: list[str], plan: Plan) -> list[str]:
    if unknown := [name for name in requested if name not in state.services]:
        raise AppError(ErrorCode.invalid_request, f"This project has no service {', '.join(unknown)}.",
                       hint="Reload the services.")
    if kind in NOT_DEPLOYING:
        return list(dict.fromkeys(requested))
    if kind == DeployKind.deploy_all:
        requested = [name for name, item in state.services.items() if not item.optional]
    names = requested + [name for name in plan.services if not state.services[name].optional]
    for name in requested:  # a tag saved earlier goes live for everyone sharing it
        for other in state.services[name].service.shares_tag_with:
            service = state.services[other].service
            if service.running_tag and service.running_tag != service.tag:
                names.append(other)
    if not names:
        raise AppError(ErrorCode.invalid_request, "There is no service to deploy.",
                       hint="Select a service, or use Save tag for a variable that no service uses.")
    return list(dict.fromkeys(names))


def _ledger(state: ServerState, names: list[str], plan: Plan) -> list[DeployChange]:
    """What goes from which tag to which. Includes tags that were saved earlier and only now go live."""
    new = {change.env_var: change.tag for change in plan.changed}
    used = {service.env_var: service for name in names if (service := state.services[name].service).env_var}
    result = []
    for var in dict.fromkeys([*new, *used]):
        members = [name for name in names if state.services[name].service.env_var == var]
        in_file = state.tag_of(var) or (used[var].tag if var in used else None)
        target = new.get(var, in_file)
        running = {state.services[name].service.running_tag for name in members} - {None, target}
        if target and (var in new or running):
            result.append(DeployChange(env_var=var, from_tag=running.pop() if len(running) == 1 else in_file,
                                       to_tag=target, services=members))
    return result


# --- reading ------------------------------------------------------------------------


def to_schema(row: Row) -> Deployment:
    changes = [DeployChange(**change) for change in row.changes]
    # Before the `start` step a failed deployment has put the old tags back itself, unless it is marked as `kept`.
    went_live = row.state == DeployState.succeeded or (row.state == DeployState.failed and (
        row.step in (DeployStep.start, DeployStep.health) or any(change.get("kept") for change in row.changes)))
    return Deployment(
        id=row.id, project=row.project, working_dir=row.working_dir, kind=DeployKind(row.kind),
        state=DeployState(row.state), step=DeployStep(row.step) if row.step else None, changes=changes,
        services=row.services, recreate=row.recreate, nickname=row.nickname, ssh_user=row.ssh_user, error=row.error,
        can_roll_back=went_live and any(_is_tag(c.from_tag) and c.from_tag != c.to_tag for c in changes),
        can_cancel=row.state == DeployState.running and row.step != DeployStep.health,
        rollback_of=row.rollback_of, started_at=row.started_at, finished_at=row.finished_at)


def env_path_of(row: Row) -> str | None:
    """Kept with the changes, so that a rollback edits the same file even if the project uses another one now."""
    return next((change["env_path"] for change in row.changes if change.get("env_path")), None)


def _in_memory(deployment_id: UUID) -> Job | None:
    return jobs.get(deployment_id) or finished.get(deployment_id)


async def get_row(conn: InstanceConnection | None, deployment_id: UUID) -> Row:
    """`conn` limits the search to that server. None is for the admin panel, which sees all of them."""
    if job := _in_memory(deployment_id):
        row = job.row
    else:
        async with Db() as db:
            row = await db.get(Row, deployment_id)
    if not row or (conn and row.host_key != conn.host_key):
        raise AppError(ErrorCode.not_found, "This deployment was not found on this server.")
    return row


async def history(conn: InstanceConnection, limit: int) -> list[Deployment]:
    async with Db() as db:
        rows = list(await db.scalars(select(Row).options(defer(Row.log, raiseload=True))
                                     .where(Row.host_key == conn.host_key)
                                     .order_by(Row.started_at.desc()).limit(limit)))
    return [to_schema(job.row if (job := _in_memory(row.id)) else row) for row in rows]


async def read_log(conn: InstanceConnection | None, deployment_id: UUID, offset: int) -> DeployLog:
    row = await get_row(conn, deployment_id)
    if job := _in_memory(deployment_id):
        data, dropped = bytes(job.log), job.dropped
    else:
        data, dropped = (row.log or "").encode(), 0
    return DeployLog(text=data[max(0, offset - dropped):].decode(errors="replace"), offset=dropped + len(data))


# --- picking up after a lost connection or a restart of this app -----------------------


async def reconcile(conn: InstanceConnection) -> None:
    """Follows what is still unfinished on this server. Keeps trying while the database does not answer."""
    delay = 1
    while conn in sessions.ready_on(conn.host_key):
        try:
            return await _pick_up(conn)
        except Exception as exc:  # noqa: BLE001
            log.warning("unfinished deployments on %s were not read: %s", conn.host_key, type(exc).__name__)
        await asyncio.sleep(delay)
        delay = min(2 * delay, 30)


async def _pick_up(conn: InstanceConnection) -> None:
    async with Db() as db:
        rows = list(await db.scalars(select(Row).options(defer(Row.log, raiseload=True)).where(
            Row.host_key == conn.host_key, Row.state.in_([DeployState.running, DeployState.unknown]),
        ).order_by(Row.started_at.desc())))
    for row in rows:
        if row.id in jobs or (row.id in finished and finished[row.id].row.finished_at):
            continue
        earlier = finished.get(row.id)
        job = jobs[row.id] = Job(row, conn, tries=earlier.tries + 1 if earlier else 0)
        lock = coordinator.deploy_lock(conn.host_key)
        job.owns_lock = not lock.locked()
        if job.owns_lock:
            await lock.acquire()
        spawn(job.run())


sessions.on_ready.append(reconcile)
