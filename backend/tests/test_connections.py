"""REST and WebSocket routes, over HTTP against an in-process SSH server."""

import asyncio
import json
import logging
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from uuid import uuid4

import httpx
import pytest
import uvicorn
import websockets
from conftest import eventually
from fake_server import CODE, PASSWORD, Behaviour, fake_server

from app import events
from app.config import settings
from app.db import Db
from app.main import app
from app.models import Instance
from app.routes.connections import LogDownload
from app.schemas import DeployKind, Deployment, DeployState, ServicesChangedEvent
from app.ssh.coordinator import coordinator
from app.ssh.session_manager import sessions


def body(port, **changes):
    return {"host": "127.0.0.1", "port": port, "username": "jane", "password": PASSWORD, "nickname": "Jane"} | changes


async def wait_for(client, cid, *states):
    async with asyncio.timeout(15):
        while True:
            found = {c["id"]: c for c in (await client.get("/api/connections")).json()}[cid]
            if found["state"] in states:
                return found
            await asyncio.sleep(0.05)


async def connect(client, port, **changes):
    response = await client.post("/api/connections", json=body(port, **changes))
    assert response.status_code == 202, response.text
    conn = await wait_for(client, response.json()["id"], "ready", "failed", "awaiting_host_key", "awaiting_challenge")
    if conn["state"] == "awaiting_host_key":
        response = await client.post(f"/api/connections/{conn['id']}/host-key",
                                     json={"prompt_id": conn["prompt"]["id"], "accept": True})
        assert response.status_code == 200
        assert response.json()["prompt"] is None
        conn = await wait_for(client, conn["id"], "ready", "failed", "awaiting_challenge")
    return conn


async def test_session_cookie(client, monkeypatch):
    monkeypatch.setattr(settings, "cookie_secure", True)
    async with httpx.AsyncClient(transport=client._transport, base_url="https://localhost",
                                 headers={"Origin": "https://localhost"}) as other:
        response = await other.post("/api/auth/login",
                                    json={"user_id": "tester", "password": "test-user-password-42"})
    assert response.status_code == 200
    cookie = response.headers["set-cookie"].lower()
    assert all(part in cookie for part in ("httponly", "samesite=strict", "secure", "path=/"))
    # What browsers demand of this prefix: without it a site next to this one could set the cookie.
    assert cookie.startswith("__host-serverferry_session=")
    assert "domain=" not in cookie
    token = other.cookies["__Host-serverferry_session"]
    async with httpx.AsyncClient(transport=client._transport, base_url="https://localhost") as fixed:
        planted = await fixed.get("/api/connections", headers={"Cookie": f"serverferry_session={token}"})
        assert planted.status_code == 401
        own = await fixed.get("/api/connections", headers={"Cookie": f"__Host-serverferry_session={token}"})
        assert own.status_code == 200
    monkeypatch.setattr(settings, "cookie_secure", False)
    assert len(client.cookies[settings.session_cookie]) == 43
    assert client.cookies[settings.session_cookie] != token
    client.cookies.clear()
    response = await client.get("/api/connections")
    assert (response.status_code, response.json()["error"]["code"]) == (401, "login_required")


async def test_health(client):
    assert (await client.get("/api/health")).json() == {"status": "ok", "database": "ok"}


async def test_origin_is_checked_on_changes(client):
    for origin in ("http://evil.example", "null", ""):
        response = await client.post("/api/connections", json=body(1), headers={"Origin": origin})
        assert (response.status_code, response.json()["error"]["code"]) == (403, "origin_rejected")
    del client.headers["origin"]
    assert (await client.delete("/api/instances/x/22")).status_code == 403
    assert (await client.get("/api/instances")).status_code == 200


async def test_names_that_are_not_ours_are_refused(client, monkeypatch):
    """DNS rebinding: evil.example points at this app, so its page is "same origin"."""
    evil = {"Host": "evil.example", "Origin": "http://evil.example"}
    for method, path in (("GET", "/api/instances"), ("GET", "/api/session"), ("POST", "/api/connections")):
        response = await client.request(method, path, headers=evil)
        assert (response.status_code, response.json()["error"]["code"]) == (403, "origin_rejected")
        assert "SITE_HOST" in response.json()["error"]["hint"]
    assert (await client.get("/api/health", headers=evil)).status_code == 200
    monkeypatch.setattr(settings, "site_hosts", "deploy.internal.example, other")
    ours = {"Host": "Deploy.internal.example:8801", "Origin": "https://deploy.internal.example:8801"}
    assert (await client.get("/api/instances", headers=ours)).status_code == 200
    assert (await client.delete("/api/instances/x/22", headers=ours)).status_code == 204


