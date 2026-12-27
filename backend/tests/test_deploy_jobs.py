"""Following, cancelling and picking up deployments, with the database but without a real server."""

import asyncio
import json
import uuid
from datetime import UTC, datetime

import pytest
from conftest import eventually
from services_fixtures import PROJECT, SECRET, container, fake_connection, make_state
from sqlalchemy import event, select

from app.db import Db, engine
from app.errors import AppError
from app.models import AuditEvent
from app.models import Deployment as Row
from app.schemas import DeployRequest
from app.services import deploy_service as service
from app.services import docker_service
from app.services.shell import Section
from app.ssh.coordinator import coordinator
from app.ssh.root_runner import CommandResult
from app.ssh.session_manager import not_connected, sessions

KEY = "10.0.0.1:22"


class Server:
    """Answers the scripts of deploy_service. `outcomes` is what follow_script says, one after the other."""

    def __init__(self, *outcomes, cancel=0, start=0):
        self.outcomes, self.cancel, self.start = list(outcomes), cancel, start
        self.scripts, self.go = [], asyncio.Event()
        self.go.set()

    async def run(self, script, *, input=None, timeout=60):
        self.scripts.append(script)
        if "done_yet" in script:
            if not self.cancel:
                self.outcomes = [f"cancelled restored {script.partition('%s\\n')[2].split()[1]}\n"]
                self.go.set()
            return CommandResult(self.cancel, "", "")
        if "setsid nohup" in script:
            return CommandResult(self.start, "", "no room" if self.start else "")
        if "pid.none" in script:
            await self.go.wait()
            outcome = self.outcomes.pop(0) if self.outcomes else "running\n"
            if isinstance(outcome, Exception):
                raise outcome
            await asyncio.sleep(0.01)
            return CommandResult(44 if outcome == "missing" else 0, outcome, "")
        return CommandResult(0, "", "")


@pytest.fixture
async def connected(database, monkeypatch):
    """`connected(server)` makes everyone reach that server."""
    ready = []
    monkeypatch.setattr(sessions, "ready_on", lambda key: list(ready) if key == KEY else [])
    monkeypatch.setattr(service, "CONTACT_ATTEMPTS", 1)

    async def no_project(*_):
        raise not_connected()
    monkeypatch.setattr(service, "find_project", no_project)
    monkeypatch.setattr(service, "load_state", lambda *_: state())

    async def state():
        return make_state(containers={"auth": [container()]})

    async def nothing(*_, **__):
        return None
    monkeypatch.setattr(service.registry_service, "verify", nothing)

    def connect(runner, **values):
        ready.append(fake_connection(runner, host_key=KEY, **values))
        return ready[-1]
    connect.ready = ready
    yield connect
    ready.clear()
    await eventually(lambda: not service.jobs)
    service.finished.clear()
    coordinator._locks.pop(KEY, None)


def start(conn, tag="v3"):
    request = DeployRequest(kind="deploy", services=["auth"], changes=[{"env_var": "AUTH_TAG", "tag": tag}],
                            expected_sha256=make_state().info.sha256)
    return service.deploy(conn, PROJECT, request)


async def stored(deployment_id):
    async with Db() as db:
        return await db.get(Row, deployment_id)


async def left_behind(**values):
    row = Row(**{"id": uuid.uuid4(), "host_key": KEY, "project": "acme", "working_dir": PROJECT.working_dir, "kind": "deploy",
                 "state": "running", "step": "pull", "services": ["auth"], "ssh_user": "deploy", "log": "old log",
                 "started_at": datetime.now(UTC), "changes": [
                     {"env_var": "AUTH_TAG", "from_tag": "v2.1.0", "to_tag": "v3", "services": ["auth"]}]} | values)
    async with Db() as db, db.begin():
        db.add(row)
    return row.id


def output(deployment_id, *steps, end="running"):
    return f"{end}\n" + "".join(f"::serverferry {deployment_id} {step}\n" for step in steps)


