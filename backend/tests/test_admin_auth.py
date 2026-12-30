"""Admin sign-in: account, cookie, limits. No real password appears here."""

import asyncio
import re
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from fastapi.routing import APIRoute
from pydantic import SecretStr
from sqlalchemy import select

from app import reset_admin
from app.config import settings
from app.db import Db
from app.models import AdminAccount, AuditEvent
from app.routes.admin import login_router, panel
from app.services import admin_auth
from app.services.admin_auth import COOKIE, AdminSessions, admins

PASSWORD = "first-Password-from-env"
NEW_PASSWORD = "a-much-better-one-42"


@pytest.fixture(autouse=True)
def admin_setup(monkeypatch):
    monkeypatch.setattr(settings, "admin_username", "admin")
    monkeypatch.setattr(settings, "admin_password", SecretStr(PASSWORD))
    monkeypatch.setattr(admin_auth, "SCRYPT_N", 2**10)
    monkeypatch.setattr(admin_auth, "NOBODY", admin_auth.hash_password("nobody"))
    monkeypatch.setattr(admins, "limiter", admin_auth.LoginLimiter())
    monkeypatch.setattr(admins, "_by_token", {})


def browser(client, ip="10.9.0.1"):
    transport = httpx.ASGITransport(client._transport.app, raise_app_exceptions=False, client=(ip, 1234))
    return httpx.AsyncClient(transport=transport, base_url="http://localhost", headers={"Origin": "http://localhost"})


async def login(client, password=PASSWORD, username="admin"):
    return await client.post("/api/admin/login", json={"username": username, "password": password})


def error(response):
    return response.status_code, response.json()["error"]["code"]


async def audit_rows():
    async with Db() as db:
        return list(await db.scalars(select(AuditEvent).order_by(AuditEvent.id)))


def test_password_hash_with_the_real_parameters(monkeypatch):
    monkeypatch.setattr(admin_auth, "SCRYPT_N", 2**17)
    stored = admin_auth.hash_password("pä$$")
    assert stored.startswith("scrypt$131072$8$1$")
    assert "pä$$" not in stored
    assert admin_auth.verify_password("pä$$", stored)
    assert not admin_auth.verify_password("pä$", stored)
    assert stored != admin_auth.hash_password("pä$$")


async def test_login_cookie_and_session(client, monkeypatch):
    monkeypatch.setattr(settings, "cookie_secure", True)
    response = await login(client)
    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["username"], body["default_password"]) == ("admin", True)
    left = datetime.fromisoformat(body["expires_at"]) - datetime.now(UTC)
    assert timedelta(hours=7.9) < left <= timedelta(hours=8)
    cookie = response.headers["set-cookie"].lower()
    parts = ("serverferry_admin=", "httponly", "samesite=strict", "secure", "path=/api/admin", "max-age=28800")
    assert all(part in cookie for part in parts)
    token = re.search(r"serverferry_admin=([^;]+)", response.headers["set-cookie"])[1]
    assert token not in repr(admins._by_token)

    response = await client.get("https://localhost/api/admin/session")
    assert response.json() == body
    assert response.headers["cache-control"] == "no-store"


async def test_every_route_but_login_needs_the_cookie(client):
    routes = [(method, route.path) for router in (panel, login_router) for route in router.routes
              if isinstance(route, APIRoute) for method in route.methods]
    assert len(routes) > 20
    for path in ("sessions", "audit", "deployments"):
        assert ("GET", f"/admin/export/{path}.csv") in routes
    served = {(method, path) for path, operations in client._transport.app.openapi()["paths"].items()
              for method in map(str.upper, operations) if "admin" in path}
    assert served == {(method, f"/api{path}") for method, path in routes}, "a route outside the protected router"

    uuid = "00000000-0000-0000-0000-000000000000"
    values = {
        "session_id": uuid, "deployment_id": uuid, "host": "h", "port": "22", "mapping_id": "1", "cid": "x",
        "user_id": "asha",
    }
    for cookie in (None, "guess", "x" * 43):
        client.cookies.clear()
        if cookie:
            client.cookies.set(COOKIE, cookie, domain="localhost.local", path="/api/admin")
        for method, path in routes:
            if path == "/admin/login":
                continue
            url = "/api" + re.sub(r"\{(\w+)\}", lambda m: values[m[1]], path)
            headers = {"Cookie": f"{COOKIE}={cookie}"} if cookie else {}
            # Bad input must not be answered before the missing cookie is.
            for extra in ({}, {"params": {"limit": "x", "days": "x", "reason": "x"}}):
                response = await client.request(method, url, headers=headers, **extra)
                assert error(response) == (401, "admin_login_required"), (method, path)


