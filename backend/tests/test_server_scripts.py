"""The shell scripts themselves, in real dash and busybox, with a stand-in for `docker`."""

import hashlib
import time
import uuid

import pytest
from services_fixtures import ENV, PROJECT, SECRET, fake_connection, make_state, shell

from app.config import settings
from app.errors import AppError
from app.schemas import DeployKind, ErrorCode, RestoreBackupRequest, SaveTagsRequest, TagChange
from app.services import env_service, registry_service
from app.services.crane_service import INSTALL
from app.services.deploy_service import LIMITS, cancel_script, follow_script, run_script, start_script
from app.services.env_service import flock, plan_changes, write_env_functions
from app.services.shell import JOBS

__all__ = ["shell"]

DIR = PROJECT.working_dir
STUB = """#!/bin/sh
echo "$*" >>/tmp/calls
env >/tmp/env-seen
for word in pull build up down stop start restart; do
  case " $* " in *" $word "*)
    echo "doing $word"
    if [ -f /tmp/hang ]; then
      sh -c 'trap "" TERM; while :; do sleep 0.3; done' stubborn &
      echo "$! $$" >/tmp/stuck; wait; sleep 600
    fi
    [ -f /tmp/slow ] && sleep 4
    [ -f /tmp/edit ] && echo "# edited" >>.env
    if [ -f "/tmp/fail-$word" ]; then echo "Error response from daemon: $word broke"; exit 1; fi
  esac
done
exit 0
"""


@pytest.fixture
def server(shell):
    """A project folder with a space in its name; .env belongs to another user and is a symlink."""
    def do(script, data=None):
        result = shell.run_now(script, data)
        assert result.exit_code == 0, result
        return result.stdout
    do(f"""rm -rf /srv /tmp/* {JOBS}; mkdir -p '{DIR}' /srv/shared
cat >/srv/shared/prod.env; chown 1234:4321 /srv/shared/prod.env; chmod 640 /srv/shared/prod.env
ln -s /srv/shared/prod.env '{DIR}/.env'""", ENV.encode())
    do("cat >/usr/local/bin/docker; chmod +x /usr/local/bin/docker", STUB.encode())
    shell.do = do
    return shell


def sha(text):
    return hashlib.sha256(text.encode()).hexdigest()


def write(server, new, *, expected=None, new_sha=None):
    return server.run_now(f"{write_env_functions()}\nwrite_env '{DIR}/.env' {expected or sha(ENV)} "
                          f"{new_sha or sha(new)} backup", new.encode())


def test_write_keeps_owner_mode_and_symlink(server):
    new = ENV.replace("v2.1.0", "v2.2.0")
    assert write(server, new).exit_code == 0
    assert server.do(f"cat '{DIR}/.env'") == new
    assert server.do(f"stat -c '%u:%g %a' /srv/shared/prod.env; readlink '{DIR}/.env'").split() == [
        "1234:4321", "640", "/srv/shared/prod.env"]
    names = server.do("cd /srv/shared; ls -A").split()
    assert len(names) == 2
    assert server.do(f"cd /srv/shared; cat {names[1]}; stat -c '%u:%g %a' {names[1]}") == f"{ENV}1234:4321 640\n"


def test_write_refuses_and_leaves_no_trace(server):
    assert write(server, "A=1\n", expected=sha("other")).exit_code == 10
    assert write(server, "A=1\n", new_sha=sha("cut off")).exit_code == 11
    assert write(server, "").exit_code == 11
    assert server.do("cat /srv/shared/prod.env; ls -A /srv/shared") == ENV + "prod.env\n"


def test_write_creates_a_missing_file_privately(server):
    server.do(f"rm '{DIR}/.env' /srv/shared/prod.env")
    assert write(server, "A=1\n", expected=sha("")).exit_code == 0
    assert server.do(f"cd '{DIR}'; ls -A; stat -c %a .env") == ".env\n600\n"


def test_only_our_own_old_backups_are_pruned(server, monkeypatch):
    monkeypatch.setattr(settings, "backups_to_keep", 3)
    keep = ["prod.env.bak", "prod.env.bak.2020", "prod.env.bak.20200101_000000.txt", "xprod.env.bak.20200101_000000"]
    server.do("cd /srv/shared; touch " + " ".join(keep + [f"prod.env.bak.2020010{i}_000000" for i in range(1, 7)]))
    assert write(server, "A=1\n").exit_code == 0
    left = set(server.do("ls -A /srv/shared").split()) - set(keep)
    assert {"prod.env", "prod.env.bak.20200105_000000", "prod.env.bak.20200106_000000"} < left
    assert len(left) == 4


