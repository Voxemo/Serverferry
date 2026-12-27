"""The parts of a deployment that need no server."""

from datetime import UTC, datetime
from uuid import uuid4

import pytest
from services_fixtures import PROJECT, SECRET, container, fake_connection, make_state

from app.errors import AppError
from app.models import Deployment as Row
from app.schemas import DeployKind, DeployState, DeployStep, ErrorCode, TagChange
from app.services import env_service, registry_service
from app.services.compose_service import ServiceState
from app.services.deploy_service import (
    STABLE_SECONDS,
    HealthWatch,
    Job,
    _affected,
    _changes_to_undo,
    _ledger,
    to_schema,
)
from app.services.docker_service import find_databases
from app.services.env_service import plan_changes, refs_for
from app.services.shell import compose
from app.ssh.coordinator import coordinator

WORKER = "registry.test/acme/worker"


def change(**tags):
    return [TagChange(env_var=var, tag=tag) for var, tag in tags.items()]


# --- planning ---


def test_plan_shows_only_changed_lines():
    plan = plan_changes(make_state(), change(AUTH_TAG="v3", WHOLE="v4", WORKER_TAG="staging", OLD_SERVICE_VERSION="8"))
    assert [(line.env_var, line.line, line.before, line.after, line.services) for line in plan.lines] == [
        ("AUTH_TAG", 2, "AUTH_TAG='v2.1.0'", "AUTH_TAG='v3'", ["auth"]),
        ("WHOLE", 5, "WHOLE=registry.test/acme/whole:v3", "WHOLE=registry.test/acme/whole:v4", ["whole"]),
        ("OLD_SERVICE_VERSION", 8, "OLD_SERVICE_VERSION=7.1", "OLD_SERVICE_VERSION=8", [])]
    assert plan.services == ["auth", "whole", "worker", "worker-scheduler"]
    assert SECRET not in str(plan.lines)


@pytest.mark.parametrize(("env", "tag", "line"), [
    ("A=1", "v2", "BILLING_TAG=v2"), ("IMG=r/a\n", None, "IMG=r/a:v2"), ("IMG='r:5000/a'\n", None, "IMG='r:5000/a:v2'"),
    ("H=r\nIMG=${H}/a:v1\n", None, "IMG=${H}/a:v2"), ("IMG=r/a:v1@sha256:ab\n", None, "IMG=r/a:v2"),
    ('IMG="r:5000/a@sha256:ab"\n', None, 'IMG="r:5000/a:v2"'),
    ("", None, "IMG=r/default:v2"),
])
def test_plan_for_missing_variables_and_whole_images(env, tag, line):
    config = {"services": {"billing": {"image": "r/b:${BILLING_TAG:-v1}"}, "img": {"image": "${IMG:-r/default:v1}"}}}
    plan = plan_changes(make_state(env, config), change(**({"BILLING_TAG": tag} if tag else {"IMG": "v2"})))
    assert plan.lines[0].after == line
    assert (plan.lines[0].before == "") == ("IMG" not in env or bool(tag))


@pytest.mark.parametrize(("env", "var"), [("A=1", "DB_PASSWORD"), ("AUTH_TAG='open\n", "AUTH_TAG")])
def test_plan_refuses_what_it_must_not_touch(env, var):
    with pytest.raises(AppError) as error:
        plan_changes(make_state(env), change(**{var: "v1"}))
    assert error.value.info.code == ErrorCode.env_invalid


def test_refs_use_the_new_tags():
    state = make_state()
    assert refs_for(state, ["auth", "billing", "built", "proxy"], change(AUTH_TAG="v3")) == [
        "registry.test/acme/auth:v3", "registry.test/acme/billing:v1.4.2", "nginx:1.27"]


