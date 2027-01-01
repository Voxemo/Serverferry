"""ClickHouse connector over the native TCP protocol via asynch (Apache 2.0).

Uses zero HTTP client libraries so Serverferry's strict no-outbound/no-HTTP invariant stays intact.
Read-only mode enforces ClickHouse's `readonly=1` setting server-side.
"""

import asyncio
import json
import re
import time
import uuid
from collections.abc import AsyncIterator
from contextlib import suppress
from typing import Any

import asynch
from asynch.errors import Error as ClickHouseError

from app.errors import AppError
from app.schemas import (
    DbActiveQuery,
    DbBrowseRequest,
    DbCapabilities,
    DbColumnInfo,
    DbConstraintInfo,
    DbEditsPreview,
    DbEditsRequest,
    DbEditsResult,
    DbErGraph,
    DbExplainResult,
    DbExportRequest,
    DbFilter,
    DbImportRequest,
    DbImportResult,
    DbObjectKind,
    DbObjectSummary,
    DbQueryResult,
    DbResultColumn,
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
    format_html_table,
    format_insert_statements,
    is_mutating_statement,
    quote_ident,
    serialize_cell,
)
from app.ssh.root_runner import RootRunner

CH_ERRORS = (ClickHouseError, OSError, TimeoutError, RuntimeError, ValueError)
_SAFE_TYPE_NAME = re.compile(r"^[A-Za-z0-9_(),\s'<>]+$")


def _ch_error(exc: Exception, fallback: str = "ClickHouse query failed.") -> AppError:
    if isinstance(exc, AppError):
        return exc
    msg = str(exc)[-1500:]
    low = msg.lower()
    if "readonly" in low or "read-only" in low or "cannot execute query in readonly mode" in low:
        return AppError(
            ErrorCode.db_read_only,
            "This connection is read only. ClickHouse refused the write query.",
            hint="Switch to Read/Write mode only when you intend to modify data.",
            detail=msg or None,
        )
    if "authentication failed" in low or "password is incorrect" in low:
        return AppError(ErrorCode.db_connection_failed, "ClickHouse did not accept this user name or password.")
    if "unknown database" in low:
        return AppError(ErrorCode.db_connection_failed, "This ClickHouse database does not exist.", detail=msg)
    if "query was cancelled" in low or "cancel" in low:
        return AppError(ErrorCode.db_query_cancelled, "The ClickHouse query was cancelled.", detail=msg or None)
    return AppError(ErrorCode.db_query_failed, fallback, detail=msg or None)


def _quote_ch_ident(name: str) -> str:
    if "\0" in name:
        raise AppError(ErrorCode.invalid_request, "Identifier cannot contain a NUL character.")
    return "`" + name.replace("`", "``") + "`"


def _quote_ch_table(database: str, table: str) -> str:
    return f"{_quote_ch_ident(database)}.{_quote_ch_ident(table)}"


def _ch_settings(read_only: bool) -> dict[str, Any]:
    return {
        "max_execution_time": 60,
        "readonly": 1 if read_only else 0,
    }


def _prep_cur(cur: Any, read_only: bool, query_id: str | None = None) -> None:
    cur.set_settings(_ch_settings(read_only))
    if query_id:
        cur.set_query_id(query_id)


