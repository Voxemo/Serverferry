"""Deployments against the real lab: docker compose -f lab/docker-compose.yml up -d

Uses lab-password and puts its sample project back afterwards. The crane test uses lab-otp-last.
"""

import asyncio
import json
import os
import subprocess
import sys
import uuid
from datetime import timedelta

import asyncpg
import pytest
from conftest import ROOT, SERVER, TEST_DB, eventually
from test_ssh_lab import LAB_PASSWORD, otp

from app.config import settings
from app.events import hub
from app.services import crane_service, deploy_service, registry_service
from app.ssh.coordinator import coordinator
from app.ssh.session_manager import sessions

pytestmark = [pytest.mark.lab, pytest.mark.usefixtures("lab")]

# The `database` fixture empties every table. If app.config was imported before conftest.py set the test
# database (a plugin can do that), it would be the real one.
assert settings.database_url.endswith(f"/{TEST_DB}"), "not the test database"

SECRETS = ("fake-db-pa", "fake jwt", "fake_stripe", "db.internal.lab.test", "mail.internal")
AUTH, BILLING, WORKER = "AUTH_SERVICE_TAG", "BILLING_TAG", "WORKER_TAG"
OWN = "/srv/svc-test"


def lab(*command: str) -> str:
    done = subprocess.run(["docker", "compose", "-f", str(ROOT / "lab" / "docker-compose.yml"), *command],
                          capture_output=True, text=True, timeout=300, check=True)
    return done.stdout


class Api:
    """What one browser does, over HTTP."""

    def __init__(self, client, cid):
        self.client, self.cid, self.c = client, cid, f"/api/connections/{cid}"
        self.p = ""

    @property
    def conn(self):
        return next(conn for conn in sessions.everywhere() if conn.id == self.cid)

    async def call(self, method, path, status=200, /, **body):
        response = await self.client.request(method, path, json=body or None, timeout=120)
        for secret in SECRETS:
            assert secret not in response.text, path
        assert response.status_code == status, response.text
        return response.json() if response.content else None

    async def open(self, path="/srv/acme", env_path=None):
        project = await self.call("POST", f"{self.c}/projects", path=path, env_path=env_path)
        self.p = f"{self.c}/projects/{project['id']}"
        return project

    async def services(self):
        view = await self.call("GET", f"{self.p}/services")
        return view["env"], {service["name"]: service for service in view["services"]}

    async def status(self, refresh=True):
        found = await self.call("GET", f"{self.p}/status?refresh={refresh}")
        return {item["service"]: item["status"] for item in found}

    async def deploy(self, *services, kind="deploy", status=202, recreate=False, **tags):
        env, _ = await self.services()
        return await self.call(
            "POST", f"{self.p}/deployments", status, kind=kind, services=services, recreate=recreate,
            changes=[{"env_var": var, "tag": tag} for var, tag in tags.items()], expected_sha256=env["sha256"])

    async def finished(self, deployment, timeout=180):
        url = f"{self.c}/deployments/{deployment['id']}"
        async with asyncio.timeout(timeout):
            while (now := await self.call("GET", url))["state"] in ("running", "unknown"):
                await asyncio.sleep(0.5)
        log = await self.call("GET", f"{url}/log")
        assert "::serverferry" not in log["text"]
        assert log["offset"] == len(log["text"].encode())
        # once more from the database
        job = deployment["id"]
        await eventually(lambda: uuid.UUID(job) not in deploy_service.jobs)
        deploy_service.finished.clear()
        assert await self.call("GET", url) == now
        assert await self.call("GET", f"{url}/log") == log
        return now, log["text"]

    async def root(self, script, input=None):
        result = await self.conn.runner.run(script, input=input, timeout=120)
        assert result.exit_code == 0, result
        return result.stdout


