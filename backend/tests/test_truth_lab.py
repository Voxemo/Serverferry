"""Does the server really look the way the app says it does?

Every action goes through the app. What happened is then read with `docker exec` on the server itself, so a mistake
in the app cannot hide itself: nothing here trusts what the app answers. Uses a project of its own on lab-otp-first.
"""

import asyncio
import json
import subprocess

import pytest
from test_deploy_lab import clean_module_state, connect, one_at_a_time  # noqa: F401 - fixtures

from app.services import deploy_service, registry_service
from app.ssh.session_manager import sessions

pytestmark = [pytest.mark.lab, pytest.mark.usefixtures("lab")]

FOLDER, ENV = "/srv/truth", "/srv/truth-conf/prod.env"  # not next to each other, as on many real servers
R = "registry.lab.test/acme"
START = """# do not touch this comment
ONE_TAG=v1.4.2
export TWO_TAG="v0.14.1"   # shared by two services

SECRET=fake-db-pa-truth
"""
COMPOSE = f"""name: truth
services:
  one: {{image: "{R}/billing:${{ONE_TAG}}", stop_grace_period: 1s, environment: {{S: "${{SECRET}}"}}}}
  two-a: {{image: "{R}/worker:${{TWO_TAG}}", stop_grace_period: 1s}}
  two-b: {{image: "{R}/worker:${{TWO_TAG}}", stop_grace_period: 1s}}
  fixed: {{image: "{R}/edge-proxy:1.4.0", stop_grace_period: 1s}}
"""


def server(script: str, *, input: str | None = None) -> str:
    """As root on the server, without the app."""
    done = subprocess.run(["docker", "exec", "-i", "serverferry-lab-lab-otp-first-1", "sh", "-c", script], input=input,
                          capture_output=True, encoding="utf-8", timeout=180, check=False)
    assert done.returncode == 0, done.stderr
    return done.stdout


def containers() -> dict[str, dict]:
    ids = server("docker ps -aq --no-trunc --filter label=com.docker.compose.project=truth").split()
    found = {}
    for item in json.loads(server(f"docker inspect {' '.join(ids)}")) if ids else []:
        found[item["Config"]["Labels"]["com.docker.compose.service"]] = {
            "id": item["Id"], "image": item["Config"]["Image"].removeprefix(f"{R}/"), "image_id": item["Image"],
            "running": item["State"]["Running"], "started": item["State"]["StartedAt"]}
    return found


def images() -> dict[str, str]:
    return {name: item["image"] for name, item in containers().items()}


def env_file() -> str:
    return server(f"cat {ENV}")


def clean() -> None:
    server("ids=$(docker ps -aq --filter label=com.docker.compose.project=truth); [ -z \"$ids\" ] || "
           "docker rm -f $ids >/dev/null; docker network rm truth_default >/dev/null 2>&1; "
           f"rm -rf {FOLDER} /srv/truth-conf")


@pytest.fixture
async def api(client, one_at_a_time):  # noqa: F811
    clean()
    server(f"mkdir -p {FOLDER} /srv/truth-conf && cat >{FOLDER}/docker-compose.yml", input=COMPOSE)
    server(f"cat >{ENV} && chmod 640 {ENV} && chown 0:1000 {ENV}", input=START)
    server(f"cd {FOLDER} && docker compose --env-file {ENV} up -d --quiet-pull 2>&1")
    sessions.on_ready.append(deploy_service.reconcile)
    api = await connect(client, 2202)
    await api.open(FOLDER, ENV)
    yield api
    clean()


BEFORE = {"one": "billing:v1.4.2", "two-a": "worker:v0.14.1", "two-b": "worker:v0.14.1", "fixed": "edge-proxy:1.4.0"}


async def act(api, action, *services):
    return await api.finished(await api.call("POST", f"{api.p}/services/action", 202, action=action, services=services))


async def test_save_writes_one_value_and_restarts_nothing(api):
    before = containers()
    env, _ = await api.services()
    await api.call("POST", f"{api.p}/env", changes=[{"env_var": "ONE_TAG", "tag": "v1.4.3"}],
                   expected_sha256=env["sha256"])
    assert env_file() == START.replace("v1.4.2", "v1.4.3")
    assert server(f"stat -c '%a %u:%g' {ENV}") == "640 0:1000\n"
    assert server(f"cat {ENV}.bak.*") == START
    assert containers() == before
    assert (await api.status())["one"] == "saved_not_deployed"