class ClickHouseConnector(DbConnector):
    capabilities = DbCapabilities(
        engine="clickhouse",
        supports_sql=True,
        supports_transactions=False,
        supports_explain=True,
        supports_fk=False,
        supports_ddl=True,
        supports_cancel=True,
        supports_dump=False,
        supports_edit=False,
    )

    def __init__(
        self,
        target: DbConnectTarget,
        local_port: int,
        conn: asynch.Connection,
        server_version: str | None,
    ) -> None:
        self._target = target
        self._local_port = local_port
        self._conn = conn
        self._lock = asyncio.Lock()
        self._read_only = target.read_only
        self.server_version = server_version
        self._running: dict[str, str] = {}

    @classmethod
    async def open(cls, target: DbConnectTarget, local_port: int) -> "ClickHouseConnector":
        conn = asynch.connect(
            host="127.0.0.1",
            port=local_port,
            database=target.database,
            user=target.username or "default",
            password=target.password,
            connect_timeout=12,
            send_receive_timeout=60,
        )
        try:
            await conn.connect()
        except CH_ERRORS as exc:
            raise _ch_error(exc, "Could not connect to ClickHouse.") from None
        version: str | None = None
        try:
            async with conn.cursor() as cur:
                _prep_cur(cur, True)
                await cur.execute("SELECT version()")
                row = await cur.fetchone()
                if row:
                    version = f"ClickHouse {row[0]}"
        except CH_ERRORS as exc:
            with suppress(Exception):
                await conn.close()
            raise _ch_error(exc, "Could not verify the ClickHouse connection.") from None
        return cls(target, local_port, conn, version)

    async def _temp_conn(self) -> asynch.Connection:
        conn = asynch.connect(
            host="127.0.0.1",
            port=self._local_port,
            database=self._target.database,
            user=self._target.username or "default",
            password=self._target.password,
            connect_timeout=10,
            send_receive_timeout=30,
        )
        await conn.connect()
        return conn

    async def close(self) -> None:
        with suppress(Exception):
            await self._conn.close()

    async def set_read_only(self, read_only: bool) -> None:
        self._read_only = read_only

    async def list_objects(self) -> DbSchemaObjects:
        try:
            async with self._lock, self._conn.cursor() as cur:
                _prep_cur(cur, self._read_only)
                await cur.execute("SELECT name FROM system.databases ORDER BY name")
                databases = [str(r[0]) for r in await cur.fetchall()]
                _prep_cur(cur, self._read_only)
                await cur.execute(
                    """
                    SELECT database, name, engine, total_rows, total_bytes
                    FROM system.tables
                    WHERE database = %(db)s
                    ORDER BY name
                    """,
                    {"db": self._target.database},
                )
                rows = await cur.fetchall()
        except CH_ERRORS as exc:
            raise _ch_error(exc, "Could not list ClickHouse tables.") from None

        objects: list[DbObjectSummary] = []
        for db_name, name, engine, total_rows, total_bytes in rows:
            eng = str(engine or "")
            if eng == "MaterializedView":
                kind: DbObjectKind = "materialized_view"
            elif "View" in eng:
                kind = "view"
            else:
                kind = "table"
            objects.append(DbObjectSummary(
                schema_name=str(db_name),
                name=str(name),
                kind=kind,
                row_estimate=int(total_rows) if total_rows is not None else None,
                total_bytes=int(total_bytes) if total_bytes is not None else None,
            ))
        return DbSchemaObjects(
            database=self._target.database,
            databases=databases,
            schemas=[self._target.database],
            objects=objects,
        )

    async def describe_table(self, schema_name: str, table: str) -> DbTableStructure:
        db = schema_name or self._target.database
        try:
            async with self._lock, self._conn.cursor() as cur:
                _prep_cur(cur, self._read_only)
                await cur.execute(
                    """
                    SELECT name, type, default_expression, is_in_primary_key, is_in_sorting_key, comment
                    FROM system.columns
                    WHERE database = %(db)s AND table = %(tbl)s
                    ORDER BY position
                    """,
                    {"db": db, "tbl": table},
                )
                col_rows = await cur.fetchall()
                if not col_rows:
                    raise AppError(ErrorCode.not_found, f"Table {db}.{table} does not exist.")
                _prep_cur(cur, self._read_only)
                await cur.execute(
                    """
                    SELECT engine, total_rows, total_bytes
                    FROM system.tables
                    WHERE database = %(db)s AND name = %(tbl)s
                    """,
                    {"db": db, "tbl": table},
                )
                tbl_row = await cur.fetchone()
                _prep_cur(cur, self._read_only)
                await cur.execute(f"SHOW CREATE TABLE {_quote_ch_table(db, table)}")
                ddl_row = await cur.fetchone()
        except CH_ERRORS as exc:
            raise _ch_error(exc, f"Could not inspect {db}.{table}.") from None

        columns: list[DbColumnInfo] = []
        primary_key: list[str] = []
        for col_name, col_type, default_expr, in_pk, _in_sort, comment in col_rows:
            type_str = str(col_type)
            is_pk = bool(in_pk)
            if is_pk:
                primary_key.append(str(col_name))
            columns.append(DbColumnInfo(
                name=str(col_name),
                data_type=type_str,
                nullable=type_str.startswith("Nullable("),
                default=str(default_expr) if default_expr else None,
                is_pk=is_pk,
                comment=str(comment) if comment else None,
            ))

        eng = str(tbl_row[0]) if tbl_row else ""
        kind: DbObjectKind = (
            "materialized_view" if eng == "MaterializedView"
            else "view" if "View" in eng
            else "table"
        )
        constraints: list[DbConstraintInfo] = []
        if primary_key:
            constraints.append(DbConstraintInfo(
                name="PRIMARY KEY",
                kind="PRIMARY KEY",
                definition=f"PRIMARY KEY ({', '.join(primary_key)})",
            ))
        return DbTableStructure(
            schema_name=db,
            name=table,
            kind=kind,
            columns=columns,
            primary_key=primary_key,
            foreign_keys=[],
            referenced_by=[],
            indexes=[],
            constraints=constraints,
            ddl=str(ddl_row[0]) if ddl_row else "",
            row_estimate=int(tbl_row[1]) if tbl_row and tbl_row[1] is not None else None,
            total_bytes=int(tbl_row[2]) if tbl_row and tbl_row[2] is not None else None,
        )

    async def er_graph(self, schema_name: str) -> DbErGraph:
        return DbErGraph(
            schema_name=schema_name or self._target.database,
            tables=[],
            edges=[],
            mermaid="erDiagram\n",
        )

    async def _allowed_columns(self, db: str, table: str) -> dict[str, str]:
        async with self._lock, self._conn.cursor() as cur:
            _prep_cur(cur, self._read_only)
            await cur.execute(
                "SELECT name, type FROM system.columns WHERE database = %(db)s AND table = %(tbl)s ORDER BY position",
                {"db": db, "tbl": table},
            )
            rows = await cur.fetchall()
        if not rows:
            raise AppError(ErrorCode.not_found, f"Table {db}.{table} does not exist.")
        return {str(name): str(col_type) for name, col_type in rows}

    def _build_where(
        self,
        filters: list[DbFilter],
        where_sql: str | None,
        allowed: dict[str, str],
    ) -> tuple[str, dict[str, Any]]:
        clauses: list[str] = []
        params: dict[str, Any] = {}
        for idx, flt in enumerate(filters):
            if flt.column not in allowed:
                raise AppError(ErrorCode.invalid_request, f"Unknown column {flt.column}.")
            col = _quote_ch_ident(flt.column)
            key = f"p{idx}"
            if flt.op == "is_null":
                clauses.append(f"{col} IS NULL")
            elif flt.op == "is_not_null":
                clauses.append(f"{col} IS NOT NULL")
            elif flt.op in ("=", "!=", ">", ">=", "<", "<="):
                clauses.append(f"{col} {flt.op} %({key})s")
                params[key] = flt.value
            elif flt.op == "like":
                clauses.append(f"toString({col}) LIKE %({key})s")
                params[key] = str(flt.value or "")
            elif flt.op == "ilike":
                clauses.append(f"lower(toString({col})) LIKE lower(%({key})s)")
                params[key] = str(flt.value or "")
            elif flt.op in ("in", "not_in"):
                raw = flt.value if isinstance(flt.value, list) else [v.strip() for v in str(flt.value or "").split(",")]
                op_kw = "IN" if flt.op == "in" else "NOT IN"
                clauses.append(f"toString({col}) {op_kw} %({key})s")
                params[key] = tuple(str(v) for v in raw)
        if where_sql and where_sql.strip():
            # Reject obvious stacked statements inside free-form filter box.
            if ";" in where_sql or "--" in where_sql or "/*" in where_sql:
                raise AppError(ErrorCode.invalid_request, "Filter WHERE clause cannot contain ';', '--', or '/*'.")
            clauses.append(f"({where_sql.strip()})")
        return (" WHERE " + " AND ".join(clauses)) if clauses else "", params

    async def browse_rows(self, request: DbBrowseRequest) -> DbQueryResult:
        db = request.schema_name or self._target.database
        t0 = time.monotonic()
        try:
            allowed = await self._allowed_columns(db, request.table)
            where, params = self._build_where(request.filters, request.where_sql, allowed)
            order_parts: list[str] = []
            for sort in request.sorts:
                if sort.column not in allowed:
                    raise AppError(ErrorCode.invalid_request, f"Unknown sort column {sort.column}.")
                direction = "DESC" if sort.direction == "desc" else "ASC"
                order_parts.append(f"{_quote_ch_ident(sort.column)} {direction}")
            order = (" ORDER BY " + ", ".join(order_parts)) if order_parts else ""
            target = _quote_ch_table(db, request.table)
            col_list = ", ".join(_quote_ch_ident(c) for c in allowed)
            fetch_limit = request.limit + 1
            sql = f"SELECT {col_list} FROM {target}{where}{order} LIMIT {fetch_limit} OFFSET {request.offset}"
            async with self._lock, self._conn.cursor() as cur:
                _prep_cur(cur, True)
                await cur.execute(sql, params)
                raw_rows = await cur.fetchall()
                total: int | None = None
                if request.count_exact:
                    _prep_cur(cur, True)
                    await cur.execute(f"SELECT count() FROM {target}{where}", params)
                    cnt = await cur.fetchone()
                    total = int(cnt[0]) if cnt else 0
        except CH_ERRORS as exc:
            raise _ch_error(exc, f"Could not browse {db}.{request.table}.") from None

        has_more = len(raw_rows) > request.limit
        trimmed = raw_rows[: request.limit]
        columns = [DbResultColumn(name=name, data_type=col_type) for name, col_type in allowed.items()]
        rows = [[serialize_cell(v) for v in row] for row in trimmed]
        return DbQueryResult(
            columns=columns,
            rows=rows,
            row_count=len(rows),
            total_count=total,
            has_more=has_more,
            duration_ms=round((time.monotonic() - t0) * 1000, 2),
            command_tag="SELECT",
        )

    async def preview_edits(self, request: DbEditsRequest) -> DbEditsPreview:
        raise AppError(
            ErrorCode.invalid_request,
            "Inline row editing is disabled for ClickHouse.",
            hint="ClickHouse is designed for append-mostly analytics. Use the SQL Console for INSERT or ALTER.",
        )

    async def commit_edits(self, request: DbEditsRequest) -> DbEditsResult:
        raise AppError(
            ErrorCode.invalid_request,
            "Inline row editing is disabled for ClickHouse.",
            hint="ClickHouse is designed for append-mostly analytics. Use the SQL Console for INSERT or ALTER.",
        )

    async def run_statement(self, sql: str, *, limit: int = 500, query_id: str | None = None) -> DbQueryResult:
        if self._read_only and is_mutating_statement(sql, "clickhouse"):
            raise AppError(
                ErrorCode.db_read_only,
                "This connection is read only. Write statements are blocked.",
                hint="Switch to Read/Write mode only when you intend to modify data.",
            )
        ch_qid = f"sf_{uuid.uuid4().hex[:16]}"
        if query_id:
            self._running[query_id] = ch_qid
        t0 = time.monotonic()
        try:
            async with self._lock, self._conn.cursor() as cur:
                _prep_cur(cur, self._read_only, ch_qid)
                await cur.execute(sql)
                desc = cur.description
                if desc:
                    all_rows = await cur.fetchall()
                    truncated = len(all_rows) > limit
                    trimmed = all_rows[:limit]
                    columns = [
                        DbResultColumn(name=str(col[0]), data_type=str(col[1] or "any"))
                        for col in desc
                    ]
                    rows = [[serialize_cell(v) for v in row] for row in trimmed]
                    return DbQueryResult(
                        columns=columns,
                        rows=rows,
                        row_count=len(rows),
                        has_more=truncated,
                        truncated=truncated,
                        duration_ms=round((time.monotonic() - t0) * 1000, 2),
                        command_tag="SELECT",
                        query_id=query_id,
                    )
                return DbQueryResult(
                    columns=[],
                    rows=[],
                    row_count=0,
                    duration_ms=round((time.monotonic() - t0) * 1000, 2),
                    command_tag="OK",
                    query_id=query_id,
                )
        except CH_ERRORS as exc:
            raise _ch_error(exc) from None
        finally:
            if query_id:
                self._running.pop(query_id, None)

    async def cancel_query(self, query_id: str) -> bool:
        ch_qid = self._running.get(query_id)
        if not ch_qid:
            return False
        return await self.terminate_query(ch_qid, terminate=False)

    async def count_matches(self, count_sql: str) -> int | None:
        try:
            async with self._lock, self._conn.cursor() as cur:
                _prep_cur(cur, True)
                await cur.execute(count_sql)
                row = await cur.fetchone()
                return int(row[0]) if row else None
        except CH_ERRORS:
            return None

    async def explain(self, sql: str, *, analyze: bool = False) -> DbExplainResult:
        verb = "EXPLAIN PIPELINE" if analyze else "EXPLAIN"
        try:
            async with self._lock, self._conn.cursor() as cur:
                _prep_cur(cur, self._read_only)
                await cur.execute(f"{verb} {sql}")
                rows = await cur.fetchall()
            raw = "\n".join(str(r[0]) for r in rows)
            return DbExplainResult(plan=None, raw=raw)
        except CH_ERRORS as exc:
            raise _ch_error(exc, "ClickHouse EXPLAIN failed.") from None

    async def active_queries(self) -> list[DbActiveQuery]:
        try:
            async with self._lock, self._conn.cursor() as cur:
                _prep_cur(cur, True)
                await cur.execute(
                    """
                    SELECT query_id, user, current_database, elapsed, toString(address), query
                    FROM system.processes
                    ORDER BY elapsed DESC
                    LIMIT 100
                    """,
                )
                rows = await cur.fetchall()
        except CH_ERRORS as exc:
            raise _ch_error(exc, "Could not read system.processes.") from None
        out: list[DbActiveQuery] = []
        for qid, user, db, elapsed, addr, query in rows:
            out.append(DbActiveQuery(
                pid=str(qid),
                username=str(user) if user else None,
                database=str(db) if db else None,
                state="active",
                duration_seconds=round(float(elapsed), 3) if elapsed is not None else None,
                client_addr=str(addr) if addr else None,
                query=str(query or "")[:2000],
            ))
        return out

    async def terminate_query(self, pid: str, *, terminate: bool = False) -> bool:
        if not re.fullmatch(r"[A-Za-z0-9_.\-:]+", pid):
            return False
        tmp = await self._temp_conn()
        try:
            async with tmp.cursor() as cur:
                # Kill query runs over a dedicated connection using parameterized literal escaping.
                safe_id = pid.replace("'", "")
                _prep_cur(cur, False)
                await cur.execute(f"KILL QUERY WHERE query_id = '{safe_id}'")
            return True
        except CH_ERRORS:
            return False
        finally:
            with suppress(Exception):
                await tmp.close()

    async def stream_export(self, request: DbExportRequest) -> AsyncIterator[bytes]:
        if request.sql:
            if self._read_only and is_mutating_statement(request.sql, "clickhouse"):
                raise AppError(ErrorCode.db_read_only, "Export query must be read only.")
            sql = request.sql
            schema = request.schema_name or self._target.database
            table = request.table or "export"
        elif request.table:
            schema = request.schema_name or self._target.database
            table = request.table
            allowed = await self._allowed_columns(schema, table)
            where, params = self._build_where(request.filters, request.where_sql, allowed)
            order_parts = []
            for sort in request.sorts:
                if sort.column not in allowed:
                    raise AppError(ErrorCode.invalid_request, f"Unknown sort column {sort.column}.")
                order_parts.append(f"{_quote_ch_ident(sort.column)} {'DESC' if sort.direction == 'desc' else 'ASC'}")
            order = (" ORDER BY " + ", ".join(order_parts)) if order_parts else ""
            col_list = ", ".join(_quote_ch_ident(c) for c in allowed)
            sql = f"SELECT {col_list} FROM {_quote_ch_table(schema, table)}{where}{order}"
            # Inline no user params when executing export via cursor — pass params separately below.
            async for chunk in self._yield_export(sql, params, request, schema, table):
                yield chunk
            return
        else:
            raise AppError(ErrorCode.invalid_request, "Choose a table or provide a SQL query to export.")

        async for chunk in self._yield_export(sql, None, request, schema, table):
            yield chunk

    async def _yield_export(
        self,
        sql: str,
        params: dict[str, Any] | None,
        request: DbExportRequest,
        schema: str,
        table: str,
    ) -> AsyncIterator[bytes]:
        tmp = await self._temp_conn()
        try:
            async with tmp.cursor() as cur:
                _prep_cur(cur, True)
                await cur.execute(sql, params or {})
                cols = [str(d[0]) for d in (cur.description or [])]
                fmt = request.format
                if fmt in ("csv", "tsv"):
                    delim = "," if fmt == "csv" else "\t"
                    yield format_csv_row(cols, delimiter=delim, neutralize=request.neutralize_formulas).encode("utf-8")
                    while True:
                        batch = await cur.fetchmany(500)
                        if not batch:
                            break
                        yield "".join(
                            format_csv_row(row, delimiter=delim, neutralize=request.neutralize_formulas)
                            for row in batch
                        ).encode("utf-8")
                elif fmt == "json":
                    yield b"[\n"
                    first = True
                    while True:
                        batch = await cur.fetchmany(500)
                        if not batch:
                            break
                        for row in batch:
                            obj = {col: serialize_cell(val) for col, val in zip(cols, row, strict=False)}
                            prefix = b"" if first else b",\n"
                            first = False
                            yield prefix + json.dumps(obj, ensure_ascii=False).encode("utf-8")
                    yield b"\n]\n"
                elif fmt == "jsonl":
                    while True:
                        batch = await cur.fetchmany(500)
                        if not batch:
                            break
                        yield "".join(
                            json.dumps(
                                {col: serialize_cell(val) for col, val in zip(cols, row, strict=False)},
                                ensure_ascii=False,
                            ) + "\n"
                            for row in batch
                        ).encode("utf-8")
                elif fmt in ("html", "ascii"):
                    raw = await cur.fetchall()
                    rows = [[serialize_cell(v) for v in row] for row in raw]
                    text = (
                        format_html_table(cols, rows)
                        if fmt == "html"
                        else format_ascii_table(cols, rows)
                    )
                    yield text.encode("utf-8")
                else:  # sql
                    while True:
                        batch = await cur.fetchmany(request.batch_size)
                        if not batch:
                            break
                        stmts = format_insert_statements(
                            schema, table, cols, batch,
                            engine="clickhouse", batch_size=request.batch_size,
                            on_conflict_nothing=False,
                        )
                        yield ("\n".join(stmts) + "\n").encode("utf-8")
        except CH_ERRORS as exc:
            raise _ch_error(exc, "ClickHouse export failed.") from None
        finally:
            with suppress(Exception):
                await tmp.close()

    async def stream_dump_command(self, runner: RootRunner, schema_name: str | None = None) -> tuple[str, str]:
        raise AppError(
            ErrorCode.invalid_request,
            "Native dump files are not supported for ClickHouse.",
            hint="Use Export to CSV, JSONL, or SQL INSERT instead.",
        )

    async def import_rows(self, request: DbImportRequest) -> DbImportResult:
        raise AppError(
            ErrorCode.invalid_request,
            "Bulk CSV/JSON import UI is disabled for ClickHouse.",
            hint="Use INSERT statements in the SQL Console.",
        )