# --- a user of the server who owns the project folder and wants more ---

THEIRS, ROOTS = "/data/theirs", "/data/roots"
# Before call number N of one program, something of theirs becomes a link to something of root
SWAP = f"""#!/bin/sh
PATH=/usr/bin:/bin
turn() {{ [ -e "$1" ] && [ ! -L "$1" ] && mv "$1" "/data/taken/${{1##*/}}" && ln -s "$2" "$1" && echo "$what" >>/data/swapped; }}
if [ "$1" != --help ] && [ -e /data/on ] && read -r program n what </data/on && [ "$program" = NAME ]; then
  if [ "$n" -gt 1 ]; then echo "$program $((n-1)) $what" >/data/on; else
    rm /data/on
    case $what in
      folder) turn {THEIRS} {ROOTS} ;;
      file) turn {THEIRS}/.env {ROOTS}/file ;;
      ours) for f in {THEIRS}/.env.tmp.* {THEIRS}/.serverferry-*; do
          if [ -d "$f" ]; then
            mv "$f" /data/taken/ && mkdir "$f" && chmod 755 "$f" && echo box >>/data/swapped
            ln -s {ROOTS}/file "$f/item"; ln -s {ROOTS}/file "$f/old"
          else turn "$f" {ROOTS}/file; fi
        done ;;
    esac
  fi
fi
exec NAME "$@"
"""
FAKED = ("cp", "mv", "cat", "mktemp", "sha256sum", "chown", "chmod", "rm")


@pytest.fixture
def thief(server):
    server.do(f"rm -rf /data; mkdir -p /usr/local/sbin {THEIRS} {ROOTS} /data/taken; cat >/data/env", ENV.encode())
    server.do(f"cp /data/env {THEIRS}/.env; cp /data/env {ROOTS}/.env; echo secret >{ROOTS}/file; chmod 600 {ROOTS}/*; "
              f"chown -R 1234 {THEIRS}")
    yield server
    server.do("cd /usr/local/sbin && rm -f " + " ".join(FAKED))


def test_swapping_links_while_env_is_saved_gains_nothing(thief):
    """Saving and putting back, with the swap before every command that they run."""
    new = ENV.replace("v2.1.0", "v2.2.0")
    for name in FAKED:
        thief.do(f"cat >/usr/local/sbin/{name}; chmod +x /usr/local/sbin/{name}", SWAP.replace("NAME", name).encode())
    thief.do("cat >/data/new", new.encode())
    thief.do("cat >/data/run", f"""{write_env_functions()}
write_env {THEIRS}/.env {sha(ENV)} {sha(new)} backup </data/new
write_env {THEIRS}/.env {sha(new)} {sha(ENV)} </data/env
""".encode())
    out = thief.do(f"""
PATH=/usr/bin:/bin
state() {{ find {ROOTS} -exec stat -c '%n %u:%g %a %s %Y' {{}} +; cat {ROOTS}/file {ROOTS}/.env; }}
state >/data/before
for program in {" ".join(FAKED)}; do for n in 1 2 3 4 5 6; do for what in folder file ours; do
  echo "$program $n $what" >/data/on
  PATH=/usr/local/sbin:$PATH sh /data/run 2>/dev/null
  rm -f /data/on; state >/data/after
  cmp -s /data/before /data/after || echo "CHANGED $program $n $what"
  [ -z "$(find {THEIRS} /data/taken -type f -exec grep -l secret {{}} +)" ] || echo "LEAKED $program $n $what"
  rm -rf {THEIRS} /data/taken {ROOTS}/.env*; mkdir {THEIRS} /data/taken; cp /data/env {THEIRS}/.env; chown -R 1234 {THEIRS}
  cp /data/env {ROOTS}/.env; chmod 600 {ROOTS}/.env; state >/data/before
done; done; done""", None)
    assert out == ""
    swapped = set(thief.do("cat /data/swapped").split())
    assert {"folder", "file", "box"} <= swapped  # the test had teeth