def test_who_is_affected():
    old = {"worker-scheduler": [container("worker-scheduler", f"{WORKER}:v1")], "worker": [container("worker", f"{WORKER}:staging")]}
    state = make_state(containers=old)
    nothing = plan_changes(state, [])
    assert _affected(state, DeployKind.deploy, ["auth"], nothing) == ["auth"]
    assert _affected(state, DeployKind.deploy, ["worker"], nothing) == ["worker", "worker-scheduler"]  # saved earlier
    assert _affected(state, DeployKind.deploy, ["auth"], plan_changes(state, change(WORKER_TAG="v2"))) == [
        "auth", "worker", "worker-scheduler"]
    assert len(_affected(state, DeployKind.deploy_all, [], nothing)) == 7
    for services, text in ((["nope"], "nope"), ([], "no service to deploy")):
        with pytest.raises(AppError, match=text):
            _affected(state, DeployKind.deploy, services, nothing)


def test_profile_services_are_only_deployed_when_named():
    config = {"services": {"api": {"image": "r/a:${T}"}, "tool": {"image": "r/a:${T}", "profiles": ["x"]}}}
    state = make_state("T=v1", config)
    plan = plan_changes(state, change(T="v2"))
    assert _affected(state, DeployKind.deploy, [], plan) == ["api"]
    assert _affected(state, DeployKind.deploy_all, [], plan) == ["api"]
    assert _affected(state, DeployKind.deploy, ["tool"], plan) == ["tool", "api"]


def test_ledger_tells_what_goes_live():
    state = make_state(containers={"auth": [container(ref="registry.test/acme/auth:v1")]})

    def ledger(names, **tags):
        return [(c.env_var, c.from_tag, c.to_tag, c.services) for c in _ledger(state, names, plan_changes(state, change(**tags)))]
    assert ledger(["auth"]) == [("AUTH_TAG", "v1", "v2.1.0", ["auth"])]  # saved before, live now
    assert ledger(["auth"], AUTH_TAG="v3") == [("AUTH_TAG", "v1", "v3", ["auth"])]
    assert ledger(["auth"], AUTH_TAG="v1") == [("AUTH_TAG", "v2.1.0", "v1", ["auth"])]
    assert ledger(["billing"]) == []


def row(**values):
    return Row(**{"id": uuid4(), "host_key": "h", "project": "acme", "working_dir": PROJECT.working_dir, "kind": "deploy",
                  "state": "succeeded", "step": "health", "services": ["auth"], "recreate": False, "ssh_user": "u",
                  "started_at": datetime.now(UTC), "changes": [
                      {"env_var": "AUTH_TAG", "from_tag": "v1", "to_tag": "v2.1.0", "services": ["auth"],
                       "env_path": "/x/.env"}]} | values)


@pytest.mark.parametrize(("values", "expected"), [
    ({}, True), ({"state": "failed"}, True), ({"state": "failed", "step": "start"}, True),
    ({"state": "failed", "step": "pull"}, False), ({"state": "failed", "step": None}, False),
    ({"state": "running"}, False), ({"state": "unknown"}, False), ({"changes": []}, False),
    ({"changes": [{"env_var": "A", "from_tag": None, "to_tag": "v1"}]}, False),
    ({"changes": [{"env_var": "A", "from_tag": "sha256:ab", "to_tag": "v1"}]}, False),
])
def test_can_roll_back(values, expected):
    assert to_schema(row(**values)).can_roll_back is expected


def test_undo_restores_only_what_differs():
    original = to_schema(row())
    assert _changes_to_undo(make_state(), original) == change(AUTH_TAG="v1")
    running_new = make_state("AUTH_TAG=v1", containers={"auth": [container()]})
    assert _changes_to_undo(running_new, original) == change(AUTH_TAG="v1")
    with pytest.raises(AppError, match="already in use"):
        _changes_to_undo(make_state("AUTH_TAG=v1"), original)


def test_compose_command():
    assert compose(PROJECT) == ("clean docker compose -p acme --project-directory '/srv/my acme' "
                                "-f '/srv/my acme/compose.yml'")
    elsewhere = PROJECT.model_copy(update={"env_path": "/etc/a b.env"})
    assert " --env-file '/etc/a b.env' " in compose(elsewhere)