async def connect(client, port=2201, nickname="Asha"):
    body = {"host": "127.0.0.1", "port": port, "username": "deploy", "password": LAB_PASSWORD, "nickname": nickname}
    response = await client.post("/api/connections", json=body)
    assert response.status_code == 202, response.text
    api = Api(client, response.json()["id"])

    async def settled():
        async with asyncio.timeout(60):
            while (now := await api.call("GET", "/api/connections")):
                me = next(conn for conn in now if conn["id"] == api.cid)
                if me["prompt"] or me["state"] in ("ready", "failed", "closed"):
                    return me
                await asyncio.sleep(0.1)
    me = await settled()
    while me["prompt"]:
        if me["prompt"]["kind"] == "host_key":
            await api.call("POST", f"{api.c}/host-key", prompt_id=me["prompt"]["id"], accept=True)
        else:
            await api.call("POST", f"{api.c}/challenge", prompt_id=me["prompt"]["id"],
                           answers=[otp.totp(otp.lab_secret())])
        await asyncio.sleep(0.2)
        me = await settled()
    assert me["state"] == "ready", me["error"]
    return api


@pytest.fixture(autouse=True)
def clean_module_state():
    registry_service._cache.clear()
    registry_service._tag_cache.clear()
    yield
    deploy_service.jobs.clear()
    deploy_service.finished.clear()


@pytest.fixture
async def one_at_a_time():
    """These tests change a shared server, and the suite may be running twice on this PC."""
    connection = await asyncpg.connect(database="serverferry", timeout=5, **SERVER)
    await connection.execute("SELECT pg_advisory_lock(8802201)")
    yield
    await connection.close()


@pytest.fixture
async def api(client, one_at_a_time):
    sessions.on_ready.append(deploy_service.reconcile)
    api = await connect(client)
    await api.root("cp -p /srv/acme/.env /srv/acme/.keep; ls -A /srv/acme >/tmp/svc-before")
    await api.open()
    yield api
    api = await connect(client)
    await api.root("cd /srv/acme && mv -f .keep .env && "
                   "for f in .env.bak.*; do grep -qxF \"$f\" /tmp/svc-before || rm -f \"$f\"; done; rm /tmp/svc-before")
    # Does nothing if all is well; a test that failed halfway may have left a service stopped or without a container.
    await api.root("cd /srv/acme && docker compose up -d --quiet-pull 2>&1")


@pytest.fixture
async def own(api):
    """A small project of our own, whose .env lives elsewhere."""
    await api.root(f"""mkdir -p {OWN}/app {OWN}/conf
cat >{OWN}/app/docker-compose.yml <<'E'
name: svc-test
services:
  edge:
    image: registry.lab.test/acme/edge-proxy:${{EDGE_TAG}}
    environment: {{PASSWORD: "${{DB_PASSWORD:?}}"}}
    stop_grace_period: 0s
  job:
    image: registry.lab.test/acme/edge-proxy:${{EDGE_TAG}}
    command: ["sh", "-c", "exit 0"]
E
printf "EDGE_TAG='1.4.0' # note\\nDB_PASSWORD='fake-db-pa-other'\\n" >{OWN}/conf/prod.env""")
    yield api
    api = await connect(api.client)
    await api.root(f"cd {OWN}/app && docker compose --env-file {OWN}/conf/prod.env down -t 0 2>&1; rm -rf {OWN}")


async def test_reading_a_project(api):
    projects = await api.call("GET", f"{api.c}/projects")
    acme = next(project for project in projects if project["name"] == "acme")
    assert (acme["working_dir"], acme["env_path"]) == ("/srv/acme", "/srv/acme/.env")
    env, services = await api.services()
    assert env["warnings"] == []
    assert {name: (s["env_var"], s["tag"], s["running_tag"]) for name, s in services.items()} == {
        "analytics": ("ANALYTICS_TAG", "v0.9.4", "v0.9.4"), "auth-service": (AUTH, "v2.1.0", "v2.1.0"),
        "billing": (BILLING, "v1.4.2", "v1.4.2"),
        "db": (None, "17.12-alpine", "17.12-alpine"), "edge-proxy": (None, "1.4.0", "1.4.0"),
        "notifier": ("NOTIFIER_TAG", "v3.0.1", "v3.0.1"), "search-engine": ("SEARCH_ENGINE_TAG", "v1.8.0", "v1.8.0"),
        "web-app": ("WEB_APP_TAG", "latest", "latest"), "worker": (WORKER, "staging", "staging"),
        "worker-scheduler": (WORKER, "staging", "staging")}
    status = await api.status()
    assert {name for name, value in status.items() if value != "up_to_date"} <= {"web-app"}
    tags = await api.call("GET", f"{api.p}/tags?repo=registry.lab.test/acme/search-engine")
    assert tags["tags"][:4] == ["2026.12.1", "2026.11.3", "v1.11.0-rc.1", "v1.10.1"]
    check = await api.call("GET", f"{api.p}/tags/check?repo=registry.lab.test/acme/billing&tag=nope")
    assert (check["result"], check["digest"]) == ("not_found", None)
    assert (await api.call("GET", f"{api.p}/tags/check?repo=nope.lab.test/a/b&tag=1"))["result"] == "unreachable"
    containers = await api.call("GET", f"{api.c}/containers")
    billing = next(c for c in containers if c["service"] == "billing")
    assert (billing["state"], billing["health"]) == ("running", "healthy")
    again = await api.call("POST", f"{api.c}/containers/{billing['id']}/restart")
    assert again["id"] == billing["id"]
    await api.call("POST", f"{api.c}/containers/nope/stop", 404)
    await api.call("POST", f"{api.c}/containers/a;reboot/stop", 422)


