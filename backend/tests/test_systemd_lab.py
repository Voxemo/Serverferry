"""The Systemctl tab against lab-systemd, a server where systemd runs everything.

What happened is read with `docker exec` on the server itself, never from the app's own answer.
"""

import asyncio
import re
import subprocess
from urllib.parse import quote, urlencode

import pytest
from conftest import _listening, eventually
from sqlalchemy import select
from test_connections import browser, close_code, connect, receive  # noqa: F401 - browser is a fixture
from test_connections_lab import everything, read_until, ready
from test_ssh_lab import leftovers

from app.db import Db
from app.models import AuditEvent
from app.services import systemd_service
from app.ssh.coordinator import coordinator

PORT = 2204
pytestmark = [pytest.mark.lab, pytest.mark.skipif(not _listening(PORT), reason="lab-systemd is not running")]
SECRET = "fake-unit-secret"


def server(script: str) -> str:
    done = subprocess.run(["docker", "exec", "-i", "serverferry-lab-lab-systemd-1", "bash", "-c", script],
                          capture_output=True, encoding="utf-8", timeout=120, check=False)
    assert done.returncode == 0, (script, done.stderr)
    return done.stdout


def shown(name: str, key: str = "ActiveState") -> str:
    return server(f"systemctl show -p {key} -- {name}.service").strip().partition("=")[2]


class Api:
    def __init__(self, browser, conn):  # noqa: F811
        self.browser, self.http, self.conn, self.c = browser, browser.http, conn, f"/api/connections/{conn.id}"

    async def get(self, path, status=200, **params):
        response = await self.http.get(self.c + path, params=params, timeout=120)
        assert SECRET not in response.text
        assert response.status_code == status, response.text
        return response

    async def units(self):
        return {unit["name"].removesuffix(".service"): unit for unit in (await self.get("/units")).json()}

    async def act(self, action, *names, status=200):
        response = await self.http.post(f"{self.c}/units/actions", timeout=240, json={
            "action": action, "names": [f"{name}.service" for name in names]})
        assert SECRET not in response.text
        assert response.status_code == status, response.text
        return response.json() if status == 200 else response.json()["error"]

    async def one(self, action, name):
        [result] = await self.act(action, name)
        return result


@pytest.fixture
async def api(browser):  # noqa: F811
    yield Api(browser, await ready(browser, PORT))
    server("systemctl start acme-api acme-web acme-stubborn acme-crashloop; systemctl enable -q acme-api")


async def audited():
    async with Db() as db:
        rows = await db.scalars(select(AuditEvent).where(AuditEvent.action.like("unit.%")).order_by(AuditEvent.id))
        return [(row.action, row.target, row.result) for row in rows]


async def test_list(api):
    assert api.conn.capabilities.systemd
    found = await api.units()
    assert {name for name, unit in found.items() if unit["own"]} == {
        "acme-api", "acme-broken", "acme-cache", "acme-cleanup", "acme-crashloop", "acme-legacy", "acme-shard@1",
        "acme-shard@2", "acme-stubborn", "acme-web"}
    installed = set(server("systemctl list-unit-files --type=service --no-legend | awk '{print $1}' | "
                           "grep -v '@\\.' | xargs systemctl show -p Id --value | grep .").split()) - {"kmod.service"}  # an alias of a masked one
    assert installed <= {f"{name}.service" for name in found}
    assert found["acme-crashloop"]["state"] == "looping"
    assert found["acme-web"]["refused"].keys() == {"reload"}
    assert found["ssh"]["refused"].keys() == {"stop", "reload", "enable", "disable"}
    assert "can_start" not in found["ssh"]
    # Several times, because it runs for a second between two crashes.
    for _ in range(4):
        assert (await api.units())["acme-crashloop"]["state"] == "looping"


async def test_a_server_without_systemd(browser):  # noqa: F811
    conn = await ready(browser)
    assert not conn.capabilities.systemd
    response = await browser.http.get(f"/api/connections/{conn.id}/units")
    assert "does not use systemd" in response.json()["error"]["message"]


