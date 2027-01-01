"""PostgreSQL connector built on asyncpg. Works over an SSH TCP tunnel with zero exposed DB ports."""

import asyncio
import csv
import io
import json
import re
import time
from collections.abc import AsyncIterator
from contextlib import suppress
from datetime import date, datetime
from decimal import Decimal
from shlex import quote
from typing import Any
from uuid import UUID

import asyncpg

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

STATEMENT_TIMEOUT_MS = 30_000
LOCK_TIMEOUT_MS = 5_000
MAX_CELL_PREVIEW = 50_000
SAFE_PG_NAME = re.compile(r"^[A-Za-z0-9_.\-$ ]{1,128}$")


def _pg_error(exc: Exception, fallback: str = "Database query failed.") -> AppError:
    if isinstance(exc, AppError):
        return exc
    if isinstance(exc, asyncpg.ReadOnlySQLTransactionError):
        return AppError(
            ErrorCode.db_read_only,
            "This connection is read only. Postgres refused the change.",
            hint="Switch to Read/Write mode only when you intend to modify data.",
            detail=str(exc),
        )
    if isinstance(exc, asyncpg.QueryCanceledError):
        return AppError(
            ErrorCode.db_query_cancelled,
            "The query was cancelled or hit the timeout.",
            detail=str(exc),
        )
    if isinstance(exc, asyncpg.InvalidPasswordError):
        return AppError(
            ErrorCode.db_connection_failed,
            "Postgres did not accept this user name or password.",
        )
    if isinstance(exc, asyncpg.InvalidCatalogNameError):
        return AppError(
            ErrorCode.db_connection_failed,
            "This database does not exist on the server.",
            detail=str(exc),
        )
    return AppError(
        ErrorCode.db_query_failed,
        fallback,
        detail=str(exc)[-2000:] or None,
    )


def _coerce_for_type(value: Any, data_type: str) -> Any:
    """Convert JSON-decoded values from the browser into native Python types expected by asyncpg."""
    if value is None:
        return None
    dt = data_type.lower()
    if dt in ("boolean", "bool"):
        if isinstance(value, bool):
            return value
        if isinstance(value, str):
            low = value.strip().lower()
            if low in ("true", "t", "1", "yes"):
                return True
            if low in ("false", "f", "0", "no"):
                return False
        raise ValueError(f"Expected boolean, got {value!r}")
    if any(t in dt for t in ("smallint", "integer", "bigint", "int2", "int4", "int8")):
        if isinstance(value, bool):
            raise ValueError("Expected integer, got boolean")
        return int(value)
    if any(t in dt for t in ("numeric", "decimal")):
        return Decimal(str(value))
    if any(t in dt for t in ("real", "double", "float")):
        return float(value)
    if dt in ("json", "jsonb"):
        return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    if dt == "uuid":
        return value if isinstance(value, UUID) else UUID(str(value))
    if dt == "bytea":
        if isinstance(value, (bytes, bytearray)):
            return bytes(value)
        text = str(value)
        if text.startswith("\\x"):
            return bytes.fromhex(text[2:])
        return text.encode("utf-8")
    if dt == "date":
        return value if isinstance(value, date) else date.fromisoformat(str(value))
    if "timestamp" in dt:
        return value if isinstance(value, datetime) else datetime.fromisoformat(str(value))
    if dt.endswith("[]") or dt.startswith("_"):
        if isinstance(value, list):
            return value
        if isinstance(value, str):
            parsed = json.loads(value)
            if isinstance(parsed, list):
                return parsed
    return value if isinstance(value, str) else str(value)


PG_ERRORS = (asyncpg.PostgresError, OSError, TimeoutError)


def _affected_count(tag: str) -> int | None:
    match = re.search(r"(\d+)$", tag or "")
    return int(match.group(1)) if match else None


def _mermaid_ident(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9_]", "_", name)