async def test_stop_start_and_restart(api):
    async def act(action, *services):
        started = await api.call("POST", f"{api.p}/services/action", 202, action=action, services=services)
        result, log = await api.finished(started)
        assert (result["state"], result["kind"], result["changes"]) == ("succeeded", action, []), log
        assert not result["can_roll_back"]
        return log
    log = await act("stop", "worker", "billing")
    assert "Stopped" in log
    status = await api.status()
    assert (status["worker"], status["billing"]) == ("stopped", "stopped")
    assert status["worker-scheduler"] != "stopped"
    await act("start", "billing")
    status = await api.status()
    assert (status["worker"], status["billing"]) == ("stopped", "up_to_date")
    before = (await api.services())[1]["billing"]["containers"][0]
    await act("restart", "billing")
    assert (await api.services())[1]["billing"]["containers"][0]["id"] == before["id"]
    result, log = await api.finished(await api.deploy("worker"))
    assert result["state"] == "succeeded", log
    assert "Stopped until now, will be started: worker" in log
    assert (await api.status())["worker"] == "up_to_date"
    await api.root("docker rm -f acme-worker-1 >&2")
    await act("start", "worker")  # there is no container to start, so it is created
    assert (await api.status())["worker"] == "up_to_date"
    await api.call("POST", f"{api.p}/services/action", 400, action="stop", services=["nope"])


async def test_postgres_containers_are_recognised(api):
    found = {c["service"]: c["database"] for c in await api.call("GET", f"{api.c}/containers")}
    assert {name for name, database in found.items() if database} <= {"db"}
    assert found["db"] == {"engine": "postgres", "username": "acme", "database": "acme_db"}


