"""Real-container integration & security tests for MariaDB, SQLite, ClickHouse, Redis, and MongoDB.

Tests skip gracefully when the matching `TEST_*` environment variables are absent (normal `pytest` runs).
When run via the multi-DB Docker harness, every engine is exercised end-to-end against its real server.
"""

import json
import os
import sqlite3
import tempfile
from pathlib import Path

import pytest

from app.errors import AppError
from app.schemas import (
    DbBrowseRequest,
    DbEditDelete,
    DbEditInsert,
    DbEditsRequest,
    DbEditUpdate,
    DbExportRequest,
    DbFilter,
    DbSort,
    ErrorCode,
    MongoFindRequest,
    RedisSetKeyRequest,
)
from app.services.db_connectors.base import DbConnectTarget
from app.services.db_connectors.clickhouse import ClickHouseConnector
from app.services.db_connectors.mongodb import MongoConnector
from app.services.db_connectors.mysql import MySqlConnector
from app.services.db_connectors.redis_conn import RedisConnector
from app.services.db_connectors.sqlite import SqliteConnector
from app.ssh.root_runner import CommandResult

pytestmark = pytest.mark.asyncio


class _LocalRootRunner:
    """Runs commands locally via /bin/sh for testing SqliteConnector against a real temp SQLite file."""

    async def run(
        self,
        command: str,
        *,
        timeout: int = 30,
        input: bytes | str | None = None,
    ) -> CommandResult:
        import asyncio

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


def _env_host_port(var: str) -> tuple[str, int] | None:
    raw = os.environ.get(var)
    if not raw:
        return None
    host, _, port_s = raw.rpartition(":")
    return host, int(port_s)


async def test_mariadb_full_flow_and_security() -> None:
    port_s = os.environ.get("TEST_MARIADB_PORT")
    if not port_s:
        pytest.skip("TEST_MARIADB_PORT not set")
    local_port = int(port_s)
    pw = os.environ["TEST_MARIADB_PASSWORD"]
    target_ro = DbConnectTarget(
        host="127.0.0.1", port=3306, username="root", password=pw, database="shop", read_only=True,
    )
    conn = await MySqlConnector.open(target_ro, local_port, engine="mariadb")
    try:
        assert conn.server_version
        objs = await conn.list_objects()
        names = {o.name for o in objs.objects}
        assert {"customers", "orders"} <= names

        struct = await conn.describe_table("shop", "orders")
        assert struct.primary_key == ["id"]
        assert any(fk.ref_table == "customers" for fk in struct.foreign_keys)
        assert "CREATE TABLE" in struct.ddl

        er = await conn.er_graph("shop")
        assert any(e.from_table == "orders" and e.to_table == "customers" for e in er.edges)

        # Browse with filter + sort
        res = await conn.browse_rows(DbBrowseRequest(
            schema_name="shop",
            table="customers",
            filters=[DbFilter(column="name", op="like", value="%Zo%")],
            sorts=[DbSort(column="id", direction="asc")],
            count_exact=True,
        ))
        assert res.row_count == 1
        assert res.total_count == 1

        # Read-only enforcement at engine level
        with pytest.raises(AppError) as exc:
            await conn.run_statement("DELETE FROM customers WHERE id = 1")
        assert exc.value.info.code == ErrorCode.db_read_only

        # Export CSV neutralizes formula cells and SQL uses INSERT IGNORE
        csv_chunks = [c async for c in conn.stream_export(DbExportRequest(
            schema_name="shop", table="customers", format="csv", neutralize_formulas=True,
        ))]
        csv_text = b"".join(csv_chunks).decode("utf-8")
        assert "'=SUM(1,2)" in csv_text

        sql_chunks = [c async for c in conn.stream_export(DbExportRequest(
            schema_name="shop", table="customers", format="sql", on_conflict_nothing=True,
        ))]
        sql_text = b"".join(sql_chunks).decode("utf-8")
        assert "INSERT IGNORE INTO" in sql_text

        # Unlock read/write, test insert + update + conflict detection + delete
        await conn.set_read_only(False)
        ins_req = DbEditsRequest(
            schema_name="shop",
            table="customers",
            ops=[DbEditInsert(values={"name": "Mira", "email": "mira@example.com"})],
        )
        preview = await conn.preview_edits(ins_req)
        assert preview.count == 1
        committed = await conn.commit_edits(ins_req)
        assert committed.affected == 1

        mira = await conn.browse_rows(DbBrowseRequest(
            schema_name="shop", table="customers", filters=[DbFilter(column="name", op="=", value="Mira")],
        ))
        mira_id = mira.rows[0][0]

        # Stale original value must trigger optimistic-concurrency conflict & rollback!
        with pytest.raises(AppError) as conflict_exc:
            await conn.commit_edits(DbEditsRequest(
                schema_name="shop",
                table="customers",
                ops=[DbEditUpdate(
                    pk={"id": mira_id},
                    original={"name": "WRONG_STALE_NAME"},
                    changes={"name": "ShouldFail"},
                )],
            ))
        assert conflict_exc.value.info.code == ErrorCode.db_conflict

        # Clean up inserted row
        del_res = await conn.commit_edits(DbEditsRequest(
            schema_name="shop",
            table="customers",
            ops=[DbEditDelete(pk={"id": mira_id}, original={"name": "Mira"})],
        ))
        assert del_res.affected == 1

        # EXPLAIN + Activity
        exp = await conn.explain("SELECT * FROM customers WHERE id = 1")
        assert exp.raw
        activity = await conn.active_queries()
        assert isinstance(activity, list)
    finally:
        await conn.close()


