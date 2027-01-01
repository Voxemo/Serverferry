"""MySQL / MariaDB connector built on aiomysql (MIT). Works over SSH tunnel with zero exposed ports."""

import asyncio
import csv
import io
import json
import re
import time
from collections.abc import AsyncIterator
from contextlib import suppress
from shlex import quote
from typing import Any

import aiomysql
import pymysql

from app.errors import AppError
from app.schemas import (
    DbActiveQuery,
    DbBrowseRequest,
    DbCapabilities,
    DbColumnInfo,
    DbConstraintInfo,
    DbEditDelete,
    DbEditInsert,
    DbEditsPreview,
    DbEditsRequest,
    DbEditsResult,
    DbEditUpdate,
    DbEngine,
    DbErEdge,
    DbErGraph,
    DbErTable,
    DbExplainResult,
    DbExportRequest,
    DbFilter,
    DbForeignKey,
    DbImportRequest,
    DbImportResult,
    DbIndexInfo,
    DbObjectKind,
    DbObjectSummary,
    DbQueryResult,
    DbResultColumn,
    DbRoutineDetail,
    DbSchemaObjects,
    DbSearchDataHit,
    DbSearchDataRequest,
    DbSearchDataResponse,
    DbTableActionRequest,
    DbTableActionResult,
    DbTableStructure,
    ErrorCode,
)
from app.services.db_connectors.base import DbConnector, DbConnectTarget
from app.services.db_sql import (
    format_ascii_table,
    format_csv_row,
    format_delete_statement,
    format_html_table,
    format_insert_statements,
    format_update_statement,
    is_mutating_statement,
    quote_ident,
    quote_table,
    serialize_cell,
    validate_ddl_type,
    validate_default_expr,
)
from app.ssh.container_shell import container_name
from app.ssh.root_runner import RootRunner

MY_ERRORS = (pymysql.MySQLError, OSError, TimeoutError, RuntimeError)
SAFE_DB_NAME = re.compile(r"^[A-Za-z0-9_.\-$]{1,128}$")


def _my_error(exc: Exception, fallback: str = "MySQL query failed.") -> AppError:
    if isinstance(exc, AppError):
        return exc
    code = exc.args[0] if isinstance(exc, pymysql.MySQLError) and exc.args else None
    msg = str(exc)[-1500:]
    if code in (1290, 1792):  # read-only server or read-only transaction
        return AppError(
            ErrorCode.db_read_only,
            "This connection is read only. MySQL refused the change.",
            hint="Switch to Read/Write mode only when you intend to modify data.",
            detail=msg,
        )
    if code in (1045, 1698):
        return AppError(ErrorCode.db_connection_failed, "MySQL did not accept this user name or password.")
    if code == 1049:
        return AppError(ErrorCode.db_connection_failed, "This database does not exist on the server.", detail=msg)
    if code in (1317, 1969, 3024):
        return AppError(ErrorCode.db_query_cancelled, "The query was cancelled or hit the timeout.", detail=msg)
    return AppError(ErrorCode.db_query_failed, fallback, detail=msg or None)


def _mermaid_ident(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9_]", "_", name)


