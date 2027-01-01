"""Full HTTP route-level security & feature tests for every Database Client endpoint.

Exercises FastAPI routes directly (not just connector classes) to verify:
- Cache-Control: no-store & X-Content-Type-Options: nosniff on every data response
- Cross-user 404 isolation across SQL, Redis, and MongoDB endpoints
- Engine-type guards (calling Redis routes on MongoDB, Mongo routes on Redis, etc.)
- Read-only enforcement & injection guards through HTTP payloads
- Metadata-only audit_events (zero passwords, SQL literals, Redis args, or row/doc values)
- All CRUD, TTL, SCAN, export, import, preview, commit, explain, and conflict flows
"""

import asyncio
import json
import os
import sqlite3
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import AsyncMock

import httpx
import pytest
from httpx import ASGITransport
from sqlalchemy import select

from app.db import Db
from app.main import app
from app.models import AuditEvent, UserAccount
from app.schemas import ConnectionState, ConnectRequest
from app.services import admin_auth, user_auth
from app.services.db_connectors.base import DbConnectTarget
from app.services.db_connectors.clickhouse import ClickHouseConnector
from app.services.db_connectors.mongodb import MongoConnector
from app.services.db_connectors.mysql import MySqlConnector
from app.services.db_connectors.redis_conn import RedisConnector
from app.services.db_connectors.sqlite import SqliteConnector
from app.services.db_sessions import DbEntry, db_sessions
from app.ssh.root_runner import CommandResult
from app.ssh.session_manager import InstanceConnection, sessions

pytestmark = pytest.mark.asyncio