def test_links_with_the_names_of_backups_are_not_followed(thief):
    new = ENV.replace("v2.1.0", "v2.2.0")
    result = thief.run_now(f"""{write_env_functions()}
i=0; while [ $i -lt 6 ]; do
  ln -s {ROOTS}/made "{THEIRS}/.env.bak.$(date -u -d "@$(($(date +%s)+i))" +%Y%m%d_%H%M%S)"; i=$((i+1)); done
write_env {THEIRS}/.env {sha(ENV)} {sha(new)} backup""", new.encode())
    assert result.exit_code == 0
    assert thief.do(f"ls -A {ROOTS}") == ".env\nfile\n"
    assert thief.do(f"cat {THEIRS}/.env") == new


async def test_a_link_is_no_backup(project_on):
    """Restoring it would copy a file of root into a .env that others may read."""
    conn, server = project_on, project_on.runner
    server.do("echo STOLEN=1 >/data-secret; chmod 600 /data-secret; ln -s /data-secret /srv/shared/prod.env.bak.20200101_000000")
    assert await env_service.backups(conn, PROJECT) == []
    with pytest.raises(AppError) as error:
        await env_service.restore(conn, PROJECT, RestoreBackupRequest(
            name="prod.env.bak.20200101_000000", expected_sha256=sha(ENV)))
    assert error.value.info.code == ErrorCode.not_found
    assert env_now(server) == ENV


# --- a whole deployment ---


def run(server, *, changes=(("AUTH_TAG", "v2.2.0"),), during=None, **options):
    plan = plan_changes(make_state(), [TagChange(env_var=var, tag=tag) for var, tag in changes])
    job = uuid.uuid4()
    kind = options.pop("kind", DeployKind.deploy)
    script = run_script(job, PROJECT, kind, plan=plan, old_sha=sha(ENV), **({"pull": ["auth"], "up": ["auth"]} | options))
    for _ in range(2):  # starting twice must not run it twice
        server.do(start_script(job, script), plan.data)
    if during:
        during(job)
    text, state = "", "running"
    while state == "running":
        out = server.do(follow_script(job, len(text)))
        state, _, new = out.partition("\n")
        text += new
    assert not server.do(f"cd {JOBS}/{job}; ls env.new env.old 2>/dev/null || true")
    return state, text.replace(f"::serverferry {job} ", "@")


def calls(server):
    prefix = f"compose -p acme --project-directory {DIR} -f {DIR}/compose.yml "
    return [line.removeprefix(prefix) for line in server.do("cat /tmp/calls 2>/dev/null || true").splitlines()]


def env_now(server):
    return server.do(f"cat '{DIR}/.env'")


def test_deploy(server):
    state, text = run(server, build=["built"], up=["auth", "built"], recreate=True)
    assert state == "ok"
    assert [line for line in text.splitlines() if line.startswith("@")] == ["@save", "@build", "@pull", "@start"]
    assert calls(server) == ["build built", "pull auth", "up -d --force-recreate --no-deps auth built"]
    assert env_now(server) == ENV.replace("v2.1.0", "v2.2.0")
    assert server.do(f"stat -c '%u %a' {JOBS}") == "0 700\n"
    seen = server.do("cat /tmp/env-seen")
    assert "COMPOSE_PROGRESS=plain" in seen
    assert SECRET not in text


def test_shell_variables_do_not_override_env(server):
    server.shell = "env AUTH_TAG=evil BILLING_TAG= sh"
    try:
        run(server)
    finally:
        server.shell = "sh"
    assert "_TAG=" not in server.do("cat /tmp/env-seen")


def test_deploy_all_leaves_the_order_to_compose_and_down_takes_down(server):
    assert run(server, changes=(), kind=DeployKind.deploy_all)[0] == "ok"
    assert run(server, changes=(), kind=DeployKind.compose_down)[0] == "ok"
    assert calls(server) == ["pull auth", "up -d", "down"]
    assert env_now(server) == ENV


def test_stop_start_restart(server):
    for kind in ("stop", "start", "restart"):
        state, text = run(server, changes=(), kind=DeployKind(kind), pull=(), existing=["auth", "a b"], up=())
        assert (state, "@pull" in text) == ("ok", False)
    assert calls(server) == ["stop auth a b", "start auth a b", "restart auth a b"]
    server.do("rm /tmp/calls")
    run(server, changes=(), kind=DeployKind.start, pull=(), existing=["auth"], up=["new"])
    run(server, changes=(), kind=DeployKind.start, pull=(), up=["new"])
    run(server, changes=(), kind=DeployKind.stop, pull=(), up=["new"])  # nothing exists, so nothing to stop
    assert calls(server) == ["start auth", "up -d --no-deps new", "up -d --no-deps new"]
    server.do("touch /tmp/fail-stop")
    assert run(server, changes=(), kind=DeployKind.stop, pull=(), existing=["auth"], up=())[0] == "stop_failed started"
    assert env_now(server) == ENV