async def test_names_with_control_characters_are_refused(client):
    for nickname in ("a\0b", "a\nb", "\x7f"):
        response = await client.post("/api/connections", json=body(22, nickname=nickname))
        assert response.status_code == 422
        assert "nickname" in response.json()["error"]["detail"]


async def test_validation_errors_do_not_echo_the_password(client):
    for bad in ({"port": 99999}, {"username": "a b"}, {"password": ["top-secret"]}, {"host": ""}):
        response = await client.post("/api/connections", json=body(22, password="top-secret") | bad)
        assert response.status_code == 422
        assert response.json()["error"]["code"] == "invalid_request"
        assert next(iter(bad)) in response.json()["error"]["detail"]
        assert "top-secret" not in response.text
    response = await client.post("/api/connections", content=b'{"password": "top-secret"', headers={
        "content-type": "application/json"})
    assert response.status_code == 422
    assert "top-secret" not in response.text


async def test_errors_have_one_shape(client):
    assert (await client.get("/api/nope")).json()["error"]["code"] == "not_found"
    assert (await client.get("/api/connections/nope/terminals")).json()["error"]["code"] == "not_found"
    response = await client.post("/api/connections", json=body(22, host="10.0.0.1"))
    assert (response.status_code, response.json()["error"]["code"]) == (403, "host_not_allowed")


async def test_unexpected_and_database_errors(client, monkeypatch, caplog):
    def broken():
        raise ConnectionRefusedError("postgres is down")

    monkeypatch.setattr("app.routes.connections.Db", broken)
    response = await client.get("/api/instances")
    assert (response.status_code, response.json()["error"]["code"]) == (503, "database_unavailable")
    assert (await client.get("/api/health")).json()["database"] == "unavailable"

    def bug():
        raise KeyError("internal detail")

    monkeypatch.setattr("app.routes.connections.Db", bug)
    caplog.set_level(logging.CRITICAL)
    response = await client.get("/api/instances")
    assert (response.status_code, response.json()["error"]["code"]) == (500, "internal")
    assert "internal detail" not in response.text


async def test_connect_label_and_forget(client):
    async with fake_server(Behaviour()) as port:
        conn = await connect(client, port)
        assert conn["state"] == "ready", conn
        assert (conn["nickname"], conn["environment"], conn["label"]) == ("Test User", "other", None)
        assert PASSWORD not in json.dumps(conn)
        again = await client.post("/api/connections", json=body(port, password="other"))
        assert again.json()["id"] == conn["id"]

        response = await client.patch(f"/api/connections/{conn['id']}/label",
                                      json={"label": " prod-api ", "environment": "production"})
        assert (response.json()["label"], response.json()["environment"]) == ("prod-api", "production")
        known = (await client.get("/api/instances")).json()
        assert [(k["host"], k["port"], k["label"], k["last_username"]) for k in known] == [
            ("127.0.0.1", port, "prod-api", "jane")]

        assert (await client.delete(f"/api/connections/{conn['id']}")).status_code == 204
        assert (await client.get("/api/connections")).json() == []
        conn = await connect(client, port)  # label survives, key is known
        assert (conn["state"], conn["label"]) == ("ready", "prod-api")
        assert (await client.delete(f"/api/instances/127.0.0.1/{port}")).status_code == 204
        assert (await client.get("/api/instances")).json() == []


async def test_challenge_over_http(client):
    b = Behaviour()
    b.rounds = [("", [("Verification code: ", False)]), ("", [("Password: ", False)])]
    b.expected = [[CODE], [PASSWORD]]
    async with fake_server(b) as port:
        conn = await connect(client, port)
        assert conn["prompt"]["fields"] == [{"prompt": "Verification code: ", "echo": False}]
        url = f"/api/connections/{conn['id']}/challenge"
        assert (await client.post(url, json={"prompt_id": "stale", "answers": [CODE]})).status_code == 404
        answer = {"prompt_id": conn["prompt"]["id"], "answers": [CODE]}
        assert (await client.post(url, json=answer)).status_code == 200
        assert (await wait_for(client, conn["id"], "ready", "failed"))["state"] == "ready"


async def test_one_browser_cannot_see_another(client):
    async with fake_server(Behaviour()) as port:
        conn = await connect(client, port)
        async with httpx.AsyncClient(transport=client._transport, base_url="http://localhost",
                                     headers={"Origin": "http://localhost"}) as other:
            res = await other.post("/api/auth/login",
                                   json={"user_id": "tester", "password": "test-user-password-42"})
            assert res.status_code == 200
            assert (await other.get("/api/connections")).json() == []
            assert (await other.delete(f"/api/connections/{conn['id']}")).status_code == 404


# --- WebSockets, through a real server ---


@asynccontextmanager
async def running_app():
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=0, log_level="error", lifespan="off"))
    task = asyncio.create_task(server.serve())
    await eventually(lambda: server.started)
    port = server.servers[0].sockets[0].getsockname()[1]
    try:
        yield port
    finally:
        server.should_exit = True
        await task