class PostgresConnector(DbConnector):
    capabilities = DbCapabilities(engine="postgres")

    def __init__(self, target: DbConnectTarget, pool: asyncpg.Pool, server_version: str | None) -> None:
        self._target = target
        self._pool = pool
        self._read_only = target.read_only
        self.server_version = server_version
        self._running: dict[str, int] = {}

    @classmethod
    async def open(cls, target: DbConnectTarget, local_port: int) -> "PostgresConnector":
        try:
            pool = await asyncpg.create_pool(
                host="127.0.0.1",
                port=local_port,
                user=target.username,
                password=target.password,
                database=target.database,
                min_size=1,
                max_size=3,
                timeout=12,
                command_timeout=STATEMENT_TIMEOUT_MS / 1000,
                server_settings={
                    "application_name": "serverferry",
                    "statement_timeout": str(STATEMENT_TIMEOUT_MS),
                    "lock_timeout": str(LOCK_TIMEOUT_MS),
                },
            )
        except PG_ERRORS as exc:
            detail = str(exc)[-1000:] or None
            hint = None
            if "connection_lost" in (detail or "").lower():
                hint = "The SSH server may have refused port forwarding (AllowTcpForwarding no in sshd_config)."
            raise AppError(
                ErrorCode.db_connection_failed,
                _pg_error(exc, "Could not connect to PostgreSQL.").info.message,
                hint=hint,
                detail=detail,
            ) from None
        try:
            async with pool.acquire() as conn:
                version = await conn.fetchval("SELECT version()")
                await conn.execute(f"SET default_transaction_read_only = {'on' if target.read_only else 'off'}")
        except PG_ERRORS as exc:
            await pool.close()
            raise _pg_error(exc, "Connected, but failed to initialize PostgreSQL session.") from None
        short = str(version).split(" on ")[0] if version else None
        return cls(target, pool, short)

    async def _acquire_configured(self) -> tuple[asyncpg.Connection, None]:
        conn = await self._pool.acquire()
        mode = "on" if self._read_only else "off"
        await conn.execute(f"SET default_transaction_read_only = {mode}")
        return conn, None

    async def close(self) -> None:
        with suppress(Exception):
            await asyncio.wait_for(self._pool.close(), timeout=5)

    async def set_read_only(self, read_only: bool) -> None:
        self._read_only = read_only

    # --- introspection -----------------------------------------------------

    async def list_objects(self) -> DbSchemaObjects:
        try:
            async with self._pool.acquire() as conn:
                db_rows = await conn.fetch(
                    "SELECT datname FROM pg_database WHERE datistemplate = false ORDER BY datname"
                )
                schema_rows = await conn.fetch(
                    """
                    SELECT nspname FROM pg_namespace
                    WHERE nspname NOT LIKE 'pg_toast%' AND nspname NOT LIKE 'pg_temp%'
                      AND nspname <> 'pg_catalog' AND nspname <> 'information_schema'
                    ORDER BY nspname
                    """
                )
                obj_rows = await conn.fetch(
                    """
                    SELECT
                      n.nspname AS schema_name,
                      c.relname AS name,
                      CASE c.relkind
                        WHEN 'r' THEN 'table'
                        WHEN 'p' THEN 'table'
                        WHEN 'v' THEN 'view'
                        WHEN 'm' THEN 'materialized_view'
                        WHEN 'S' THEN 'sequence'
                      END AS kind,
                      CASE WHEN c.relkind IN ('r', 'p', 'm') THEN GREATEST(c.reltuples::bigint, 0) END AS row_estimate,
                      CASE WHEN c.relkind IN ('r', 'p', 'm') THEN pg_relation_size(c.oid) END AS size_bytes,
                      CASE WHEN c.relkind IN ('r', 'p', 'm') THEN pg_indexes_size(c.oid) END AS index_bytes,
                      CASE WHEN c.relkind IN ('r', 'p', 'm') THEN pg_total_relation_size(c.oid) END AS total_bytes
                    FROM pg_class c
                    JOIN pg_namespace n ON n.oid = c.relnamespace
                    WHERE c.relkind IN ('r', 'p', 'v', 'm', 'S')
                      AND n.nspname NOT IN ('pg_catalog', 'information_schema')
                      AND n.nspname NOT LIKE 'pg_toast%' AND n.nspname NOT LIKE 'pg_temp%'
                    ORDER BY n.nspname, kind, c.relname
                    """
                )
                fn_rows = await conn.fetch(
                    """
                    SELECT
                      n.nspname AS schema_name,
                      p.proname AS name,
                      l.lanname AS language,
                      pg_get_function_identity_arguments(p.oid) AS signature
                    FROM pg_proc p
                    JOIN pg_namespace n ON n.oid = p.pronamespace
                    JOIN pg_language l ON l.oid = p.prolang
                    WHERE n.nspname NOT IN ('pg_catalog', 'information_schema')
                      AND n.nspname NOT LIKE 'pg_toast%' AND n.nspname NOT LIKE 'pg_temp%'
                      AND p.prokind IN ('f', 'p')
                    ORDER BY n.nspname, p.proname
                    LIMIT 500
                    """
                )
                trig_rows = await conn.fetch(
                    """
                    SELECT
                      n.nspname AS schema_name,
                      t.tgname AS name,
                      c.relname AS table_name
                    FROM pg_trigger t
                    JOIN pg_class c ON c.oid = t.tgrelid
                    JOIN pg_namespace n ON n.oid = c.relnamespace
                    WHERE NOT t.tgisinternal
                      AND n.nspname NOT IN ('pg_catalog', 'information_schema')
                      AND n.nspname NOT LIKE 'pg_toast%' AND n.nspname NOT LIKE 'pg_temp%'
                    ORDER BY n.nspname, c.relname, t.tgname
                    LIMIT 500
                    """
                )
        except PG_ERRORS as exc:
            raise _pg_error(exc, "Could not list database objects.") from None

        items = [
            DbObjectSummary(
                schema_name=r["schema_name"],
                name=r["name"],
                kind=r["kind"],
                row_estimate=r["row_estimate"],
                size_bytes=r["size_bytes"],
                index_bytes=r["index_bytes"],
                total_bytes=r["total_bytes"],
            )
            for r in obj_rows
        ]
        items.extend(
            DbObjectSummary(
                schema_name=r["schema_name"],
                name=r["name"],
                kind="function",
                signature=r["signature"] or "",
                language=r["language"],
            )
            for r in fn_rows
        )
        items.extend(
            DbObjectSummary(
                schema_name=r["schema_name"],
                name=r["name"],
                kind="trigger",
                table_name=r["table_name"],
            )
            for r in trig_rows
        )

        return DbSchemaObjects(
            database=self._target.database,
            databases=[r["datname"] for r in db_rows],
            schemas=[r["nspname"] for r in schema_rows],
            objects=items,
        )

    async def _require_table(self, conn: asyncpg.Connection, schema_name: str, table: str) -> tuple[int, DbObjectKind]:
        row = await conn.fetchrow(
            """
            SELECT c.oid,
              CASE c.relkind
                WHEN 'r' THEN 'table'
                WHEN 'p' THEN 'table'
                WHEN 'v' THEN 'view'
                WHEN 'm' THEN 'materialized_view'
                WHEN 'S' THEN 'sequence'
              END AS kind
            FROM pg_class c
            JOIN pg_namespace n ON n.oid = c.relnamespace
            WHERE n.nspname = $1 AND c.relname = $2 AND c.relkind IN ('r', 'p', 'v', 'm', 'S')
            """,
            schema_name,
            table,
        )
        if not row:
            raise AppError(ErrorCode.not_found, f"{schema_name}.{table} does not exist.")
        return int(row["oid"]), row["kind"]

    async def _columns(self, conn: asyncpg.Connection, oid: int) -> list[DbColumnInfo]:
        rows = await conn.fetch(
            """
            SELECT
              a.attname AS name,
              pg_catalog.format_type(a.atttypid, a.atttypmod) AS data_type,
              NOT a.attnotnull AS nullable,
              pg_get_expr(ad.adbin, ad.adrelid) AS default_expr,
              COALESCE(pk.is_pk, false) AS is_pk,
              COALESCE(uq.is_unique, false) AS is_unique,
              (a.attgenerated <> '' OR a.attidentity <> '') AS is_generated,
              col_description(a.attrelid, a.attnum) AS comment
            FROM pg_attribute a
            LEFT JOIN pg_attrdef ad ON ad.adrelid = a.attrelid AND ad.adnum = a.attnum
            LEFT JOIN LATERAL (
              SELECT true AS is_pk FROM pg_constraint con
              WHERE con.conrelid = a.attrelid AND con.contype = 'p' AND a.attnum = ANY(con.conkey)
              LIMIT 1
            ) pk ON true
            LEFT JOIN LATERAL (
              SELECT true AS is_unique FROM pg_constraint con
              WHERE con.conrelid = a.attrelid AND con.contype = 'u' AND array_length(con.conkey, 1) = 1
                AND a.attnum = ANY(con.conkey)
              LIMIT 1
            ) uq ON true
            WHERE a.attrelid = $1 AND a.attnum > 0 AND NOT a.attisdropped
            ORDER BY a.attnum
            """,
            oid,
        )
        return [
            DbColumnInfo(
                name=r["name"],
                data_type=r["data_type"],
                nullable=r["nullable"],
                default=r["default_expr"],
                is_pk=bool(r["is_pk"]),
                is_unique=bool(r["is_unique"]),
                is_generated=bool(r["is_generated"]),
                comment=r["comment"],
            )
            for r in rows
        ]

    async def describe_table(self, schema_name: str, table: str) -> DbTableStructure:
        try:
            async with self._pool.acquire() as conn:
                oid, kind = await self._require_table(conn, schema_name, table)
                columns = await self._columns(conn, oid)
                stats = await conn.fetchrow(
                    """
                    SELECT GREATEST(reltuples::bigint, 0) AS row_estimate,
                           pg_total_relation_size(oid) AS total_bytes
                    FROM pg_class WHERE oid = $1
                    """,
                    oid,
                )
                fk_rows = await conn.fetch(
                    """
                    SELECT con.conname AS name, a.attname AS col,
                           rn.nspname AS ref_schema, rc.relname AS ref_table, ra.attname AS ref_col,
                           CASE con.confupdtype
                             WHEN 'a' THEN 'NO ACTION' WHEN 'r' THEN 'RESTRICT' WHEN 'c' THEN 'CASCADE'
                             WHEN 'n' THEN 'SET NULL' WHEN 'd' THEN 'SET DEFAULT'
                           END AS on_update,
                           CASE con.confdeltype
                             WHEN 'a' THEN 'NO ACTION' WHEN 'r' THEN 'RESTRICT' WHEN 'c' THEN 'CASCADE'
                             WHEN 'n' THEN 'SET NULL' WHEN 'd' THEN 'SET DEFAULT'
                           END AS on_delete
                    FROM pg_constraint con
                    CROSS JOIN LATERAL unnest(con.conkey, con.confkey) AS k(attnum, ref_attnum)
                    JOIN pg_attribute a ON a.attrelid = con.conrelid AND a.attnum = k.attnum
                    JOIN pg_class rc ON rc.oid = con.confrelid
                    JOIN pg_namespace rn ON rn.oid = rc.relnamespace
                    JOIN pg_attribute ra ON ra.attrelid = con.confrelid AND ra.attnum = k.ref_attnum
                    WHERE con.conrelid = $1 AND con.contype = 'f'
                    ORDER BY con.conname, k.attnum
                    """,
                    oid,
                )
                ref_rows = await conn.fetch(
                    """
                    SELECT con.conname AS name,
                           fn.nspname AS from_schema, fc.relname AS from_table, fa.attname AS from_col,
                           ta.attname AS ref_col
                    FROM pg_constraint con
                    CROSS JOIN LATERAL unnest(con.conkey, con.confkey) AS k(attnum, ref_attnum)
                    JOIN pg_class fc ON fc.oid = con.conrelid
                    JOIN pg_namespace fn ON fn.oid = fc.relnamespace
                    JOIN pg_attribute fa ON fa.attrelid = con.conrelid AND fa.attnum = k.attnum
                    JOIN pg_attribute ta ON ta.attrelid = con.confrelid AND ta.attnum = k.ref_attnum
                    WHERE con.confrelid = $1 AND con.contype = 'f'
                    ORDER BY fn.nspname, fc.relname, con.conname
                    """,
                    oid,
                )
                idx_rows = await conn.fetch(
                    """
                    SELECT ic.relname AS name, am.amname AS method,
                           ix.indisunique AS unique, ix.indisprimary AS primary,
                           pg_relation_size(ic.oid) AS size_bytes,
                           COALESCE(st.idx_scan, 0) AS scans,
                           pg_get_indexdef(ic.oid) AS definition,
                           ARRAY(
                             SELECT a.attname FROM unnest(ix.indkey) WITH ORDINALITY AS k(attnum, ord)
                             LEFT JOIN pg_attribute a ON a.attrelid = ix.indrelid AND a.attnum = k.attnum
                             ORDER BY k.ord
                           ) AS columns
                    FROM pg_index ix
                    JOIN pg_class ic ON ic.oid = ix.indexrelid
                    JOIN pg_am am ON am.oid = ic.relam
                    LEFT JOIN pg_stat_user_indexes st ON st.indexrelid = ic.oid
                    WHERE ix.indrelid = $1
                    ORDER BY ix.indisprimary DESC, ic.relname
                    """,
                    oid,
                )
                con_rows = await conn.fetch(
                    """
                    SELECT conname AS name,
                           CASE contype
                             WHEN 'p' THEN 'PRIMARY KEY' WHEN 'f' THEN 'FOREIGN KEY'
                             WHEN 'u' THEN 'UNIQUE' WHEN 'c' THEN 'CHECK' ELSE contype::text
                           END AS kind,
                           pg_get_constraintdef(oid) AS definition
                    FROM pg_constraint WHERE conrelid = $1
                    ORDER BY contype, conname
                    """,
                    oid,
                )
                view_def = None
                if kind in ("view", "materialized_view"):
                    view_def = await conn.fetchval("SELECT pg_get_viewdef($1, true)", oid)
        except PG_ERRORS as exc:
            raise _pg_error(exc, "Could not inspect table structure.") from None

        fks = [
            DbForeignKey(
                name=r["name"], column=r["col"], ref_schema=r["ref_schema"],
                ref_table=r["ref_table"], ref_column=r["ref_col"],
                on_update=r["on_update"], on_delete=r["on_delete"],
            )
            for r in fk_rows
        ]
        referenced_by = [
            DbForeignKey(
                name=r["name"], column=r["from_col"], ref_schema=r["from_schema"],
                ref_table=r["from_table"], ref_column=r["ref_col"],
            )
            for r in ref_rows
        ]
        indexes = [
            DbIndexInfo(
                name=r["name"],
                columns=[c for c in (r["columns"] or []) if c],
                unique=bool(r["unique"]),
                primary=bool(r["primary"]),
                method=r["method"],
                size_bytes=r["size_bytes"],
                scans=r["scans"],
                definition=r["definition"],
            )
            for r in idx_rows
        ]
        constraints = [
            DbConstraintInfo(name=r["name"], kind=r["kind"], definition=r["definition"])
            for r in con_rows
        ]
        pk = [col.name for col in columns if col.is_pk]
        ddl = _build_ddl(schema_name, table, kind, columns, constraints, indexes, view_def)
        return DbTableStructure(
            schema_name=schema_name,
            name=table,
            kind=kind,
            columns=columns,
            primary_key=pk,
            foreign_keys=fks,
            referenced_by=referenced_by,
            indexes=indexes,
            constraints=constraints,
            ddl=ddl,
            row_estimate=stats["row_estimate"] if stats and kind in ("table", "materialized_view") else None,
            total_bytes=stats["total_bytes"] if stats and kind in ("table", "materialized_view") else None,
        )

    async def er_graph(self, schema_name: str) -> DbErGraph:
        try:
            async with self._pool.acquire() as conn:
                tbl_rows = await conn.fetch(
                    """
                    SELECT c.oid, c.relname AS name
                    FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
                    WHERE n.nspname = $1 AND c.relkind IN ('r', 'p')
                    ORDER BY c.relname
                    """,
                    schema_name,
                )
                tables: list[DbErTable] = []
                for row in tbl_rows:
                    cols = await self._columns(conn, int(row["oid"]))
                    tables.append(DbErTable(schema_name=schema_name, name=row["name"], columns=cols))
                edge_rows = await conn.fetch(
                    """
                    SELECT con.conname AS name,
                           fn.nspname AS from_schema, fc.relname AS from_table, fa.attname AS from_column,
                           tn.nspname AS to_schema, tc.relname AS to_table, ta.attname AS to_column
                    FROM pg_constraint con
                    CROSS JOIN LATERAL unnest(con.conkey, con.confkey) AS k(attnum, ref_attnum)
                    JOIN pg_class fc ON fc.oid = con.conrelid
                    JOIN pg_namespace fn ON fn.oid = fc.relnamespace
                    JOIN pg_attribute fa ON fa.attrelid = con.conrelid AND fa.attnum = k.attnum
                    JOIN pg_class tc ON tc.oid = con.confrelid
                    JOIN pg_namespace tn ON tn.oid = tc.relnamespace
                    JOIN pg_attribute ta ON ta.attrelid = con.confrelid AND ta.attnum = k.ref_attnum
                    WHERE con.contype = 'f' AND (fn.nspname = $1 OR tn.nspname = $1)
                    ORDER BY fc.relname, con.conname
                    """,
                    schema_name,
                )
        except PG_ERRORS as exc:
            raise _pg_error(exc, "Could not build ER diagram.") from None

        edges = [
            DbErEdge(
                name=r["name"],
                from_schema=r["from_schema"], from_table=r["from_table"], from_column=r["from_column"],
                to_schema=r["to_schema"], to_table=r["to_table"], to_column=r["to_column"],
            )
            for r in edge_rows
        ]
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
        target = quote_table(schema_name, table, "postgres")
        where_parts: list[str] = []
        params: list[Any] = []
        for f in filters:
            if f.column not in col_map:
                raise AppError(ErrorCode.invalid_request, f"Unknown column {f.column!r}.")
            ident = quote_ident(f.column, "postgres")
            dtype = col_map[f.column].data_type
            if f.op == "is_null":
                where_parts.append(f"{ident} IS NULL")
            elif f.op == "is_not_null":
                where_parts.append(f"{ident} IS NOT NULL")
            elif f.op in ("in", "not_in"):
                raw_list = f.value if isinstance(f.value, list) else [
                    x.strip() for x in str(f.value or "").split(",") if x.strip()
                ]
                typed = [_coerce_for_type(item, dtype) for item in raw_list]
                placeholders = []
                for item in typed:
                    params.append(item)
                    placeholders.append(f"${len(params)}")
                kw = "IN" if f.op == "in" else "NOT IN"
                where_parts.append(f"{ident} {kw} ({', '.join(placeholders)})" if placeholders else "1 = 0")
            elif f.op in ("like", "ilike"):
                params.append(str(f.value or ""))
                kw = "LIKE" if f.op == "like" else "ILIKE"
                where_parts.append(f"{ident}::text {kw} ${len(params)}")
            else:
                op_map = {"=": "=", "!=": "<>", ">": ">", ">=": ">=", "<": "<", "<=": "<="}
                sql_op = op_map.get(f.op)
                if not sql_op:
                    raise AppError(ErrorCode.invalid_request, f"Unsupported filter operator {f.op!r}.")
                params.append(_coerce_for_type(f.value, dtype))
                where_parts.append(f"{ident} {sql_op} ${len(params)}")
        if where_sql and where_sql.strip():
            if ";" in where_sql or "--" in where_sql or "/*" in where_sql:
                raise AppError(ErrorCode.invalid_request, "Filter WHERE clause cannot contain ';', '--', or '/*'.")
            where_parts.append(f"({where_sql.strip()})")
        where = f" WHERE {' AND '.join(where_parts)}" if where_parts else ""

        order_parts: list[str] = []
        for s in sorts:
            if s.column not in col_map:
                raise AppError(ErrorCode.invalid_request, f"Unknown sort column {s.column!r}.")
            direction = "DESC" if s.direction == "desc" else "ASC"
            order_parts.append(f"{quote_ident(s.column, 'postgres')} {direction}")
        order = f" ORDER BY {', '.join(order_parts)}" if order_parts else ""
        return f"SELECT * FROM {target}{where}{order}", params, f"SELECT COUNT(*) FROM {target}{where}"

    async def browse_rows(self, request: DbBrowseRequest) -> DbQueryResult:
        started = time.monotonic()
        try:
            async with self._pool.acquire() as conn, conn.transaction(readonly=True):
                oid, _ = await self._require_table(conn, request.schema_name, request.table)
                columns = await self._columns(conn, oid)
                col_map = {c.name: c for c in columns}
                base_sql, params, count_sql = self._build_browse_sql(
                    request.schema_name, request.table, col_map,
                    request.filters, request.where_sql, request.sorts,
                )
                fetch_params = [*params, request.limit + 1, request.offset]
                query_sql = f"{base_sql} LIMIT ${len(params) + 1} OFFSET ${len(params) + 2}"
                records = await conn.fetch(query_sql, *fetch_params)
                total = await conn.fetchval(count_sql, *params) if request.count_exact else None
        except AppError:
            raise
        except ValueError as exc:
            raise AppError(ErrorCode.invalid_request, f"Invalid filter value: {exc}") from None
        except PG_ERRORS as exc:
            raise _pg_error(exc, "Could not load rows.") from None

        has_more = len(records) > request.limit
        shown = records[: request.limit]
        col_names = [c.name for c in columns]
        rows = [[serialize_cell(record[name]) for name in col_names] for record in shown]
        return DbQueryResult(
            columns=[DbResultColumn(name=c.name, data_type=c.data_type) for c in columns],
            rows=rows,
            row_count=len(rows),
            total_count=int(total) if total is not None else None,
            has_more=has_more,
            duration_ms=round((time.monotonic() - started) * 1000, 1),
        )

    # --- editing (optimistic concurrency + atomic transaction) -------------

    def _check_edits_allowed(self, columns: list[DbColumnInfo], request: DbEditsRequest) -> tuple[dict[str, DbColumnInfo], list[str]]:
        col_map = {c.name: c for c in columns}
        pk = [c.name for c in columns if c.is_pk]
        needs_pk = any(isinstance(op, (DbEditUpdate, DbEditDelete)) for op in request.ops)
        if needs_pk and not pk:
            raise AppError(
                ErrorCode.invalid_request,
                "This table has no primary key, so rows cannot be edited or deleted safely.",
                hint="Use the SQL Console with an explicit WHERE clause if you need to change it.",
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

    def _render_edit_sql(self, request: DbEditsRequest, col_map: dict[str, DbColumnInfo]) -> list[str]:
        stmts: list[str] = []
        for op in request.ops:
            if isinstance(op, DbEditInsert):
                cols = list(op.values.keys())
                vals = [_coerce_for_type(op.values[c], col_map[c].data_type) for c in cols]
                stmts.extend(format_insert_statements(request.schema_name, request.table, cols, [vals]))
            elif isinstance(op, DbEditUpdate):
                typed_pk = {c: _coerce_for_type(v, col_map[c].data_type) for c, v in op.pk.items()}
                typed_orig = {c: _coerce_for_type(v, col_map[c].data_type) for c, v in op.original.items()}
                typed_chg = {c: _coerce_for_type(v, col_map[c].data_type) for c, v in op.changes.items()}
                stmts.append(format_update_statement(
                    request.schema_name, request.table, typed_pk, typed_chg, original=typed_orig,
                ))
            elif isinstance(op, DbEditDelete):
                typed_pk = {c: _coerce_for_type(v, col_map[c].data_type) for c, v in op.pk.items()}
                typed_orig = {c: _coerce_for_type(v, col_map[c].data_type) for c, v in op.original.items()}
                stmts.append(format_delete_statement(
                    request.schema_name, request.table, typed_pk, original=typed_orig,
                ))
        return stmts

    async def preview_edits(self, request: DbEditsRequest) -> DbEditsPreview:
        try:
            async with self._pool.acquire() as conn:
                oid, _ = await self._require_table(conn, request.schema_name, request.table)
                columns = await self._columns(conn, oid)
                col_map, _ = self._check_edits_allowed(columns, request)
                stmts = self._render_edit_sql(request, col_map)
        except AppError:
            raise
        except ValueError as exc:
            raise AppError(ErrorCode.invalid_request, f"Invalid value: {exc}") from None
        except PG_ERRORS as exc:
            raise _pg_error(exc, "Could not preview changes.") from None
        return DbEditsPreview(statements=stmts, count=len(stmts))

    async def commit_edits(self, request: DbEditsRequest) -> DbEditsResult:
        if self._read_only:
            raise AppError(
                ErrorCode.db_read_only,
                "This connection is read only.",
                hint="Switch to Read/Write mode to commit changes.",
            )
        started = time.monotonic()
        try:
            async with self._pool.acquire() as conn:
                oid, _ = await self._require_table(conn, request.schema_name, request.table)
                columns = await self._columns(conn, oid)
                col_map, _ = self._check_edits_allowed(columns, request)
                preview_sql = self._render_edit_sql(request, col_map)
                target = quote_table(request.schema_name, request.table, "postgres")
                affected = 0
                async with conn.transaction(readonly=False):
                    for op in request.ops:
                        if isinstance(op, DbEditInsert):
                            cols = list(op.values.keys())
                            params = [_coerce_for_type(op.values[c], col_map[c].data_type) for c in cols]
                            col_list = ", ".join(quote_ident(c, "postgres") for c in cols)
                            placeholders = ", ".join(f"${i + 1}" for i in range(len(params)))
                            status = await conn.execute(
                                f"INSERT INTO {target} ({col_list}) VALUES ({placeholders})", *params
                            )
                            affected += _affected_count(status) or 1
                        elif isinstance(op, DbEditUpdate):
                            params = []
                            sets = []
                            for c, v in op.changes.items():
                                params.append(_coerce_for_type(v, col_map[c].data_type))
                                sets.append(f"{quote_ident(c, 'postgres')} = ${len(params)}")
                            wheres = self._param_where(op.pk, op.original, col_map, params)
                            status = await conn.execute(
                                f"UPDATE {target} SET {', '.join(sets)} WHERE {' AND '.join(wheres)}", *params
                            )
                            if _affected_count(status) != 1:
                                raise AppError(
                                    ErrorCode.db_conflict,
                                    "A row was changed or deleted by someone else before you committed.",
                                    hint="No changes were saved. Reload the table and apply your edit again.",
                                )
                            affected += 1
                        elif isinstance(op, DbEditDelete):
                            params = []
                            wheres = self._param_where(op.pk, op.original, col_map, params)
                            status = await conn.execute(
                                f"DELETE FROM {target} WHERE {' AND '.join(wheres)}", *params
                            )
                            if _affected_count(status) != 1:
                                raise AppError(
                                    ErrorCode.db_conflict,
                                    "A row was changed or deleted by someone else before you committed.",
                                    hint="No changes were saved. Reload the table and try again.",
                                )
                            affected += 1
        except AppError:
            raise
        except ValueError as exc:
            raise AppError(ErrorCode.invalid_request, f"Invalid value: {exc}") from None
        except PG_ERRORS as exc:
            raise _pg_error(exc, "Commit failed. All changes were rolled back.") from None

        return DbEditsResult(
            committed=True,
            affected=affected,
            statements=preview_sql,
            duration_ms=round((time.monotonic() - started) * 1000, 1),
        )

    @staticmethod
    def _param_where(
        pk: dict[str, Any],
        original: dict[str, Any],
        col_map: dict[str, DbColumnInfo],
        params: list[Any],
    ) -> list[str]:
        checks: list[str] = []
        seen: set[str] = set()
        for source in (pk, original):
            for col, raw in source.items():
                if col in seen:
                    continue
                seen.add(col)
                ident = quote_ident(col, "postgres")
                if raw is None:
                    checks.append(f"{ident} IS NULL")
                else:
                    params.append(_coerce_for_type(raw, col_map[col].data_type))
                    checks.append(f"{ident} IS NOT DISTINCT FROM ${len(params)}")
        return checks

    # --- query console, explain, cancel ------------------------------------

    async def run_statement(self, sql: str, *, limit: int = 500, query_id: str | None = None) -> DbQueryResult:
        started = time.monotonic()
        try:
            async with self._pool.acquire() as conn:
                pid = conn.get_server_pid()
                if query_id:
                    self._running[query_id] = pid
                try:
                    async with conn.transaction(readonly=self._read_only):
                        stmt = await conn.prepare(sql)
                        attrs = stmt.get_attributes()
                        if attrs:
                            records = await stmt.fetch(timeout=STATEMENT_TIMEOUT_MS / 1000)
                            truncated = len(records) > limit
                            shown = records[:limit]
                            cols = [DbResultColumn(name=a.name, data_type=a.type.name) for a in attrs]
                            rows = [[serialize_cell(r[i]) for i in range(len(cols))] for r in shown]
                            tag = stmt.get_statusmsg()
                            return DbQueryResult(
                                columns=cols,
                                rows=rows,
                                row_count=len(rows),
                                total_count=len(records) if not truncated else None,
                                has_more=truncated,
                                truncated=truncated,
                                duration_ms=round((time.monotonic() - started) * 1000, 1),
                                command_tag=tag,
                                query_id=query_id,
                            )
                        tag = await conn.execute(sql)
                        return DbQueryResult(
                            columns=[],
                            rows=[],
                            row_count=_affected_count(tag) or 0,
                            duration_ms=round((time.monotonic() - started) * 1000, 1),
                            command_tag=tag,
                            query_id=query_id,
                        )
                finally:
                    if query_id:
                        self._running.pop(query_id, None)
        except PG_ERRORS as exc:
            raise _pg_error(exc, "Query failed.") from None

    async def cancel_query(self, query_id: str) -> bool:
        pid = self._running.get(query_id)
        if not pid:
            return False
        return await self.terminate_query(str(pid), terminate=False)

    async def count_matches(self, count_sql: str) -> int | None:
        try:
            async with self._pool.acquire() as conn, conn.transaction(readonly=True):
                val = await conn.fetchval(count_sql, timeout=10)
                return int(val) if val is not None else None
        except PG_ERRORS:
            return None

    async def explain(self, sql: str, *, analyze: bool = False) -> DbExplainResult:
        if analyze and self._read_only and is_mutating_statement(sql, "postgres"):
            raise AppError(
                ErrorCode.db_read_only,
                "EXPLAIN ANALYZE executes the query, so mutating statements are blocked in read-only mode.",
            )
        opts = "ANALYZE, BUFFERS, FORMAT JSON" if analyze else "FORMAT JSON"
        try:
            async with self._pool.acquire() as conn, conn.transaction(readonly=self._read_only):
                raw = await conn.fetchval(f"EXPLAIN ({opts}) {sql}")
        except PG_ERRORS as exc:
            raise _pg_error(exc, "Could not explain this query.") from None
        parsed = json.loads(raw) if isinstance(raw, str) else raw
        first = parsed[0] if isinstance(parsed, list) and parsed else {}
        return DbExplainResult(
            plan=first.get("Plan") if isinstance(first, dict) else parsed,
            raw=json.dumps(parsed, indent=2),
            execution_ms=first.get("Execution Time") if isinstance(first, dict) else None,
            planning_ms=first.get("Planning Time") if isinstance(first, dict) else None,
        )

    # --- active queries & locks --------------------------------------------

    async def active_queries(self) -> list[DbActiveQuery]:
        try:
            async with self._pool.acquire() as conn:
                rows = await conn.fetch(
                    """
                    SELECT
                      pid,
                      usename AS username,
                      datname AS database,
                      state,
                      COALESCE(wait_event_type || ':' || wait_event, wait_event) AS wait_event,
                      EXTRACT(EPOCH FROM (now() - query_start))::float8 AS duration_seconds,
                      client_addr::text AS client_addr,
                      pg_blocking_pids(pid) AS blocked_by,
                      query,
                      (pid = pg_backend_pid()) AS is_self
                    FROM pg_stat_activity
                    WHERE datname = current_database()
                    ORDER BY (state = 'active') DESC, query_start ASC NULLS LAST
                    LIMIT 200
                    """
                )
        except PG_ERRORS as exc:
            raise _pg_error(exc, "Could not list active queries.") from None
        return [
            DbActiveQuery(
                pid=str(r["pid"]),
                username=r["username"],
                database=r["database"],
                state=r["state"],
                wait_event=r["wait_event"],
                duration_seconds=round(r["duration_seconds"], 2) if r["duration_seconds"] is not None else None,
                client_addr=r["client_addr"],
                blocked_by=[str(p) for p in (r["blocked_by"] or [])],
                query=(r["query"] or "")[:2000],
                is_self=bool(r["is_self"]),
            )
            for r in rows
        ]

    async def terminate_query(self, pid: str, *, terminate: bool = False) -> bool:
        if not pid.isdigit():
            raise AppError(ErrorCode.invalid_request, "Invalid process id.")
        fn = "pg_terminate_backend" if terminate else "pg_cancel_backend"
        try:
            async with self._pool.acquire() as conn:
                return bool(await conn.fetchval(f"SELECT {fn}($1::int)", int(pid)))
        except PG_ERRORS as exc:
            raise _pg_error(exc, "Could not stop this query.") from None

    # --- streaming export, dump & import -----------------------------------

    async def stream_export(self, request: DbExportRequest) -> AsyncIterator[bytes]:
        if request.sql:
            query_sql = request.sql.strip().rstrip(";")
            params: list[Any] = []
            schema_name = request.schema_name or "public"
            table_name = request.table or "export"
        elif request.schema_name and request.table:
            schema_name = request.schema_name
            table_name = request.table
            async with self._pool.acquire() as conn:
                oid, _ = await self._require_table(conn, schema_name, table_name)
                columns = await self._columns(conn, oid)
                col_map = {c.name: c for c in columns}
                query_sql, params, _ = self._build_browse_sql(
                    schema_name, table_name, col_map,
                    request.filters, request.where_sql, request.sorts,
                )
        else:
            raise AppError(ErrorCode.invalid_request, "Choose a table or provide SQL to export.")

        async with self._pool.acquire() as conn, conn.transaction(readonly=True):
            stmt = await conn.prepare(query_sql)
            col_names = [a.name for a in stmt.get_attributes()]
            if request.format in ("csv", "tsv"):
                delim = "\t" if request.format == "tsv" else ","
                yield format_csv_row(col_names, delimiter=delim, neutralize=request.neutralize_formulas).encode()
                async for record in stmt.cursor(*params):
                    yield format_csv_row(
                        [record[i] for i in range(len(col_names))],
                        delimiter=delim,
                        neutralize=request.neutralize_formulas,
                    ).encode()
            elif request.format == "jsonl":
                async for record in stmt.cursor(*params):
                    obj = {col_names[i]: serialize_cell(record[i]) for i in range(len(col_names))}
                    yield (json.dumps(obj, ensure_ascii=False) + "\n").encode()
            elif request.format == "json":
                yield b"[\n"
                first = True
                async for record in stmt.cursor(*params):
                    obj = {col_names[i]: serialize_cell(record[i]) for i in range(len(col_names))}
                    prefix = b"" if first else b",\n"
                    first = False
                    yield prefix + json.dumps(obj, ensure_ascii=False).encode()
                yield b"\n]\n"
            elif request.format == "sql":
                batch: list[list[Any]] = []
                size = max(1, min(request.batch_size, 500))
                async for record in stmt.cursor(*params):
                    batch.append([record[i] for i in range(len(col_names))])
                    if len(batch) >= size:
                        stmts = format_insert_statements(
                            schema_name, table_name, col_names, batch,
                            batch_size=size, on_conflict_nothing=request.on_conflict_nothing,
                        )
                        yield ("\n".join(stmts) + "\n").encode()
                        batch = []
                if batch:
                    stmts = format_insert_statements(
                        schema_name, table_name, col_names, batch,
                        batch_size=size, on_conflict_nothing=request.on_conflict_nothing,
                    )
                    yield ("\n".join(stmts) + "\n").encode()
            elif request.format in ("html", "ascii"):
                rows = [[serialize_cell(record[i]) for i in range(len(col_names))] async for record in stmt.cursor(*params)]
                text = (
                    format_html_table(col_names, rows)
                    if request.format == "html"
                    else format_ascii_table(col_names, rows)
                )
                yield text.encode("utf-8")

    async def stream_dump_command(self, runner: RootRunner, schema_name: str | None = None) -> tuple[str, str]:
        if not self._target.container_id:
            raise AppError(
                ErrorCode.invalid_request,
                "Database dump is available for detected Postgres containers.",
            )
        cname = await container_name(runner, self._target.container_id, running=True)
        args = ["pg_dump", "--no-owner", "--no-privileges", "-U", self._target.username, "-d", self._target.database]
        if schema_name:
            if not SAFE_PG_NAME.fullmatch(schema_name):
                raise AppError(ErrorCode.invalid_request, "Invalid schema name.")
            args += ["-n", schema_name]
        # Passwords never appear in command-line arguments or process env (ps).
        # If a password is present, write a 0600 temp .pgpass strictly over stdin.
        if self._target.password:
            def esc_pgpass(text: str) -> str:
                return text.replace("\\", "\\\\").replace(":", "\\:")

            pgpass = (
                f"*:*:{esc_pgpass(self._target.database)}:"
                f"{esc_pgpass(self._target.username)}:{esc_pgpass(self._target.password)}\n"
            ).encode()
            create = await runner.run(
                f"docker exec -i {quote(cname)} sh -c "
                "'umask 077; f=$(mktemp /tmp/.sf-pgpass-XXXXXX) && cat >\"$f\" && printf %s \"$f\"'",
                input=pgpass,
                timeout=20,
            )
            pgpass_path = create.stdout.strip()
            if create.exit_code or not re.fullmatch(r"/tmp/\.sf-pgpass-[A-Za-z0-9]+", pgpass_path):
                raise AppError(
                    ErrorCode.command_failed,
                    "Could not prepare credentials for pg_dump.",
                    detail=create.stderr.strip()[-500:] or None,
                )
            inner = (
                f"trap 'rm -f {quote(pgpass_path)}' EXIT INT TERM; "
                f"PGPASSFILE={quote(pgpass_path)} {' '.join(quote(a) for a in args)}"
            )
            script = f"exec docker exec {quote(cname)} sh -c {quote(inner)}"
        else:
            script = f"exec docker exec {quote(cname)} {' '.join(quote(a) for a in args)}"
        safe_db = re.sub(r"[^A-Za-z0-9_.-]+", "_", self._target.database)
        return script, f"{safe_db}.sql"

    async def import_rows(self, request: DbImportRequest) -> DbImportResult:
        if not request.dry_run and self._read_only:
            raise AppError(ErrorCode.db_read_only, "Switch to Read/Write mode to import rows.")
        started = time.monotonic()
        try:
            source_cols, raw_rows = _parse_import(request.format, request.content)
        except ValueError as exc:
            return DbImportResult(ok=False, dry_run=request.dry_run, row_count=0, columns=[], errors=[str(exc)])
        if not source_cols:
            return DbImportResult(ok=False, dry_run=request.dry_run, row_count=0, columns=[],
                                  errors=["No columns found in import data."])

        try:
            async with self._pool.acquire() as conn:
                oid, _ = await self._require_table(conn, request.schema_name, request.table)
                columns = await self._columns(conn, oid)
                col_map = {c.name: c for c in columns}
                mapping = request.column_map or {c: c for c in source_cols if c in col_map}
                target_cols = [mapping[c] for c in source_cols if c in mapping and mapping[c] in col_map]
                if not target_cols:
                    return DbImportResult(
                        ok=False, dry_run=request.dry_run, row_count=0, columns=source_cols,
                        errors=["None of the source columns match columns in the target table."],
                    )
                source_indices = [i for i, c in enumerate(source_cols) if c in mapping and mapping[c] in col_map]
                errors: list[str] = []
                typed_rows: list[list[Any]] = []
                for idx, r in enumerate(raw_rows, start=1):
                    row_vals: list[Any] = []
                    for src_i, tgt_col in zip(source_indices, target_cols, strict=True):
                        val = r[src_i] if src_i < len(r) else None
                        if request.empty_as_null and val == "":
                            val = None
                        try:
                            row_vals.append(_coerce_for_type(val, col_map[tgt_col].data_type))
                        except (ValueError, TypeError) as exc:
                            errors.append(f"Row {idx}, column {tgt_col}: {exc}")
                            if len(errors) >= 20:
                                break
                    if len(errors) >= 20:
                        break
                    typed_rows.append(row_vals)
                if errors or request.dry_run:
                    preview = [[serialize_cell(v) for v in r] for r in typed_rows[:10]]
                    return DbImportResult(
                        ok=not errors,
                        dry_run=request.dry_run,
                        row_count=len(raw_rows),
                        columns=target_cols,
                        preview_rows=preview,
                        errors=errors,
                        duration_ms=round((time.monotonic() - started) * 1000, 1),
                    )
                target = quote_table(request.schema_name, request.table, "postgres")
                col_list = ", ".join(quote_ident(c, "postgres") for c in target_cols)
                placeholders = ", ".join(f"${i + 1}" for i in range(len(target_cols)))
                async with conn.transaction(readonly=False):
                    await conn.executemany(
                        f"INSERT INTO {target} ({col_list}) VALUES ({placeholders})",
                        typed_rows,
                    )
        except AppError:
            raise
        except PG_ERRORS as exc:
            raise _pg_error(exc, "Import failed. All rows were rolled back.") from None

        return DbImportResult(
            ok=True,
            dry_run=False,
            row_count=len(typed_rows),
            columns=target_cols,
            preview_rows=[[serialize_cell(v) for v in r] for r in typed_rows[:10]],
            duration_ms=round((time.monotonic() - started) * 1000, 1),
        )


def _parse_import(fmt: str, content: str) -> tuple[list[str], list[list[Any]]]:
    if fmt == "csv":
        reader = csv.reader(io.StringIO(content))
        rows = list(reader)
        if not rows:
            return [], []
        return rows[0], rows[1:]
    data = json.loads(content)
    if not isinstance(data, list) or not all(isinstance(item, dict) for item in data):
        raise ValueError("JSON import must be an array of objects.")
    if not data:
        return [], []
    cols = list(dict.fromkeys(k for row in data for k in row))
    return cols, [[row.get(c) for c in cols] for row in data]


def _build_ddl(
    schema_name: str,
    table: str,
    kind: DbObjectKind,
    columns: list[DbColumnInfo],
    constraints: list[DbConstraintInfo],
    indexes: list[DbIndexInfo],
    view_def: str | None,
) -> str:
    qualified = quote_table(schema_name, table, "postgres")
    if kind in ("view", "materialized_view"):
        prefix = "CREATE MATERIALIZED VIEW" if kind == "materialized_view" else "CREATE VIEW"
        return f"{prefix} {qualified} AS\n{(view_def or '').strip()}"
    if kind == "sequence":
        return f"-- Sequence {qualified}"
    parts: list[str] = []
    for col in columns:
        line = f"  {quote_ident(col.name, 'postgres')} {col.data_type}"
        if col.default:
            line += f" DEFAULT {col.default}"
        if not col.nullable:
            line += " NOT NULL"
        parts.append(line)
    for con in constraints:
        parts.append(f"  CONSTRAINT {quote_ident(con.name, 'postgres')} {con.definition}")
    lines = [f"CREATE TABLE {qualified} (\n" + ",\n".join(parts) + "\n);"]
    for idx in indexes:
        if not idx.primary and not any(c.name == idx.name and c.kind == "UNIQUE" for c in constraints):
            lines.append(idx.definition + ";")
    return "\n\n".join(lines)


# Attach DataGrip power-tool methods to PostgresConnector cleanly.
async def _pg_describe_routine(
    self: PostgresConnector,
    schema_name: str,
    name: str,
    kind: DbObjectKind,
    signature: str | None = None,
) -> DbRoutineDetail:
    try:
        async with self._pool.acquire() as conn:
            if kind == "function":
                if signature is not None:
                    row = await conn.fetchrow(
                        """
                        SELECT l.lanname AS language,
                               pg_get_function_result(p.oid) AS return_type,
                               pg_get_function_identity_arguments(p.oid) AS args,
                               pg_get_functiondef(p.oid) AS ddl
                        FROM pg_proc p
                        JOIN pg_namespace n ON n.oid = p.pronamespace
                        JOIN pg_language l ON l.oid = p.prolang
                        WHERE n.nspname = $1 AND p.proname = $2
                          AND pg_get_function_identity_arguments(p.oid) = $3
                        LIMIT 1
                        """,
                        schema_name, name, signature,
                    )
                else:
                    row = await conn.fetchrow(
                        """
                        SELECT l.lanname AS language,
                               pg_get_function_result(p.oid) AS return_type,
                               pg_get_function_identity_arguments(p.oid) AS args,
                               pg_get_functiondef(p.oid) AS ddl
                        FROM pg_proc p
                        JOIN pg_namespace n ON n.oid = p.pronamespace
                        JOIN pg_language l ON l.oid = p.prolang
                        WHERE n.nspname = $1 AND p.proname = $2
                        LIMIT 1
                        """,
                        schema_name, name,
                    )
                if not row:
                    raise AppError(ErrorCode.not_found, f"Function {schema_name}.{name} not found.")
                return DbRoutineDetail(
                    schema_name=schema_name, name=name, kind="function",
                    language=row["language"], return_type=row["return_type"],
                    args=row["args"], ddl=row["ddl"] or "",
                )
            if kind == "trigger":
                row = await conn.fetchrow(
                    """
                    SELECT c.relname AS table_name, pg_get_triggerdef(t.oid, true) AS ddl
                    FROM pg_trigger t
                    JOIN pg_class c ON c.oid = t.tgrelid
                    JOIN pg_namespace n ON n.oid = c.relnamespace
                    WHERE n.nspname = $1 AND t.tgname = $2 AND NOT t.tgisinternal
                    LIMIT 1
                    """,
                    schema_name, name,
                )
                if not row:
                    raise AppError(ErrorCode.not_found, f"Trigger {schema_name}.{name} not found.")
                return DbRoutineDetail(
                    schema_name=schema_name, name=name, kind="trigger",
                    table_name=row["table_name"], ddl=(row["ddl"] or "") + ";",
                )
            if kind == "sequence":
                row = await conn.fetchrow(
                    """
                    SELECT data_type, start_value, min_value, max_value, increment_by, cycle, cache_size, last_value
                    FROM pg_sequences
                    WHERE schemaname = $1 AND sequencename = $2
                    """,
                    schema_name, name,
                )
                if not row:
                    raise AppError(ErrorCode.not_found, f"Sequence {schema_name}.{name} not found.")
                ddl = (
                    f"-- Sequence {quote_table(schema_name, name, 'postgres')}\n"
                    f"-- Type: {row['data_type']}, Last value: {row['last_value']}\n"
                    f"CREATE SEQUENCE {quote_table(schema_name, name, 'postgres')}\n"
                    f"  AS {row['data_type']}\n"
                    f"  INCREMENT BY {row['increment_by']}\n"
                    f"  MINVALUE {row['min_value']} MAXVALUE {row['max_value']}\n"
                    f"  START WITH {row['start_value']} CACHE {row['cache_size']}"
                    f"{' CYCLE' if row['cycle'] else ' NO CYCLE'};"
                )
                return DbRoutineDetail(schema_name=schema_name, name=name, kind="sequence", ddl=ddl)
    except PG_ERRORS as exc:
        raise _pg_error(exc, f"Could not inspect {schema_name}.{name}.") from None
    raise AppError(ErrorCode.invalid_request, f"Unsupported routine kind {kind}.")


async def _pg_list_schema_columns(self: PostgresConnector, schema_name: str) -> dict[str, list[DbColumnInfo]]:
    try:
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                """
                SELECT
                  c.relname AS table_name,
                  a.attname AS name,
                  format_type(a.atttypid, a.atttypmod) AS data_type,
                  NOT a.attnotnull AS nullable,
                  pg_get_expr(ad.adbin, ad.adrelid) AS default_expr,
                  EXISTS (
                    SELECT 1 FROM pg_index i
                    WHERE i.indrelid = c.oid AND i.indisprimary AND a.attnum = ANY(i.indkey)
                  ) AS is_pk
                FROM pg_class c
                JOIN pg_namespace n ON n.oid = c.relnamespace
                JOIN pg_attribute a ON a.attrelid = c.oid
                LEFT JOIN pg_attrdef ad ON ad.adrelid = c.oid AND ad.adnum = a.attnum
                WHERE n.nspname = $1 AND c.relkind IN ('r', 'p', 'v', 'm')
                  AND a.attnum > 0 AND NOT a.attisdropped
                ORDER BY c.relname, a.attnum
                """,
                schema_name,
            )
    except PG_ERRORS as exc:
        raise _pg_error(exc, "Could not list schema columns.") from None
    out: dict[str, list[DbColumnInfo]] = {}
    for r in rows:
        out.setdefault(r["table_name"], []).append(DbColumnInfo(
            name=r["name"], data_type=r["data_type"], nullable=bool(r["nullable"]),
            default=r["default_expr"], is_pk=bool(r["is_pk"]),
        ))
    return out