async def test_changes_need_the_origin(client):
    assert (await login(client)).status_code == 200
    for origin in ("http://evil.example", "null"):
        for method, path in (("POST", "login"), ("POST", "logout"), ("PUT", "settings"), ("DELETE", "mappings/1")):
            response = await client.request(method, f"/api/admin/{path}", headers={"Origin": origin})
            assert error(response) == (403, "origin_rejected")
    assert (await client.get("/api/admin/session")).status_code == 200


async def test_wrong_password_and_unknown_user_look_the_same(client, monkeypatch):
    checked = []
    real = admin_auth.verify_password
    monkeypatch.setattr(admin_auth, "verify_password", lambda p, s: checked.append(s.split("$")[:4]) or real(p, s))
    wrong = await login(client, "nope")
    unknown = await login(client, "nope", "root")
    assert error(wrong) == error(unknown) == (401, "admin_login_failed")
    assert wrong.json()["error"]["message"] == unknown.json()["error"]["message"]
    assert len(checked) == 2 and checked[0] == checked[1]
    assert "set-cookie" not in wrong.headers
    assert error(await login(client, "nope", "a\0b")) == (401, "admin_login_failed")
    assert (await login(client)).status_code == 200


async def test_login_limit_per_address(client):
    async with browser(client, "10.9.0.1") as bad, browser(client, "10.9.0.2") as good:
        codes = [error(await login(bad, "nope")) for _ in range(5)]
        assert codes == [(401, "admin_login_failed")] * 5
        response = await login(bad)  # right password, but paused
        assert error(response) == (429, "login_paused")
        assert 0 < response.json()["error"]["retry_after"] <= 900
        assert response.headers["retry-after"] == str(response.json()["error"]["retry_after"])
        assert (await login(good)).status_code == 200
        times = admins.limiter._attempts["10.9.0.1"]
        for index in range(len(times)):
            times[index] -= admin_auth.FAILURE_WINDOW
        assert (await login(bad)).status_code == 200
        assert "10.9.0.1" not in admins.limiter._attempts


async def test_parallel_guesses_do_not_get_past_the_limit(client):
    responses = await asyncio.gather(*(login(client, f"guess{n}") for n in range(20)))
    codes = [error(response)[1] for response in responses]
    assert codes.count("admin_login_failed") == 5
    assert codes.count("login_paused") == 15


async def test_guessing_from_many_addresses_gets_slower(monkeypatch):
    slept = []

    async def sleep(seconds):
        slept.append(seconds)

    limiter = admin_auth.LoginLimiter()
    stored = admin_auth.hash_password("right")
    monkeypatch.setattr(admin_auth.asyncio, "sleep", sleep)
    for number in range(40):
        limiter.begin(f"10.0.0.{number}")
        assert not await limiter.check("wrong", stored)
    assert len(slept) == 30
    assert slept[0] < 1 and slept[-1] == admin_auth.MAX_DELAY


async def test_no_account_without_a_password_in_the_environment(client, monkeypatch):
    monkeypatch.setattr(settings, "admin_password", SecretStr(""))
    for password in ("", "x"):
        response = await login(client, password)
        assert error(response) == (401, "admin_login_failed")
        assert "ADMIN_PASSWORD" in response.json()["error"]["hint"]
    await admin_auth.ensure_admin()
    async with Db() as db:
        assert not list(await db.scalars(select(AdminAccount)))