async def test_cancel_from_a_colleagues_connection(connected):
    server = Server()
    server.go.clear()
    asha, ben = connected(server), connected(server, id="c2", nickname=None, username="ben")
    deployment = await start(asha)
    assert deployment.can_cancel
    result = await service.cancel(ben, deployment.id)
    assert (result.state, result.can_cancel) == ("failed", False)
    assert result.error == "Cancelled by ben. The previous tags are back in .env and nothing was restarted."
    assert not coordinator.deploy_lock(KEY).locked()
    assert KEY not in coordinator.active
    assert "Cancelled by ben." in (await stored(deployment.id)).log

    async def actions():
        async with Db() as db:
            return {(row.action, row.ssh_user) for row in await db.scalars(select(AuditEvent))}
    assert ("deploy.cancelled", "ben") in await actions()
    with pytest.raises(AppError, match="no longer"):
        await service.cancel(ben, deployment.id)
    with pytest.raises(AppError, match="not found"):
        await service.cancel(fake_connection(server, host_key="other:22"), deployment.id)


async def test_cancel_after_a_restart_of_the_app(connected):
    conn = connected(Server())
    deployment_id = await left_behind()
    result = await service.cancel(conn, deployment_id)
    assert (result.state, result.error.partition(".")[0]) == ("failed", "Cancelled by Asha")


async def test_cancel_too_late_or_during_the_health_check(connected):
    conn = connected(Server(cancel=3))
    deployment_id = await left_behind()
    with pytest.raises(AppError, match="no longer"):
        await service.cancel(conn, deployment_id)
    checking = await left_behind(step="health")
    with pytest.raises(AppError, match="no longer"):
        await service.cancel(conn, checking)


@pytest.mark.parametrize(("steps", "end", "hint", "back"), [
    (("save", "pull"), "died", "may still be in .env", True), (("save",), "died", "may still be in .env", True),
    (("pull",), "died", "cut off", False), (("save", "pull"), "died restored", "previous tags are back", False),
    (("save", "pull"), "pull_failed kept", "still in .env", True),
    (("save", "pull"), "pull_timeout restored", "longer than 30 minutes", False),
    (("save", "start"), "start_timeout started", "Some containers may already", True),
    ((), "never", "Nothing was changed", False),
])
async def test_endings_and_rollback(connected, steps, end, hint, back):
    deployment_id = await left_behind(step=None)
    conn = connected(Server(output(deployment_id, *steps, end=end)))
    await service.reconcile(conn)
    await eventually(lambda: not service.jobs)
    service.finished.clear()
    row = await stored(deployment_id)
    assert hint in row.error
    assert service.to_schema(row).can_roll_back is back


async def test_slow_start_is_followed_and_a_failed_one_is_not(connected):
    server = Server("running\n", "running\n", "pull_failed restored\n")
    deployment = await start(connected(server))
    await eventually(lambda: not service.jobs)
    assert (await stored(deployment.id)).error.startswith("Pulling the images failed.")
    server.outcomes, server.start = ["missing"], 92
    deployment = await start(connected.ready[0])
    await eventually(lambda: not service.jobs)
    row = await stored(deployment.id)
    assert (row.error, row.log) == ("The deployment could not be started on the server. Nothing was changed.", "no room")
    # The answer was a failure, but the script is there after all.
    server.outcomes, server.start = ["pull_failed none\n"], 124
    deployment = await start(connected.ready[0])
    await eventually(lambda: not service.jobs)
    assert (await stored(deployment.id)).error.startswith("Pulling")


async def test_login_while_a_lost_job_is_being_stored(connected, monkeypatch):
    storing, go_on = asyncio.Event(), asyncio.Event()
    original = service.Job.store

    async def slow_store(self, **options):
        if self.row.state == "unknown":
            storing.set()
            await go_on.wait()
        return await original(self, **options)
    monkeypatch.setattr(service.Job, "store", slow_store)
    deployment = await start(connected(Server(not_connected())))
    connected.ready.clear()
    await storing.wait()
    conn = connected(Server("pull_failed none\n"))
    await service.reconcile(conn)  # on_ready of the new login: it cannot do anything yet
    go_on.set()
    await eventually(lambda: service.finished[deployment.id].row.finished_at)