async def test_save_then_deploy_then_roll_back(api):
    subscriber = hub.subscribe(api.conn.session_id)
    env, _ = await api.services()
    change = {"env_var": AUTH, "tag": "v2.2.1"}
    preview = await api.call("POST", f"{api.p}/env/preview", changes=[change])
    assert preview["lines"] == [{"env_var": AUTH, "line": 4, "before": f"{AUTH}='v2.1.0'",
                                 "after": f"{AUTH}='v2.2.1'", "services": ["auth-service"]}]
    await api.call("POST", f"{api.p}/env/preview", 400, changes=[{"env_var": "DB_PASSWORD", "tag": "x"}])
    error = await api.call("POST", f"{api.p}/env", 409, changes=[change], expected_sha256="0" * 64)
    assert error["error"]["code"] == "env_changed"
    saved = await api.call("POST", f"{api.p}/env", changes=[change], expected_sha256=env["sha256"])
    now, services = await api.services()
    assert now["sha256"] == saved["sha256"]
    assert (services["auth-service"]["tag"], services["auth-service"]["running_tag"]) == ("v2.2.1", "v2.1.0")
    assert (await api.status())["auth-service"] == "saved_not_deployed"

    result, log = await api.finished(await api.deploy("auth-service"))
    assert (result["state"], result["step"], result["error"]) == ("succeeded", "health", None)
    assert [(c["from_tag"], c["to_tag"]) for c in result["changes"]] == [("v2.1.0", "v2.2.1")]
    assert result["can_roll_back"]
    assert "All containers are running." in log
    assert (await api.status())["auth-service"] == "up_to_date"
    events = [json.loads(subscriber.queue.get_nowait()) for _ in range(subscriber.queue.qsize())]
    steps = [e["deployment"]["step"] for e in events if e["type"] == "deploy.updated"]
    assert list(dict.fromkeys(steps)) == [None, "pull", "start", "health"]
    text = ""
    for event in events:
        if event["type"] == "deploy.log":
            assert event["offset"] == len(text.encode())
            text += event["text"]
    assert text == log
    assert events[-1]["type"] in ("services.changed", "connection.updated", "deploy.updated")

    back = await api.call("POST", f"{api.c}/deployments/{result['id']}/rollback", 202)
    assert back["rollback_of"] == result["id"]
    assert (await api.finished(back))[0]["state"] == "succeeded"
    assert (await api.services())[1]["auth-service"]["running_tag"] == "v2.1.0"
    again = await api.call("POST", f"{api.c}/deployments/{result['id']}/rollback", 400)
    assert "nothing to roll back" in again["error"]["message"]

    backups = await api.call("GET", f"{api.p}/env/backups")
    assert backups[0]["changes"] == [{"env_var": AUTH, "current": "v2.1.0", "backup": "v2.2.1"}]
    env, _ = await api.services()
    await api.call("POST", f"{api.p}/env/restore", name=backups[0]["name"], expected_sha256=env["sha256"])
    assert (await api.services())[1]["auth-service"]["tag"] == "v2.2.1"
    history = await api.call("GET", f"{api.c}/deployments")
    assert [d["kind"] for d in history] == ["rollback", "deploy"]
    actions = {entry["action"] for entry in await api.call("GET", f"{api.c}/audit")}
    assert {"env.save", "env.restore", "deploy.started", "deploy.finished", "rollback.started"} <= actions


async def test_pull_latest(api):
    lab("run", "--rm", "--no-deps", "seed", "lab-seed", "update", "web-app", "latest")
    try:
        assert (await api.status())["web-app"] == "update_available"
        result, _ = await api.finished(await api.deploy("web-app"))
        assert (result["state"], result["changes"], result["can_roll_back"]) == ("succeeded", [], False)
        assert (await api.status())["web-app"] == "up_to_date"
    finally:  # leave it as others expect it
        lab("run", "--rm", "--no-deps", "seed", "lab-seed", "update", "web-app", "latest")


async def test_deploy_selected_and_all(api):
    result, _ = await api.finished(await api.deploy("billing", **{BILLING: "v1.4.3", WORKER: "v0.14.1"}))
    assert result["state"] == "succeeded", result
    assert sorted(result["services"]) == ["billing", "worker", "worker-scheduler"]
    _, services = await api.services()
    assert {services[name]["running_tag"] for name in ("worker", "worker-scheduler")} == {"v0.14.1"}
    ids = {name: s["containers"][0]["id"] for name, s in services.items()}

    result, _ = await api.finished(await api.deploy(kind="deploy_all", **{BILLING: "v1.4.2"}))
    assert result["state"] == "succeeded", result
    assert len(result["services"]) == 10
    _, services = await api.services()
    assert services["edge-proxy"]["containers"][0]["id"] == ids["edge-proxy"]
    assert services["billing"]["running_tag"] == "v1.4.2"


async def test_broken_tag_fails_with_logs_and_rolls_back(api):
    result, log = await api.finished(await api.deploy(**{BILLING: "v1.5.0-broken"}))
    assert (result["state"], result["step"], result["can_roll_back"]) == ("failed", "health", True)
    assert "billing" in result["error"]
    assert "Last log lines of acme-billing-1" in log
    result, _ = await api.finished(await api.call("POST", f"{api.c}/deployments/{result['id']}/rollback", 202))
    assert result["state"] == "succeeded"
    assert (await api.services())[1]["billing"]["running_tag"] == "v1.4.2"


async def test_unhealthy_tag(api):
    result, _ = await api.finished(await api.deploy(**{AUTH: "v2.3.0-unhealthy"}))
    assert result["state"] == "failed"
    assert "health check" in result["error"]