async def test_stop_start_restart_reload(api):
    async with api.browser.ws("/ws/events") as events:
        result = await api.one("stop", "acme-api")
        assert (result["ok"], result["message"], shown("acme-api")) == (True, "Stopped", "inactive")
        assert await receive(events, "units.changed") == {"type": "units.changed", "connection_id": api.conn.id}
    result = await api.one("start", "acme-api")
    assert (result["ok"], result["unit"]["state"], shown("acme-api")) == (True, "running", "active")
    pid = shown("acme-api", "MainPID")
    assert (await api.one("reload", "acme-api"))["ok"]
    assert shown("acme-api", "MainPID") == pid
    assert "settings loaded again" in server("journalctl -u acme-api -n 20 -o cat")
    assert (await api.one("restart", "acme-api"))["ok"]
    assert shown("acme-api", "MainPID") != pid
    assert await audited() == [(f"unit.{action}", "acme-api.service", "ok")
                               for action in ("stop", "start", "reload", "restart")]


async def test_a_start_that_fails_is_not_called_a_success(api):
    for name in ("acme-broken", "acme-crashloop"):
        server(f"systemctl stop {name}")
        result = await api.one("start", name)
        assert not result["ok"], result
        assert "exit code 3" in result["message"]
        assert "FATAL cannot read /etc/acme/missing.conf" in result["log_tail"]
    assert await audited() == [("unit.start", "acme-broken.service", "failed"),
                               ("unit.start", "acme-crashloop.service", "failed")]


async def test_a_service_file_with_an_error(api):
    path = "/etc/systemd/system/acme-typo.service"
    server(f"printf '[Service]\\nType=simple\\n' > {path}; systemctl daemon-reload")
    try:
        unit = (await api.units())["acme-typo"]
        assert (unit["state"], unit["problem"], unit["own"]) == ("failed", "its service file has an error", True)
        assert "has an error" in unit["refused"]["start"]
    finally:
        server(f"rm {path}; systemctl daemon-reload")


async def test_a_changed_service_file(api):
    path = "/etc/systemd/system/acme-legacy.service"
    server(f"cp -p {path} /tmp/keep; echo '# changed' >> {path}")
    try:
        assert (await api.units())["acme-legacy"]["needs_daemon_reload"]
    finally:
        server(f"mv /tmp/keep {path}; systemctl daemon-reload")


async def test_jobs_and_dependencies(api):
    result = await api.one("start", "acme-cleanup")
    assert (result["ok"], result["message"]) == (True, "It ran and finished.")
    assert (await api.units())["acme-cache"]["also_stops"] == ["acme-web.service"]
    assert (await api.one("stop", "acme-cache"))["ok"]
    assert shown("acme-web") == "inactive"  # as announced
    assert (await api.one("start", "acme-web"))["ok"]
    assert shown("acme-cache") == "active"


async def test_several_at_once(api):
    before = {name: shown(name, "MainPID") for name in ("acme-shard@1", "acme-shard@2")}
    results = await api.act("restart", "acme-shard@1", "acme-broken", "acme-shard@2")
    assert [(item["name"], item["ok"]) for item in results] == [
        ("acme-shard@1.service", True), ("acme-broken.service", False), ("acme-shard@2.service", True)]
    assert all(shown(name, "MainPID") != pid for name, pid in before.items())
    # One that is refused: nothing happens to the others either.
    before = shown("acme-shard@1", "MainPID")
    await api.act("restart", "acme-shard@1", "dbus", status=400)
    assert shown("acme-shard@1", "MainPID") == before


async def test_slow_to_stop(api, monkeypatch):
    monkeypatch.setattr(systemd_service, "WAIT", 3)
    result = await api.one("stop", "acme-stubborn")
    assert (result["ok"], result["unit"]["state"]) == (True, "stopping")
    assert "Still stopping" in result["message"]
    await asyncio.sleep(7)
    assert shown("acme-stubborn") in ("inactive", "failed")


async def test_start_on_boot(api):
    assert (await api.one("disable", "acme-api"))["message"] == "Does not start after a reboot"
    assert (shown("acme-api", "UnitFileState"), shown("acme-api")) == ("disabled", "active")
    assert (await api.one("enable", "acme-api"))["ok"]
    assert shown("acme-api", "UnitFileState") == "enabled"
    assert "something else" in (await api.act("disable", "acme-cleanup", status=400))["message"]


async def test_what_keeps_the_server_reachable(api):
    for name in ("ssh", "docker", "containerd", "dbus", "systemd-journald", "systemd-logind"):
        before = shown(name)
        for action in ("stop", "disable"):
            assert "here, because" in (await api.act(action, name, status=400))["message"]
        assert shown(name) == before
    assert (await api.act("stop", "no-such", status=404))["code"] == "not_found"
    assert await audited() == []