def _pg_build_table_action_sql(request: DbTableActionRequest) -> tuple[list[str], str]:
    target = quote_table(request.schema_name, request.name, "postgres")
    act = request.action
    if act == "truncate":
        return [f"TRUNCATE TABLE {target}{' CASCADE' if request.cascade else ''};"], f"Truncated {target}."
    if act == "refresh_mv":
        return [f"REFRESH MATERIALIZED VIEW {target};"], f"Refreshed materialized view {target}."
    if act == "vacuum_analyze":
        return [f"VACUUM (ANALYZE) {target};"], f"Ran VACUUM ANALYZE on {target}."
    if act == "reset_sequence":
        val = int(request.sequence_value or 1)
        return [f"SELECT setval({format_lit_str(target)}, {val}, false);"], f"Reset sequence {target} to {val}."
    if act == "add_column":
        if not request.column_name or not request.data_type:
            raise AppError(ErrorCode.invalid_request, "Column name and data type are required.")
        dtype = validate_ddl_type(request.data_type)
        clause = f"ALTER TABLE {target} ADD COLUMN {quote_ident(request.column_name, 'postgres')} {dtype}"
        if request.default_expr and request.default_expr.strip():
            clause += f" DEFAULT {validate_default_expr(request.default_expr)}"
        if not request.nullable:
            clause += " NOT NULL"
        return [clause + ";"], f"Added column {request.column_name}."
    if act == "drop_column":
        if not request.column_name:
            raise AppError(ErrorCode.invalid_request, "Column name is required.")
        casc = " CASCADE" if request.cascade else ""
        return [f"ALTER TABLE {target} DROP COLUMN {quote_ident(request.column_name, 'postgres')}{casc};"], (
            f"Dropped column {request.column_name}."
        )
    if act == "rename_column":
        if not request.column_name or not request.new_name:
            raise AppError(ErrorCode.invalid_request, "Current and new column names are required.")
        return [(
            f"ALTER TABLE {target} RENAME COLUMN {quote_ident(request.column_name, 'postgres')} "
            f"TO {quote_ident(request.new_name, 'postgres')};"
        )], f"Renamed column {request.column_name} to {request.new_name}."
    if act == "add_index":
        if not request.index_columns:
            raise AppError(ErrorCode.invalid_request, "Pick at least one column for the index.")
        idx_name = request.index_name or f"idx_{request.name}_{'_'.join(request.index_columns)}"
        cols = ", ".join(quote_ident(c, "postgres") for c in request.index_columns)
        uniq = "UNIQUE " if request.index_unique else ""
        return [f"CREATE {uniq}INDEX {quote_ident(idx_name, 'postgres')} ON {target} ({cols});"], (
            f"Created index {idx_name}."
        )
    if act == "drop_index":
        if not request.index_name:
            raise AppError(ErrorCode.invalid_request, "Index name is required.")
        idx_target = quote_table(request.schema_name, request.index_name, "postgres")
        return [f"DROP INDEX {idx_target};"], f"Dropped index {request.index_name}."
    raise AppError(ErrorCode.invalid_request, f"Unsupported action {act}.")