async def test_deploy_replaces_exactly_what_it_says(api):
    before = containers()
    assert images() == BEFORE
    result, _ = await api.finished(await api.deploy("two-a", TWO_TAG="v0.13.0"))
    after = containers()
    assert result["state"] == "succeeded"
    assert images() == BEFORE | {"two-a": "worker:v0.13.0", "two-b": "worker:v0.13.0"}  # they share the variable
    assert sorted(result["services"]) == ["two-a", "two-b"]
    assert all(item["running"] for item in after.values())
    assert (after["one"], after["fixed"]) == (before["one"], before["fixed"])
    assert env_file() == START.replace("v0.14.1", "v0.13.0")
    wanted = server(f"docker image inspect --format '{{{{.Id}}}}' {R}/worker:v0.13.0").strip()
    assert after["two-a"]["image_id"] == after["two-b"]["image_id"] == wanted

    back, _ = await api.finished(await api.call("POST", f"{api.c}/deployments/{result['id']}/rollback", 202))
    assert back["state"] == "succeeded"
    assert images() == BEFORE
    assert env_file() == START
    assert containers()["one"] == before["one"]


async def test_deploy_all_and_recreate(api):
    before = containers()
    result, _ = await api.finished(await api.deploy(kind="deploy_all", ONE_TAG="v1.4.3"))
    after = containers()
    assert result["state"] == "succeeded"
    assert images() == BEFORE | {"one": "billing:v1.4.3"}
    assert {name for name in after if after[name]["id"] != before[name]["id"]} == {"one"}
    result, _ = await api.finished(await api.deploy(kind="deploy_all", recreate=True))
    assert result["state"] == "succeeded"
    assert not {item["id"] for item in containers().values()} & {item["id"] for item in after.values()}


async def test_a_crashing_version_is_a_failure_and_rolls_back(api):
    result, _ = await api.finished(await api.deploy(ONE_TAG="v1.5.0-broken"))
    assert result["state"] == "failed"
    assert images()["one"] == "billing:v1.5.0-broken"  # as the app says: it is not put back by itself
    back, _ = await api.finished(await api.call("POST", f"{api.c}/deployments/{result['id']}/rollback", 202))
    assert back["state"] == "succeeded"
    one = containers()["one"]
    assert (one["image"], one["running"]) == ("billing:v1.4.2", True)
    assert env_file() == START


async def test_a_failed_pull_changes_nothing(api, monkeypatch):
    async def fine(*_):
        return None
    monkeypatch.setattr(registry_service, "verify", fine)
    before = containers()
    result, _ = await api.finished(await api.deploy(ONE_TAG="v9.9.9", TWO_TAG="v0.13.0"))
    assert result["state"] == "failed"
    assert "nothing was restarted" in result["error"]
    assert containers() == before
    assert env_file() == START


async def test_stop_start_restart(api):
    before = containers()
    result, _ = await act(api, "stop", "one", "fixed")
    now = containers()
    assert result["state"] == "succeeded"
    assert {name: item["running"] for name, item in now.items()} == {
        "one": False, "fixed": False, "two-a": True, "two-b": True}
    result, _ = await act(api, "start", "one", "fixed")
    now = containers()
    assert result["state"] == "succeeded"
    assert all(item["running"] for item in now.values())
    assert now["one"]["id"] == before["one"]["id"]
    result, _ = await act(api, "restart", "two-a")
    after = containers()
    assert result["state"] == "succeeded"
    assert after["two-a"]["running"]
    assert after["two-a"]["started"] > now["two-a"]["started"]
    assert after["two-b"] == now["two-b"]


async def test_start_and_restart_of_something_that_crashes_are_failures(api):
    server(f"sed -i 's/v1.4.2/v1.5.0-broken/' {ENV} && cd {FOLDER} && docker compose --env-file {ENV} up -d one 2>&1; "
           "docker stop -t 1 truth-one-1")
    for action in ("start", "restart"):
        result, _ = await act(api, action, "one")
        assert result["state"] == "failed", action


async def test_container_buttons(api):
    one = containers()["one"]
    for action, running in (("stop", False), ("start", True), ("restart", True)):
        answer = await api.call("POST", f"{api.c}/containers/{one['id']}/{action}")
        now = containers()["one"]
        assert (now["id"], now["running"], answer["state"] == "running") == (one["id"], running, running), action
        assert (now["started"] > one["started"]) == running, action
        one = now
    server("docker rm -f truth-one-1")
    await api.call("POST", f"{api.c}/containers/{one['id']}/start", 404)


async def test_take_down(api):
    await api.call("POST", f"{api.p}/down", 400, confirm="something else")
    assert len(containers()) == 4
    result, _ = await api.finished(await api.call("POST", f"{api.p}/down", 202, confirm="truth"))
    assert result["state"] == "succeeded"
    assert containers() == {}
    assert env_file() == START
    result, _ = await api.finished(await api.deploy(kind="deploy_all"))
    assert result["state"] == "succeeded"
    assert images() == BEFORE