class Browser:
    def __init__(self, port):
        self.port = port
        self.http = httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}",
                                      headers={"Origin": f"http://127.0.0.1:{port}"})

    async def __aenter__(self):
        res = await self.http.post("/api/auth/login",
                                   json={"user_id": "tester", "password": "test-user-password-42"})
        assert res.status_code == 200
        return self

    async def __aexit__(self, *_):
        await self.http.aclose()

    def ws(self, path, *, origin=None, cookie=True):
        name = settings.session_cookie
        headers = {"Cookie": f"{name}={self.http.cookies[name]}"} if cookie else {}
        return websockets.connect(f"ws://127.0.0.1:{self.port}{path}", additional_headers=headers,
                                  origin=origin or f"http://127.0.0.1:{self.port}")


async def receive(ws, kind, check=lambda message: True):
    async with asyncio.timeout(10):
        while True:
            message = json.loads(await ws.recv())
            if message["type"] == kind and check(message):
                return message


async def close_code(ws):
    async with asyncio.timeout(10):
        await ws.wait_closed()
    return ws.close_code


@pytest.fixture
async def browser(database, fresh_state, monkeypatch):
    from app.db import Db
    from app.models import UserAccount
    from app.services import admin_auth

    monkeypatch.setattr(admin_auth, "SCRYPT_N", 2**10)
    monkeypatch.setattr(admin_auth, "NOBODY", admin_auth.hash_password("nobody"))
    async with Db() as db, db.begin():
        db.add(UserAccount(
            user_id="tester",
            display_name="Test User",
            password_hash=admin_auth.hash_password("test-user-password-42"),
            must_change_password=False,
            enabled=True,
        ))
    async with running_app() as port, Browser(port) as b:
        yield b


async def test_websocket_refusals(browser):
    async with browser.ws("/ws/events", origin="http://evil.example") as ws:
        assert await close_code(ws) == 4403
    async with browser.ws("/ws/events", cookie=False) as ws:
        assert await close_code(ws) == 4401
    rebound = {"Host": "evil.example", "Cookie": f"{settings.session_cookie}={browser.http.cookies[settings.session_cookie]}"}
    async with websockets.connect(f"ws://127.0.0.1:{browser.port}/ws/events", additional_headers=rebound,
                                  origin="http://evil.example") as ws:
        assert await close_code(ws) == 4403
    for path in ("/ws/terminal/nope/nope", "/ws/logs/nope/abc", "/ws/logs/nope/-bad"):
        async with browser.ws(path) as ws:
            assert await close_code(ws) == 4404


async def test_events(browser):
    async with fake_server(Behaviour()) as port, browser.ws("/ws/events") as ws, Browser(browser.port) as mate:
        assert await receive(ws, "hello") == {"type": "hello", "connections": []}
        mine = await connect(browser.http, port)
        states = []

        def is_ready(message):
            states.append(message["connection"]["state"])
            return states[-1] == "ready"

        await receive(ws, "connection.updated", is_ready)
        assert states[0] == "connecting"
        assert "awaiting_host_key" in states
        assert states[-3:] == ["elevating", "checking_tools", "ready"]

        # a teammate deploys on the same server
        theirs = await connect(mate.http, port, username="john")
        host_key = f"127.0.0.1:{port}"
        coordinator.active[host_key] = Deployment(
            id=uuid4(), project="shop", working_dir="/srv/shop", kind=DeployKind.deploy, state=DeployState.running,
            step=None, changes=[], services=["api"], nickname="John", ssh_user="john", started_at=datetime.now(UTC))
        update = await receive(ws, "connection.updated", lambda m: m["connection"]["active_deployment"])
        assert update["connection"]["id"] == mine["id"]
        assert update["connection"]["active_deployment"]["nickname"] == "John"
        async with browser.ws("/ws/events") as second_tab:
            hello = await receive(second_tab, "hello")
            assert hello["connections"][0]["active_deployment"]["nickname"] == "John"
        coordinator.active.pop(host_key)
        await receive(ws, "connection.updated", lambda m: m["connection"]["active_deployment"] is None)
        events.hub.to_host(host_key, lambda cid: ServicesChangedEvent(connection_id=cid))
        assert (await receive(ws, "services.changed"))["connection_id"] == mine["id"] != theirs["id"]

        await browser.http.delete(f"/api/connections/{mine['id']}")
        assert (await receive(ws, "connection.removed"))["connection_id"] == mine["id"]