# Keep unused quote_ident reference tidy if needed by subclasses.
_ = quote_ident


async def _ch_list_schema_columns(self: ClickHouseConnector, schema_name: str) -> dict[str, list[DbColumnInfo]]:
    db = schema_name or self._target.database
    try:
        async with self._lock, self._conn.cursor() as cur:
            _prep_cur(cur, True)
            await cur.execute(
                """
                SELECT table, name, type, default_expression, is_in_primary_key
                FROM system.columns
                WHERE database = %(db)s
                ORDER BY table, position
                """,
                {"db": db},
            )
            rows = await cur.fetchall()
    except CH_ERRORS as exc:
        raise _ch_error(exc, "Could not list ClickHouse columns.") from None
    out: dict[str, list[DbColumnInfo]] = {}
    for tbl, name, col_type, default_expr, in_pk in rows:
        tstr = str(col_type)
        out.setdefault(str(tbl), []).append(DbColumnInfo(
            name=str(name), data_type=tstr, nullable=tstr.startswith("Nullable("),
            default=str(default_expr) if default_expr else None, is_pk=bool(in_pk),
        ))
    return out


async def _ch_table_action(self: ClickHouseConnector, request: DbTableActionRequest) -> DbTableActionResult:
    if request.action != "truncate":
        raise AppError(ErrorCode.invalid_request, f"Action {request.action} is not supported for ClickHouse.")
    target = _quote_ch_table(request.schema_name or self._target.database, request.name)
    stmts = [f"TRUNCATE TABLE {target};"]
    if request.dry_run:
        return DbTableActionResult(dry_run=True, executed=False, statements=stmts, message="Preview ready.")
    if self._read_only:
        raise AppError(ErrorCode.db_read_only, "This connection is read only.")
    try:
        async with self._lock, self._conn.cursor() as cur:
            _prep_cur(cur, False)
            await cur.execute(f"TRUNCATE TABLE {target}")
    except CH_ERRORS as exc:
        raise _ch_error(exc, "ClickHouse truncate failed.") from None
    return DbTableActionResult(dry_run=False, executed=True, statements=stmts, message=f"Truncated {target}.")