async def test_a_take_down_that_leaves_something_is_a_failure(api, monkeypatch):
    """As if Compose had said it was done when it was not."""
    real = deploy_service.run_script

    def lying(*args, **kwargs):
        return real(*args, **kwargs).replace(" down || failed", " version || failed")
    monkeypatch.setattr(deploy_service, "run_script", lying)
    result, _ = await api.finished(await api.call("POST", f"{api.p}/down", 202, confirm="truth"))
    assert len(containers()) == 4
    assert result["state"] == "failed"


async def test_a_service_that_disappears_during_a_deploy_is_not_a_success(api, monkeypatch):
    real = deploy_service.Job._wait_until_healthy

    async def edited_meanwhile(job):
        server(f"sed -i '/^  one:/d' {FOLDER}/docker-compose.yml; docker rm -f truth-one-1")
        return await real(job)
    monkeypatch.setattr(deploy_service.Job, "_wait_until_healthy", edited_meanwhile)
    result, _ = await api.finished(await api.deploy("one"))
    assert result["state"] == "failed"
    assert "one" in result["error"]


async def test_cancel_leaves_everything_as_it_was(api, monkeypatch):
    before = containers()
    real = deploy_service.run_script

    def slow(job, *args, **kwargs):  # a pull that takes its time, started the way `dc` starts Compose
        wait = f"""limited 1 env SERVERFERRY_JOB={job} setsid sh -c 'echo $$ >"$0"; exec "$@"' "$job/step" sleep 4711"""
        return real(job, *args, **kwargs).replace("step pull\n", f"step pull\n{wait} || failed pull\n")
    monkeypatch.setattr(deploy_service, "run_script", slow)
    started = await api.deploy(ONE_TAG="v1.4.3")
    async with asyncio.timeout(20):
        while (await api.call("GET", f"{api.c}/deployments/{started['id']}"))["step"] != "pull":
            await asyncio.sleep(0.2)
    assert env_file() == START.replace("v1.4.2", "v1.4.3")
    result = await api.call("POST", f"{api.c}/deployments/{started['id']}/cancel")
    assert result["state"] == "failed"
    assert "Nothing was restarted" in result["error"] or "nothing was restarted" in result["error"]
    assert containers() == before
    assert env_file() == START
    assert server("ps -eo args | grep -c '[s]leep 4711' || true").strip() == "0"


async def test_restore_brings_back_the_file(api):
    env, _ = await api.services()
    await api.call("POST", f"{api.p}/env", changes=[{"env_var": "ONE_TAG", "tag": "v1.4.3"}],
                   expected_sha256=env["sha256"])
    server(f"echo ADDED=1 >>{ENV}")
    [backup] = await api.call("GET", f"{api.p}/env/backups")
    env, _ = await api.services()
    await api.call("POST", f"{api.p}/env/restore", name=backup["name"], expected_sha256=env["sha256"])
    assert env_file() == START
    kept = server(f"cat $(ls -t {ENV}.bak.* | head -1)")  # what was replaced can be brought back too
    assert "ADDED=1" in kept


async def test_someone_else_edits_the_file(api):
    env, _ = await api.services()
    server(f"sed -i s/v0.14.1/v0.13.0/ {ENV}")
    edited = env_file()
    error = await api.call("POST", f"{api.p}/env", 409, changes=[{"env_var": "ONE_TAG", "tag": "v1.4.3"}],
                           expected_sha256=env["sha256"])
    assert "Nothing was written" in error["error"]["message"]
    assert env_file() == edited


async def test_statuses_follow_the_server(api):
    assert set((await api.status()).values()) == {"up_to_date"}
    server("docker stop -t 1 truth-one-1; docker rm -f truth-fixed-1")
    status = await api.status()
    assert (status["one"], status["fixed"]) == ("finished", "not_running")  # never "up to date"
    server(f"sed -i s/v1.4.2/v9.9.9/ {ENV}")
    assert (await api.status())["one"] == "tag_missing"


async def test_disconnect_ends_the_login_on_the_server(api):
    def logins():
        return int(server("ps -eo args | grep -c '[s]shd: deploy' || true"))
    assert logins()
    terminal = await api.call("POST", f"{api.c}/terminals", kind="server", root=True)
    assert terminal["id"]
    await api.call("DELETE", api.c, 204)
    async with asyncio.timeout(10):
        while logins():
            await asyncio.sleep(0.3)
    assert server("ps -eo args | grep -c '[s]udo.* su' || true").strip() == "0"