class MySqlConnector(DbConnector):
    def __init__(
        self,
        target: DbConnectTarget,
        pool: aiomysql.Pool,
        engine: DbEngine,
        server_version: str | None,
    ) -> None:
        self._target = target
        self._pool = pool
        self._read_only = target.read_only
        self.capabilities = DbCapabilities(engine=engine, supports_dump=True)
        self.server_version = server_version
        self._running: dict[str, int] = {}

    @classmethod
    async def open(cls, target: DbConnectTarget, local_port: int, engine: DbEngine = "mysql") -> "MySqlConnector":
        try:
            pool = await aiomysql.create_pool(
                host="127.0.0.1",
                port=local_port,
                user=target.username,
                password=target.password,
                db=target.database,
                minsize=1,
                maxsize=3,
                connect_timeout=12,
                autocommit=False,
                charset="utf8mb4",
            )
        except MY_ERRORS as exc:
            detail = str(exc)[-1000:] or None
            hint = None
            if "lost connection" in (detail or "").lower() or "reset" in (detail or "").lower():
                hint = "The SSH server may have refused port forwarding (AllowTcpForwarding no in sshd_config)."
            raise AppError(
                ErrorCode.db_connection_failed,
                _my_error(exc, f"Could not connect to {engine}.").info.message,
                hint=hint,
                detail=detail,
            ) from None
        try:
            async with pool.acquire() as conn, conn.cursor() as cur:
                await cur.execute("SELECT VERSION()")
                row = await cur.fetchone()
                ver = str(row[0]) if row else None
        except MY_ERRORS as exc:
            pool.close()
            await pool.wait_closed()
            raise _my_error(exc, f"Connected, but failed to initialize {engine} session.") from None
        return cls(target, pool, engine, ver)

    async def _set_tx_mode(self, cur: aiomysql.Cursor, *, read_only: bool) -> None:
        mode = "READ ONLY" if read_only else "READ WRITE"
        await cur.execute(f"SET TRANSACTION {mode}")

    async def _try_timeout(self, cur: aiomysql.Cursor) -> None:
        with suppress(pymysql.MySQLError):
            if self.capabilities.engine == "mariadb" or "mariadb" in (self.server_version or "").lower():
                await cur.execute("SET SESSION max_statement_time = 30")
            else:
                await cur.execute("SET SESSION max_execution_time = 30000")

    async def close(self) -> None:
        with suppress(Exception):
            self._pool.close()
            await asyncio.wait_for(self._pool.wait_closed(), timeout=5)

    async def set_read_only(self, read_only: bool) -> None:
        self._read_only = read_only

    # --- introspection -----------------------------------------------------

    async def list_objects(self) -> DbSchemaObjects:
        try:
            async with self._pool.acquire() as conn, conn.cursor() as cur:
                await cur.execute("SHOW DATABASES")
                all_dbs = [str(r[0]) for r in await cur.fetchall()]
                databases = [
                    d for d in all_dbs
                    if d not in ("information_schema", "performance_schema", "mysql", "sys")
                ]
                await cur.execute(
                    """
                    SELECT TABLE_SCHEMA, TABLE_NAME, TABLE_TYPE,
                           TABLE_ROWS, DATA_LENGTH, INDEX_LENGTH
                    FROM information_schema.TABLES
                    WHERE TABLE_SCHEMA = %s
                    ORDER BY TABLE_TYPE, TABLE_NAME
                    """,
                    (self._target.database,),
                )
                rows = await cur.fetchall()
                fn_rows: list[Any] = []
                trig_rows: list[Any] = []
                with suppress(pymysql.MySQLError):
                    await cur.execute(
                        """
                        SELECT ROUTINE_SCHEMA, ROUTINE_NAME, ROUTINE_TYPE, EXTERNAL_LANGUAGE
                        FROM information_schema.ROUTINES
                        WHERE ROUTINE_SCHEMA = %s
                        ORDER BY ROUTINE_NAME
                        LIMIT 500
                        """,
                        (self._target.database,),
                    )
                    fn_rows = list(await cur.fetchall())
                with suppress(pymysql.MySQLError):
                    await cur.execute(
                        """
                        SELECT TRIGGER_SCHEMA, TRIGGER_NAME, EVENT_OBJECT_TABLE
                        FROM information_schema.TRIGGERS
                        WHERE TRIGGER_SCHEMA = %s
                        ORDER BY EVENT_OBJECT_TABLE, TRIGGER_NAME
                        LIMIT 500
                        """,
                        (self._target.database,),
                    )
                    trig_rows = list(await cur.fetchall())
        except MY_ERRORS as exc:
            raise _my_error(exc, "Could not list database objects.") from None

        objects: list[DbObjectSummary] = []
        for r in rows:
            kind: DbObjectKind = "view" if "VIEW" in str(r[2]).upper() else "table"
            data_b = int(r[4]) if r[4] is not None else None
            idx_b = int(r[5]) if r[5] is not None else None
            total_b = (data_b or 0) + (idx_b or 0) if (data_b is not None or idx_b is not None) else None
            objects.append(DbObjectSummary(
                schema_name=str(r[0]),
                name=str(r[1]),
                kind=kind,
                row_estimate=int(r[3]) if r[3] is not None else None,
                size_bytes=data_b,
                index_bytes=idx_b,
                total_bytes=total_b,
            ))
        for r in fn_rows:
            objects.append(DbObjectSummary(
                schema_name=str(r[0]),
                name=str(r[1]),
                kind="function",
                language=str(r[3] or r[2] or "SQL"),
            ))
        for r in trig_rows:
            objects.append(DbObjectSummary(
                schema_name=str(r[0]),
                name=str(r[1]),
                kind="trigger",
                table_name=str(r[2]),
            ))
        return DbSchemaObjects(
            database=self._target.database,
            databases=databases,
            schemas=[self._target.database],
            objects=objects,
        )

    async def _require_table(self, cur: aiomysql.Cursor, schema_name: str, table: str) -> DbObjectKind:
        await cur.execute(
            "SELECT TABLE_TYPE FROM information_schema.TABLES WHERE TABLE_SCHEMA = %s AND TABLE_NAME = %s",
            (schema_name, table),
        )
        row = await cur.fetchone()
        if not row:
            raise AppError(ErrorCode.not_found, f"{schema_name}.{table} does not exist.")
        return "view" if "VIEW" in str(row[0]).upper() else "table"

    async def _columns(self, cur: aiomysql.Cursor, schema_name: str, table: str) -> list[DbColumnInfo]:
        await cur.execute(
            """
            SELECT COLUMN_NAME, COLUMN_TYPE, IS_NULLABLE, COLUMN_DEFAULT,
                   COLUMN_KEY, EXTRA, COLUMN_COMMENT
            FROM information_schema.COLUMNS
            WHERE TABLE_SCHEMA = %s AND TABLE_NAME = %s
            ORDER BY ORDINAL_POSITION
            """,
            (schema_name, table),
        )
        out: list[DbColumnInfo] = []
        for r in await cur.fetchall():
            extra = str(r[5] or "").lower()
            out.append(DbColumnInfo(
                name=str(r[0]),
                data_type=str(r[1]),
                nullable=str(r[2]).upper() == "YES",
                default=str(r[3]) if r[3] is not None else None,
                is_pk=str(r[4] or "").upper() == "PRI",
                is_unique=str(r[4] or "").upper() == "UNI",
                is_generated=("auto_increment" in extra or "generated" in extra),
                comment=str(r[6]) if r[6] else None,
            ))
        return out

    async def describe_table(self, schema_name: str, table: str) -> DbTableStructure:
        try:
            async with self._pool.acquire() as conn, conn.cursor() as cur:
                kind = await self._require_table(cur, schema_name, table)
                columns = await self._columns(cur, schema_name, table)
                await cur.execute(
                    """
                    SELECT k.CONSTRAINT_NAME, k.COLUMN_NAME, k.REFERENCED_TABLE_SCHEMA,
                           k.REFERENCED_TABLE_NAME, k.REFERENCED_COLUMN_NAME,
                           rc.UPDATE_RULE, rc.DELETE_RULE
                    FROM information_schema.KEY_COLUMN_USAGE k
                    JOIN information_schema.REFERENTIAL_CONSTRAINTS rc
                      ON rc.CONSTRAINT_SCHEMA = k.CONSTRAINT_SCHEMA AND rc.CONSTRAINT_NAME = k.CONSTRAINT_NAME
                    WHERE k.TABLE_SCHEMA = %s AND k.TABLE_NAME = %s AND k.REFERENCED_TABLE_NAME IS NOT NULL
                    ORDER BY k.CONSTRAINT_NAME, k.ORDINAL_POSITION
                    """,
                    (schema_name, table),
                )
                fks = [
                    DbForeignKey(
                        name=str(r[0]), column=str(r[1]), ref_schema=str(r[2]),
                        ref_table=str(r[3]), ref_column=str(r[4]),
                        on_update=str(r[5]), on_delete=str(r[6]),
                    )
                    for r in await cur.fetchall()
                ]
                await cur.execute(
                    """
                    SELECT CONSTRAINT_NAME, TABLE_SCHEMA, TABLE_NAME, COLUMN_NAME, REFERENCED_COLUMN_NAME
                    FROM information_schema.KEY_COLUMN_USAGE
                    WHERE REFERENCED_TABLE_SCHEMA = %s AND REFERENCED_TABLE_NAME = %s
                    ORDER BY TABLE_SCHEMA, TABLE_NAME, CONSTRAINT_NAME
                    """,
                    (schema_name, table),
                )
                ref_by = [
                    DbForeignKey(
                        name=str(r[0]), column=str(r[3]), ref_schema=str(r[1]),
                        ref_table=str(r[2]), ref_column=str(r[4]),
                    )
                    for r in await cur.fetchall()
                ]
                await cur.execute(
                    """
                    SELECT INDEX_NAME, NON_UNIQUE, INDEX_TYPE, COLUMN_NAME, SEQ_IN_INDEX
                    FROM information_schema.STATISTICS
                    WHERE TABLE_SCHEMA = %s AND TABLE_NAME = %s
                    ORDER BY INDEX_NAME, SEQ_IN_INDEX
                    """,
                    (schema_name, table),
                )
                idx_map: dict[str, dict[str, Any]] = {}
                for r in await cur.fetchall():
                    name = str(r[0])
                    entry = idx_map.setdefault(name, {
                        "name": name, "unique": int(r[1]) == 0, "primary": name == "PRIMARY",
                        "method": str(r[2]), "columns": [],
                    })
                    entry["columns"].append(str(r[3]))
                indexes = [
                    DbIndexInfo(
                        name=v["name"], columns=v["columns"], unique=v["unique"], primary=v["primary"],
                        method=v["method"],
                        definition=f"{'PRIMARY KEY' if v['primary'] else 'UNIQUE INDEX' if v['unique'] else 'INDEX'} "
                                   f"{quote_ident(v['name'], 'mysql')} ({', '.join(quote_ident(c, 'mysql') for c in v['columns'])})",
                    )
                    for v in idx_map.values()
                ]
                await cur.execute(
                    """
                    SELECT CONSTRAINT_NAME, CONSTRAINT_TYPE
                    FROM information_schema.TABLE_CONSTRAINTS
                    WHERE TABLE_SCHEMA = %s AND TABLE_NAME = %s
                    ORDER BY CONSTRAINT_TYPE, CONSTRAINT_NAME
                    """,
                    (schema_name, table),
                )
                constraints = [
                    DbConstraintInfo(name=str(r[0]), kind=str(r[1]), definition=str(r[1]))
                    for r in await cur.fetchall()
                ]
                await cur.execute(f"SHOW CREATE TABLE {quote_table(schema_name, table, 'mysql')}")
                ddl_row = await cur.fetchone()
                ddl = str(ddl_row[1]) + ";" if ddl_row and len(ddl_row) > 1 else ""
        except MY_ERRORS as exc:
            raise _my_error(exc, "Could not inspect table structure.") from None

        return DbTableStructure(
            schema_name=schema_name,
            name=table,
            kind=kind,
            columns=columns,
            primary_key=[c.name for c in columns if c.is_pk],
            foreign_keys=fks,
            referenced_by=ref_by,
            indexes=indexes,
            constraints=constraints,
            ddl=ddl,
        )

    async def er_graph(self, schema_name: str) -> DbErGraph:
        try:
            async with self._pool.acquire() as conn, conn.cursor() as cur:
                await cur.execute(
                    """
                    SELECT TABLE_NAME FROM information_schema.TABLES
                    WHERE TABLE_SCHEMA = %s AND TABLE_TYPE = 'BASE TABLE'
                    ORDER BY TABLE_NAME
                    """,
                    (schema_name,),
                )
                table_names = [str(r[0]) for r in await cur.fetchall()]
                tables = [
                    DbErTable(schema_name=schema_name, name=t, columns=await self._columns(cur, schema_name, t))
                    for t in table_names
                ]
                await cur.execute(
                    """
                    SELECT CONSTRAINT_NAME, TABLE_SCHEMA, TABLE_NAME, COLUMN_NAME,
                           REFERENCED_TABLE_SCHEMA, REFERENCED_TABLE_NAME, REFERENCED_COLUMN_NAME
                    FROM information_schema.KEY_COLUMN_USAGE
                    WHERE TABLE_SCHEMA = %s AND REFERENCED_TABLE_NAME IS NOT NULL
                    ORDER BY TABLE_NAME, CONSTRAINT_NAME
                    """,
                    (schema_name,),
                )
                edges = [
                    DbErEdge(
                        name=str(r[0]), from_schema=str(r[1]), from_table=str(r[2]), from_column=str(r[3]),
                        to_schema=str(r[4]), to_table=str(r[5]), to_column=str(r[6]),
                    )
                    for r in await cur.fetchall()
                ]
        except MY_ERRORS as exc:
            raise _my_error(exc, "Could not build ER diagram.") from None

        lines = ["erDiagram"]
        for t in tables:
            lines.append(f"  {_mermaid_ident(t.name)} {{")
            for c in t.columns[:30]:
                typ = re.sub(r"[^A-Za-z0-9_]", "_", c.data_type)
                tag = " PK" if c.is_pk else ""
                lines.append(f"    {typ} {_mermaid_ident(c.name)}{tag}")
            lines.append("  }")
        for e in edges:
            lines.append(
                f'  {_mermaid_ident(e.to_table)} ||--o{{ {_mermaid_ident(e.from_table)} : "{e.from_column}"'
            )
        return DbErGraph(schema_name=schema_name, tables=tables, edges=edges, mermaid="\n".join(lines))

    # --- browsing ----------------------------------------------------------

    def _build_browse_sql(
        self,
        schema_name: str,
        table: str,
        col_map: dict[str, DbColumnInfo],
        filters: list[DbFilter],
        where_sql: str | None,
        sorts: list[Any],
    ) -> tuple[str, list[Any], str]:
        target = quote_table(schema_name, table, "mysql")
        where_parts: list[str] = []
        params: list[Any] = []
        for f in filters:
            if f.column not in col_map:
                raise AppError(ErrorCode.invalid_request, f"Unknown column {f.column!r}.")
            ident = quote_ident(f.column, "mysql")
            if f.op == "is_null":
                where_parts.append(f"{ident} IS NULL")
            elif f.op == "is_not_null":
                where_parts.append(f"{ident} IS NOT NULL")
            elif f.op in ("in", "not_in"):
                raw_list = f.value if isinstance(f.value, list) else [
                    x.strip() for x in str(f.value or "").split(",") if x.strip()
                ]
                if not raw_list:
                    where_parts.append("1 = 0")
                else:
                    params.extend(raw_list)
                    kw = "IN" if f.op == "in" else "NOT IN"
                    where_parts.append(f"{ident} {kw} ({', '.join(['%s'] * len(raw_list))})")
            elif f.op == "like":
                params.append(str(f.value or ""))
                where_parts.append(f"CAST({ident} AS CHAR) LIKE %s")
            elif f.op == "ilike":
                params.append(str(f.value or "").lower())
                where_parts.append(f"LOWER(CAST({ident} AS CHAR)) LIKE %s")
            else:
                op_map = {"=": "=", "!=": "<>", ">": ">", ">=": ">=", "<": "<", "<=": "<="}
                sql_op = op_map.get(f.op)
                if not sql_op:
                    raise AppError(ErrorCode.invalid_request, f"Unsupported filter operator {f.op!r}.")
                params.append(f.value)
                where_parts.append(f"{ident} {sql_op} %s")
        if where_sql and where_sql.strip():
            if ";" in where_sql or "--" in where_sql or "/*" in where_sql:
                raise AppError(ErrorCode.invalid_request, "Filter WHERE clause cannot contain ';', '--', or '/*'.")
            where_parts.append(f"({where_sql.strip()})")
        where = f" WHERE {' AND '.join(where_parts)}" if where_parts else ""
        order_parts: list[str] = []
        for s in sorts:
            if s.column not in col_map:
                raise AppError(ErrorCode.invalid_request, f"Unknown sort column {s.column!r}.")
            order_parts.append(f"{quote_ident(s.column, 'mysql')} {'DESC' if s.direction == 'desc' else 'ASC'}")
        order = f" ORDER BY {', '.join(order_parts)}" if order_parts else ""
        return f"SELECT * FROM {target}{where}{order}", params, f"SELECT COUNT(*) FROM {target}{where}"

    async def browse_rows(self, request: DbBrowseRequest) -> DbQueryResult:
        started = time.monotonic()
        try:
            async with self._pool.acquire() as conn, conn.cursor() as cur:
                await self._try_timeout(cur)
                await self._set_tx_mode(cur, read_only=True)
                await conn.begin()
                try:
                    await self._require_table(cur, request.schema_name, request.table)
                    columns = await self._columns(cur, request.schema_name, request.table)
                    col_map = {c.name: c for c in columns}
                    base_sql, params, count_sql = self._build_browse_sql(
                        request.schema_name, request.table, col_map,
                        request.filters, request.where_sql, request.sorts,
                    )
                    await cur.execute(f"{base_sql} LIMIT %s OFFSET %s", (*params, request.limit + 1, request.offset))
                    records = await cur.fetchall()
                    total = None
                    if request.count_exact:
                        await cur.execute(count_sql, tuple(params))
                        cnt = await cur.fetchone()
                        total = int(cnt[0]) if cnt else 0
                finally:
                    await conn.rollback()
        except AppError:
            raise
        except MY_ERRORS as exc:
            raise _my_error(exc, "Could not load rows.") from None

        has_more = len(records) > request.limit
        shown = records[: request.limit]
        rows = [[serialize_cell(v) for v in rec] for rec in shown]
        return DbQueryResult(
            columns=[DbResultColumn(name=c.name, data_type=c.data_type) for c in columns],
            rows=rows,
            row_count=len(rows),
            total_count=total,
            has_more=has_more,
            duration_ms=round((time.monotonic() - started) * 1000, 1),
        )

    # --- editing (optimistic concurrency + NULL-safe <=> ) -----------------

    def _validate_edits(self, columns: list[DbColumnInfo], request: DbEditsRequest) -> tuple[dict[str, DbColumnInfo], list[str]]:
        col_map = {c.name: c for c in columns}
        pk = [c.name for c in columns if c.is_pk]
        if any(isinstance(op, (DbEditUpdate, DbEditDelete)) for op in request.ops) and not pk:
            raise AppError(
                ErrorCode.invalid_request,
                "This table has no primary key, so rows cannot be edited or deleted safely.",
            )
        for op in request.ops:
            if isinstance(op, DbEditInsert):
                for col in op.values:
                    if col not in col_map:
                        raise AppError(ErrorCode.invalid_request, f"Unknown column {col!r}.")
            elif isinstance(op, DbEditUpdate):
                if not op.changes:
                    raise AppError(ErrorCode.invalid_request, "Update has no changed columns.")
                for col in (*op.pk, *op.changes, *op.original):
                    if col not in col_map:
                        raise AppError(ErrorCode.invalid_request, f"Unknown column {col!r}.")
                if set(pk) - set(op.pk):
                    raise AppError(ErrorCode.invalid_request, "Update is missing primary key column(s).")
            elif isinstance(op, DbEditDelete):
                for col in (*op.pk, *op.original):
                    if col not in col_map:
                        raise AppError(ErrorCode.invalid_request, f"Unknown column {col!r}.")
                if set(pk) - set(op.pk):
                    raise AppError(ErrorCode.invalid_request, "Delete is missing primary key column(s).")
        return col_map, pk

    def _render_edit_sql(self, request: DbEditsRequest) -> list[str]:
        eng = self.capabilities.engine
        stmts: list[str] = []
        for op in request.ops:
            if isinstance(op, DbEditInsert):
                cols = list(op.values.keys())
                stmts.extend(format_insert_statements(
                    request.schema_name, request.table, cols, [[op.values[c] for c in cols]], engine=eng,
                ))
            elif isinstance(op, DbEditUpdate):
                stmts.append(format_update_statement(
                    request.schema_name, request.table, op.pk, op.changes, engine=eng, original=op.original,
                ))
            elif isinstance(op, DbEditDelete):
                stmts.append(format_delete_statement(
                    request.schema_name, request.table, op.pk, engine=eng, original=op.original,
                ))
        return stmts

    async def preview_edits(self, request: DbEditsRequest) -> DbEditsPreview:
        try:
            async with self._pool.acquire() as conn, conn.cursor() as cur:
                await self._require_table(cur, request.schema_name, request.table)
                columns = await self._columns(cur, request.schema_name, request.table)
                self._validate_edits(columns, request)
                stmts = self._render_edit_sql(request)
        except AppError:
            raise
        except MY_ERRORS as exc:
            raise _my_error(exc, "Could not preview changes.") from None
        return DbEditsPreview(statements=stmts, count=len(stmts))

    async def commit_edits(self, request: DbEditsRequest) -> DbEditsResult:
        if self._read_only:
            raise AppError(ErrorCode.db_read_only, "This connection is read only.")
        started = time.monotonic()
        eng = self.capabilities.engine
        target = quote_table(request.schema_name, request.table, eng)
        try:
            async with self._pool.acquire() as conn, conn.cursor() as cur:
                await self._require_table(cur, request.schema_name, request.table)
                columns = await self._columns(cur, request.schema_name, request.table)
                self._validate_edits(columns, request)
                preview_sql = self._render_edit_sql(request)
                await self._set_tx_mode(cur, read_only=False)
                await conn.begin()
                affected = 0
                try:
                    for op in request.ops:
                        if isinstance(op, DbEditInsert):
                            cols = list(op.values.keys())
                            params = [op.values[c] for c in cols]
                            col_list = ", ".join(quote_ident(c, eng) for c in cols)
                            await cur.execute(
                                f"INSERT INTO {target} ({col_list}) VALUES ({', '.join(['%s'] * len(params))})",
                                tuple(params),
                            )
                            affected += cur.rowcount or 1
                        elif isinstance(op, DbEditUpdate):
                            params = list(op.changes.values())
                            sets = [f"{quote_ident(c, eng)} = %s" for c in op.changes]
                            wheres = _my_where(op.pk, op.original, eng, params)
                            await cur.execute(
                                f"UPDATE {target} SET {', '.join(sets)} WHERE {' AND '.join(wheres)}",
                                tuple(params),
                            )
                            if cur.rowcount != 1:
                                raise AppError(
                                    ErrorCode.db_conflict,
                                    "A row was changed or deleted by someone else before you committed.",
                                    hint="No changes were saved. Reload the table and try again.",
                                )
                            affected += 1
                        elif isinstance(op, DbEditDelete):
                            params = []
                            wheres = _my_where(op.pk, op.original, eng, params)
                            await cur.execute(f"DELETE FROM {target} WHERE {' AND '.join(wheres)}", tuple(params))
                            if cur.rowcount != 1:
                                raise AppError(
                                    ErrorCode.db_conflict,
                                    "A row was changed or deleted by someone else before you committed.",
                                    hint="No changes were saved. Reload the table and try again.",
                                )
                            affected += 1
                    await conn.commit()
                except BaseException:
                    await conn.rollback()
                    raise
        except AppError:
            raise
        except MY_ERRORS as exc:
            raise _my_error(exc, "Commit failed. All changes were rolled back.") from None
        return DbEditsResult(
            committed=True,
            affected=affected,
            statements=preview_sql,
            duration_ms=round((time.monotonic() - started) * 1000, 1),
        )

    # --- query console, explain, cancel ------------------------------------

    async def run_statement(self, sql: str, *, limit: int = 500, query_id: str | None = None) -> DbQueryResult:
        started = time.monotonic()
        try:
            async with self._pool.acquire() as conn, conn.cursor() as cur:
                await self._try_timeout(cur)
                await cur.execute("SELECT CONNECTION_ID()")
                cid_row = await cur.fetchone()
                if query_id and cid_row:
                    self._running[query_id] = int(cid_row[0])
                await self._set_tx_mode(cur, read_only=self._read_only)
                await conn.begin()
                try:
                    await cur.execute(sql)
                    if cur.description:
                        records = await cur.fetchmany(limit + 1)
                        truncated = len(records) > limit
                        shown = records[:limit]
                        cols = [DbResultColumn(name=str(d[0]), data_type=str(d[1])) for d in cur.description]
                        rows = [[serialize_cell(v) for v in rec] for rec in shown]
                        await conn.commit() if not self._read_only else await conn.rollback()
                        return DbQueryResult(
                            columns=cols,
                            rows=rows,
                            row_count=len(rows),
                            has_more=truncated,
                            truncated=truncated,
                            duration_ms=round((time.monotonic() - started) * 1000, 1),
                            command_tag=f"SELECT {len(rows)}",
                            query_id=query_id,
                        )
                    affected = max(cur.rowcount, 0)
                    await conn.commit() if not self._read_only else await conn.rollback()
                    return DbQueryResult(
                        columns=[],
                        rows=[],
                        row_count=affected,
                        duration_ms=round((time.monotonic() - started) * 1000, 1),
                        command_tag=f"OK ({affected} affected)",
                        query_id=query_id,
                    )
                except BaseException:
                    await conn.rollback()
                    raise
                finally:
                    if query_id:
                        self._running.pop(query_id, None)
        except MY_ERRORS as exc:
            raise _my_error(exc, "Query failed.") from None

    async def cancel_query(self, query_id: str) -> bool:
        pid = self._running.get(query_id)
        if not pid:
            return False
        return await self.terminate_query(str(pid), terminate=False)

    async def count_matches(self, count_sql: str) -> int | None:
        try:
            async with self._pool.acquire() as conn, conn.cursor() as cur:
                await cur.execute(count_sql)
                row = await cur.fetchone()
                await conn.rollback()
                return int(row[0]) if row else None
        except MY_ERRORS:
            return None

    async def explain(self, sql: str, *, analyze: bool = False) -> DbExplainResult:
        if analyze and self._read_only and is_mutating_statement(sql, self.capabilities.engine):
            raise AppError(ErrorCode.db_read_only, "EXPLAIN ANALYZE executes writes and is blocked in read-only mode.")
        prefix = "EXPLAIN ANALYZE " if analyze else "EXPLAIN FORMAT=JSON "
        try:
            async with self._pool.acquire() as conn, conn.cursor() as cur:
                await self._set_tx_mode(cur, read_only=self._read_only)
                await conn.begin()
                try:
                    await cur.execute(prefix + sql)
                    rows = await cur.fetchall()
                finally:
                    await conn.rollback()
        except MY_ERRORS as exc:
            raise _my_error(exc, "Could not explain this query.") from None
        raw = "\n".join(str(r[0]) for r in rows)
        try:
            parsed = json.loads(raw)
        except ValueError:
            parsed = {"Node Type": "Plan", "raw": raw}
        return DbExplainResult(plan=parsed, raw=raw)

    async def active_queries(self) -> list[DbActiveQuery]:
        try:
            async with self._pool.acquire() as conn, conn.cursor() as cur:
                await cur.execute("SELECT CONNECTION_ID()")
                me = await cur.fetchone()
                my_id = int(me[0]) if me else -1
                await cur.execute("SHOW FULL PROCESSLIST")
                rows = await cur.fetchall()
        except MY_ERRORS as exc:
            raise _my_error(exc, "Could not list active queries.") from None
        return [
            DbActiveQuery(
                pid=str(r[0]),
                username=str(r[1]) if r[1] else None,
                client_addr=str(r[2]) if r[2] else None,
                database=str(r[3]) if r[3] else None,
                state=str(r[4]) if r[4] else None,
                duration_seconds=float(r[5]) if r[5] is not None else None,
                wait_event=str(r[6]) if r[6] else None,
                query=str(r[7] or "")[:2000],
                is_self=int(r[0]) == my_id,
            )
            for r in rows
        ]

    async def terminate_query(self, pid: str, *, terminate: bool = False) -> bool:
        if not pid.isdigit():
            raise AppError(ErrorCode.invalid_request, "Invalid connection id.")
        stmt = f"KILL {int(pid)}" if terminate else f"KILL QUERY {int(pid)}"
        try:
            async with self._pool.acquire() as conn, conn.cursor() as cur:
                await cur.execute(stmt)
                return True
        except MY_ERRORS:
            return False

    # --- streaming export, dump & import -----------------------------------

    async def stream_export(self, request: DbExportRequest) -> AsyncIterator[bytes]:
        eng = self.capabilities.engine
        if request.sql:
            query_sql = request.sql.strip().rstrip(";")
            params: list[Any] = []
            schema_name = request.schema_name or self._target.database
            table_name = request.table or "export"
        elif request.schema_name and request.table:
            schema_name = request.schema_name
            table_name = request.table
            async with self._pool.acquire() as conn, conn.cursor() as cur:
                await self._require_table(cur, schema_name, table_name)
                columns = await self._columns(cur, schema_name, table_name)
                col_map = {c.name: c for c in columns}
                query_sql, params, _ = self._build_browse_sql(
                    schema_name, table_name, col_map,
                    request.filters, request.where_sql, request.sorts,
                )
        else:
            raise AppError(ErrorCode.invalid_request, "Choose a table or provide SQL to export.")

        async with self._pool.acquire() as conn, conn.cursor(aiomysql.SSCursor) as cur:
            await self._set_tx_mode(cur, read_only=True)
            await conn.begin()
            try:
                await cur.execute(query_sql, tuple(params) if params else None)
                col_names = [str(d[0]) for d in (cur.description or [])]
                if request.format in ("csv", "tsv"):
                    delim = "\t" if request.format == "tsv" else ","
                    yield format_csv_row(col_names, delimiter=delim, neutralize=request.neutralize_formulas).encode()
                    while row := await cur.fetchone():
                        yield format_csv_row(
                            list(row), delimiter=delim, neutralize=request.neutralize_formulas,
                        ).encode()
                elif request.format == "jsonl":
                    while row := await cur.fetchone():
                        obj = {col_names[i]: serialize_cell(row[i]) for i in range(len(col_names))}
                        yield (json.dumps(obj, ensure_ascii=False) + "\n").encode()
                elif request.format == "json":
                    yield b"[\n"
                    first = True
                    while row := await cur.fetchone():
                        obj = {col_names[i]: serialize_cell(row[i]) for i in range(len(col_names))}
                        yield (b"" if first else b",\n") + json.dumps(obj, ensure_ascii=False).encode()
                        first = False
                    yield b"\n]\n"
                elif request.format == "sql":
                    batch: list[list[Any]] = []
                    size = max(1, min(request.batch_size, 500))
                    while row := await cur.fetchone():
                        batch.append(list(row))
                        if len(batch) >= size:
                            stmts = format_insert_statements(
                                schema_name, table_name, col_names, batch,
                                engine=eng, batch_size=size, on_conflict_nothing=request.on_conflict_nothing,
                            )
                            yield ("\n".join(stmts) + "\n").encode()
                            batch = []
                    if batch:
                        stmts = format_insert_statements(
                            schema_name, table_name, col_names, batch,
                            engine=eng, batch_size=size, on_conflict_nothing=request.on_conflict_nothing,
                        )
                        yield ("\n".join(stmts) + "\n").encode()
                elif request.format in ("html", "ascii"):
                    all_rows = [[serialize_cell(v) for v in row] for row in await cur.fetchall()]
                    text = (
                        format_html_table(col_names, all_rows)
                        if request.format == "html"
                        else format_ascii_table(col_names, all_rows)
                    )
                    yield text.encode("utf-8")
            finally:
                await conn.rollback()

    async def stream_dump_command(self, runner: RootRunner, schema_name: str | None = None) -> tuple[str, str]:
        if not self._target.container_id:
            raise AppError(ErrorCode.invalid_request, "Database dump is available for detected containers.")
        cname = await container_name(runner, self._target.container_id, running=True)
        db_name = schema_name or self._target.database
        if not SAFE_DB_NAME.fullmatch(db_name):
            raise AppError(ErrorCode.invalid_request, "Invalid database name.")
        # Detect mariadb-dump or mysqldump inside container.
        check = await runner.run(
            f"docker exec {quote(cname)} sh -c 'command -v mariadb-dump || command -v mysqldump'", timeout=15,
        )
        tool = check.stdout.strip().splitlines()[0] if check.stdout.strip() else "mysqldump"
        # Passwords never appear in CLI args or env (visible in `ps`).
        cfg = (
            f"[client]\nuser={self._target.username}\npassword={self._target.password}\n"
        ).encode()
        create = await runner.run(
            f"docker exec -i {quote(cname)} sh -c "
            "'umask 077; f=$(mktemp /tmp/.sf-mycnf-XXXXXX) && cat >\"$f\" && printf %s \"$f\"'",
            input=cfg,
            timeout=20,
        )
        cfg_path = create.stdout.strip()
        if create.exit_code or not re.fullmatch(r"/tmp/\.sf-mycnf-[A-Za-z0-9]+", cfg_path):
            raise AppError(ErrorCode.command_failed, "Could not prepare credentials for dump.")
        inner = (
            f"trap 'rm -f {quote(cfg_path)}' EXIT INT TERM; "
            f"{quote(tool)} --defaults-extra-file={quote(cfg_path)} --single-transaction {quote(db_name)}"
        )
        safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", db_name)
        return f"exec docker exec {quote(cname)} sh -c {quote(inner)}", f"{safe}.sql"

    async def import_rows(self, request: DbImportRequest) -> DbImportResult:
        if not request.dry_run and self._read_only:
            raise AppError(ErrorCode.db_read_only, "Switch to Read/Write mode to import rows.")
        started = time.monotonic()
        try:
            if request.format == "csv":
                rows_raw = list(csv.reader(io.StringIO(request.content)))
                source_cols, raw_rows = (rows_raw[0], rows_raw[1:]) if rows_raw else ([], [])
            else:
                data = json.loads(request.content)
                if not isinstance(data, list) or not all(isinstance(i, dict) for i in data):
                    raise ValueError("JSON import must be an array of objects.")
                source_cols = list(dict.fromkeys(k for r in data for k in r))
                raw_rows = [[r.get(c) for c in source_cols] for r in data]
        except ValueError as exc:
            return DbImportResult(ok=False, dry_run=request.dry_run, row_count=0, columns=[], errors=[str(exc)])

        eng = self.capabilities.engine
        try:
            async with self._pool.acquire() as conn, conn.cursor() as cur:
                await self._require_table(cur, request.schema_name, request.table)
                columns = await self._columns(cur, request.schema_name, request.table)
                col_map = {c.name: c for c in columns}
                mapping = request.column_map or {c: c for c in source_cols if c in col_map}
                target_cols = [mapping[c] for c in source_cols if c in mapping and mapping[c] in col_map]
                if not target_cols:
                    return DbImportResult(
                        ok=False, dry_run=request.dry_run, row_count=0, columns=source_cols,
                        errors=["No source columns match the target table."],
                    )
                indices = [i for i, c in enumerate(source_cols) if c in mapping and mapping[c] in col_map]
                cleaned: list[list[Any]] = []
                for r in raw_rows:
                    vals = [r[i] if i < len(r) else None for i in indices]
                    if request.empty_as_null:
                        vals = [None if v == "" else v for v in vals]
                    cleaned.append(vals)
                if request.dry_run:
                    return DbImportResult(
                        ok=True, dry_run=True, row_count=len(cleaned), columns=target_cols,
                        preview_rows=[[serialize_cell(v) for v in r] for r in cleaned[:10]],
                        duration_ms=round((time.monotonic() - started) * 1000, 1),
                    )
                target = quote_table(request.schema_name, request.table, eng)
                col_list = ", ".join(quote_ident(c, eng) for c in target_cols)
                await self._set_tx_mode(cur, read_only=False)
                await conn.begin()
                try:
                    await cur.executemany(
                        f"INSERT INTO {target} ({col_list}) VALUES ({', '.join(['%s'] * len(target_cols))})",
                        cleaned,
                    )
                    await conn.commit()
                except BaseException:
                    await conn.rollback()
                    raise
        except AppError:
            raise
        except MY_ERRORS as exc:
            raise _my_error(exc, "Import failed. All rows were rolled back.") from None
        return DbImportResult(
            ok=True, dry_run=False, row_count=len(cleaned), columns=target_cols,
            preview_rows=[[serialize_cell(v) for v in r] for r in cleaned[:10]],
            duration_ms=round((time.monotonic() - started) * 1000, 1),
        )