async def _ch_search_data(self: ClickHouseConnector, request: DbSearchDataRequest) -> DbSearchDataResponse:
    started = time.monotonic()
    db = request.schema_name or self._target.database
    hits: list[DbSearchDataHit] = []
    scanned = 0
    truncated = False
    try:
        cols_by_table = await self.list_schema_columns(db)
        tables = sorted(cols_by_table.keys())
        if len(tables) > request.max_tables:
            truncated = True
            tables = tables[: request.max_tables]
        needle = f"%{request.query}%"
        for tname in tables:
            scanned += 1
            searchable = [c.name for c in cols_by_table[tname] if "String" in c.data_type or "UUID" in c.data_type]
            if not searchable:
                continue
            target = _quote_ch_table(db, tname)
            sel = ", ".join(_quote_ch_ident(c) for c in searchable)
            if request.case_sensitive:
                conds = " OR ".join(f"toString({_quote_ch_ident(c)}) LIKE %(q)s" for c in searchable)
            else:
                conds = " OR ".join(f"lower(toString({_quote_ch_ident(c)})) LIKE lower(%(q)s)" for c in searchable)
            async with self._lock, self._conn.cursor() as cur:
                _prep_cur(cur, True)
                await cur.execute(
                    f"SELECT {sel} FROM {target} WHERE {conds} LIMIT {request.max_hits_per_table}",
                    {"q": needle},
                )
                rows = await cur.fetchall()
            cmp_q = request.query if request.case_sensitive else request.query.lower()
            for r in rows:
                for col, val in zip(searchable, r, strict=False):
                    sval = str(val or "")
                    if cmp_q in (sval if request.case_sensitive else sval.lower()):
                        hits.append(DbSearchDataHit(schema_name=db, table=tname, column=col, pk={}, preview=sval[:200]))
                        break
    except CH_ERRORS as exc:
        raise _ch_error(exc, "ClickHouse search failed.") from None
    return DbSearchDataResponse(
        hits=hits, tables_scanned=scanned, truncated=truncated,
        duration_ms=round((time.monotonic() - started) * 1000, 1),
    )


ClickHouseConnector.list_schema_columns = _ch_list_schema_columns  # type: ignore[method-assign]
ClickHouseConnector.table_action = _ch_table_action  # type: ignore[method-assign]
ClickHouseConnector.search_data = _ch_search_data  # type: ignore[method-assign]