def test_deploy_says_which_stopped_services_it_starts(server):
    assert "will be started: auth, billing" in run(server, changes=(), wakes=["auth", "billing"])[1]


@pytest.mark.parametrize("step", ["build", "pull"])
def test_failed_pull_puts_the_tags_back(server, step):
    server.do(f"touch /tmp/fail-{step}")
    state, text = run(server, build=["built"])
    assert state == f"{step}_failed restored"
    assert "previous tags are back" in text
    assert env_now(server) == ENV
    assert "up" not in " ".join(calls(server))


def test_failed_pull_keeps_what_someone_else_edited(server):
    server.do("touch /tmp/fail-pull /tmp/edit")
    assert run(server)[0] == "pull_failed kept"
    assert env_now(server) == ENV.replace("v2.1.0", "v2.2.0") + "# edited\n"


def test_failed_pull_without_changes(server):
    server.do("touch /tmp/fail-pull")
    assert run(server, changes=())[0] == "pull_failed none"


def test_failed_start_keeps_the_new_tags(server):
    server.do("touch /tmp/fail-up")
    assert run(server)[0] == "start_failed started"
    assert "v2.2.0" in env_now(server)


def test_env_changed_just_before(server):
    server.do("echo X=1 >>/srv/shared/prod.env")
    assert run(server)[0] == "env_changed"
    assert not calls(server)


def test_second_job_and_saving_are_locked_out_while_one_runs(server):
    server.do("touch /tmp/slow")

    def during(_):
        assert run(server, changes=())[0] == "locked"
        assert server.run_now(flock(PROJECT)).exit_code == 75
    assert run(server, during=during)[0] == "ok"
    assert server.run_now(flock(PROJECT)).exit_code == 0


def test_killed_job_is_noticed(server):
    server.do("touch /tmp/slow")
    started = time.monotonic()
    assert run(server, during=lambda job: server.do(f"kill -9 $(cat {JOBS}/{job}/pid)"))[0] == "died"
    assert time.monotonic() - started < 15


# --- cancelling and time limits ---


def alive(server, pids="/tmp/stuck"):
    return server.do(f'for p in $(cat {pids}); do [ -d /proc/$p ] && echo $p; done; true').split()


def hang(server, *, then, **options):
    """Runs until the step hangs, does `then(job)`, and returns the result."""
    def during(job):
        server.do("i=0; while [ ! -s /tmp/stuck ] && [ $i -lt 50 ]; do sleep 0.2; i=$((i+1)); done; [ -s /tmp/stuck ]")
        assert len(alive(server)) == 2
        then(job)
    # the same command line and the same kind of session, but not ours
    server.do("touch /tmp/hang; setsid sh -c 'echo $$ >/tmp/other; docker() { sleep 60; }; docker pull; :' >/dev/null 2>&1 &")
    state, text = run(server, during=during, **options)
    assert not alive(server)
    assert alive(server, "/tmp/other")
    assert server.run_now(flock(PROJECT)).exit_code == 0
    return state, text


WHO = "Aśha 'O\\n' $(id)"


def test_cancel_kills_the_step_and_puts_the_tags_back(server):
    codes = []
    state, text = hang(server, then=lambda job: codes.append(server.run_now(cancel_script(job, WHO)).exit_code))
    assert (codes, state) == ([0], f"cancelled restored {WHO}")
    assert "previous tags are back" in text
    assert env_now(server) == ENV
    assert calls(server) == ["pull auth"]


@pytest.mark.parametrize("kind", ["deploy", "stop"])
def test_cancel_once_containers_change_leaves_env_alone(server, kind):
    options = {"changes": (), "existing": ["auth"], "kind": DeployKind.stop} if kind == "stop" else {}
    state, _ = hang(server, pull=(), then=lambda job: server.do(cancel_script(job, "Ben")), **options)
    assert state == "cancelled started Ben"
    assert ("v2.2.0" in env_now(server)) == (kind == "deploy")