async def test_sqlite_full_flow_and_security() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        db_file = Path(tmp) / "test.db"
        raw = sqlite3.connect(db_file)
        raw.execute("PRAGMA foreign_keys = ON")
        raw.execute("CREATE TABLE customers (id INTEGER PRIMARY KEY, name TEXT NOT NULL, note TEXT)")
        raw.execute(
            "CREATE TABLE orders (id INTEGER PRIMARY KEY, customer_id INTEGER NOT NULL, "
            "amount REAL, FOREIGN KEY (customer_id) REFERENCES customers(id))"
        )
        raw.execute("INSERT INTO customers (id, name, note) VALUES (1, 'Asha', '=1+1'), (2, 'Zoë', 'O''Brien')")
        raw.execute("INSERT INTO orders (id, customer_id, amount) VALUES (10, 1, 42.5)")
        raw.commit()
        raw.close()

        runner = _LocalRootRunner()
        target = DbConnectTarget(host="local", port=0, username="", password="", database=str(db_file), read_only=True)
        conn = await SqliteConnector.open(target, runner)  # type: ignore[arg-type]
        try:
            objs = await conn.list_objects()
            assert {"customers", "orders"} <= {o.name for o in objs.objects}

            struct = await conn.describe_table("main", "orders")
            assert struct.primary_key == ["id"]
            assert any(fk.ref_table == "customers" for fk in struct.foreign_keys)

            # mode=ro enforces read-only inside SQLite itself!
            with pytest.raises(AppError) as ro_exc:
                await conn.run_statement("DELETE FROM customers WHERE id = 1")
            assert ro_exc.value.info.code == ErrorCode.db_read_only

            # Browse + filter
            res = await conn.browse_rows(DbBrowseRequest(
                schema_name="main",
                table="customers",
                filters=[DbFilter(column="name", op="=", value="Zoë")],
                count_exact=True,
            ))
            assert res.row_count == 1
            assert res.total_count == 1

            # Formula neutralisation in CSV export
            csv_data = b"".join([c async for c in conn.stream_export(DbExportRequest(
                schema_name="main", table="customers", format="csv", neutralize_formulas=True,
            ))]).decode("utf-8")
            assert "'=1+1" in csv_data

            # Read/write edit + conflict + rollback
            await conn.set_read_only(False)
            ins = await conn.commit_edits(DbEditsRequest(
                schema_name="main", table="customers", ops=[DbEditInsert(values={"id": 3, "name": "Dev", "note": None})],
            ))
            assert ins.affected == 1

            with pytest.raises(AppError) as conflict_exc:
                await conn.commit_edits(DbEditsRequest(
                    schema_name="main",
                    table="customers",
                    ops=[DbEditUpdate(pk={"id": 3}, original={"name": "STALE"}, changes={"name": "Nope"})],
                ))
            assert conflict_exc.value.info.code == ErrorCode.db_conflict

            # EXPLAIN QUERY PLAN
            exp = await conn.explain("SELECT * FROM customers WHERE id = 1")
            assert exp.raw
        finally:
            await conn.close()