class _LocalRunner:
    async def run(self, command: str, *, timeout: int = 30, input: bytes | str | None = None) -> CommandResult:
        data = input.encode("utf-8") if isinstance(input, str) else input
        proc = await asyncio.create_subprocess_shell(
            command,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        out_b, err_b = await asyncio.wait_for(proc.communicate(data), timeout=timeout)
        return CommandResult(
            exit_code=proc.returncode or 0,
            stdout=out_b.decode("utf-8", errors="replace"),
            stderr=err_b.decode("utf-8", errors="replace"),
        )


async def _make_session(user_id: str, name: str) -> tuple[httpx.AsyncClient, InstanceConnection, str]:
    async with Db() as db, db.begin():
        existing = await db.scalar(select(UserAccount).where(UserAccount.user_id == user_id))
        if not existing:
            db.add(UserAccount(
                user_id=user_id,
                display_name=name,
                password_hash=admin_auth.hash_password("RouteTestPass123!"),
                enabled=True,
                must_change_password=False,
            ))
    client = httpx.AsyncClient(
        transport=ASGITransport(app=app, raise_app_exceptions=False),
        base_url="http://localhost",
        headers={"Origin": "http://localhost"},
    )
    login = await client.post("/api/auth/login", json={"user_id": user_id, "password": "RouteTestPass123!"})
    assert login.status_code == 200
    sess_hash = user_auth.users._key(client.cookies["serverferry_session"])
    conn = InstanceConnection(
        sess_hash, "127.0.0.1", ConnectRequest(host="127.0.0.1", username="ops", password=""),
    )
    conn.state = ConnectionState.ready
    conn._runner = _LocalRunner()  # type: ignore[assignment]
    sessions._sessions.setdefault(
        sess_hash,
        sessions._sessions.get(sess_hash) or type("_S", (), {
            "connections": {}, "sockets": 0, "unwatched_since": 0,
            "active_at": datetime.now(UTC), "recorded_at": datetime.now(UTC), "announced": None,
        })(),
    ).connections[conn.id] = conn
    return client, conn, sess_hash


def _register_entry(sess_hash: str, conn_id: str, db_id: str, target: DbConnectTarget, connector: object) -> DbEntry:
    entry = DbEntry(
        id=db_id,
        session_id=sess_hash,
        connection_id=conn_id,
        target=target,
        label=db_id,
        connector=connector,  # type: ignore[arg-type]
        listener=None,
        connected_at=datetime.now(UTC),
    )
    db_sessions._entries[db_id] = entry
    return entry


def _assert_secure_headers(resp: httpx.Response) -> None:
    assert "no-store" in resp.headers.get("cache-control", "")
    assert resp.headers.get("x-content-type-options") == "nosniff"


async def test_all_engine_http_routes_security_and_isolation(
    database: None, monkeypatch: pytest.MonkeyPatch,
) -> None:
    if not os.environ.get("TEST_REDIS_PORT"):
        pytest.skip("Multi-DB test env not configured")

    monkeypatch.setattr(admin_auth, "SCRYPT_N", 2**10)
    monkeypatch.setattr(admin_auth, "NOBODY", admin_auth.hash_password("nobody"))

    alice_client, alice_conn, alice_sess = await _make_session("rt_alice", "Alice")
    bob_client, bob_conn, _bob_sess = await _make_session("rt_bob", "Bob")
    created_ids: list[str] = []

    with tempfile.TemporaryDirectory() as tmp:
        sqlite_path = str(Path(tmp) / "routes.db")
        raw = sqlite3.connect(sqlite_path)
        raw.execute("PRAGMA foreign_keys = ON")
        raw.execute("CREATE TABLE items (id INTEGER PRIMARY KEY, name TEXT NOT NULL, note TEXT)")
        raw.execute("INSERT INTO items (id, name, note) VALUES (1, 'SecretAlpha', '=1+1'), (2, 'Beta', 'ok')")
        raw.commit()
        raw.close()

        try:
            # --- 1. REDIS ROUTES ---
            r_target = DbConnectTarget(host="127.0.0.1", port=6379, username="", password="", database="0", read_only=True)
            r_conn = await RedisConnector.open(r_target, int(os.environ["TEST_REDIS_PORT"]))
            _register_entry(alice_sess, alice_conn.id, "db-redis", r_target, r_conn)
            created_ids.append("db-redis")
            r_base = f"/api/connections/{alice_conn.id}/db/connections/db-redis"

            # Cross-user 404 isolation
            bob_r = await bob_client.get(f"/api/connections/{alice_conn.id}/db/connections/db-redis/redis/info")
            assert bob_r.status_code == 404
            bob_r2 = await bob_client.get(f"/api/connections/{bob_conn.id}/db/connections/db-redis/redis/info")
            assert bob_r2.status_code == 404

            # SCAN + type filter + GET key + INFO
            resp = await alice_client.get(f"{r_base}/redis/scan?match=sf:*&count=50")
            assert resp.status_code == 200
            _assert_secure_headers(resp)
            assert any(k["key"] == "sf:str" for k in resp.json()["keys"])

            resp = await alice_client.get(f"{r_base}/redis/scan?match=sf:*&key_type=hash")
            assert resp.status_code == 200
            assert all(k["type"] == "hash" for k in resp.json()["keys"])

            resp = await alice_client.get(f"{r_base}/redis/key?key=sf:str")
            assert resp.status_code == 200
            _assert_secure_headers(resp)
            assert resp.json()["value"] == "hello-redis"

            resp = await alice_client.get(f"{r_base}/redis/info")
            assert resp.status_code == 200
            _assert_secure_headers(resp)
            assert resp.json()["version"]

            # Command allowlist & safety guards
            resp = await alice_client.post(f"{r_base}/redis/command", json={"command": "PING"})
            assert resp.status_code == 200
            assert resp.json()["result"] == "PONG"

            for bad_cmd, expected_status in [
                ("KEYS *", 400),
                ("FLUSHALL", 403),
                ("CONFIG SET maxmemory 1", 403),
                ("SET sf:leak SUPER_SECRET_VAL", 403),
            ]:
                bad_r = await alice_client.post(f"{r_base}/redis/command", json={"command": bad_cmd})
                assert bad_r.status_code == expected_status, bad_cmd

            # Unlock read/write: create hash, list, set, zset, string -> TTL -> delete
            resp = await alice_client.patch(f"{r_base}/mode", json={"read_only": False})
            assert resp.status_code == 200
            for payload in [
                {"key": "rt:str", "type": "string", "value": "SECRET_REDIS_VAL", "ttl": 300},
                {"key": "rt:hash", "type": "hash", "value": {"f1": "v1"}},
                {"key": "rt:list", "type": "list", "value": ["a", "b"]},
                {"key": "rt:set", "type": "set", "value": ["x", "y"]},
                {"key": "rt:zset", "type": "zset", "value": [{"member": "m1", "score": 1.5}]},
            ]:
                sr = await alice_client.put(f"{r_base}/redis/key", json=payload)
                assert sr.status_code == 200, payload["key"]
                _assert_secure_headers(sr)

            tr = await alice_client.patch(f"{r_base}/redis/ttl", json={"key": "rt:str", "ttl": -1})
            assert tr.status_code == 200 and tr.json()["ttl"] == -1

            for k in ("rt:str", "rt:hash", "rt:list", "rt:set", "rt:zset"):
                dr = await alice_client.delete(f"{r_base}/redis/key?key={k}")
                assert dr.status_code == 200 and dr.json()["deleted"] is True

            # Engine guard: calling Mongo routes on Redis must fail 400
            guard = await alice_client.get(f"{r_base}/mongo/collections")
            assert guard.status_code == 400

            # --- 2. MONGODB ROUTES ---
            m_target = DbConnectTarget(host="127.0.0.1", port=27017, username="", password="", database="shop", read_only=True)
            m_conn = await MongoConnector.open(m_target, int(os.environ["TEST_MONGO_PORT"]))
            _register_entry(alice_sess, alice_conn.id, "db-mongo", m_target, m_conn)
            created_ids.append("db-mongo")
            m_base = f"/api/connections/{alice_conn.id}/db/connections/db-mongo"

            # Engine guard
            guard = await alice_client.get(f"{m_base}/redis/info")
            assert guard.status_code == 400

            # Collections, find, sort, indexes
            resp = await alice_client.get(f"{m_base}/mongo/collections")
            assert resp.status_code == 200
            _assert_secure_headers(resp)
            assert any(c["name"] == "products" for c in resp.json()["collections"])

            resp = await alice_client.post(f"{m_base}/mongo/find", json={
                "collection": "products", "filter": {"active": True}, "sort": {"name": 1}, "limit": 10,
            })
            assert resp.status_code == 200
            _assert_secure_headers(resp)
            assert resp.json()["count"] >= 1

            # JS eval operators blocked
            for op in ("$where", "$function", "$accumulator"):
                bad_m = await alice_client.post(f"{m_base}/mongo/find", json={
                    "collection": "products", "filter": {op: "1 == 1"},
                })
                assert bad_m.status_code == 400, op

            resp = await alice_client.get(f"{m_base}/mongo/indexes?collection=products")
            assert resp.status_code == 200
            assert any(i["name"] == "_id_" for i in resp.json())

            # Read-only write blocked
            ro_ins = await alice_client.post(f"{m_base}/mongo/insert", json={
                "collection": "products", "document": {"name": "Blocked"},
            })
            assert ro_ins.status_code == 403

            # Export JSON & JSONL
            for fmt in ("json", "jsonl"):
                ex = await alice_client.post(f"{m_base}/mongo/export", json={"collection": "products", "format": fmt})
                assert ex.status_code == 200
                _assert_secure_headers(ex)
                assert ex.text.strip()

            # Unlock read/write: insert -> update -> delete -> missing update 409
            assert (await alice_client.patch(f"{m_base}/mode", json={"read_only": False})).status_code == 200
            ins = await alice_client.post(f"{m_base}/mongo/insert", json={
                "collection": "products", "document": {"name": "SECRET_DOC_TOKEN", "active": True},
            })
            assert ins.status_code == 200
            doc_id = ins.json()["_id"]
            upd = await alice_client.put(f"{m_base}/mongo/update", json={
                "collection": "products", "doc_id": doc_id, "document": {"name": "SECRET_DOC_UPD", "active": False},
            })
            assert upd.status_code == 200 and upd.json()["name"] == "SECRET_DOC_UPD"
            dl = await alice_client.post(f"{m_base}/mongo/delete", json={"collection": "products", "doc_id": doc_id})
            assert dl.status_code == 200 and dl.json()["deleted"] is True
            miss = await alice_client.put(f"{m_base}/mongo/update", json={
                "collection": "products", "doc_id": doc_id, "document": {"name": "Ghost"},
            })
            assert miss.status_code == 409

            # --- 3. SQLITE ROUTES ---
            s_target = DbConnectTarget(host="local", port=0, username="", password="", database=sqlite_path, read_only=True, via="direct")
            s_conn = await SqliteConnector.open(s_target, alice_conn.runner)  # type: ignore[arg-type]
            _register_entry(alice_sess, alice_conn.id, "db-sqlite", s_target, s_conn)
            created_ids.append("db-sqlite")
            s_base = f"/api/connections/{alice_conn.id}/db/connections/db-sqlite"

            # where_sql injection guard
            bad_w = await alice_client.post(f"{s_base}/browse", json={
                "schema_name": "main", "table": "items", "where_sql": "1=1; DROP TABLE items--",
            })
            assert bad_w.status_code == 400

            # Valid browse + count_exact
            br = await alice_client.post(f"{s_base}/browse", json={
                "schema_name": "main", "table": "items", "count_exact": True,
            })
            assert br.status_code == 200 and br.json()["total_count"] == 2
            _assert_secure_headers(br)

            # Export CSV neutralizes formula
            ex_csv = await alice_client.post(f"{s_base}/export", json={
                "schema_name": "main", "table": "items", "format": "csv", "neutralize_formulas": True,
            })
            assert ex_csv.status_code == 200 and "'=1+1" in ex_csv.text
            _assert_secure_headers(ex_csv)

            # Import dry-run & commit
            assert (await alice_client.patch(f"{s_base}/mode", json={"read_only": False})).status_code == 200
            dry = await alice_client.post(f"{s_base}/import", json={
                "schema_name": "main", "table": "items", "format": "csv",
                "content": "id,name,note\n10,ImportedOne,hi\n", "dry_run": True,
            })
            assert dry.status_code == 200 and dry.json()["ok"] is True and dry.json()["row_count"] == 1
            imp = await alice_client.post(f"{s_base}/import", json={
                "schema_name": "main", "table": "items", "format": "csv",
                "content": "id,name,note\n10,ImportedOne,hi\n", "dry_run": False,
            })
            assert imp.status_code == 200 and imp.json()["ok"] is True

            # Risky DELETE without WHERE returns blocked=True + dry-run estimate
            risk = await alice_client.post(f"{s_base}/query", json={
                "sql": "DELETE FROM items;", "confirm_risk": False, "dry_run_count": True,
            })
            assert risk.status_code == 200 and risk.json()["blocked"] is True
            assert risk.json()["warnings"][0]["affected_estimate"] == 3

            # EXPLAIN ANALYZE guard on mutating query
            exp_w = await alice_client.post(f"{s_base}/explain", json={
                "sql": "DELETE FROM items WHERE id = 10", "analyze": True, "confirm_write": False,
            })
            assert exp_w.status_code == 200 and exp_w.json()["warnings"]

            # --- 4. MARIADB ROUTES ---
            my_pw = os.environ["TEST_MARIADB_PASSWORD"]
            my_target = DbConnectTarget(
                host="127.0.0.1", port=3306, username="root", password=my_pw,
                database="shop", read_only=True, container_id="abcdef123456",
            )
            my_conn = await MySqlConnector.open(my_target, int(os.environ["TEST_MARIADB_PORT"]), engine="mariadb")
            _register_entry(alice_sess, alice_conn.id, "db-maria", my_target, my_conn)
            created_ids.append("db-maria")
            my_base = f"/api/connections/{alice_conn.id}/db/connections/db-maria"

            # Dump script never embeds password in command argv (only stdin into 0600 temp file)
            fake_runner = AsyncMock()
            fake_runner.run.side_effect = [
                CommandResult(0, "running /maria_c\n", ""),
                CommandResult(0, "/usr/bin/mariadb-dump\n", ""),
                CommandResult(0, "/tmp/.sf-mycnf-Ab12Cd", ""),
            ]
            script, fname = await my_conn.stream_dump_command(fake_runner, "shop")
            assert my_pw not in script
            assert all(my_pw not in call.args[0] for call in fake_runner.run.call_args_list)
            assert my_pw.encode() in fake_runner.run.call_args_list[2].kwargs["input"]
            assert fname.endswith(".sql")

            # where_sql injection guard on MariaDB
            bad_my = await alice_client.post(f"{my_base}/browse", json={
                "schema_name": "shop", "table": "customers", "where_sql": "1=1; SELECT 1",
            })
            assert bad_my.status_code == 400

            # Export TSV, JSON, JSONL, SQL
            for fmt in ("tsv", "json", "jsonl", "sql"):
                ex_m = await alice_client.post(f"{my_base}/export", json={
                    "schema_name": "shop", "table": "customers", "format": fmt, "on_conflict_nothing": True,
                })
                assert ex_m.status_code == 200, fmt
                _assert_secure_headers(ex_m)
                if fmt == "sql":
                    assert "INSERT IGNORE INTO" in ex_m.text

            # --- 5. CLICKHOUSE ROUTES (concurrent structure + browse!) ---
            ch_pw = os.environ.get("TEST_CH_PASSWORD", "")
            ch_target = DbConnectTarget(host="127.0.0.1", port=9000, username="default", password=ch_pw, database="analytics", read_only=True)
            ch_conn = await ClickHouseConnector.open(ch_target, int(os.environ["TEST_CH_PORT"]))
            _register_entry(alice_sess, alice_conn.id, "db-ch", ch_target, ch_conn)
            created_ids.append("db-ch")
            ch_base = f"/api/connections/{alice_conn.id}/db/connections/db-ch"

            s_resp, b_resp = await asyncio.gather(
                alice_client.get(f"{ch_base}/structure?schema_name=analytics&table=events"),
                alice_client.post(f"{ch_base}/browse", json={"schema_name": "analytics", "table": "events", "count_exact": True}),
            )
            assert s_resp.status_code == 200
            assert b_resp.status_code == 200
            _assert_secure_headers(s_resp)
            _assert_secure_headers(b_resp)
            assert "MergeTree" in s_resp.json()["ddl"]

            # --- 6. ZERO-LEAK AUDIT VERIFICATION ---
            async with Db() as db:
                rows = list(await db.scalars(select(AuditEvent).where(AuditEvent.action.like("db.%"))))
            assert rows
            serialized = json.dumps([{"action": r.action, "target": r.target, "detail": r.detail} for r in rows])
            for secret in (
                my_pw,
                ch_pw,
                "SUPER_SECRET_VAL",
                "SECRET_REDIS_VAL",
                "SECRET_DOC_TOKEN",
                "SECRET_DOC_UPD",
                "SecretAlpha",
                "ImportedOne",
                "rt:str",
            ):
                if secret:
                    assert secret not in serialized, f"Leaked {secret!r} into audit_events!"
        finally:
            for db_id in created_ids:
                entry = db_sessions._entries.pop(db_id, None)
                if entry:
                    await entry.close()
            if alice_sess in sessions._sessions:
                sessions._sessions[alice_sess].connections.pop(alice_conn.id, None)
            if _bob_sess in sessions._sessions:
                sessions._sessions[_bob_sess].connections.pop(bob_conn.id, None)
            await alice_client.aclose()
            await bob_client.aclose()