async def test_one_missing_tag_stops_everything(api):
    before, _ = await api.services()
    error = await api.deploy(status=400, **{BILLING: "v1.4.3", AUTH: "v9.9.9"})
    assert error["error"]["code"] == "tag_not_found"
    assert "auth-service:v9.9.9" in error["error"]["message"]
    after, services = await api.services()
    assert after["sha256"] == before["sha256"]
    assert services["billing"]["running_tag"] == "v1.4.2"
    assert await api.call("GET", f"{api.c}/deployments") == []
    assert not coordinator.deploy_lock(api.conn.host_key).locked()


async def test_failed_pull_restores_the_env(api, monkeypatch):
    async def fine(*_):
        return None
    monkeypatch.setattr(registry_service, "verify", fine)
    before, _ = await api.services()
    result, log = await api.finished(await api.deploy(**{BILLING: "v9.9.9", AUTH: "v2.2.0"}))
    assert (result["state"], result["step"], result["can_roll_back"]) == ("failed", "pull", False)
    assert "previous tags are back in .env" in result["error"]
    assert "manifest unknown" in log
    after, services = await api.services()
    assert after["sha256"] == before["sha256"]
    assert services["auth-service"]["running_tag"] == "v2.1.0"


async def test_lock(api, client):
    first = await api.deploy(kind="deploy_all", recreate=True)
    error = await api.deploy("billing", status=409)
    assert error["error"]["code"] == "deploy_locked"
    assert "Asha is deploying all of acme" in error["error"]["message"]
    env, _ = await api.services()
    await api.call("POST", f"{api.p}/env", 409, changes=[{"env_var": AUTH, "tag": "v2.2.0"}],
                   expected_sha256=env["sha256"])
    me = (await api.call("GET", "/api/connections"))[0]
    assert me["active_deployment"]["id"] == first["id"]
    assert (await api.finished(first))[0]["state"] == "succeeded"
    assert (await api.call("GET", "/api/connections"))[0]["active_deployment"] is None


async def wait_for_step(deployment, step):
    job = deploy_service.jobs[uuid.UUID(deployment["id"])]
    order = [None, "save", "pull", "start", "health"]
    await eventually(lambda: order.index(job.row.step) >= order.index(step), 60)
    return job


async def test_connection_lost_and_picked_up_by_a_later_login(api, client, monkeypatch):
    monkeypatch.setattr(deploy_service, "CONTACT_ATTEMPTS", 2)
    first = await api.deploy(kind="deploy_all", recreate=True, **{BILLING: "v1.4.3"})
    job = await wait_for_step(first, "pull")
    api.conn._ssh.abort()
    await eventually(lambda: job.row.state == "unknown", 60)
    await eventually(lambda: not deploy_service.jobs, 60)
    assert not coordinator.active
    assert not coordinator.deploy_lock(job.row.host_key).locked()
    api = await connect(client, nickname="Ben")
    result, log = await api.finished(first)
    assert (result["state"], result["nickname"]) == ("succeeded", "Asha")
    assert "Saved the new tags" in log
    await api.open()
    assert (await api.services())[1]["billing"]["running_tag"] == "v1.4.3"


async def test_connection_lost_but_a_colleague_is_connected(api, client):
    other = await sessions.connect("other-browser", api_request(), None)
    await eventually(lambda: other.state == "ready" or other.prompt, 60)
    if other.prompt:  # the lab server is set to `sudo-code`
        other._resolve([otp.totp(otp.lab_secret())])
        await eventually(lambda: other.state == "ready", 60)
    first = await api.deploy(kind="deploy_all", recreate=True)
    await wait_for_step(first, "start")
    api.conn._ssh.abort()
    await eventually(lambda: not deploy_service.jobs, 120)
    assert deploy_service.finished[uuid.UUID(first["id"])].row.state == "succeeded"


async def test_user_disconnects_during_a_deploy(api, client, monkeypatch):
    monkeypatch.setattr(deploy_service, "CONTACT_ATTEMPTS", 2)
    first = await api.deploy(kind="deploy_all", recreate=True, **{BILLING: "v1.4.3"})
    await wait_for_step(first, "pull")
    await api.call("DELETE", api.c, 204)
    await eventually(lambda: not deploy_service.jobs, 60)
    result, _ = await (await connect(client, nickname="Ben")).finished(first)
    assert (result["state"], result["nickname"]) == ("succeeded", "Asha")