def _my_where(pk: dict[str, Any], original: dict[str, Any], eng: DbEngine, params: list[Any]) -> list[str]:
    checks: list[str] = []
    seen: set[str] = set()
    for src in (pk, original):
        for col, val in src.items():
            if col in seen:
                continue
            seen.add(col)
            ident = quote_ident(col, eng)
            if val is None:
                checks.append(f"{ident} IS NULL")
            else:
                params.append(val)
                checks.append(f"{ident} <=> %s")
    return checks


async def _my_describe_routine(
    self: MySqlConnector,
    schema_name: str,
    name: str,
    kind: DbObjectKind,
    signature: str | None = None,
) -> DbRoutineDetail:
    eng = self.capabilities.engine
    target = quote_table(schema_name, name, eng)
    try:
        async with self._pool.acquire() as conn, conn.cursor() as cur:
            if kind == "function":
                await cur.execute(
                    "SELECT ROUTINE_TYPE, DTD_IDENTIFIER FROM information_schema.ROUTINES "
                    "WHERE ROUTINE_SCHEMA = %s AND ROUTINE_NAME = %s LIMIT 1",
                    (schema_name, name),
                )
                meta = await cur.fetchone()
                rtype = str(meta[0]) if meta else "FUNCTION"
                await cur.execute(f"SHOW CREATE {rtype} {target}")
                row = await cur.fetchone()
                ddl = str(row[2]) if row and len(row) > 2 and row[2] else ""
                return DbRoutineDetail(
                    schema_name=schema_name, name=name, kind="function",
                    language="SQL", return_type=str(meta[1]) if meta and meta[1] else None, ddl=ddl,
                )
            if kind == "trigger":
                await cur.execute(f"SHOW CREATE TRIGGER {target}")
                row = await cur.fetchone()
                ddl = str(row[2]) if row and len(row) > 2 and row[2] else ""
                return DbRoutineDetail(schema_name=schema_name, name=name, kind="trigger", ddl=ddl)
    except MY_ERRORS as exc:
        raise _my_error(exc, f"Could not inspect {schema_name}.{name}.") from None
    raise AppError(ErrorCode.invalid_request, f"Unsupported routine kind {kind}.")


