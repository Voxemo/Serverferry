"""User accounts: admin CRUD, sign-in, forced password change, profile password change, revocation, and limits."""

import json

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import select

from app.config import settings
from app.db import Db
from app.main import app
from app.models import AuditEvent
from app.services import admin_auth, user_auth
from app.services.admin_auth import admins

ADMIN_PW = "admin-test-password-42"
TEMP_PW = "Temp-User-Pass-123!"
NEW_PW = "Brand-New-User-Pass-456!"
RESET_PW = "Admin-Reset-Pass-789!"


@pytest.fixture(autouse=True)
def auth_setup(monkeypatch):
    monkeypatch.setattr(settings, "admin_username", "admin")
    monkeypatch.setattr(settings, "admin_password", SecretStr(ADMIN_PW))
    monkeypatch.setattr(admin_auth, "SCRYPT_N", 2**10)
    monkeypatch.setattr(admin_auth, "NOBODY", admin_auth.hash_password("nobody"))
    monkeypatch.setattr(admins, "limiter", admin_auth.LoginLimiter())
    monkeypatch.setattr(admins, "_by_token", {})
    monkeypatch.setattr(user_auth.users, "limiter", admin_auth.LoginLimiter("sign-ins"))
    monkeypatch.setattr(user_auth.users, "_by_key", {})


def browser(ip="10.9.1.1"):
    transport = httpx.ASGITransport(app, raise_app_exceptions=False, client=(ip, 1234))
    return httpx.AsyncClient(transport=transport, base_url="http://localhost", headers={"Origin": "http://localhost"})


def err(response):
    return response.status_code, response.json()["error"]["code"]


async def _login_admin(client):
    res = await client.post("/api/admin/login", json={"username": "admin", "password": ADMIN_PW})
    assert res.status_code == 200


async def audit_rows():
    async with Db() as db:
        return list(await db.scalars(select(AuditEvent).order_by(AuditEvent.id)))


async def test_unauthenticated_blocked_and_has_users_reported(database, fresh_state):
    async with browser() as c:
        status = await c.get("/api/auth/session")
        assert status.status_code == 200
        assert status.json() == {"user": None, "has_users": False}
        assert "no-store" in status.headers.get("cache-control", "")

        assert err(await c.get("/api/session")) == (401, "login_required")
        assert err(await c.get("/api/connections")) == (401, "login_required")
        assert err(await c.get("/api/instances")) == (401, "login_required")
        assert err(await c.get("/api/admin/users")) == (401, "admin_login_required")


async def test_full_user_lifecycle_and_forced_password_change(database, fresh_state):
    async with browser("10.9.1.10") as admin_c, browser("10.9.1.2") as user_c1, browser("10.9.1.3") as user_c2:
        await _login_admin(admin_c)
        # Admin creates user (mixed case normalized to lowercase)
        created = await admin_c.post("/api/admin/users", json={
            "user_id": "Asha.K",
            "display_name": "Asha Kulkarni",
            "password": TEMP_PW,
            "must_change_password": True,
        })
        assert created.status_code == 201
        body = created.json()
        assert body["user_id"] == "asha.k"
        assert body["display_name"] == "Asha Kulkarni"
        assert body["must_change_password"] is True
        assert body["enabled"] is True
        assert body["active_sessions"] == 0
        assert "password" not in body
        assert "password_hash" not in body

        # Duplicate and validation errors
        assert (await admin_c.post("/api/admin/users", json={
            "user_id": "asha.k", "password": TEMP_PW,
        })).status_code == 409
        assert (await admin_c.post("/api/admin/users", json={
            "user_id": "bob", "password": "short",
        })).status_code == 422
        assert (await admin_c.post("/api/admin/users", json={
            "user_id": "bad user!", "password": TEMP_PW,
        })).status_code == 422

        # User sees has_users=True before login
        pre = await user_c1.get("/api/auth/session")
        assert pre.json() == {"user": None, "has_users": True}

        # Login in two browsers with temp password
        login1 = await user_c1.post("/api/auth/login", json={"user_id": "ASHA.K", "password": TEMP_PW})
        assert login1.status_code == 200
        assert login1.json()["user_id"] == "asha.k"
        assert login1.json()["must_change_password"] is True
        set_cookie = login1.headers["set-cookie"].lower()
        assert "httponly" in set_cookie and "samesite=strict" in set_cookie

        assert (await user_c2.post("/api/auth/login", json={"user_id": "asha.k", "password": TEMP_PW})).status_code == 200

        # Blocked from app routes until password is changed
        assert err(await user_c1.get("/api/connections")) == (403, "password_change_required")
        assert err(await user_c1.get("/api/instances")) == (403, "password_change_required")
        assert err(await user_c1.get("/api/session")) == (403, "password_change_required")

        # Validation on password change
        assert err(await user_c1.post("/api/auth/password", json={
            "current_password": "wrong-password-123", "new_password": NEW_PW,
        })) == (401, "login_failed")
        assert err(await user_c1.post("/api/auth/password", json={
            "current_password": TEMP_PW, "new_password": TEMP_PW,
        })) == (400, "invalid_request")
        assert (await user_c1.post("/api/auth/password", json={
            "current_password": TEMP_PW, "new_password": "short",
        })).status_code == 422

        # Successful change clears flag, keeps c1 open, and signs out c2
        changed = await user_c1.post("/api/auth/password", json={
            "current_password": TEMP_PW, "new_password": NEW_PW,
        })
        assert changed.status_code == 200
        assert changed.json()["must_change_password"] is False
        assert (await user_c1.get("/api/connections")).status_code == 200
        assert (await user_c1.get("/api/instances")).status_code == 200
        assert err(await user_c2.get("/api/connections")) == (401, "login_required")

        # Admin list shows 1 active session and last_login_at set
        listed = (await admin_c.get("/api/admin/users")).json()
        assert len(listed) == 1
        assert listed[0]["active_sessions"] == 1
        assert listed[0]["last_login_at"] is not None
        assert listed[0]["must_change_password"] is False

        # Logout clears session
        assert (await user_c1.post("/api/auth/logout")).status_code == 204
        assert err(await user_c1.get("/api/connections")) == (401, "login_required")

        # Ensure no secret ever landed in audit rows
        serialized = json.dumps([
            {"action": r.action, "target": r.target, "detail": r.detail, "nickname": r.nickname}
            for r in await audit_rows()
        ])
        for secret in (ADMIN_PW, TEMP_PW, NEW_PW, "scrypt$"):
            assert secret not in serialized


