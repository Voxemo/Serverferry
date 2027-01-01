"""Comprehensive real-DB & security tests for all DataGrip Pro features.

Covers:
- Deep introspection (tables, views, materialized views, sequences, functions, triggers)
- Routine / trigger / sequence DDL viewer
- Batch schema columns for column-aware SQL autocomplete
- Dialect SQL formatting (sqlglot) + syntax error handling
- Table Designer & safe maintenance actions (dry-run preview, read-only block, DDL injection guards,
  add/rename/drop column, add/drop index, refresh MV, reset sequence, truncate)
- Bounded Search Across Database + zero-leak audit check (never audits the search needle!)
- Cross-schema Diff (added/removed/changed tables, columns, indexes, FKs)
- HTML (XSS-escaped) & Pretty ASCII export extractors
- Cache-Control: no-store, X-Content-Type-Options: nosniff, and cross-user 404 isolation
"""

import json
import secrets
from datetime import UTC, datetime

import asyncpg
import httpx
import pytest
from conftest import SERVER
from httpx import ASGITransport
from sqlalchemy import select

from app.db import Db
from app.errors import AppError
from app.main import app
from app.models import AuditEvent, UserAccount
from app.schemas import ConnectionState, ConnectRequest
from app.services import admin_auth, user_auth
from app.services.db_connectors.base import DbConnectTarget
from app.services.db_connectors.postgres import PostgresConnector
from app.services.db_sessions import DbEntry, db_sessions
from app.services.db_sql import (
    format_ascii_table,
    format_html_table,
    format_sql_pretty,
    validate_ddl_type,
    validate_default_expr,
)
from app.ssh.session_manager import InstanceConnection, sessions

pytestmark = pytest.mark.asyncio


def test_sql_format_extractors_and_ddl_validators() -> None:
    pretty = format_sql_pretty("select a,b from users where a=1 and b='x'", "postgres")
    assert "SELECT" in pretty and "\n" in pretty and pretty.endswith(";")

    html_out = format_html_table(["name", "note"], [["<script>alert(1)</script>", None]])
    assert "<script>" not in html_out
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html_out
    assert "<em>NULL</em>" in html_out

    ascii_out = format_ascii_table(["id", "name"], [[1, "Asha"], [2, "Zoë"]])
    assert "+----+------+" in ascii_out
    assert "| 1  | Asha |" in ascii_out

    assert validate_ddl_type("varchar(120)") == "varchar(120)"
    assert validate_ddl_type("numeric(10, 2)") == "numeric(10, 2)"
    with pytest.raises(AppError):
        validate_ddl_type("text; DROP TABLE users")
    with pytest.raises(AppError):
        validate_default_expr("'ok'; -- evil")