async def test_inactivity_does_not_end_a_deploy(api):
    session_id = api.conn.session_id
    first = await api.deploy(kind="deploy_all", recreate=True)
    await wait_for_step(first, "pull")
    session = sessions._sessions[session_id]
    session.active_at -= timedelta(hours=5)
    sessions._sweep(session_id, session)
    assert api.conn.state == "ready"
    await eventually(lambda: not deploy_service.jobs, 120)
    assert deploy_service.finished[uuid.UUID(first["id"])].row.state == "succeeded"
    session.active_at -= timedelta(hours=5)
    sessions._sweep(session_id, session)
    await eventually(lambda: not sessions.ready_on("127.0.0.1:2201"), 10)


def api_request():
    from app.schemas import ConnectRequest
    return ConnectRequest(host="127.0.0.1", port=2201, username="deploy", password=LAB_PASSWORD, nickname="Ben")


async def test_app_restarted_in_the_middle(api, client):
    first = await api.deploy(kind="deploy_all", recreate=True, **{BILLING: "v1.4.3"})
    job = await wait_for_step(first, "start")
    # What a crash leaves: nothing in memory, a `running` row, and the script still working on the server.
    host_key = job.row.host_key

    async def crashed(*_, **__):
        raise asyncio.CancelledError

    async def nothing(**_):
        return False
    job.call, job.store = crashed, nothing
    await eventually(lambda: not deploy_service.jobs, 60)
    deploy_service.finished.clear()
    coordinator.active.clear()
    await sessions.close_all()

    api = await connect(client, nickname="Ben")
    await eventually(lambda: coordinator.active or not deploy_service.jobs, 10)
    result, log = await api.finished(first)
    assert result["state"] == "succeeded"
    assert "Saved the new tags" in log
    assert not coordinator.deploy_lock(host_key).locked()


async def test_env_file_elsewhere(own):
    api, env_path = own, f"{OWN}/conf/prod.env"
    error = await api.call("POST", f"{api.c}/projects", 404, path=f"{OWN}/app", env_path="../conf/nope.env")
    assert f"{OWN}/conf/nope.env" in error["error"]["message"]
    project = await api.open(f"{OWN}/app", "../conf/prod.env")
    assert project["env_path"] == env_path
    result, log = await api.finished(await api.deploy(kind="deploy_all"))
    assert result["state"] == "succeeded", log  # `job` has ended with exit code 0, which is fine
    result, _ = await api.finished(await api.deploy(EDGE_TAG="1.4.1"))
    assert result["services"] == ["edge", "job"]
    assert await api.root(f"cat {env_path}") == "EDGE_TAG='1.4.1' # note\nDB_PASSWORD='fake-db-pa-other'\n"
    assert await api.root(f"ls -A {OWN}/app") == "docker-compose.yml\n"
    listed = [p for p in await api.call("GET", f"{api.c}/projects") if p["name"] == "svc-test"]
    assert [(p["env_path"], p["id"]) for p in listed] == [(env_path, project["id"])]
    assert (await api.status())["job"] == "up_to_date"
    (backup,) = await api.call("GET", f"{api.p}/env/backups")
    assert backup["name"].startswith("prod.env.bak.")
    deploy_service.finished.clear()
    result, _ = await api.finished(await api.call("POST", f"{api.c}/deployments/{result['id']}/rollback", 202))
    assert result["state"] == "succeeded"
    assert "1.4.0" in await api.root(f"cat {env_path}")

    await api.root(f"mv {env_path} {env_path}.away")
    env, services = await api.services()
    assert not env["exists"]
    assert env_path in env["warnings"][0]
    assert set(services) == {"edge", "job"}
    await api.root(f"mv {env_path}.away {env_path}")

    await api.call("POST", f"{api.p}/down", 400, confirm="acme")
    down, _ = await api.finished(await api.call("POST", f"{api.p}/down", 202, confirm="svc-test"))
    assert (down["state"], down["can_roll_back"]) == ("succeeded", False)
    assert not (await api.services())[1]["edge"]["containers"]


