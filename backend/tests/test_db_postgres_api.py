"""End-to-end Postgres connector + security + isolation tests against real Postgres."""

import json
import secrets
from datetime import UTC, datetime

import asyncpg
import httpx
import pytest
from conftest import SERVER
from sqlalchemy import select

from app.db import Db
from app.errors import AppError
from app.main import app
from app.models import AuditEvent, UserAccount
from app.schemas import (
    DbBrowseRequest,
    DbEditDelete,
    DbEditInsert,
    DbEditsRequest,
    DbEditUpdate,
    DbExportRequest,
    DbFilter,
    DbImportRequest,
    ErrorCode,
)
from app.services import admin_auth, user_auth
from app.services.db_connectors.base import DbConnectTarget
from app.services.db_connectors.postgres import PostgresConnector
from app.services.db_sessions import DbEntry, db_sessions
from app.ssh.session_manager import InstanceConnection, sessions


@pytest.fixture
async def pg_db():
    db_name = f"sf_db_test_{secrets.token_hex(4)}"
    admin_conn = await asyncpg.connect(database="serverferry", **SERVER)
    try:
        await admin_conn.execute(f'CREATE DATABASE "{db_name}"')
    finally:
        await admin_conn.close()

    conn = await asyncpg.connect(database=db_name, **SERVER)
    try:
        await conn.execute("""
            CREATE TABLE customers (
              id serial PRIMARY KEY,
              name text NOT NULL,
              email text NOT NULL UNIQUE,
              meta jsonb,
              note text
            );
            CREATE TABLE invoices (
              id serial PRIMARY KEY,
              customer_id integer NOT NULL REFERENCES customers(id),
              amount numeric(10, 2) NOT NULL,
              big_id bigint NOT NULL DEFAULT 9007199254740993
            );
            CREATE TABLE no_pk (
              label text,
              val integer
            );
            CREATE TABLE composite_items (
              tenant text NOT NULL,
              item_id integer NOT NULL,
              title text NOT NULL,
              PRIMARY KEY (tenant, item_id)
            );
            CREATE TABLE "order" (
              "MixedCase" serial PRIMARY KEY,
              payload bytea
            );
            INSERT INTO customers (name, email, meta, note) VALUES
              ('Asha O''Brien', 'asha@example.test', '{"tier":"pro"}', NULL),
              ('Zoë', 'zoe@example.test', '{"tier":"free"}', '');
            INSERT INTO invoices (customer_id, amount) VALUES (1, 19.99), (2, 49.50);
            INSERT INTO no_pk (label, val) VALUES ('x', 1);
            INSERT INTO composite_items (tenant, item_id, title) VALUES ('a', 1, 'First'), ('b', 1, 'Second');
            INSERT INTO "order" (payload) VALUES (decode('deadbeef', 'hex'));
        """)
    finally:
        await conn.close()

    target = DbConnectTarget(
        host=SERVER["host"],
        port=SERVER["port"],
        username=SERVER["user"],
        password=SERVER["password"],
        database=db_name,
        read_only=True,
    )
    connector = await PostgresConnector.open(target, SERVER["port"])
    try:
        yield connector, db_name
    finally:
        await connector.close()
        admin_conn = await asyncpg.connect(database="serverferry", **SERVER)
        try:
            await admin_conn.execute(f'DROP DATABASE IF EXISTS "{db_name}" WITH (FORCE)')
        finally:
            await admin_conn.close()


async def test_postgres_introspection_ddl_er_and_edge_types(pg_db):
    connector, _ = pg_db
    objects = await connector.list_objects()
    names = {o.name for o in objects.objects}
    assert {"customers", "invoices", "no_pk", "composite_items", "order"} <= names

    struct = await connector.describe_table("public", "invoices")
    assert struct.primary_key == ["id"]
    assert struct.foreign_keys[0].ref_table == "customers"
    assert "CREATE TABLE" in struct.ddl

    er = await connector.er_graph("public")
    assert er.mermaid.startswith("erDiagram")
    assert any(e.from_table == "invoices" and e.to_table == "customers" for e in er.edges)

    inv = await connector.browse_rows(DbBrowseRequest(schema_name="public", table="invoices", count_exact=True))
    assert inv.total_count == 2
    big_idx = [c.name for c in inv.columns].index("big_id")
    assert inv.rows[0][big_idx] == "9007199254740993"

    cust = await connector.browse_rows(DbBrowseRequest(
        schema_name="public", table="customers",
        filters=[DbFilter(column="note", op="is_null")],
    ))
    assert cust.row_count == 1
    assert cust.rows[0][1] == "Asha O'Brien"

    reserved = await connector.browse_rows(DbBrowseRequest(schema_name="public", table="order"))
    assert reserved.rows[0][1] == "\\xdeadbeef"