def test_first_cancel_counts_and_a_late_one_is_refused(server):
    def twice(job):
        server.do(f"echo Ben >{JOBS}/{job}/cancel")
        assert server.run_now(cancel_script(job, "Asha")).exit_code == 0
        last.append(job)
    last = []
    assert hang(server, then=twice)[0] == "cancelled restored Ben"
    server.do("rm /tmp/hang")
    run(server, changes=(), during=last.append)
    server.do(f"i=0; while [ ! -f {JOBS}/{last[1]}/exit ] && [ $i -lt 50 ]; do sleep 0.2; i=$((i+1)); done")
    assert server.run_now(cancel_script(last[1], "Asha")).exit_code == 3
    assert server.run_now(cancel_script(uuid.uuid4(), "Asha")).exit_code == 44


@pytest.mark.parametrize("limit", ["pull", "start"])
def test_a_step_that_hangs_is_ended(server, monkeypatch, limit):
    monkeypatch.setitem(LIMITS, limit, 0)
    server.do("touch /tmp/hang")
    state, _ = run(server, **({"pull": ()} if limit == "start" else {}))
    assert state == {"pull": "pull_timeout restored", "start": "start_timeout started"}[limit]
    assert (env_now(server) == ENV) == (limit == "pull")
    assert server.run_now(flock(PROJECT)).exit_code == 0


def test_shutdown_puts_the_tags_back(server):
    state, _ = hang(server, then=lambda job: server.do(f"kill $(cat {JOBS}/{job}/pid)"))
    assert state == "died restored"
    assert env_now(server) == ENV


def test_what_a_killed_job_left_running_is_stopped(server):
    assert hang(server, then=lambda job: server.do(f"kill -9 $(cat {JOBS}/{job}/pid)"))[0] == "died"
    assert "v2.2.0" in env_now(server)


def test_a_script_that_starts_too_late_does_nothing(server):
    server.do("command -v setsid >/tmp/setsid; mv $(cat /tmp/setsid) /tmp/setsid.real; "
              "printf '#!/bin/sh\\nexit 0\\n' >$(cat /tmp/setsid); chmod +x $(cat /tmp/setsid)")
    try:
        job = uuid.uuid4()
        server.do(start_script(job, run_script(job, PROJECT, DeployKind.deploy, up=["auth"])), b"")
        assert server.do(follow_script(job, 0)) == "running\n"
        server.do(f"touch -d '2020-01-01 00:00:00' {JOBS}/{job}/run.sh")
        assert server.do(follow_script(job, 0)) == "never\n"
        assert server.run_now(f"cd {JOBS}/{job} && sh run.sh {job}").exit_code == 1
        assert not calls(server)
        assert server.do(follow_script(job, 0)) == "never\n"
    finally:
        server.do("mv /tmp/setsid.real $(cat /tmp/setsid)")


def test_no_setsid_means_nothing_was_started(server):
    result = server.run_now(start_script(uuid.uuid4(), "x").replace("command -v setsid", "false"), b"")
    assert (result.exit_code, "setsid" in result.stderr) == (92, True)


def test_unknown_job(server):
    assert server.run_now(follow_script(uuid.uuid4(), 0)).exit_code == 44


def test_jobs_folder_of_someone_else_is_refused(server):
    server.do(f"mkdir {JOBS}; chown 1000 {JOBS}")
    assert server.run_now(start_script(uuid.uuid4(), "echo no"), b"").exit_code == 91


def test_old_job_folders_are_removed(server):
    server.do(f"mkdir -m 700 -p {JOBS}/old {JOBS}/new; touch -d '2020-01-01 00:00:00' {JOBS}/old")
    run(server, changes=())
    assert server.do(f"cd {JOBS}; ls -d old new 2>/dev/null || true") == "new\n"


# --- saving, backups, restoring ---


@pytest.fixture
def project_on(server, monkeypatch):
    async def load(conn, project):
        result = await conn.runner.run(f"cat '{DIR}/.env'")
        state = make_state(result.stdout)
        state.info.sha256 = sha(result.stdout)
        return state

    async def nothing(*_, **__):
        return None
    monkeypatch.setattr(env_service, "load_state", load)
    monkeypatch.setattr(registry_service, "verify", nothing)
    monkeypatch.setattr(env_service.audit, "record", nothing)
    return fake_connection(server)