async def test_login_while_the_database_is_down(connected, monkeypatch):
    deployment_id = await left_behind()
    conn = connected(Server("pull_failed none\n"))
    pick_up, failures = service._pick_up, [OSError(), OSError()]

    async def flaky(conn):
        if failures:
            raise failures.pop()
        await pick_up(conn)
    monkeypatch.setattr(service, "_pick_up", flaky)
    real_sleep = asyncio.sleep
    monkeypatch.setattr(service.asyncio, "sleep", lambda seconds: real_sleep(min(seconds, 0.01)))
    await service.reconcile(conn)
    await eventually(lambda: not service.jobs)
    assert (await stored(deployment_id)).state == "failed"


async def test_a_new_deployment_is_not_taken_for_one_left_behind(connected, monkeypatch):
    server = Server()
    server.go.clear()
    conn = connected(server)
    seen = []

    def committed(_):
        seen.append(len(service.jobs))
    event.listen(engine.sync_engine, "commit", committed)
    try:
        deployment = await start(conn)
    finally:
        event.remove(engine.sync_engine, "commit", committed)
    assert seen[0] == 1
    await service.cancel(conn, deployment.id)


async def test_history_does_not_read_logs(connected):
    conn = connected(Server())
    await left_behind(state="succeeded")
    statements = []

    def before(*args):
        statements.append(args[2])
    event.listen(engine.sync_engine, "before_cursor_execute", before)
    try:
        assert len(await service.history(conn, 50)) == 1
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", before)
    assert not any("deployments.log" in statement for statement in statements)


# --- secrets in container logs ---


def test_container_environment_is_hidden():
    redact = make_state().redact
    env = {"JWT_SECRET": "s3cr3t", "DATABASE_URL": "postgres://app:p%40ss-w0rd@db/x", "API_TOKEN": 'a"b\\c',
           "ODD": "zX81-kq20-77", "NODE_ENV": "production", "PORT": "8080", "LANG": "en_US.UTF-8", "PATH": "/usr/bin:/bin",
           "PG_VERSION": "17.12-alpine", "POSTGRES_PASSWORD": "worker", "SERVICE_KEY": "abc"}
    shown = redact.with_container_env(env)(
        f"{SECRET} s3cr3t s3cr3ts pw p%40ss-w0rd p@ss-w0rd \"a\\\"b\\\\c\" zX81-kq20-77 production 8080 en_US.UTF-8 "
        "/usr/bin:/bin 17.12-alpine worker registry.test/acme/auth:v2.1.0 abc")
    assert shown == ("*** *** s3cr3ts pw *** *** \"***\" *** production 8080 en_US.UTF-8 /usr/bin:/bin 17.12-alpine worker "
                     "registry.test/acme/auth:v2.1.0 abc")
    assert "s3cr3t" in redact("s3cr3t")  # the original is unchanged


async def test_log_of_a_failed_container(connected):
    cut = "half-a-secret s3cr3t\n" + "x" * (service.LOG_TAIL - 21)

    def section(name, text):
        import base64
        return f"@{name} 0 {base64.b64encode(text.encode()).decode()}\n"

    class Logs(Server):
        text = "\x1b[31mpassword s3cr3t is wrong\x1b[0m\n"

        async def run(self, script, **_):
            return CommandResult(0, section("log", self.text) + section("env", json.dumps(["DB_PASS=s3cr3t", "A"])), "")
    server = Logs()
    connected(server)
    job = service.Job(await stored(await left_behind()), connected.ready[0], make_state().redact)
    await job._show_logs([container()])
    assert "password *** is wrong" in job.log.decode()
    server.text = cut
    await job._show_logs([container()])
    assert "half-a-secret" not in job.log.decode()
    assert job._redactor_for(Section(0, b"nonsense")) is job.redact


# --- one container ---


async def test_container_that_removes_itself(connected):
    full = "a" * 64

    class Gone(Server):
        async def run(self, script, **_):
            return CommandResult(0, f"{full} /one-off acme/job:1\n" if "container inspect" in script else "", "")
    result = await docker_service.act(connected(Gone()), "one-off", "stop")
    assert (result.id, result.name, result.state) == (full, "one-off", "removed")
    async with Db() as db:
        assert [(row.action, row.target) for row in await db.scalars(select(AuditEvent))] == [("container.stop", "one-off")]