def test_lock_says_who_and_what():
    conn = fake_connection(None, host_key="lock-test")
    coordinator.active["lock-test"] = to_schema(row(state="running", nickname="Asha", services=["auth", "billing"]))
    try:
        assert "Asha is deploying auth, billing on this server." in env_service.locked_error(conn.host_key).info.message
    finally:
        del coordinator.active["lock-test"]


# --- log ---


def test_feed_cuts_markers_colours_and_secrets():
    state = make_state()
    job = Job(row(state="running", step=None), fake_connection(None), state.redact)
    marker = f"::serverferry {job.row.id} "
    raw = (f"first\n{marker}pull\n\x1b[32mPulling\x1b[0m 10%\rPulling 100%\r\nurl://u:{SECRET}@db é\nlast").encode()
    for index in range(len(raw)):  # byte by byte: nothing may slip through at a boundary
        job.feed(raw[index : index + 1])
    job.feed(b"", final=True)
    assert job.log.decode() == "first\nPulling 100%\nurl://u:***@db é\nlast\n"
    assert job.row.step == DeployStep.pull
    assert job.read == len(raw)


def test_long_logs_are_cut_but_offsets_stay_true(monkeypatch):
    monkeypatch.setattr("app.services.deploy_service.LOG_KEPT", 1000)
    job = Job(row(state=DeployState.running), fake_connection(None))
    for number in range(1000):
        job.write(f"{number:09}\n")
    assert job.dropped + len(job.log) == 10_000
    assert job.log.endswith(b"000000999\n")
    assert len(job.log) <= 4000


# --- health ---


def look(watch, now, *containers, **options):
    item = ServiceState(make_state().services["auth"].service, "registry.test/acme/auth:v2.1.0", containers=list(containers),
                        **options)
    return watch.look([item], {item.ref: "sha256:local"}, now)


def test_health_check_decides():
    watch = HealthWatch()
    assert not look(watch, 0, container(health="starting"))
    assert look(watch, 1, container(health="healthy"))
    assert not watch.problems
    assert look(watch, 2, container(health="unhealthy"))
    assert "unhealthy" in watch.problems["id-auth"]


def test_without_health_check_it_must_stay_up():
    watch = HealthWatch()
    assert not look(watch, 0, container())
    assert not look(watch, 4, container(started_at="t1", restarts=1))  # restarted: the clock starts again
    assert not look(watch, STABLE_SECONDS + 1, container(started_at="t1", restarts=1))
    assert look(watch, STABLE_SECONDS + 4, container(started_at="t1", restarts=1))
    assert not watch.problems


def test_crash_loop_and_exit():
    watch = HealthWatch()
    assert not look(watch, 0, container(state="restarting", restarts=1, exit_code=3))
    assert look(watch, 2, container(state="running", restarts=4, exit_code=3))
    assert "keeps restarting" in watch.problems["id-auth"]
    watch = HealthWatch()
    assert look(watch, 0, container(state="exited", exit_code=1, policy="no"))
    assert "exit code 1" in watch.problems["id-auth"]


def test_exit_code_of_a_crash_loop():
    watch = HealthWatch()
    look(watch, 0, container(state="restarting", restarts=1, exit_code=3))
    assert look(watch, 2, container(state="running", restarts=4, exit_code=0))  # running again for a moment
    assert watch.problems["id-auth"] == "auth keeps restarting (exit code 3)"
    watch = HealthWatch()
    look(watch, 0, container())
    assert look(watch, 2, container(restarts=3))
    assert watch.problems["id-auth"] == "auth keeps restarting"


def test_one_off_task_and_absent_containers():
    assert look(HealthWatch(), 0, container(state="exited", policy="no"))
    watch = HealthWatch()
    assert look(watch, 0, container(state="exited"))  # a service that should stay up
    assert watch.problems
    assert not look(HealthWatch(), 0)
    assert look(HealthWatch(), 0, may_be_absent=True)