async def test_read_only_enforced_at_postgres_level(pg_db):
    connector, _ = pg_db
    with pytest.raises(Exception) as exc:
        await connector.run_statement("INSERT INTO customers (name, email) VALUES ('X', 'x@example.test')")
    assert getattr(getattr(exc.value, "info", None), "code", None) is ErrorCode.db_read_only

    with pytest.raises(Exception) as exc2:
        await connector.explain("DELETE FROM customers WHERE id = 1", analyze=True)
    assert getattr(getattr(exc2.value, "info", None), "code", None) is ErrorCode.db_read_only

    plan = await connector.explain("SELECT * FROM invoices WHERE customer_id = 1", analyze=False)
    assert plan.plan is not None


async def test_atomic_edits_composite_pk_no_pk_and_conflict_detection(pg_db):
    connector, db_name = pg_db
    await connector.set_read_only(False)

    # No PK table must refuse UPDATE/DELETE
    with pytest.raises(Exception) as exc:
        await connector.preview_edits(DbEditsRequest(
            schema_name="public", table="no_pk",
            ops=[DbEditDelete(pk={}, original={"label": "x", "val": 1})],
        ))
    assert getattr(getattr(exc.value, "info", None), "code", None) is ErrorCode.invalid_request

    # Composite PK updates exactly one row
    comp_res = await connector.commit_edits(DbEditsRequest(
        schema_name="public", table="composite_items",
        ops=[DbEditUpdate(
            pk={"tenant": "b", "item_id": 1},
            original={"tenant": "b", "item_id": 1, "title": "Second"},
            changes={"title": "Second Updated"},
        )],
    ))
    assert comp_res.committed is True and comp_res.affected == 1

    # Conflict detection: stale original value must abort with db_conflict
    with pytest.raises(Exception) as conflict:
        await connector.commit_edits(DbEditsRequest(
            schema_name="public", table="composite_items",
            ops=[DbEditUpdate(
                pk={"tenant": "b", "item_id": 1},
                original={"tenant": "b", "item_id": 1, "title": "Second"},  # stale!
                changes={"title": "Overwrite Attempt"},
            )],
        ))
    assert getattr(getattr(conflict.value, "info", None), "code", None) is ErrorCode.db_conflict

    # Atomic rollback: constraint failure on op #2 must roll back op #1
    with pytest.raises(AppError):
        await connector.commit_edits(DbEditsRequest(
            schema_name="public", table="customers",
            ops=[
                DbEditInsert(values={"name": "Should Rollback", "email": "rb@example.test"}),
                DbEditInsert(values={"name": "Duplicate", "email": "zoe@example.test"}),  # unique violation
            ],
        ))
    check = await asyncpg.connect(database=db_name, **SERVER)
    try:
        assert await check.fetchval("SELECT COUNT(*) FROM customers WHERE email = 'rb@example.test'") == 0
    finally:
        await check.close()