async def _my_list_schema_columns(self: MySqlConnector, schema_name: str) -> dict[str, list[DbColumnInfo]]:
    try:
        async with self._pool.acquire() as conn, conn.cursor() as cur:
            await cur.execute(
                """
                SELECT TABLE_NAME, COLUMN_NAME, COLUMN_TYPE, IS_NULLABLE, COLUMN_DEFAULT, COLUMN_KEY
                FROM information_schema.COLUMNS
                WHERE TABLE_SCHEMA = %s
                ORDER BY TABLE_NAME, ORDINAL_POSITION
                """,
                (schema_name,),
            )
            rows = await cur.fetchall()
    except MY_ERRORS as exc:
        raise _my_error(exc, "Could not list schema columns.") from None
    out: dict[str, list[DbColumnInfo]] = {}
    for tbl, col, ctype, nullable, dflt, ckey in rows:
        out.setdefault(str(tbl), []).append(DbColumnInfo(
            name=str(col), data_type=str(ctype), nullable=(str(nullable).upper() == "YES"),
            default=str(dflt) if dflt is not None else None, is_pk=(str(ckey) == "PRI"),
        ))
    return out


async def _my_table_action(self: MySqlConnector, request: DbTableActionRequest) -> DbTableActionResult:
    eng = self.capabilities.engine
    target = quote_table(request.schema_name, request.name, eng)
    act = request.action
    if act == "truncate":
        stmts, msg = [f"TRUNCATE TABLE {target};"], f"Truncated {target}."
    elif act == "vacuum_analyze":
        stmts, msg = [f"ANALYZE TABLE {target};"], f"Analyzed {target}."
    elif act == "add_column":
        if not request.column_name or not request.data_type:
            raise AppError(ErrorCode.invalid_request, "Column name and data type are required.")
        clause = f"ALTER TABLE {target} ADD COLUMN {quote_ident(request.column_name, eng)} {validate_ddl_type(request.data_type)}"
        if request.default_expr and request.default_expr.strip():
            clause += f" DEFAULT {validate_default_expr(request.default_expr)}"
        if not request.nullable:
            clause += " NOT NULL"
        stmts, msg = [clause + ";"], f"Added column {request.column_name}."
    elif act == "drop_column":
        if not request.column_name:
            raise AppError(ErrorCode.invalid_request, "Column name is required.")
        stmts, msg = [f"ALTER TABLE {target} DROP COLUMN {quote_ident(request.column_name, eng)};"], (
            f"Dropped column {request.column_name}."
        )
    elif act == "rename_column":
        if not request.column_name or not request.new_name:
            raise AppError(ErrorCode.invalid_request, "Current and new column names are required.")
        stmts, msg = [(
            f"ALTER TABLE {target} RENAME COLUMN {quote_ident(request.column_name, eng)} "
            f"TO {quote_ident(request.new_name, eng)};"
        )], f"Renamed column {request.column_name} to {request.new_name}."
    elif act == "add_index":
        if not request.index_columns:
            raise AppError(ErrorCode.invalid_request, "Pick at least one column for the index.")
        idx_name = request.index_name or f"idx_{request.name}_{'_'.join(request.index_columns)}"
        cols = ", ".join(quote_ident(c, eng) for c in request.index_columns)
        uniq = "UNIQUE " if request.index_unique else ""
        stmts, msg = [f"CREATE {uniq}INDEX {quote_ident(idx_name, eng)} ON {target} ({cols});"], (
            f"Created index {idx_name}."
        )
    elif act == "drop_index":
        if not request.index_name:
            raise AppError(ErrorCode.invalid_request, "Index name is required.")
        stmts, msg = [f"DROP INDEX {quote_ident(request.index_name, eng)} ON {target};"], (
            f"Dropped index {request.index_name}."
        )
    else:
        raise AppError(ErrorCode.invalid_request, f"Action {act} is not supported for {eng}.")

    if request.dry_run:
        return DbTableActionResult(dry_run=True, executed=False, statements=stmts, message="Preview ready.")
    if self._read_only:
        raise AppError(ErrorCode.db_read_only, "This connection is read only. Schema/data actions are blocked.")
    try:
        async with self._pool.acquire() as conn, conn.cursor() as cur:
            for s in stmts:
                await cur.execute(s)
            await conn.commit()
    except MY_ERRORS as exc:
        raise _my_error(exc, f"Action {act} failed.") from None
    return DbTableActionResult(dry_run=False, executed=True, statements=stmts, message=msg)