def format_lit_str(text: str) -> str:
    return "'" + text.replace("'", "''") + "'"


async def _pg_table_action(self: PostgresConnector, request: DbTableActionRequest) -> DbTableActionResult:
    stmts, ok_msg = _pg_build_table_action_sql(request)
    if request.dry_run:
        return DbTableActionResult(dry_run=True, executed=False, statements=stmts, message="Preview ready.")
    if self._read_only:
        raise AppError(
            ErrorCode.db_read_only,
            "This connection is read only. Maintenance and DDL actions are blocked.",
            hint="Switch to Read/Write mode only when you intend to change the schema or data.",
        )
    try:
        async with self._pool.acquire() as conn:
            await conn.execute(f"SET statement_timeout = {STATEMENT_TIMEOUT_MS}")
            if request.action == "vacuum_analyze":
                for s in stmts:
                    await conn.execute(s)
            else:
                async with conn.transaction(readonly=False):
                    for s in stmts:
                        await conn.execute(s)
    except PG_ERRORS as exc:
        raise _pg_error(exc, f"Action {request.action} failed.") from None
    return DbTableActionResult(dry_run=False, executed=True, statements=stmts, message=ok_msg)


async def _pg_search_data(self: PostgresConnector, request: DbSearchDataRequest) -> DbSearchDataResponse:
    started = time.monotonic()
    hits: list[DbSearchDataHit] = []
    scanned = 0
    truncated = False
    needle = f"%{request.query}%"
    op = "LIKE" if request.case_sensitive else "ILIKE"
    try:
        async with self._pool.acquire() as conn, conn.transaction(readonly=True):
            await conn.execute("SET LOCAL statement_timeout = 15000")
            tables = await conn.fetch(
                """
                SELECT c.oid, c.relname
                FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
                WHERE n.nspname = $1 AND c.relkind IN ('r', 'p')
                ORDER BY c.relname
                LIMIT $2
                """,
                request.schema_name, request.max_tables + 1,
            )
            if len(tables) > request.max_tables:
                truncated = True
                tables = tables[: request.max_tables]
            for tbl in tables:
                scanned += 1
                tname = tbl["relname"]
                cols = await self._columns(conn, int(tbl["oid"]))
                pk_cols = [c.name for c in cols if c.is_pk]
                searchable = [
                    c.name for c in cols
                    if any(k in c.data_type.lower() for k in ("char", "text", "json", "uuid", "citext"))
                ]
                if not searchable:
                    continue
                target = quote_table(request.schema_name, tname, "postgres")
                select_cols = list(dict.fromkeys([*pk_cols, *searchable]))
                sel_sql = ", ".join(quote_ident(c, "postgres") for c in select_cols)
                conds = " OR ".join(f"{quote_ident(c, 'postgres')}::text {op} $1" for c in searchable)
                found = await conn.fetch(
                    f"SELECT {sel_sql} FROM {target} WHERE {conds} LIMIT {request.max_hits_per_table}",
                    needle,
                )
                cmp_q = request.query if request.case_sensitive else request.query.lower()
                for row in found:
                    pk_obj = {k: serialize_cell(row[k]) for k in pk_cols}
                    for col in searchable:
                        val = row[col]
                        if val is None:
                            continue
                        sval = json.dumps(val, ensure_ascii=False) if isinstance(val, (dict, list)) else str(val)
                        hay = sval if request.case_sensitive else sval.lower()
                        if cmp_q in hay:
                            hits.append(DbSearchDataHit(
                                schema_name=request.schema_name,
                                table=tname,
                                column=col,
                                pk=pk_obj,
                                preview=sval[:200],
                            ))
                            break
    except PG_ERRORS as exc:
        raise _pg_error(exc, "Search across database failed.") from None
    return DbSearchDataResponse(
        hits=hits, tables_scanned=scanned, truncated=truncated,
        duration_ms=round((time.monotonic() - started) * 1000, 1),
    )


PostgresConnector.describe_routine = _pg_describe_routine  # type: ignore[method-assign]
PostgresConnector.list_schema_columns = _pg_list_schema_columns  # type: ignore[method-assign]
PostgresConnector.table_action = _pg_table_action  # type: ignore[method-assign]
PostgresConnector.search_data = _pg_search_data  # type: ignore[method-assign]