async def test_admin_disable_reset_and_delete_revoke_sessions(database, fresh_state):
    async with browser("10.9.1.10") as admin_c, browser("10.9.1.4") as user_c:
        await _login_admin(admin_c)
        assert (await admin_c.post("/api/admin/users", json={
            "user_id": "rohan",
            "display_name": "Rohan",
            "password": TEMP_PW,
            "must_change_password": False,
        })).status_code == 201
        assert (await user_c.post("/api/auth/login", json={"user_id": "rohan", "password": TEMP_PW})).status_code == 200
        assert (await user_c.get("/api/connections")).status_code == 200

        # Disable immediately revokes session and blocks login
        disabled = await admin_c.patch("/api/admin/users/rohan", json={"enabled": False})
        assert disabled.status_code == 200
        assert disabled.json()["enabled"] is False
        assert err(await user_c.get("/api/connections")) == (401, "login_required")
        assert err(await user_c.post("/api/auth/login", json={"user_id": "rohan", "password": TEMP_PW})) == (
            403, "user_disabled",
        )

        # Re-enable and log back in
        assert (await admin_c.patch("/api/admin/users/rohan", json={"enabled": True})).status_code == 200
        assert (await user_c.post("/api/auth/login", json={"user_id": "rohan", "password": TEMP_PW})).status_code == 200

        # Reset password revokes session and sets must_change_password
        reset = await admin_c.post("/api/admin/users/rohan/password", json={
            "new_password": RESET_PW,
            "must_change_password": True,
        })
        assert reset.status_code == 200
        assert reset.json()["must_change_password"] is True
        assert err(await user_c.get("/api/connections")) == (401, "login_required")
        assert err(await user_c.post("/api/auth/login", json={"user_id": "rohan", "password": TEMP_PW})) == (
            401, "login_failed",
        )
        relogin = await user_c.post("/api/auth/login", json={"user_id": "rohan", "password": RESET_PW})
        assert relogin.status_code == 200
        assert relogin.json()["must_change_password"] is True

        # Delete user revokes session immediately and removes from list
        assert (await admin_c.delete("/api/admin/users/rohan")).status_code == 204
        assert (await user_c.get("/api/auth/session")).json() == {"user": None, "has_users": False}
        assert (await admin_c.get("/api/admin/users")).json() == []
        assert (await admin_c.delete("/api/admin/users/rohan")).status_code == 404

        actions = {r.action for r in await audit_rows()}
        assert {"admin.user.created", "admin.user.updated", "admin.user.password_reset", "admin.user.deleted"} <= actions


async def test_user_rate_limit_does_not_lock_out_admin(database, fresh_state):
    async with browser("10.9.1.50") as user_c, browser("10.9.1.50") as admin_c:
        for _ in range(5):
            assert err(await user_c.post("/api/auth/login", json={
                "user_id": "ghost", "password": "wrong-password-123",
            })) == (401, "login_failed")
        paused = await user_c.post("/api/auth/login", json={
            "user_id": "ghost", "password": "wrong-password-123",
        })
        assert err(paused) == (429, "login_paused")
        assert "retry-after" in paused.headers
        assert (await admin_c.post("/api/admin/login", json={
            "username": "admin", "password": ADMIN_PW,
        })).status_code == 200