async def test_redis_full_flow_and_security() -> None:
    port_s = os.environ.get("TEST_REDIS_PORT")
    if not port_s:
        pytest.skip("TEST_REDIS_PORT not set")
    local_port = int(port_s)
    target = DbConnectTarget(host="127.0.0.1", port=6379, username="", password="", database="0", read_only=True)
    conn = await RedisConnector.open(target, local_port)
    try:
        assert conn.server_version
        info = await conn.get_info()
        assert info.version

        # Safe SCAN returns seeded keys
        scan = await conn.scan_keys(cursor=0, match="sf:*", count=100)
        names = {k.key for k in scan.keys}
        assert "sf:str" in names
        assert "sf:hash" in names

        # Inspect string & hash
        s_det = await conn.get_key("sf:str")
        assert s_det.type == "string"
        assert s_det.value == "hello-redis"
        h_det = await conn.get_key("sf:hash")
        assert h_det.type == "hash"
        assert h_det.value["role"] == "ops"

        # Security: KEYS * always blocked, FLUSHALL always blocked, SET blocked in RO mode
        with pytest.raises(AppError) as keys_exc:
            await conn.run_command("KEYS *")
        assert keys_exc.value.info.code == ErrorCode.invalid_request

        with pytest.raises(AppError) as flush_exc:
            await conn.run_command("FLUSHALL")
        assert flush_exc.value.info.code == ErrorCode.db_read_only

        with pytest.raises(AppError) as set_exc:
            await conn.run_command("SET sf:blocked 1")
        assert set_exc.value.info.code == ErrorCode.db_read_only

        with pytest.raises(AppError) as wr_exc:
            await conn.set_key(RedisSetKeyRequest(key="sf:blocked", type="string", value="no"))
        assert wr_exc.value.info.code == ErrorCode.db_read_only

        # Read-only allowlisted command works
        ping = await conn.run_command("PING")
        assert ping.command == "PING"
        assert ping.result == "PONG"

        # Unlock read/write: create, TTL update, delete
        await conn.set_read_only(False)
        created = await conn.set_key(RedisSetKeyRequest(key="sf:temp", type="string", value="ok", ttl=120))
        assert created.value == "ok"
        assert created.ttl > 0
        new_ttl = await conn.set_ttl("sf:temp", -1)
        assert new_ttl == -1
        assert await conn.delete_key("sf:temp") is True

        # FLUSHALL remains blocked even in Read/Write mode!
        with pytest.raises(AppError):
            await conn.run_command("FLUSHDB")
    finally:
        await conn.close()