async def test_postgres_datagrip_full_suite(database: None, fresh_state: None, monkeypatch: pytest.MonkeyPatch) -> None:
    db_name = f"sf_dg_{secrets.token_hex(4)}"
    admin_conn = await asyncpg.connect(database="serverferry", **SERVER)
    await admin_conn.execute(f'CREATE DATABASE "{db_name}"')
    await admin_conn.close()

    conn = await asyncpg.connect(database=db_name, **SERVER)
    try:
        await conn.execute("""
            CREATE TABLE users (
                id serial PRIMARY KEY,
                name text NOT NULL,
                email text UNIQUE,
                note text
            );
            CREATE TABLE orders (
                id serial PRIMARY KEY,
                user_id integer REFERENCES users(id),
                total numeric(10,2) NOT NULL
            );
            CREATE INDEX idx_orders_user ON orders(user_id);
            CREATE MATERIALIZED VIEW user_totals AS
                SELECT u.id, u.name, COALESCE(SUM(o.total), 0) AS total
                FROM users u LEFT JOIN orders o ON o.user_id = u.id GROUP BY u.id, u.name;
            CREATE OR REPLACE FUNCTION greet_user(p_name text) RETURNS text LANGUAGE sql AS $$
                SELECT 'Hello ' || p_name;
            $$;
            CREATE OR REPLACE FUNCTION touch_note() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN
                IF NEW.note IS NULL THEN NEW.note := 'touched'; END IF;
                RETURN NEW;
            END;
            $$;
            CREATE TRIGGER trg_users_touch BEFORE INSERT ON users
                FOR EACH ROW EXECUTE FUNCTION touch_note();
            INSERT INTO users (name, email, note) VALUES
                ('Asha', 'asha@example.test', 'NEEDLE_SECRET_42'),
                ('Leo', 'leo@example.test', '<img src=x onerror=alert(1)>');
            INSERT INTO orders (user_id, total) VALUES (1, 50.00);
            REFRESH MATERIALIZED VIEW user_totals;

            CREATE SCHEMA staging;
            CREATE TABLE staging.users (
                id integer PRIMARY KEY,
                name varchar(80) NOT NULL,
                extra_col boolean DEFAULT false
            );
            CREATE TABLE staging.only_staging (id integer PRIMARY KEY);
        """)
    finally:
        await conn.close()

    target = DbConnectTarget(
        host=SERVER["host"], port=SERVER["port"], username=SERVER["user"],
        password=SERVER["password"], database=db_name, read_only=True,
    )
    pg = await PostgresConnector.open(target, SERVER["port"])
    pg._target = target

    monkeypatch.setattr(admin_auth, "SCRYPT_N", 2**10)
    monkeypatch.setattr(admin_auth, "NOBODY", admin_auth.hash_password("nobody"))
    async with Db() as db, db.begin():
        for uid in ("dg_alice", "dg_bob"):
            db.add(UserAccount(
                user_id=uid, display_name=uid,
                password_hash=admin_auth.hash_password("DgTestPass123!"),
                must_change_password=False, enabled=True,
            ))

    transport = ASGITransport(app=app, raise_app_exceptions=False)
    async with (
        httpx.AsyncClient(transport=transport, base_url="http://localhost", headers={"Origin": "http://localhost"}) as alice,
        httpx.AsyncClient(transport=transport, base_url="http://localhost", headers={"Origin": "http://localhost"}) as bob,
    ):
        assert (await alice.post("/api/auth/login", json={"user_id": "dg_alice", "password": "DgTestPass123!"})).status_code == 200
        assert (await bob.post("/api/auth/login", json={"user_id": "dg_bob", "password": "DgTestPass123!"})).status_code == 200

        a_sid = user_auth.users._key(alice.cookies["serverferry_session"])
        b_sid = user_auth.users._key(bob.cookies["serverferry_session"])
        a_conn = InstanceConnection(a_sid, "127.0.0.1", ConnectRequest(host="127.0.0.1", username="ops", password=""))
        a_conn.state = ConnectionState.ready
        b_conn = InstanceConnection(b_sid, "127.0.0.1", ConnectRequest(host="127.0.0.1", username="ops", password=""))
        b_conn.state = ConnectionState.ready
        for sid, c in ((a_sid, a_conn), (b_sid, b_conn)):
            sessions._sessions.setdefault(
                sid,
                sessions._sessions.get(sid) or type("_S", (), {
                    "connections": {}, "sockets": 0, "unwatched_since": 0,
                    "active_at": datetime.now(UTC), "recorded_at": datetime.now(UTC), "announced": None,
                })(),
            ).connections[c.id] = c

        db_entry = DbEntry(
            id="dg-pg", session_id=a_sid, connection_id=a_conn.id,
            target=target, label="dg-pg", connector=pg, listener=None, connected_at=datetime.now(UTC),
        )
        db_sessions._entries["dg-pg"] = db_entry
        base = f"/api/connections/{a_conn.id}/db/connections/dg-pg"
        try:
            # 1. Cross-user 404 isolation on new DataGrip routes
            assert (await bob.get(f"/api/connections/{b_conn.id}/db/connections/dg-pg/schema-columns?schema_name=public")).status_code == 404
            assert (await bob.post(f"/api/connections/{b_conn.id}/db/connections/dg-pg/format", json={"sql": "select 1"})).status_code == 404

            # 2. Deep introspection: tables, views, MV, sequences, functions, triggers
            objs_r = await alice.get(f"{base}/objects")
            assert objs_r.status_code == 200 and "no-store" in objs_r.headers["cache-control"]
            objs = objs_r.json()
            assert "public" in objs["schemas"] and "staging" in objs["schemas"]
            by_kind = {}
            for o in objs["objects"]:
                if o["schema_name"] == "public":
                    by_kind.setdefault(o["kind"], set()).add(o["name"])
            assert "users" in by_kind["table"]
            assert "user_totals" in by_kind["materialized_view"]
            assert "users_id_seq" in by_kind["sequence"]
            assert "greet_user" in by_kind["function"]
            assert "trg_users_touch" in by_kind["trigger"]

            # 3. Routine / trigger / sequence source DDL
            fn_r = await alice.get(f"{base}/routine?schema_name=public&name=greet_user&kind=function&signature=p_name%20text")
            assert fn_r.status_code == 200 and "Hello" in fn_r.json()["ddl"]
            assert fn_r.headers["x-content-type-options"] == "nosniff"
            tr_r = await alice.get(f"{base}/routine?schema_name=public&name=trg_users_touch&kind=trigger")
            assert tr_r.status_code == 200 and "CREATE TRIGGER" in tr_r.json()["ddl"]
            sq_r = await alice.get(f"{base}/routine?schema_name=public&name=users_id_seq&kind=sequence")
            assert sq_r.status_code == 200 and "CREATE SEQUENCE" in sq_r.json()["ddl"]

            # 4. Batch schema columns for column-aware autocomplete
            cols_r = await alice.get(f"{base}/schema-columns?schema_name=public")
            assert cols_r.status_code == 200
            assert "email" in [c["name"] for c in cols_r.json()["columns"]["users"]]

            # 5. Format SQL endpoint
            fmt_r = await alice.post(f"{base}/format", json={"sql": "select id,name from users where id=1"})
            assert fmt_r.status_code == 200 and "SELECT" in fmt_r.json()["sql"]
            bad_fmt = await alice.post(f"{base}/format", json={"sql": "SELECT FROM WHERE (("})
            assert bad_fmt.status_code == 400

            # 6. HTML (XSS escaped) & ASCII export extractors
            html_ex = await alice.post(f"{base}/export", json={"schema_name": "public", "table": "users", "format": "html"})
            assert html_ex.status_code == 200
            assert "<img src=x" not in html_ex.text
            assert "&lt;img src=x" in html_ex.text
            ascii_ex = await alice.post(f"{base}/export", json={"schema_name": "public", "table": "users", "format": "ascii"})
            assert ascii_ex.status_code == 200 and "+---" in ascii_ex.text and "Asha" in ascii_ex.text

            # 7. Search text across database (case-insensitive)
            sr = await alice.post(f"{base}/search-data", json={"schema_name": "public", "query": "needle_secret_42"})
            assert sr.status_code == 200
            assert sr.json()["hits"][0]["table"] == "users"
            assert sr.json()["hits"][0]["column"] == "note"

            # 8. Schema diff: identical self-diff vs public->staging
            same = await alice.post(f"{base}/schema-diff", json={"source_schema": "public", "target_schema": "public"})
            assert same.status_code == 200 and same.json()["identical"] is True
            diff = await alice.post(f"{base}/schema-diff", json={"source_schema": "public", "target_schema": "staging"})
            assert diff.status_code == 200 and diff.json()["identical"] is False
            by_tbl = {t["table"]: t for t in diff.json()["tables"]}
            assert by_tbl["orders"]["status"] == "removed"
            assert by_tbl["only_staging"]["status"] == "added"
            assert by_tbl["users"]["status"] == "changed"
            col_status = {c["name"]: c["status"] for c in by_tbl["users"]["columns"]}
            assert col_status["extra_col"] == "added"
            assert col_status["email"] == "removed"
            assert col_status["name"] == "changed"

            # 9. Table Designer & safe maintenance actions
            # Preview works in RO mode; execute is strictly blocked (403)!
            prev = await alice.post(f"{base}/table-action", json={
                "action": "add_column", "schema_name": "public", "name": "users",
                "column_name": "phone", "data_type": "text", "dry_run": True,
            })
            assert prev.status_code == 200 and "ALTER TABLE" in prev.json()["statements"][0]
            blk = await alice.post(f"{base}/table-action", json={
                "action": "add_column", "schema_name": "public", "name": "users",
                "column_name": "phone", "data_type": "text", "dry_run": False,
            })
            assert blk.status_code == 403

            # Injection attempt rejected (400)
            inj = await alice.post(f"{base}/table-action", json={
                "action": "add_column", "schema_name": "public", "name": "users",
                "column_name": "x", "data_type": "text; DROP TABLE orders", "dry_run": True,
            })
            assert inj.status_code == 400

            # Unlock R/W and exercise full DDL + maintenance lifecycle!
            assert (await alice.patch(f"{base}/mode", json={"read_only": False})).status_code == 200
            for body in [
                {"action": "add_column", "schema_name": "public", "name": "users", "column_name": "phone", "data_type": "varchar(40)", "dry_run": False},
                {"action": "rename_column", "schema_name": "public", "name": "users", "column_name": "phone", "new_name": "mobile", "dry_run": False},
                {"action": "add_index", "schema_name": "public", "name": "users", "index_name": "idx_users_mobile", "index_columns": ["mobile"], "dry_run": False},
                {"action": "drop_index", "schema_name": "public", "name": "users", "index_name": "idx_users_mobile", "dry_run": False},
                {"action": "drop_column", "schema_name": "public", "name": "users", "column_name": "mobile", "dry_run": False},
                {"action": "refresh_mv", "schema_name": "public", "name": "user_totals", "dry_run": False},
                {"action": "vacuum_analyze", "schema_name": "public", "name": "users", "dry_run": False},
                {"action": "reset_sequence", "schema_name": "public", "name": "users_id_seq", "sequence_value": 100, "dry_run": False},
                {"action": "truncate", "schema_name": "public", "name": "orders", "dry_run": False},
            ]:
                ar = await alice.post(f"{base}/table-action", json=body)
                assert ar.status_code == 200 and ar.json()["executed"] is True, body["action"]

            # 10. Zero-leak audit verification (search needle & password never logged!)
            async with Db() as db:
                events = list(await db.scalars(select(AuditEvent).where(AuditEvent.action.like("db.%"))))
            serialized = json.dumps([{"action": e.action, "target": e.target, "detail": e.detail} for e in events])
            assert "needle_secret_42" not in serialized.lower()
            assert "NEEDLE_SECRET_42" not in serialized
            assert SERVER["password"] not in serialized
        finally:
            db_sessions._entries.pop("dg-pg", None)
            await pg.close()
            cleanup = await asyncpg.connect(database="serverferry", **SERVER)
            try:
                await cleanup.execute(f'DROP DATABASE IF EXISTS "{db_name}" WITH (FORCE)')
            finally:
                await cleanup.close()
