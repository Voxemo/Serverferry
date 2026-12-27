"""Previewing, saving and restoring tags in a project's .env file."""

import hashlib
import re
from collections.abc import AsyncIterator, Iterable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from shlex import quote

from app.config import settings
from app.errors import AppError
from app.events import hub
from app.schemas import (
    DiffLine,
    EnvBackup,
    EnvFileInfo,
    EnvPreview,
    ErrorCode,
    Project,
    RestoreBackupRequest,
    SaveTagsRequest,
    ServicesChangedEvent,
    TagChange,
)
from app.services import audit, env_parser, registry_service
from app.services.compose_service import ServerState, load_state, make_ref, tag_span
from app.services.shell import EMIT, HOLD, JOBS, MAKE_JOBS_DIR, parse_sections, without_handles
from app.ssh.coordinator import coordinator
from app.ssh.session_manager import InstanceConnection

STAMP = "[0-9]" * 8 + "_" + "[0-9]" * 6
EMPTY = hashlib.sha256(b"").hexdigest()

# write_env FILE EXPECTED_SHA NEW_SHA [backup] <content
# remove_env FILE EXPECTED_SHA
# 0 done, 10 changed since it was read, 11 the copy is not what was sent, 45 its folder was replaced, else cannot be written
# Both run in a subshell, which keeps their handles and traps apart from the script around them, and always finish.
WRITE_ENV = HOLD + f"""
sha() {{ sha256sum <"$1" | cut -c1-64; }}
env_sha() {{ if [ -f "$1" ]; then sha "$1"; elif there "$1"; then echo other; else echo {EMPTY}; fi; }}
write_env() (
  umask 077; trap '' HUP INT TERM PIPE
  real "$1" && [ -d "${{r%/*}}/" ] || exit 12
  hold 5 "$r"; F=$P
  [ "$(env_sha "$F")" = "$2" ] || exit 10
  box "${{F%/*}}"; trap '' HUP INT TERM PIPE
  if there "$F"; then
    cp -pP "$F" "$H/old" && plain "$H/old" || exit 12
    [ "$(sha "$H/old")" = "$2" ] || exit 10
    cp -p "$H/old" "$H/item" || exit 12
  fi
  cat >"$H/item" || exit 12
  [ -s "$H/item" ] && [ "$(sha "$H/item")" = "$3" ] || exit 11
  bak=
  if [ "$4" = backup ] && there "$H/old"; then
    while bak="$F.bak.$(date -u +%Y%m%d_%H%M%S)"; there "$bak"; do sleep 1; done
    put "$H/old" "$bak"
  fi
  undone() {{ [ -z "$bak" ] || rm -f "$bak"; exit "$1"; }}
  [ "$(env_sha "$F")" = "$2" ] || undone 10
  [ ! -d "$F" ] && mv -f $flat "$H/item" "$F" || undone 12
  set -- "$F".bak.{STAMP}
  while [ $# -gt {{keep}} ]; do rm -f "$1"; shift; done
  exit 0
)
remove_env() (
  trap '' HUP INT TERM PIPE
  real "$1" || exit 12
  hold 5 "$r"
  [ "$(env_sha "$P")" = "$2" ] || exit 10
  rm -f "$P"
)
"""


def write_env_functions() -> str:
    return WRITE_ENV.replace("{keep}", str(settings.backups_to_keep))


def lock_file(project: Project) -> str:
    """One lock per project folder on the server, so another copy of this app cannot interfere."""
    return f"{JOBS}/{hashlib.sha256(project.working_dir.encode()).hexdigest()[:16]}.lock"


def flock(project: Project) -> str:
    return MAKE_JOBS_DIR + f"""exec 9>{lock_file(project)}
if command -v flock >/dev/null 2>&1; then flock -n 9 || exit 75; fi
"""


@asynccontextmanager
async def server_lock(conn: InstanceConnection, doing: str) -> AsyncIterator[None]:
    """The per-server lock, or deploy_locked at once."""
    acquire_now(conn, doing)
    lock = coordinator.deploy_lock(conn.host_key)
    await lock.acquire()
    try:
        yield
    finally:
        release(conn.host_key)


_holders: dict[str, str] = {}  # who holds a lock before the deployment itself is known


def acquire_now(conn: InstanceConnection, doing: str) -> None:
    """Raises if someone holds the lock. The caller acquires it right after, without awaiting in between."""
    if coordinator.deploy_lock(conn.host_key).locked():
        raise locked_error(conn.host_key)
    _holders[conn.host_key] = f"{conn.nickname or conn.username} is {doing}"