async def test_default_folder_of_the_server(own):
    api, conn = own, own.conn
    conn.project_dir, conn.env_path = f"{OWN}/app/", "../conf/prod.env"
    projects = await api.call("GET", f"{api.c}/projects")
    assert [p["name"] for p in projects] == ["svc-test", "acme"]
    assert projects[0]["env_path"] == f"{OWN}/conf/prod.env"
    for folder, message in ((f"{OWN}/nope", f"There is no folder {OWN}/nope"),
                            (f"{OWN}/conf", f"There is no compose file in {OWN}/conf")):
        conn.project_dir, conn.env_path = folder, None
        first = (await api.call("GET", f"{api.c}/projects"))[0]
        assert first["working_dir"] == folder
        error = await api.call("GET", f"{api.c}/projects/{first['id']}/services", 404 if "nope" in folder else 400)
        assert message in error["error"]["message"]
        assert "admin" in error["error"]["hint"]


async def test_mapping_scopes(api):
    from app.db import Db
    from app.models import MappingOverride
    repo = "registry.lab.test/acme/"
    async with Db() as db, db.begin():
        for host_key, folder, name in (("", "", "every"), (api.conn.host_key, "", "server")):
            for var in (AUTH, BILLING)[: 2 if name == "every" else 1]:
                db.add(MappingOverride(host_key=host_key, working_dir=folder, env_var=var, repo=repo + name))

    async def repos():
        _, services = await api.services()
        return [services[name]["repo"].removeprefix(repo) for name in ("auth-service", "billing", "worker")]
    assert await repos() == ["server", "every", "worker"]
    await api.call("PUT", f"{api.p}/mapping/{AUTH}", 204, repo=repo + "project", display_name="Login")
    assert await repos() == ["project", "every", "worker"]
    _, services = await api.services()
    assert (services["auth-service"]["mapping"], services["auth-service"]["found_repo"]) == (
        "project", repo + "auth-service")
    await api.call("PUT", f"{api.p}/mapping/{AUTH}", 204, repo=repo + "again")  # keeps the name
    _, services = await api.services()
    assert (services["auth-service"]["repo"], services["auth-service"]["display_name"]) == (repo + "again", "Login")
    await api.call("DELETE", f"{api.p}/mapping/{AUTH}", 204)
    assert await repos() == ["server", "every", "worker"]


async def test_crane_install(client, tmp_path, monkeypatch):
    api = await connect(client, 2203)
    await api.open()
    assert set((await api.status()).values()) == {"login_required"}
    error = await api.call("GET", f"{api.p}/tags?repo=registry.lab.test/acme/billing", 400)
    assert error["error"]["code"] == "tag_listing_unavailable"
    lab("exec", "lab-otp-last", "lab-ctl", "login")
    try:
        status = await api.status()  # through buildx
        assert status.pop("web-app") == "update_available", status
        assert set(status.values()) == {"up_to_date"}, status
        lab("exec", "lab-otp-last", "lab-ctl", "offline")
        monkeypatch.setattr(crane_service, "BUNDLE_DIR", tmp_path)
        error = await api.call("POST", f"{api.c}/crane", 400)
        assert error["error"]["code"] == "crane_install_failed"
        assert (await api.root("command -v crane || echo none")).strip() == "none"
        fetch = await asyncio.to_thread(
            subprocess.run, [sys.executable, "scripts/fetch_crane.py"], capture_output=True, text=True, check=False,
            cwd=ROOT / "backend", env=os.environ | {"CRANE_BUNDLE_DIR": str(tmp_path)})
        assert fetch.returncode == 0, fetch.stderr
        assert (await api.call("POST", f"{api.c}/crane"))["crane"]
        await api.root("rm /usr/local/bin/crane")
        lab("exec", "lab-otp-last", "lab-ctl", "online")
        assert (await api.call("POST", f"{api.c}/crane"))["tag_listing"]
        tags = await api.call("GET", f"{api.p}/tags?repo=registry.lab.test/acme/billing")
        assert tags["tags"][0] == "v1.5.0"
        env, _ = await api.services()
        preview = await api.call("POST", f"{api.p}/env/preview",
                                 changes=[{"env_var": "ANALYTICS_TAG", "tag": "v0.10.0"}])
        assert (preview["lines"][0]["before"], preview["lines"][0]["after"]) == ("", "ANALYTICS_TAG=v0.10.0")
        assert preview["sha256"] == env["sha256"]
    finally:
        lab("exec", "lab-otp-last", "lab-ctl", "online")
        lab("exec", "lab-otp-last", "lab-ctl", "logout")
        await api.root("rm -f /usr/local/bin/crane")