async def test_mongodb_full_flow_and_security() -> None:
    port_s = os.environ.get("TEST_MONGO_PORT")
    if not port_s:
        pytest.skip("TEST_MONGO_PORT not set")
    local_port = int(port_s)
    target = DbConnectTarget(host="127.0.0.1", port=27017, username="", password="", database="shop", read_only=True)
    conn = await MongoConnector.open(target, local_port)
    try:
        assert conn.server_version
        dbs, colls = await conn.list_collections()
        assert "shop" in dbs
        assert any(c.name == "products" for c in colls)

        # Find + indexes
        found = await conn.find_documents(MongoFindRequest(collection="products", filter={"active": True}))
        assert found.count >= 1
        idxs = await conn.list_indexes("products")
        assert any(i.name == "_id_" for i in idxs)

        # Security: $where / $function blocked!
        with pytest.raises(AppError) as where_exc:
            await conn.find_documents(MongoFindRequest(collection="products", filter={"$where": "return true"}))
        assert where_exc.value.info.code == ErrorCode.invalid_request

        # Read-only write blocked!
        with pytest.raises(AppError) as ro_exc:
            await conn.insert_document("products", {"name": "Blocked"})
        assert ro_exc.value.info.code == ErrorCode.db_read_only

        # Export JSONL
        raw_jsonl = b"".join([c async for c in conn.stream_collection_export("products", {}, "jsonl")]).decode("utf-8")
        first_doc = json.loads(raw_jsonl.splitlines()[0])
        assert "_id" in first_doc

        # Unlock read/write: insert -> update -> delete
        await conn.set_read_only(False)
        ins = await conn.insert_document("products", {"name": "Widget", "price": 9.99, "active": True})
        doc_id = ins["_id"]
        upd = await conn.update_document("products", doc_id, {"name": "Widget Pro", "price": 19.99, "active": True})
        assert upd["name"] == "Widget Pro"
        assert await conn.delete_document("products", doc_id) is True

        # Updating a deleted/non-existent document must raise db_conflict cleanly
        with pytest.raises(AppError) as missing_exc:
            await conn.update_document("products", doc_id, {"name": "Ghost"})
        assert missing_exc.value.info.code == ErrorCode.db_conflict
    finally:
        await conn.close()


async def test_clickhouse_full_flow_and_security() -> None:
    port_s = os.environ.get("TEST_CH_PORT")
    if not port_s:
        pytest.skip("TEST_CH_PORT not set")
    local_port = int(port_s)
    pw = os.environ.get("TEST_CH_PASSWORD", "")
    target = DbConnectTarget(
        host="127.0.0.1", port=9000, username="default", password=pw, database="analytics", read_only=True,
    )
    conn = await ClickHouseConnector.open(target, local_port)
    try:
        assert conn.server_version
        assert conn.capabilities.supports_edit is False
        objs = await conn.list_objects()
        assert any(o.name == "events" for o in objs.objects)

        struct = await conn.describe_table("analytics", "events")
        assert struct.primary_key
        assert "CREATE TABLE" in struct.ddl

        # Concurrent describe + browse (exactly what the UI triggers) must not race on the TCP socket.
        import asyncio

        c_struct, c_rows = await asyncio.gather(
            conn.describe_table("analytics", "events"),
            conn.browse_rows(DbBrowseRequest(schema_name="analytics", table="events", count_exact=True)),
        )
        assert c_struct.name == "events"
        assert c_rows.row_count >= 1

        # Browse + filter + sort
        res = await conn.browse_rows(DbBrowseRequest(
            schema_name="analytics",
            table="events",
            filters=[DbFilter(column="kind", op="=", value="signup")],
            sorts=[DbSort(column="id", direction="asc")],
            count_exact=True,
        ))
        assert res.row_count >= 1
        assert res.total_count == res.row_count

        # Security: readonly=1 rejects write queries and inline edits are disabled
        with pytest.raises(AppError) as ro_exc:
            await conn.run_statement("INSERT INTO analytics.events VALUES (99, 'hack', '2026-01-01 00:00:00')")
        assert ro_exc.value.info.code == ErrorCode.db_read_only

        with pytest.raises(AppError) as edit_exc:
            await conn.preview_edits(DbEditsRequest(
                schema_name="analytics", table="events", ops=[DbEditInsert(values={"id": 1})],
            ))
        assert edit_exc.value.info.code == ErrorCode.invalid_request

        # EXPLAIN + system.processes
        exp = await conn.explain("SELECT count() FROM analytics.events")
        assert exp.raw
        procs = await conn.active_queries()
        assert isinstance(procs, list)

        # Streaming export (CSV + JSONL + SQL)
        csv_text = b"".join([c async for c in conn.stream_export(DbExportRequest(
            schema_name="analytics", table="events", format="csv",
        ))]).decode("utf-8")
        assert "signup" in csv_text

        jsonl_text = b"".join([c async for c in conn.stream_export(DbExportRequest(
            schema_name="analytics", table="events", format="jsonl",
        ))]).decode("utf-8")
        assert json.loads(jsonl_text.splitlines()[0])["kind"]
    finally:
        await conn.close()