async def test_slow_browser_is_disconnected(browser, monkeypatch):
    from app.services.user_auth import users

    monkeypatch.setattr(events, "QUEUE_SIZE", 5)
    async with browser.ws("/ws/events") as ws:
        await receive(ws, "hello")
        session_id = users._key(browser.http.cookies[settings.session_cookie])
        for _ in range(20):
            events.hub.to_session(session_id, ServicesChangedEvent(connection_id="x"))
        assert await close_code(ws) == 1013


async def test_closing_the_last_tab_starts_the_grace_period(browser, monkeypatch):
    monkeypatch.setattr(settings, "session_grace_seconds", 1)
    async with fake_server(Behaviour()) as port:
        async with browser.ws("/ws/events") as ws:
            await receive(ws, "hello")
            conn = await connect(browser.http, port)
            await asyncio.sleep(1.3)
            assert (await wait_for(browser.http, conn["id"], "ready", "closed"))["state"] == "ready"
        conn = await wait_for(browser.http, conn["id"], "closed")
        assert conn["error"]["code"] == "not_connected"
        assert sessions.ready_on(f"127.0.0.1:{port}") == []
        assert conn["close_reason"] == "tab_closed"


async def test_what_counts_as_activity(browser):
    from app.services.user_auth import users

    async with fake_server(Behaviour()) as port, browser.ws("/ws/events") as ws:
        conn = await connect(browser.http, port)
        session = sessions._sessions[users._key(browser.http.cookies[settings.session_cookie])]
        await receive(ws, "connection.updated", lambda m: m["connection"]["idle_closes_at"])
        terminal = (await browser.http.post(f"/api/connections/{conn['id']}/terminals", json={"root": False})).json()

        before = session.active_at
        await browser.http.get("/api/connections")
        async with browser.ws(f"/ws/terminal/{conn['id']}/{terminal['id']}") as shell:
            await asyncio.sleep(0.1)
            assert session.active_at == before  # polling and open sockets
            await asyncio.sleep(0.05)
            await shell.send(b"x")
            await eventually(lambda: session.active_at > before)
        before = session.active_at
        await asyncio.sleep(0.05)  # the Windows clock moves in steps of 16 ms
        assert (await browser.http.post("/api/activity")).status_code == 204
        assert session.active_at > before


async def test_public_settings(client):
    assert (await client.get("/api/settings")).json() == {
        "idle_timeout_minutes": 30, "session_grace_minutes": 10, "only_registered_instances": False,
        "require_name": True, "default_project_name": ""}


async def test_settings_with_odd_seconds(client, monkeypatch):
    monkeypatch.setattr(settings, "idle_timeout_seconds", 1000)
    monkeypatch.setattr(settings, "session_grace_seconds", 45)
    shown = (await client.get("/api/settings")).json()
    assert (shown["idle_timeout_minutes"], shown["session_grace_minutes"]) == (17, 1)


async def test_visitors_cannot_change_what_an_admin_set(client):
    async with fake_server(Behaviour()) as port:
        async with Db() as db, db.begin():
            db.add(Instance(host="prod", port=port, ip="127.0.0.1", registered=True, label="prod",
                            environment="production"))
            db.add(Instance(host="blocked", port=22, environment="other", enabled=False))
        for path in (f"prod/{port}", "blocked/22"):
            response = await client.delete(f"/api/instances/{path}")
            assert (response.status_code, response.json()["error"]["code"]) == (403, "invalid_request")
        assert len((await client.get("/api/instances")).json()) == 2
        conn = await connect(client, port)  # by address, but it is the same machine
        assert (conn["label"], conn["environment"]) == ("prod", "production")
        response = await client.patch(f"/api/connections/{conn['id']}/label", json={"label": "x"})
        assert response.status_code == 403
        found = (await client.get("/api/connections")).json()[0]
        assert (found["label"], found["environment"]) == ("prod", "production")
        assert (await client.delete("/api/instances/unknown/22")).status_code == 204


class _Runner:
    """A command that prints for ever, and the bookkeeping of real slots."""

    def __init__(self):
        self.closed = 0

    @asynccontextmanager
    async def stream(self, script, *, download=False):
        assert download

        async def chunks():
            while True:
                await asyncio.sleep(0)
                yield b"x" * 1000

        try:
            yield chunks()
        finally:
            self.closed += 1


async def test_a_download_nobody_takes_is_given_up(monkeypatch):
    monkeypatch.setattr("app.routes.connections.SEND_TIMEOUT", 0.2)
    runner, sent = _Runner(), []

    async def send(message):
        sent.append(message)
        if len(sent) > 3:
            await asyncio.Event().wait()  # the browser stops reading

    async def receive():
        await asyncio.Event().wait()

    async with asyncio.timeout(3):
        await LogDownload(runner, "logs", "x.txt")({"type": "http"}, receive, send)
    assert runner.closed == 1
    assert sent[-1]["more_body"]  # never ended properly, so the browser shows it as failed
