"""Shared fixtures. Tests that use the `database` fixture (directly or through `client`) need Postgres
on 127.0.0.1 (POSTGRES_PORT, normally 5440) and get a database of their own, dropped afterwards."""

import asyncio
import os
import socket
import sys
import time
from pathlib import Path

import asyncpg
import httpx
import pytest

ROOT = Path(__file__).parent.parent.parent


def _setting(name: str, default: str) -> str:
    """As `docker compose` reads it: the shell first, then .env."""
    env = ROOT / ".env"
    lines = env.read_text(encoding="utf-8").splitlines() if env.exists() else []
    found = [line.partition("=")[2].strip() for line in lines if line.startswith(f"{name}=")]
    return os.environ.get(name) or (found[-1] if found else "") or default


SERVER = {"host": "127.0.0.1", "port": int(_setting("POSTGRES_PORT", "5440")), "user": "serverferry",
          "password": _setting("POSTGRES_PASSWORD", "change-me")}
TEST_DB = f"serverferry_test_{os.getpid()}"
# Before anything imports app.config. An outer DATABASE_URL never applies: tests delete data.
os.environ["DATABASE_URL"] = "postgresql+asyncpg://{user}:{password}@{host}:{port}/".format(**SERVER) + TEST_DB
os.environ["ALLOWED_HOSTS"] = "127.0.0.1"
os.environ["SITE_HOSTS"] = ""
sys.path.insert(0, str(Path(__file__).parent))


async def _admin(*statements: str) -> None:
    connection = await asyncpg.connect(database="serverferry", timeout=5, **SERVER)
    try:
        for statement in statements:
            await connection.execute(statement)
    finally:
        await connection.close()


@pytest.fixture(scope="session")
def _test_database():
    async def create() -> None:
        from app.db import engine
        from app.models import Base

        # app.config may have been imported before this file set DATABASE_URL. The fixtures empty every table.
        assert engine.url.database == TEST_DB, f"refusing to run tests on database {engine.url.database!r}"
        await _admin(f'DROP DATABASE IF EXISTS "{TEST_DB}" WITH (FORCE)', f'CREATE DATABASE "{TEST_DB}"')
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        await engine.dispose()

    asyncio.run(create())
    yield
    asyncio.run(_admin(f'DROP DATABASE IF EXISTS "{TEST_DB}" WITH (FORCE)'))


@pytest.fixture
async def database(_test_database):
    """Empty tables. The pool is closed after each test, because every test has its own event loop."""
    from app.db import engine
    from app.models import Base

    async with engine.begin() as connection:
        for table in Base.metadata.sorted_tables:
            await connection.execute(table.delete())
    yield
    await engine.dispose()


@pytest.fixture
async def fresh_state(monkeypatch):
    """No connections, locks or login failures left over from another test."""
    from app.services import access_log, admin_auth, user_auth
    from app.services.runtime import runtime
    from app.ssh.coordinator import coordinator
    from app.ssh.session_manager import sessions

    monkeypatch.setattr("app.ssh.session_manager.SWEEP_SECONDS", 0.1)
    monkeypatch.setattr(runtime, "_stored", {})
    monkeypatch.setattr(user_auth.users, "_by_key", {})
    monkeypatch.setattr(user_auth.users, "limiter", admin_auth.LoginLimiter("sign-ins"))
    callbacks, sessions.on_ready = sessions.on_ready, []
    yield sessions
    await sessions.close_all()
    user_auth.users.clear()
    coordinator._hosts.clear()
    coordinator._locks.clear()
    coordinator.active.clear()
    access_log._unsaved.clear()
    sessions.on_ready = callbacks


@pytest.fixture
async def client(database, fresh_state, monkeypatch):
    """HTTP client signed in as a test user."""
    from app.db import Db
    from app.main import app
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

    transport = httpx.ASGITransport(app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://localhost",
                                 headers={"Origin": "http://localhost"}) as c:
        res = await c.post("/api/auth/login", json={"user_id": "tester", "password": "test-user-password-42"})
        assert res.status_code == 200
        assert (await c.get("/api/session")).status_code == 204
        yield c


def _listening(port: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=2) as sock:
            return sock.recv(4).startswith(b"SSH")
    except OSError:
        return False


@pytest.fixture(scope="session")
def lab() -> None:
    if not all(_listening(port) for port in (2201, 2202, 2203)):
        pytest.skip("the lab is not running")


async def eventually(condition, timeout: float = 15):
    """Wait until condition() is truthy and return its value."""
    deadline = time.monotonic() + timeout
    while not (value := condition()):
        assert time.monotonic() < deadline, "condition was not met in time"
        await asyncio.sleep(0.02)
    return value