async def test_save_list_and_restore(project_on):
    conn = project_on
    change = SaveTagsRequest(changes=[TagChange(env_var="AUTH_TAG", tag="v2.2.0")], expected_sha256=sha(ENV))
    info = await env_service.save(conn, PROJECT, change)
    new = ENV.replace("v2.1.0", "v2.2.0")
    assert info.sha256 == sha(new)
    with pytest.raises(AppError) as error:
        await env_service.save(conn, PROJECT, change)
    assert error.value.info.code == ErrorCode.env_changed

    (backup,) = await env_service.backups(conn, PROJECT)
    assert backup.changes == [{"env_var": "AUTH_TAG", "current": "v2.2.0", "backup": "v2.1.0"}]
    assert SECRET not in backup.model_dump_json()
    info = await env_service.restore(conn, PROJECT, RestoreBackupRequest(name=backup.name, expected_sha256=sha(new)))
    assert info.sha256 == sha(ENV)
    assert len(await env_service.backups(conn, PROJECT)) == 2
    for name in ("other.env.bak.20200101_000000", "prod.env.bak.20200101_000000"):
        with pytest.raises(AppError) as error:
            await env_service.restore(conn, PROJECT, RestoreBackupRequest(name=name, expected_sha256=sha(ENV)))
        assert error.value.info.code == ErrorCode.not_found


async def test_registry_script(server):
    digest = "sha256:" + "b" * 64
    server.do("cat >/usr/local/bin/crane; chmod +x /usr/local/bin/crane", f"""#!/bin/sh
case "$*" in
  "digest --insecure plain:5000/a:1") echo {digest} ;;
  "digest r.test/b:2") echo "Error: GET https://r.test: MANIFEST_UNKNOWN: manifest unknown" >&2; exit 1 ;;
  "manifest --insecure --platform linux/amd64 plain:5000/a:1") printf '{{"config": {{"digest": "sha256:cfg"}}}}' ;;
  *) echo "unexpected $*" >&2; exit 1 ;;
esac
""".encode())
    server.do("cat >/usr/local/bin/docker", b"""#!/bin/sh
case "$1 $2" in
  "info --format") echo "plain:5000 127.0.0.0/8 " ;;
  "version --format") echo amd64 ;;
  "image inspect") [ "$5" = plain:5000/a:1 ] && echo '"sha256:cfg" ["plain:5000/a@sha256:old"]' ;;
esac
""")
    registry_service.forget("10.0.0.1:22")
    refs = ["plain:5000/a:1", "r.test/b:2"]
    remotes, images = await registry_service.lookup(fake_connection(server), refs, local=refs)
    assert remotes[refs[0]].digest == digest
    assert remotes[refs[0]].matches(images[refs[0]])
    assert remotes[refs[1]].result == "not_found"
    assert refs[1] not in images


# --- crane ---


CRANE = "/usr/local/bin/crane"
URL = "https://example.test/crane.tgz"
# Stand-ins for curl and wget. A file /tmp/fail-<name> makes one fail.
DOWNLOADER = """#!/bin/sh
echo "${0##*/}" >>/tmp/calls
[ -f "/tmp/fail-${0##*/}" ] && exit 7
for arg; do [ "$last" = -o ] || [ "$last" = -O ] && cp /tmp/crane.tgz "$arg"; last=$arg; done
exit 0
"""


@pytest.fixture
def archive(server):
    server.do(f"cat >/tmp/crane; chmod +x /tmp/crane; cd /tmp; tar -czf crane.tgz crane; rm -f {CRANE} /tmp/crane",
              b"#!/bin/sh\necho v1\n")
    for tool in ("curl", "wget"):
        server.do(f"cat >/usr/local/bin/{tool}; chmod +x /usr/local/bin/{tool}", DOWNLOADER.encode())
    yield server.do("sha256sum </tmp/crane.tgz | cut -c1-64").strip()
    server.do("rm -f /usr/local/bin/curl /usr/local/bin/wget /usr/local/bin/crane")


def install(server, checksum, how="download", data=None):
    return server.run_now(f"set -- {how} {checksum} {URL}\n{INSTALL}", data).exit_code


def test_crane_download_falls_back(server, archive):
    assert install(server, archive) == 0
    assert server.do(f"stat -c '%u %a' {CRANE}; ls -A /usr/local/bin | grep new || true; cat /tmp/calls") == "0 755\ncurl\n"
    server.do(f"rm {CRANE} /tmp/calls; touch /tmp/fail-curl")
    assert install(server, archive) == 0
    assert server.do("cat /tmp/calls") == "curl\nwget\n"
    server.do(f"rm {CRANE}; touch /tmp/fail-wget")
    assert install(server, archive) == 20
    assert install(server, archive, "upload", b"cut off") == 21
    assert server.run_now(f"test -e {CRANE}").exit_code == 1