async def test_export_import_and_cross_user_isolation(pg_db, database, fresh_state, monkeypatch):
    connector, _ = pg_db
    await connector.set_read_only(False)

    # CSV import dry-run + commit
    dry = await connector.import_rows(DbImportRequest(
        schema_name="public", table="customers", format="csv",
        content="name,email,note\nImported User,imp@example.test,\n",
        dry_run=True, empty_as_null=True,
    ))
    assert dry.ok is True and dry.dry_run is True and dry.row_count == 1
    committed = await connector.import_rows(DbImportRequest(
        schema_name="public", table="customers", format="csv",
        content="name,email,note\nImported User,imp@example.test,\n",
        dry_run=False, empty_as_null=True,
    ))
    assert committed.ok is True and committed.row_count == 1

    # Streamed SQL export
    chunks = [chunk async for chunk in connector.stream_export(DbExportRequest(
        schema_name="public", table="customers", format="sql", on_conflict_nothing=True, batch_size=2,
    ))]
    sql_dump = b"".join(chunks).decode()
    assert "INSERT INTO" in sql_dump and "ON CONFLICT DO NOTHING" in sql_dump

    # Cross-user HTTP isolation & audit hygiene
    monkeypatch.setattr(admin_auth, "SCRYPT_N", 2**10)
    monkeypatch.setattr(admin_auth, "NOBODY", admin_auth.hash_password("nobody"))
    async with Db() as db, db.begin():
        for uid in ("alice", "bob"):
            db.add(UserAccount(
                user_id=uid, display_name=uid.title(),
                password_hash=admin_auth.hash_password("valid-pass-12345"),
                must_change_password=False, enabled=True,
            ))
    transport = httpx.ASGITransport(app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://localhost",
                                 headers={"Origin": "http://localhost"}) as alice, \
            httpx.AsyncClient(transport=transport, base_url="http://localhost",
                              headers={"Origin": "http://localhost"}) as bob:
        assert (await alice.post("/api/auth/login", json={"user_id": "alice", "password": "valid-pass-12345"})).status_code == 200
        assert (await bob.post("/api/auth/login", json={"user_id": "bob", "password": "valid-pass-12345"})).status_code == 200

        alice_sid = user_auth.users._key(alice.cookies["serverferry_session"])
        bob_sid = user_auth.users._key(bob.cookies["serverferry_session"])

        from app.schemas import ConnectRequest
        fake_conn_a = InstanceConnection(alice_sid, "127.0.0.1", ConnectRequest(host="127.0.0.1", username="deploy", password=""))
        fake_conn_b = InstanceConnection(bob_sid, "127.0.0.1", ConnectRequest(host="127.0.0.1", username="deploy", password=""))
        sessions._sessions.setdefault(alice_sid, sessions._sessions.get(alice_sid) or type("_S", (), {
            "connections": {}, "sockets": 0, "unwatched_since": 0, "active_at": datetime.now(UTC),
            "recorded_at": datetime.now(UTC), "announced": None,
        })()).connections[fake_conn_a.id] = fake_conn_a
        sessions._sessions.setdefault(bob_sid, sessions._sessions.get(bob_sid) or type("_S", (), {
            "connections": {}, "sockets": 0, "unwatched_since": 0, "active_at": datetime.now(UTC),
            "recorded_at": datetime.now(UTC), "announced": None,
        })()).connections[fake_conn_b.id] = fake_conn_b

        db_entry = DbEntry(
            id="db-secret-id", session_id=alice_sid, connection_id=fake_conn_a.id,
            target=connector._target, label="test", connector=connector, listener=None,
            connected_at=datetime.now(UTC),
        )
        db_sessions._entries[db_entry.id] = db_entry
        try:
            # Alice sees her DB; Bob gets 404
            ok_res = await alice.get(f"/api/connections/{fake_conn_a.id}/db/connections/db-secret-id/objects")
            assert ok_res.status_code == 200
            assert "no-store" in ok_res.headers.get("cache-control", "")

            denied = await bob.get(f"/api/connections/{fake_conn_b.id}/db/connections/db-secret-id/objects")
            assert denied.status_code == 404

            # Risky query blocked with dry-run count estimate
            risk = await alice.post(
                f"/api/connections/{fake_conn_a.id}/db/connections/db-secret-id/query",
                json={"sql": "DELETE FROM customers", "dry_run_count": True},
            )
            assert risk.status_code == 200
            body = risk.json()
            assert body["blocked"] is True
            assert body["warnings"][0]["affected_estimate"] == 3

            # Audit log contains zero secrets or row values
            async with Db() as db:
                rows = list(await db.scalars(select(AuditEvent)))
            serialized = json.dumps([{"action": r.action, "detail": r.detail, "target": r.target} for r in rows])
            for secret in (SERVER["password"], "imp@example.test", "Asha O'Brien"):
                assert secret not in serialized
        finally:
            db_sessions._entries.pop(db_entry.id, None)