async def test_restart_ssh(api):
    assert (await api.one("restart", "ssh"))["ok"]
    assert await api.units()  # this connection survived
    assert await connect(api.http, PORT, username="deploy", password="wrong", nickname="x")  # and ssh answers
    pid = shown("ssh", "MainPID")
    server("echo 'Nonsense yes' > /etc/ssh/sshd_config.d/99-test.conf")
    try:
        error = await api.act("restart", "ssh", status=502)
        assert "settings have an error" in error["message"]
        assert "Nonsense" in error["detail"]
        assert (shown("ssh"), shown("ssh", "MainPID")) == ("active", pid)
    finally:
        server("rm /etc/ssh/sshd_config.d/99-test.conf")


async def test_restart_docker(api):
    pid = shown("docker", "MainPID")
    lock = coordinator.deploy_lock(api.conn.host_key)
    await lock.acquire()
    try:
        assert (await api.act("restart", "docker", status=409))["code"] == "deploy_locked"
        assert shown("docker", "MainPID") == pid
    finally:
        lock.release()
    assert (await api.one("restart", "docker"))["ok"]
    assert shown("docker", "MainPID") != pid
    assert not lock.locked()
    server("docker info >/dev/null")


async def test_file(api):
    file = (await api.get("/units/acme-api.service/file")).json()
    assert file["hidden"] == 7
    assert "ExecReload=/bin/kill -HUP $MAINPID" in file["text"]
    assert "fake-old-secret" not in file["text"]
    await api.get("/units/no-such.service/file", 404)
    await api.get("/units/*.service/file", 422)
    async with Db() as db:
        rows = await db.scalars(select(AuditEvent))
        assert SECRET not in repr([(row.action, row.target, row.detail) for row in rows])


async def test_logs(api):
    path = f"/ws/unit-logs/{api.conn.id}/" + quote("acme-api.service")

    async def logs(**options):
        async with api.browser.ws(f"{path}?{urlencode(options)}") as ws:
            return (await everything(ws)).splitlines()
    async with api.browser.ws(f"{path}?lines=5") as ws, api.browser.ws(f"{path}?lines=5") as mate:
        seen = await read_until(ws, "ERROR")  # live
        assert "blob data" not in seen
        assert "café" in await read_until(ws, "café")
        await read_until(mate, "seq=")
        assert len(api.conn.logs._shared) == 1
    await eventually(lambda: not api.conn.logs._shared)
    await asyncio.sleep(2)
    assert not await leftovers(api.conn, "journalctl -q --no-pager -a -o cat -u acme-api.service -f")
    assert len(await logs(lines=20, follow=False)) == 20
    assert "acme-api.service" in (await logs(mode="head", lines=1))[0]
    found = await logs(search="PAYMENT", follow=False, lines=2)
    assert len(found) == 2
    assert all("payment timeout" in line for line in found)
    assert await logs(search="'; echo injected; '", follow=False) == []
    assert re.match(r"\d{4}-\d\d-\d\dT", (await logs(timestamps=True, follow=False, lines=1))[0])
    assert 0 < len(await logs(since="5s", follow=False)) < 12

    async with api.browser.ws(f"{path}?{urlencode({'search': 'REQUEST SEQ', 'lines': 2})}") as ws:
        seen = await read_until(ws, "\n")
        for _ in range(8):
            seen += await ws.recv()
        numbers = [int(number) for number in re.findall(r"seq=(\d+)", seen)]
        assert numbers == list(range(numbers[0], numbers[0] + len(numbers)))  # no gap, nothing twice
        assert len(numbers) >= 6
    for bad in ({"lines": 0}, {"since": "2026-12-23"}, {"search": "a\nb"}):
        async with api.browser.ws(f"{path}?{urlencode(bad)}") as ws:
            assert await close_code(ws) == 1008
    async with api.browser.ws(f"/ws/unit-logs/{api.conn.id}/bad.timer") as ws:
        assert await close_code(ws) == 4404

    response = await api.get("/units/acme-api.service/logs.txt", search="payment timeout")
    assert "acme-api_20" in response.headers["content-disposition"]
    assert "payment timeout" in response.text
    assert "seq=1 " in (await api.get("/units/acme-api.service/logs.txt")).text