async def test_environment_only_creates_the_account_once(client, monkeypatch):
    await asyncio.gather(*(admin_auth.ensure_admin() for _ in range(3)))
    monkeypatch.setattr(settings, "admin_password", SecretStr("changed-later-in-env"))
    await admin_auth.ensure_admin()
    assert error(await login(client, "changed-later-in-env")) == (401, "admin_login_failed")
    response = await login(client)
    assert response.json()["default_password"] is False  # no longer what the environment says


async def test_password_change_ends_other_sessions(client):
    async with browser(client) as other:
        assert (await login(client)).status_code == (await login(other)).status_code == 200
        change = {"current_password": "wrong", "new_password": NEW_PASSWORD}
        assert error(await client.post("/api/admin/password", json=change)) == (401, "admin_login_failed")
        change = {"current_password": PASSWORD, "new_password": "short"}
        response = await client.post("/api/admin/password", json=change)
        assert error(response) == (422, "invalid_request")
        assert PASSWORD not in response.text
        change["new_password"] = PASSWORD
        assert error(await client.post("/api/admin/password", json=change)) == (400, "invalid_request")
        change["new_password"] = NEW_PASSWORD
        assert (await client.post("/api/admin/password", json=change)).status_code == 204

        assert (await client.get("/api/admin/session")).json()["default_password"] is False
        assert error(await other.get("/api/admin/session")) == (401, "admin_login_required")
        assert error(await login(other)) == (401, "admin_login_failed")
        assert (await login(other, NEW_PASSWORD)).status_code == 200
    rows = [r for r in await audit_rows() if r.action.startswith("admin.")]
    assert [(r.result) for r in rows if r.action == "admin.password.changed"] == ["failed", "ok"]
    for row in rows:
        assert PASSWORD not in repr(row.__dict__) and NEW_PASSWORD not in repr(row.__dict__)


async def test_logout_and_expiry(client, monkeypatch):
    await login(client)
    token = client.cookies[COOKIE]
    response = await client.post("/api/admin/logout")
    assert response.status_code == 204
    assert COOKIE not in client.cookies
    response = await client.get("/api/admin/session", headers={"Cookie": f"{COOKIE}={token}"})
    assert error(response) == (401, "admin_login_required")

    monkeypatch.setattr(settings, "admin_session_seconds", 0)
    token, _ = await admins.login("admin", PASSWORD, "10.0.0.1")
    response = await client.get("/api/admin/session", headers={"Cookie": f"{COOKIE}={token}"})
    assert error(response) == (401, "admin_login_required")


async def test_sign_ins_are_audited(client):
    async with browser(client, "10.9.0.7") as visitor:
        await login(visitor, "nope", "oops-my-password")
        await login(visitor)
        await visitor.post("/api/admin/logout")
    rows = [r for r in await audit_rows() if r.action.startswith("admin.")]
    assert [(r.action, r.result, r.source_ip, r.nickname) for r in rows] == [
        ("admin.login", "failed", "10.9.0.7", None), ("admin.login", "ok", "10.9.0.7", "admin"),
        ("admin.logout", "ok", "10.9.0.7", "admin")]
    assert not any("oops" in repr(row.__dict__) for row in rows)


async def test_reset_admin(client, monkeypatch, capsys):
    await login(client)
    await client.post("/api/admin/password", json={"current_password": PASSWORD, "new_password": NEW_PASSWORD})
    assert await reset_admin.main() == 0
    assert PASSWORD not in capsys.readouterr().out
    assert error(await client.get("/api/admin/session")) == (401, "admin_login_required")
    assert (await login(client)).status_code == 200
    monkeypatch.setattr(settings, "admin_password", SecretStr(""))
    assert await reset_admin.main() == 1
    assert "ADMIN_PASSWORD" in capsys.readouterr().err
    assert (await client.get("/api/admin/session")).status_code == 200


async def test_sessions_do_not_survive_a_restart(client):
    await login(client)
    token = client.cookies[COOKIE]
    with pytest.raises(Exception, match="Sign in as an admin"):
        await AdminSessions().get(token, None)