def release(host_key: str) -> None:
    _holders.pop(host_key, None)
    lock = coordinator.deploy_lock(host_key)
    if lock.locked():
        lock.release()


def locked_error(host_key: str) -> AppError:
    if active := coordinator.active.get(host_key):
        who = active.nickname or active.ssh_user
        what = {"compose_down": f"taking {active.project} down", "deploy_all": f"deploying all of {active.project}",
                "rollback": f"rolling back {', '.join(active.services)}",
                "stop": f"stopping {', '.join(active.services)}", "start": f"starting {', '.join(active.services)}",
                "restart": f"restarting {', '.join(active.services)}"}.get(
            active.kind, f"deploying {', '.join(active.services)}")
        text = f"{who} is {what}"
    else:
        text = _holders.get(host_key, "Someone else is changing this project")
    return AppError(ErrorCode.deploy_locked, f"{text} on this server.", hint="Wait until it is finished.")


# --- planning ---------------------------------------------------------------------


@dataclass(frozen=True)
class Plan:
    text: str  # the new .env
    changed: list[TagChange]  # without the ones that already have this tag
    lines: list[DiffLine]
    services: list[str]  # every service that uses one of the requested variables, changed or not

    @property
    def data(self) -> bytes:
        return env_parser.encode(self.text)

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.data).hexdigest()


def plan_changes(state: ServerState, changes: Iterable[TagChange]) -> Plan:
    """Only variables known to hold an image tag may be touched, because their lines are shown."""
    text, changed, services = state.env.text, [], []
    for change in {change.env_var: change for change in changes}.values():
        var = state.tag_vars.get(change.env_var)
        if not var:
            raise AppError(ErrorCode.env_invalid, f"{change.env_var} does not hold an image tag in this project.",
                           hint="Reload the services.")
        services += var.services
        entry = state.env.get(var.name)
        if entry and state.tag_of(var.name) == change.tag:
            continue
        raw = change.tag
        if var.is_image:
            raw = make_ref(var.repo or "", change.tag)
            if entry and (current := entry.raw.partition("@")[0]):  # a tag replaces a pinned digest
                span = tag_span(current)
                raw = f"{current[:span[0]]}{change.tag}{current[span[1]:]}" if span else f"{current}:{change.tag}"
        try:
            text = env_parser.set_value(text, var.name, raw)
        except ValueError as exc:
            raise AppError(ErrorCode.env_invalid, f"{var.name} cannot be changed here: {exc}.",
                           hint="Fix the .env file in the terminal.") from None
        changed.append(change)
    after = env_parser.parse(text)
    lines = []
    for change in changed:
        var, entry, old = state.tag_vars[change.env_var], after.get(change.env_var), state.env.get(change.env_var)
        if not entry or state.tag_of(var.name, after) != change.tag:
            raise AppError(ErrorCode.env_invalid, f"{var.name} cannot be changed safely in this .env file.",
                           hint="Fix the .env file in the terminal.")
        lines.append(DiffLine(env_var=var.name, line=entry.line, before=state.env.line_text(old.line) if old else "",
                              after=after.line_text(entry.line), services=list(var.services)))
    return Plan(text, changed, lines, list(dict.fromkeys(services)))


def refs_for(state: ServerState, services: Iterable[str], changes: Iterable[TagChange]) -> list[str]:
    """Images to look for in the registry, with the new tags filled in. Built services have none."""
    new = {change.env_var: change.tag for change in changes}
    refs = []
    for name in services:
        item = state.services[name]
        tag = new.get(item.service.env_var or "", item.service.tag)
        if item.build or not item.service.repo:
            continue
        if not tag:
            raise AppError(ErrorCode.env_invalid, f"No tag is set for {name}.", hint="Pick a tag first.")
        refs.append(make_ref(item.service.repo, tag))
    return refs


def expect_unchanged(state: ServerState, sha256: str) -> None:
    if state.info.sha256 != sha256:
        raise env_changed()


def env_changed() -> AppError:
    return AppError(ErrorCode.env_changed, "The .env file was changed by someone else. Nothing was written.",
                    hint="Reload to see the current tags, then try again.")


def write_error(code: int, stderr: str) -> AppError:
    if code == 10:
        return env_changed()
    if code == 75:
        return AppError(ErrorCode.deploy_locked, "Another deployment is running for this project on the server.",
                        hint="Wait until it is finished.")
    if code == 45:
        return AppError(ErrorCode.command_failed, "The .env file was not written: something moved or replaced its folder at "
                        "this moment.", hint="Look at the folder in the terminal before you try again.")
    # stderr only holds messages of cp, mv and mktemp: file names, never content
    return AppError(ErrorCode.command_failed, "The .env file could not be written. It is unchanged.",
                    detail=without_handles(stderr).strip()[-1000:] or None)