def test_old_image_is_not_healthy():
    for wrong in (container(image_id="sha256:old", health="healthy"),
                  container(ref="registry.test/acme/auth:v1", health="healthy")):
        watch = HealthWatch()
        assert not look(watch, 0, wrong)
        assert "another image" in watch.waiting["id-auth"]


def test_start_keeps_the_image_a_container_has():
    item = ServiceState(make_state().services["auth"].service, "registry.test/acme/auth:v2.1.0",
                        containers=[container(image_id="sha256:old", health="healthy")])
    assert HealthWatch(any_image=True).look([item], {item.ref: "sha256:local"}, 0)
    assert not HealthWatch().look([item], {item.ref: "sha256:local"}, 0)


# --- stop, start, restart ---


@pytest.mark.parametrize("kind", ["stop", "start", "restart"])
def test_service_actions_touch_only_what_was_asked(kind):
    state = make_state(containers={"worker-scheduler": [container("worker-scheduler", f"{WORKER}:v1")]})
    assert _affected(state, DeployKind(kind), ["worker", "worker"], plan_changes(state, [])) == ["worker"]
    with pytest.raises(AppError, match="nope"):
        _affected(state, DeployKind(kind), ["nope"], plan_changes(state, []))
    assert not to_schema(row(kind=kind, changes=[])).can_roll_back


@pytest.mark.parametrize(("values", "here", "expected"), [
    ({"exit_code": 137}, False, True), ({"exit_code": 143}, False, True), ({"exit_code": 0}, False, True),
    ({"exit_code": 1}, False, True),  # Docker would have restarted a crash
    ({"exit_code": 137, "trouble": True}, True, False), ({"exit_code": 127, "trouble": True}, False, False),
    ({"exit_code": 1, "policy": "no"}, False, False), ({"exit_code": 1, "policy": "no"}, True, True),
    ({"exit_code": 143, "policy": "no"}, False, True), ({"exit_code": 1, "policy": "on-failure"}, False, False),
    ({"state": "running"}, True, False), ({"state": "restarting", "exit_code": 1}, True, False),
])
def test_stopped_or_crashed(values, here, expected):
    item = make_state(containers={"auth": [container(**{"state": "exited"} | values)]}).services["auth"]
    item.stopped_here = here
    assert item.stopped is expected
    status = registry_service.decide(item, None, None)[0]
    assert (status == "stopped") is expected


def test_stopped_needs_every_container():
    both = [container(id="1"), container(id="2", state="exited", exit_code=137)]
    assert not make_state(containers={"auth": both}).services["auth"].stopped
    assert not make_state().services["auth"].stopped


# --- databases ---


def test_find_databases():
    ids = [character * 64 for character in "abcdefg"]
    text = "\n".join([
        f"@{ids[0]} registry.test:5000/acme/postgres:17-alpine", "POSTGRES_USER=acme", "POSTGRES_DB=acme_db", "PGDATA=/x",
        f"@{ids[1]} timescale/timescaledb-ha:pg17", "POSTGRES_USER=only",
        f"@{ids[2]} bitnami/postgresql", "POSTGRESQL_USERNAME=b=c", "POSTGRESQL_DATABASE=d",
        f"@{ids[3]} acme/own-db:1", "PGDATA=/var/lib/postgresql/data",
        f"@{ids[4]} acme/web:1", "POSTGRES_USER=acme", "POSTGRES_DB=acme_db",  # a client's settings
        f"@{ids[5]} postgrest/postgrest:v12", f"@{ids[6]} prometheuscommunity/postgres-exporter"])
    assert {key[0]: (info.username, info.database) for key, info in find_databases(text).items()} == {
        "a": ("acme", "acme_db"), "b": ("only", "only"), "c": ("b=c", "d"), "d": ("postgres", "postgres")}