async def _my_search_data(self: MySqlConnector, request: DbSearchDataRequest) -> DbSearchDataResponse:
    started = time.monotonic()
    eng = self.capabilities.engine
    hits: list[DbSearchDataHit] = []
    scanned = 0
    truncated = False
    needle = f"%{request.query}%"
    try:
        cols_by_table = await self.list_schema_columns(request.schema_name)
        tables = sorted(cols_by_table.keys())
        if len(tables) > request.max_tables:
            truncated = True
            tables = tables[: request.max_tables]
        async with self._pool.acquire() as conn, conn.cursor() as cur:
            await self._try_timeout(cur)
            for tname in tables:
                scanned += 1
                cols = cols_by_table[tname]
                pk_cols = [c.name for c in cols if c.is_pk]
                searchable = [
                    c.name for c in cols
                    if any(k in c.data_type.lower() for k in ("char", "text", "json", "enum"))
                ]
                if not searchable:
                    continue
                target = quote_table(request.schema_name, tname, eng)
                sel_cols = list(dict.fromkeys([*pk_cols, *searchable]))
                sel_sql = ", ".join(quote_ident(c, eng) for c in sel_cols)
                if request.case_sensitive:
                    conds = " OR ".join(f"CAST({quote_ident(c, eng)} AS CHAR) LIKE BINARY %s" for c in searchable)
                else:
                    conds = " OR ".join(f"LOWER(CAST({quote_ident(c, eng)} AS CHAR)) LIKE LOWER(%s)" for c in searchable)
                await cur.execute(
                    f"SELECT {sel_sql} FROM {target} WHERE {conds} LIMIT {request.max_hits_per_table}",
                    tuple([needle] * len(searchable)),
                )
                rows = await cur.fetchall()
                cmp_q = request.query if request.case_sensitive else request.query.lower()
                for row in rows:
                    row_map = dict(zip(sel_cols, row, strict=False))
                    pk_obj = {k: serialize_cell(row_map[k]) for k in pk_cols}
                    for col in searchable:
                        val = row_map[col]
                        if val is None:
                            continue
                        sval = str(val)
                        hay = sval if request.case_sensitive else sval.lower()
                        if cmp_q in hay:
                            hits.append(DbSearchDataHit(
                                schema_name=request.schema_name, table=tname, column=col,
                                pk=pk_obj, preview=sval[:200],
                            ))
                            break
    except MY_ERRORS as exc:
        raise _my_error(exc, "Search across database failed.") from None
    return DbSearchDataResponse(
        hits=hits, tables_scanned=scanned, truncated=truncated,
        duration_ms=round((time.monotonic() - started) * 1000, 1),
    )


MySqlConnector.describe_routine = _my_describe_routine  # type: ignore[method-assign]
MySqlConnector.list_schema_columns = _my_list_schema_columns  # type: ignore[method-assign]
MySqlConnector.table_action = _my_table_action  # type: ignore[method-assign]
MySqlConnector.search_data = _my_search_data  # type: ignore[method-assign]