# --- actions -----------------------------------------------------------------------


async def preview(conn: InstanceConnection, project: Project, changes: list[TagChange]) -> EnvPreview:
    state = await load_state(conn, project)
    return EnvPreview(sha256=state.info.sha256, lines=plan_changes(state, changes).lines)


async def save(conn: InstanceConnection, project: Project, request: SaveTagsRequest) -> EnvFileInfo:
    async with server_lock(conn, "saving tags"):
        state = await load_state(conn, project)
        expect_unchanged(state, request.expected_sha256)
        plan = plan_changes(state, request.changes)
        if not plan.changed:
            return state.info
        await registry_service.verify(conn, refs_for(state, [
            name for change in plan.changed for name in state.tag_vars[change.env_var].services], plan.changed))
        result = await conn.runner.run(
            flock(project) + write_env_functions()
            + f"write_env {quote(project.env_path)} {state.info.sha256} {plan.sha256} backup",
            input=plan.data, timeout=30)
        tags = {change.env_var: f"{state.tag_of(change.env_var)} -> {change.tag}" for change in plan.changed}
        if result.exit_code:
            await audit.record(conn, "env.save", project.name, "failed", changes=tags)
            raise write_error(result.exit_code, result.stderr)
        await audit.record(conn, "env.save", project.name, changes=tags)
    hub.to_host(conn.host_key, lambda cid: ServicesChangedEvent(connection_id=cid, project_id=project.id))
    return state.info.model_copy(update={"sha256": plan.sha256, "exists": True})


async def backups(conn: InstanceConnection, project: Project) -> list[EnvBackup]:
    state = await load_state(conn, project)
    result = await conn.runner.run(EMIT + f"""
f=$(readlink -f {quote(project.env_path)}) || exit 0
printf %s "${{f##*/}}" | emit base 0
for b in "$f".bak.{STAMP}; do [ -f "$b" ] && [ ! -L "$b" ] && emit "${{b##*.bak.}}" 0 <"$b"; done
exit 0
""", timeout=30)
    sections = parse_sections(result)
    base = sections.pop("base").text if "base" in sections else ".env"
    current = {name: state.tag_of(name) for name in state.tag_vars}
    found = []
    for stamp, section in sections.items():
        try:
            created = datetime.strptime(stamp, "%Y%m%d_%H%M%S").replace(tzinfo=UTC)
        except ValueError:
            continue
        old = env_parser.parse(env_parser.decode(section.data))
        found.append(EnvBackup(name=f"{base}.bak.{stamp}", created_at=created, changes=[
            {"env_var": name, "current": tag, "backup": before}
            for name, tag in current.items() if (before := state.tag_of(name, old)) != tag]))
    return sorted(found, key=lambda backup: backup.name, reverse=True)


async def restore(conn: InstanceConnection, project: Project, request: RestoreBackupRequest) -> EnvFileInfo:
    stamp = re.search(r"\.bak\.(\d{8}_\d{6})$", request.name)[1]
    async with server_lock(conn, "restoring a backup"):
        result = await conn.runner.run(flock(project) + write_env_functions() + f"""
real {quote(project.env_path)} || exit 12
f=$r; hold 5 "$f"; b="$P.bak.{stamp}"
[ "${{f##*/}}.bak.{stamp}" = {quote(request.name)} ] && plain "$b" || exit 44
T=$(mktemp -d) || exit 12
trap 'rm -rf "$T"' EXIT; trap 'exit 1' HUP INT TERM PIPE
cp -P "$b" "$T/b" && plain "$T/b" || exit 44  # it could become a link to something else at any moment
write_env "$f" {quote(request.expected_sha256)} "$(sha "$T/b")" backup <"$T/b"
""", timeout=30)
        await audit.record(conn, "env.restore", project.name, "failed" if result.exit_code else "ok",
                           backup=request.name)
        if result.exit_code == 44:
            raise AppError(ErrorCode.not_found, f"The backup {request.name} no longer exists.")
        if result.exit_code:
            raise write_error(result.exit_code, result.stderr)
    hub.to_host(conn.host_key, lambda cid: ServicesChangedEvent(connection_id=cid, project_id=project.id))
    return (await load_state(conn, project)).info


