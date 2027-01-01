"""SQLite connector executed over SSH using stdlib sqlite3 (zero extra deps, zero exposed ports).

All SQL, filters, and values travel strictly over stdin as JSON — never on CLI arguments (`ps`).
Read-only mode opens the database file with SQLite's `mode=ro` URI flag.
"""

import json
import re
import time
from collections.abc import AsyncIterator
from shlex import quote
from typing import Any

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
    serialize_cell,
    validate_ddl_type,
    validate_default_expr,
)
from app.ssh.root_runner import RootRunner

# Minimal POSIX-safe runner script executed via python3 on the remote host (stdin JSON -> stdout JSON).
_REMOTE_PY = r"""
import json, sqlite3, sys, urllib.parse
req = json.loads(sys.stdin.read())
path = req["path"]
ro = bool(req.get("read_only", True))
uri = "file:" + urllib.parse.quote(path, safe="/") + ("?mode=ro" if ro else "?mode=rw")
conn = sqlite3.connect(uri, uri=True, timeout=10.0)
conn.row_factory = sqlite3.Row
try:
    cur = conn.cursor()
    cur.execute("PRAGMA foreign_keys = ON")
    sql = req["sql"]
    params = req.get("params") or []
    limit = int(req.get("limit", 500))
    mode = req.get("mode", "query")
    if mode == "batch":
        out = []
        conn.execute("BEGIN")
        try:
            for item in req["ops"]:
                cur.execute(item["sql"], item.get("params") or [])
                if item.get("expect_one") and cur.rowcount != 1:
                    raise RuntimeError("CONFLICT")
                out.append(max(cur.rowcount, 0))
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        print(json.dumps({"ok": True, "affected": sum(out)}))
    else:
        cur.execute(sql, params)
        if cur.description:
            rows = cur.fetchmany(limit + 1)
            truncated = len(rows) > limit
            cols = [{"name": d[0], "data_type": "any"} for d in cur.description]
            data = [[v.hex() if isinstance(v, (bytes, bytearray)) else v for v in tuple(r)] for r in rows[:limit]]
            print(json.dumps({"ok": True, "columns": cols, "rows": data, "truncated": truncated, "row_count": len(data)}))
        else:
            if not ro:
                conn.commit()
            print(json.dumps({"ok": True, "columns": [], "rows": [], "truncated": False, "row_count": max(cur.rowcount, 0)}))
except sqlite3.OperationalError as exc:
    msg = str(exc)
    code = "read_only" if "readonly" in msg.lower() else "query_failed"
    print(json.dumps({"ok": False, "code": code, "message": msg}))
except RuntimeError as exc:
    if str(exc) == "CONFLICT":
        print(json.dumps({"ok": False, "code": "conflict", "message": "Row changed or deleted concurrently."}))
    else:
        print(json.dumps({"ok": False, "code": "query_failed", "message": str(exc)}))
except Exception as exc:
    print(json.dumps({"ok": False, "code": "query_failed", "message": str(exc)}))
finally:
    conn.close()
"""


def _mermaid_ident(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9_]", "_", name)


class SqliteConnector(DbConnector):
    capabilities = DbCapabilities(
        engine="sqlite", supports_explain=True, supports_cancel=False, supports_dump=True,
    )

    def __init__(self, target: DbConnectTarget, runner: RootRunner, server_version: str | None) -> None:
        self._target = target
        self._runner = runner
        self._read_only = target.read_only
        self._path = target.database
        self.server_version = server_version

    @classmethod
    async def open(cls, target: DbConnectTarget, runner: RootRunner) -> "SqliteConnector":
        path = target.database.strip()
        if not path.startswith("/") or "\0" in path:
            raise AppError(ErrorCode.invalid_request, "Enter an absolute path to the SQLite database file on the server.")
        check = await runner.run(
            f"[ -f {quote(path)} ] && command -v python3 >/dev/null && "
            "python3 -c 'import sqlite3; print(sqlite3.sqlite_version)'",
            timeout=15,
        )
        if check.exit_code or not check.stdout.strip():
            raise AppError(
                ErrorCode.db_connection_failed,
                f"Could not open SQLite file {path} on the server.",
                hint="Confirm the file exists and python3 is installed on the target server.",
                detail=check.stderr.strip()[-500:] or None,
            )
        inst = cls(target, runner, f"SQLite {check.stdout.strip()}")
        # Verify file is a valid readable SQLite database right away.
        await inst._exec("SELECT name FROM sqlite_master LIMIT 1", read_only=True)
        return inst

    async def _exec(
        self,
        sql: str = "",
        params: list[Any] | None = None,
        *,
        limit: int = 500,
        read_only: bool | None = None,
        ops: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        ro = self._read_only if read_only is None else read_only
        payload = json.dumps({
            "path": self._path,
            "read_only": ro,
            "sql": sql,
            "params": params or [],
            "limit": limit,
            "mode": "batch" if ops is not None else "query",
            "ops": ops or [],
        }).encode()
        result = await self._runner.run(f"python3 -c {quote(_REMOTE_PY)}", input=payload, timeout=35)
        if result.exit_code:
            raise AppError(ErrorCode.db_query_failed, "SQLite command failed.", detail=result.stderr.strip()[-1000:])
        data = json.loads(result.stdout.strip())
        if not data.get("ok"):
            code_map = {
                "read_only": ErrorCode.db_read_only,
                "conflict": ErrorCode.db_conflict,
            }
            raise AppError(code_map.get(data.get("code", ""), ErrorCode.db_query_failed), data.get("message", "SQLite error"))
        return data

    async def close(self) -> None:
        return None

    async def set_read_only(self, read_only: bool) -> None:
        self._read_only = read_only

    async def list_objects(self) -> DbSchemaObjects:
        data = await self._exec(
            "SELECT name, type, tbl_name FROM sqlite_master "
            "WHERE type IN ('table','view','trigger') AND name NOT LIKE 'sqlite_%' ORDER BY type, name",
            read_only=True,
        )
        objects = [
            DbObjectSummary(
                schema_name="main",
                name=str(row[0]),
                kind="view" if row[1] == "view" else "trigger" if row[1] == "trigger" else "table",
                table_name=str(row[2]) if row[1] == "trigger" and row[2] else None,
            )
            for row in data["rows"]
        ]
        return DbSchemaObjects(database=self._path, databases=[self._path], schemas=["main"], objects=objects)

    async def _columns(self, table: str) -> list[DbColumnInfo]:
        ident = quote_ident(table, "sqlite")
        data = await self._exec(f"PRAGMA table_info({ident})", read_only=True)
        return [
            DbColumnInfo(
                name=str(r[1]),
                data_type=str(r[2] or "TEXT"),
                nullable=not bool(r[3]),
                default=str(r[4]) if r[4] is not None else None,
                is_pk=bool(r[5]),
            )
            for r in data["rows"]
        ]

    async def describe_table(self, schema_name: str, table: str) -> DbTableStructure:
        ddl_data = await self._exec(
            "SELECT type, sql FROM sqlite_master WHERE name = ? AND type IN ('table','view')",
            [table], read_only=True,
        )
        if not ddl_data["rows"]:
            raise AppError(ErrorCode.not_found, f"Table {table} does not exist.")
        kind = "view" if ddl_data["rows"][0][0] == "view" else "table"
        ddl = str(ddl_data["rows"][0][1] or "") + ";"
        columns = await self._columns(table)
        fk_data = await self._exec(f"PRAGMA foreign_key_list({quote_ident(table, 'sqlite')})", read_only=True)
        fks = [
            DbForeignKey(
                name=f"fk_{r[0]}_{r[1]}",
                column=str(r[3]),
                ref_schema="main",
                ref_table=str(r[2]),
                ref_column=str(r[4]),
                on_update=str(r[5]),
                on_delete=str(r[6]),
            )
            for r in fk_data["rows"]
        ]
        idx_data = await self._exec(f"PRAGMA index_list({quote_ident(table, 'sqlite')})", read_only=True)
        indexes: list[DbIndexInfo] = []
        for r in idx_data["rows"]:
            idx_name = str(r[1])
            info = await self._exec(f"PRAGMA index_info({quote_ident(idx_name, 'sqlite')})", read_only=True)
            cols = [str(x[2]) for x in info["rows"]]
            indexes.append(DbIndexInfo(
                name=idx_name, columns=cols, unique=bool(r[2]), primary=(r[3] == "pk"),
                method="btree", definition=f"INDEX {quote_ident(idx_name, 'sqlite')} ({', '.join(cols)})",
            ))
        return DbTableStructure(
            schema_name="main", name=table, kind=kind, columns=columns,
            primary_key=[c.name for c in columns if c.is_pk],
            foreign_keys=fks, referenced_by=[], indexes=indexes,
            constraints=[DbConstraintInfo(name="ddl", kind="SCHEMA", definition=ddl)],
            ddl=ddl,
        )

    async def er_graph(self, schema_name: str) -> DbErGraph:
        objs = await self.list_objects()
        tables: list[DbErTable] = []
        edges: list[DbErEdge] = []
        for obj in objs.objects:
            if obj.kind != "table":
                continue
            cols = await self._columns(obj.name)
            tables.append(DbErTable(schema_name="main", name=obj.name, columns=cols))
            fk_data = await self._exec(f"PRAGMA foreign_key_list({quote_ident(obj.name, 'sqlite')})", read_only=True)
            for r in fk_data["rows"]:
                edges.append(DbErEdge(
                    name=f"fk_{r[0]}", from_schema="main", from_table=obj.name, from_column=str(r[3]),
                    to_schema="main", to_table=str(r[2]), to_column=str(r[4]),
                ))
        lines = ["erDiagram"]
        for t in tables:
            lines.append(f"  {_mermaid_ident(t.name)} {{")
            for c in t.columns[:30]:
                typ = re.sub(r"[^A-Za-z0-9_]", "_", c.data_type)
                lines.append(f"    {typ} {_mermaid_ident(c.name)}{' PK' if c.is_pk else ''}")
            lines.append("  }")
        for e in edges:
            lines.append(
                f'  {_mermaid_ident(e.to_table)} ||--o{{ {_mermaid_ident(e.from_table)} : "{e.from_column}"'
            )
        return DbErGraph(schema_name="main", tables=tables, edges=edges, mermaid="\n".join(lines))

    async def browse_rows(self, request: DbBrowseRequest) -> DbQueryResult:
        started = time.monotonic()
        cols = await self._columns(request.table)
        if not cols:
            raise AppError(ErrorCode.not_found, f"Table {request.table} does not exist.")
        col_map = {c.name for c in cols}
        where_parts: list[str] = []
        params: list[Any] = []
        for f in request.filters:
            if f.column not in col_map:
                raise AppError(ErrorCode.invalid_request, f"Unknown column {f.column!r}.")
            ident = quote_ident(f.column, "sqlite")
            if f.op == "is_null":
                where_parts.append(f"{ident} IS NULL")
            elif f.op == "is_not_null":
                where_parts.append(f"{ident} IS NOT NULL")
            elif f.op in ("in", "not_in"):
                raw_list = f.value if isinstance(f.value, list) else [x.strip() for x in str(f.value or "").split(",") if x.strip()]
                params.extend(raw_list)
                kw = "IN" if f.op == "in" else "NOT IN"
                where_parts.append(f"{ident} {kw} ({', '.join(['?'] * len(raw_list))})" if raw_list else "1 = 0")
            elif f.op in ("like", "ilike"):
                params.append(str(f.value or ""))
                where_parts.append(f"LOWER(CAST({ident} AS TEXT)) LIKE LOWER(?)" if f.op == "ilike" else f"{ident} LIKE ?")
            else:
                op = {"=": "=", "!=": "<>", ">": ">", ">=": ">=", "<": "<", "<=": "<="}.get(f.op)
                if not op:
                    raise AppError(ErrorCode.invalid_request, f"Unsupported operator {f.op!r}.")
                params.append(f.value)
                where_parts.append(f"{ident} {op} ?")
        if request.where_sql and request.where_sql.strip():
            if ";" in request.where_sql or "--" in request.where_sql or "/*" in request.where_sql:
                raise AppError(ErrorCode.invalid_request, "Filter WHERE clause cannot contain ';', '--', or '/*'.")
            where_parts.append(f"({request.where_sql.strip()})")
        where = f" WHERE {' AND '.join(where_parts)}" if where_parts else ""
        order_parts = []
        for s in request.sorts:
            if s.column not in col_map:
                raise AppError(ErrorCode.invalid_request, f"Unknown sort column {s.column!r}.")
            order_parts.append(f"{quote_ident(s.column, 'sqlite')} {'DESC' if s.direction == 'desc' else 'ASC'}")
        order = f" ORDER BY {', '.join(order_parts)}" if order_parts else ""
        target = quote_ident(request.table, "sqlite")
        data = await self._exec(
            f"SELECT * FROM {target}{where}{order} LIMIT ? OFFSET ?",
            [*params, request.limit + 1, request.offset],
            limit=request.limit,
            read_only=True,
        )
        total: int | None = None
        if request.count_exact:
            cnt = await self._exec(f"SELECT COUNT(*) FROM {target}{where}", params, limit=1, read_only=True)
            total = int(cnt["rows"][0][0]) if cnt["rows"] else 0
        return DbQueryResult(
            columns=[DbResultColumn(name=c.name, data_type=c.data_type) for c in cols],
            rows=[[serialize_cell(v) for v in r] for r in data["rows"]],
            row_count=data["row_count"],
            total_count=total,
            has_more=data["truncated"],
            duration_ms=round((time.monotonic() - started) * 1000, 1),
        )

    def _render_preview(self, request: DbEditsRequest) -> list[str]:
        stmts: list[str] = []
        for op in request.ops:
            if isinstance(op, DbEditInsert):
                cols = list(op.values.keys())
                stmts.extend(format_insert_statements("", request.table, cols, [[op.values[c] for c in cols]], engine="sqlite"))
            elif isinstance(op, DbEditUpdate):
                stmts.append(format_update_statement("", request.table, op.pk, op.changes, engine="sqlite", original=op.original))
            elif isinstance(op, DbEditDelete):
                stmts.append(format_delete_statement("", request.table, op.pk, engine="sqlite", original=op.original))
        return stmts

    async def preview_edits(self, request: DbEditsRequest) -> DbEditsPreview:
        stmts = self._render_preview(request)
        return DbEditsPreview(statements=stmts, count=len(stmts))

    async def commit_edits(self, request: DbEditsRequest) -> DbEditsResult:
        if self._read_only:
            raise AppError(ErrorCode.db_read_only, "This connection is read only.")
        cols = await self._columns(request.table)
        col_map = {c.name for c in cols}
        pk = [c.name for c in cols if c.is_pk]
        if any(isinstance(op, (DbEditUpdate, DbEditDelete)) for op in request.ops) and not pk:
            raise AppError(ErrorCode.invalid_request, "This table has no primary key.")
        target = quote_ident(request.table, "sqlite")
        ops: list[dict[str, Any]] = []
        for op in request.ops:
            if isinstance(op, DbEditInsert):
                keys = [k for k in op.values if k in col_map]
                ops.append({
                    "sql": f"INSERT INTO {target} ({', '.join(quote_ident(k, 'sqlite') for k in keys)}) "
                           f"VALUES ({', '.join(['?'] * len(keys))})",
                    "params": [op.values[k] for k in keys],
                })
            elif isinstance(op, DbEditUpdate):
                params = list(op.changes.values())
                sets = [f"{quote_ident(k, 'sqlite')} = ?" for k in op.changes if k in col_map]
                wheres = _sqlite_where(op.pk, op.original, col_map, params)
                ops.append({
                    "sql": f"UPDATE {target} SET {', '.join(sets)} WHERE {' AND '.join(wheres)}",
                    "params": params,
                    "expect_one": True,
                })
            elif isinstance(op, DbEditDelete):
                params = []
                wheres = _sqlite_where(op.pk, op.original, col_map, params)
                ops.append({
                    "sql": f"DELETE FROM {target} WHERE {' AND '.join(wheres)}",
                    "params": params,
                    "expect_one": True,
                })
        started = time.monotonic()
        res = await self._exec(ops=ops, read_only=False)
        return DbEditsResult(
            committed=True,
            affected=int(res["affected"]),
            statements=self._render_preview(request),
            duration_ms=round((time.monotonic() - started) * 1000, 1),
        )

    async def run_statement(self, sql: str, *, limit: int = 500, query_id: str | None = None) -> DbQueryResult:
        started = time.monotonic()
        data = await self._exec(sql, limit=limit)
        return DbQueryResult(
            columns=[DbResultColumn(**c) for c in data["columns"]],
            rows=[[serialize_cell(v) for v in r] for r in data["rows"]],
            row_count=data["row_count"],
            has_more=data["truncated"],
            truncated=data["truncated"],
            duration_ms=round((time.monotonic() - started) * 1000, 1),
            command_tag=f"{data['row_count']} row(s)",
            query_id=query_id,
        )

    async def cancel_query(self, query_id: str) -> bool:
        return False

    async def count_matches(self, count_sql: str) -> int | None:
        try:
            data = await self._exec(count_sql, read_only=True)
            return int(data["rows"][0][0]) if data["rows"] else None
        except AppError:
            return None

    async def explain(self, sql: str, *, analyze: bool = False) -> DbExplainResult:
        if analyze and self._read_only and is_mutating_statement(sql, "sqlite"):
            raise AppError(ErrorCode.db_read_only, "Mutating statements are blocked in read-only mode.")
        data = await self._exec(f"EXPLAIN QUERY PLAN {sql}", read_only=True)
        plan = {
            "Node Type": "SQLite Query Plan",
            "Plans": [{"Node Type": str(r[-1])} for r in data["rows"]],
        }
        return DbExplainResult(plan=plan, raw=json.dumps(data["rows"], indent=2))

    async def active_queries(self) -> list[DbActiveQuery]:
        return []

    async def terminate_query(self, pid: str, *, terminate: bool = False) -> bool:
        return False

    async def stream_export(self, request: DbExportRequest) -> AsyncIterator[bytes]:
        sql = request.sql or f"SELECT * FROM {quote_ident(request.table or '', 'sqlite')}"
        data = await self._exec(sql, limit=50_000, read_only=True)
        cols = [c["name"] for c in data["columns"]]
        rows = data["rows"]
        if request.format in ("csv", "tsv"):
            delim = "\t" if request.format == "tsv" else ","
            yield format_csv_row(cols, delimiter=delim, neutralize=request.neutralize_formulas).encode()
            for r in rows:
                yield format_csv_row(r, delimiter=delim, neutralize=request.neutralize_formulas).encode()
        elif request.format == "jsonl":
            for r in rows:
                yield (json.dumps(dict(zip(cols, r, strict=True)), ensure_ascii=False) + "\n").encode()
        elif request.format == "json":
            yield json.dumps([dict(zip(cols, r, strict=True)) for r in rows], ensure_ascii=False, indent=2).encode()
        elif request.format in ("html", "ascii"):
            text = format_html_table(cols, rows) if request.format == "html" else format_ascii_table(cols, rows)
            yield text.encode("utf-8")
        elif request.format == "sql":
            stmts = format_insert_statements(
                "", request.table or "export", cols, rows,
                engine="sqlite", batch_size=request.batch_size, on_conflict_nothing=request.on_conflict_nothing,
            )
            yield ("\n".join(stmts) + "\n").encode()

    async def stream_dump_command(self, runner: RootRunner, schema_name: str | None = None) -> tuple[str, str]:
        script = f"exec python3 -c 'import sqlite3,sys; c=sqlite3.connect(sys.argv[1]); print(\"\\n\".join(c.iterdump()))' {quote(self._path)}"
        return script, "sqlite_dump.sql"

    async def import_rows(self, request: DbImportRequest) -> DbImportResult:
        if not request.dry_run and self._read_only:
            raise AppError(ErrorCode.db_read_only, "Switch to Read/Write mode to import rows.")
        import csv
        import io
        if request.format == "csv":
            parsed = list(csv.reader(io.StringIO(request.content)))
            cols, raw = (parsed[0], parsed[1:]) if parsed else ([], [])
        else:
            data = json.loads(request.content)
            cols = list(dict.fromkeys(k for r in data for k in r))
            raw = [[r.get(c) for c in cols] for r in data]
        if request.dry_run:
            return DbImportResult(ok=True, dry_run=True, row_count=len(raw), columns=cols, preview_rows=raw[:10])
        target = quote_ident(request.table, "sqlite")
        ops = [
            {
                "sql": f"INSERT INTO {target} ({', '.join(quote_ident(c, 'sqlite') for c in cols)}) "
                       f"VALUES ({', '.join(['?'] * len(cols))})",
                "params": [None if (request.empty_as_null and v == "") else v for v in r],
            }
            for r in raw
        ]
        res = await self._exec(ops=ops, read_only=False)
        return DbImportResult(ok=True, dry_run=False, row_count=int(res["affected"]), columns=cols, preview_rows=raw[:10])


def _sqlite_where(pk: dict[str, Any], original: dict[str, Any], col_map: set[str], params: list[Any]) -> list[str]:
    checks: list[str] = []
    seen: set[str] = set()
    for src in (pk, original):
        for col, val in src.items():
            if col in seen or col not in col_map:
                continue
            seen.add(col)
            ident = quote_ident(col, "sqlite")
            if val is None:
                checks.append(f"{ident} IS NULL")
            else:
                params.append(val)
                checks.append(f"{ident} IS ?")
    return checks


async def _sq_describe_routine(
    self: SqliteConnector,
    schema_name: str,
    name: str,
    kind: DbObjectKind,
    signature: str | None = None,
) -> DbRoutineDetail:
    if kind != "trigger":
        raise AppError(ErrorCode.invalid_request, f"SQLite does not support {kind} routines.")
    data = await self._exec(
        "SELECT tbl_name, sql FROM sqlite_master WHERE type = 'trigger' AND name = ?",
        [name], read_only=True,
    )
    if not data["rows"]:
        raise AppError(ErrorCode.not_found, f"Trigger {name} not found.")
    return DbRoutineDetail(
        schema_name="main", name=name, kind="trigger",
        table_name=str(data["rows"][0][0] or ""), ddl=str(data["rows"][0][1] or "") + ";",
    )


async def _sq_list_schema_columns(self: SqliteConnector, schema_name: str) -> dict[str, list[DbColumnInfo]]:
    objs = await self.list_objects()
    out: dict[str, list[DbColumnInfo]] = {}
    for obj in objs.objects:
        if obj.kind in ("table", "view"):
            out[obj.name] = await self._columns(obj.name)
    return out


async def _sq_table_action(self: SqliteConnector, request: DbTableActionRequest) -> DbTableActionResult:
    target = quote_ident(request.name, "sqlite")
    act = request.action
    if act == "truncate":
        stmts, msg = [f"DELETE FROM {target};"], f"Cleared all rows from {target}."
    elif act == "vacuum_analyze":
        stmts, msg = [f"ANALYZE {target};"], f"Analyzed {target}."
    elif act == "add_column":
        if not request.column_name or not request.data_type:
            raise AppError(ErrorCode.invalid_request, "Column name and data type are required.")
        clause = f"ALTER TABLE {target} ADD COLUMN {quote_ident(request.column_name, 'sqlite')} {validate_ddl_type(request.data_type)}"
        if request.default_expr and request.default_expr.strip():
            clause += f" DEFAULT {validate_default_expr(request.default_expr)}"
        if not request.nullable:
            clause += " NOT NULL"
        stmts, msg = [clause + ";"], f"Added column {request.column_name}."
    elif act == "rename_column":
        if not request.column_name or not request.new_name:
            raise AppError(ErrorCode.invalid_request, "Current and new column names are required.")
        stmts, msg = [(
            f"ALTER TABLE {target} RENAME COLUMN {quote_ident(request.column_name, 'sqlite')} "
            f"TO {quote_ident(request.new_name, 'sqlite')};"
        )], f"Renamed column {request.column_name} to {request.new_name}."
    elif act == "add_index":
        if not request.index_columns:
            raise AppError(ErrorCode.invalid_request, "Pick at least one column for the index.")
        idx_name = request.index_name or f"idx_{request.name}_{'_'.join(request.index_columns)}"
        cols = ", ".join(quote_ident(c, "sqlite") for c in request.index_columns)
        uniq = "UNIQUE " if request.index_unique else ""
        stmts, msg = [f"CREATE {uniq}INDEX {quote_ident(idx_name, 'sqlite')} ON {target} ({cols});"], (
            f"Created index {idx_name}."
        )
    elif act == "drop_index":
        if not request.index_name:
            raise AppError(ErrorCode.invalid_request, "Index name is required.")
        stmts, msg = [f"DROP INDEX {quote_ident(request.index_name, 'sqlite')};"], (
            f"Dropped index {request.index_name}."
        )
    else:
        raise AppError(ErrorCode.invalid_request, f"Action {act} is not supported for SQLite.")
    if request.dry_run:
        return DbTableActionResult(dry_run=True, executed=False, statements=stmts, message="Preview ready.")
    if self._read_only:
        raise AppError(ErrorCode.db_read_only, "This connection is read only.")
    for s in stmts:
        await self._exec(s.rstrip(";"), read_only=False)
    return DbTableActionResult(dry_run=False, executed=True, statements=stmts, message=msg)


async def _sq_search_data(self: SqliteConnector, request: DbSearchDataRequest) -> DbSearchDataResponse:
    started = time.monotonic()
    hits: list[DbSearchDataHit] = []
    scanned = 0
    truncated = False
    objs = await self.list_objects()
    tables = [o.name for o in objs.objects if o.kind == "table"]
    if len(tables) > request.max_tables:
        truncated = True
        tables = tables[: request.max_tables]
    needle = f"%{request.query}%"
    for tname in tables:
        scanned += 1
        cols = await self._columns(tname)
        pk_cols = [c.name for c in cols if c.is_pk]
        searchable = [c.name for c in cols if "INT" not in c.data_type.upper() and "BLOB" not in c.data_type.upper()]
        if not searchable:
            continue
        target = quote_ident(tname, "sqlite")
        sel_cols = list(dict.fromkeys([*pk_cols, *searchable]))
        sel_sql = ", ".join(quote_ident(c, "sqlite") for c in sel_cols)
        conds = " OR ".join(
            f"CAST({quote_ident(c, 'sqlite')} AS TEXT) LIKE ?" if request.case_sensitive
            else f"LOWER(CAST({quote_ident(c, 'sqlite')} AS TEXT)) LIKE LOWER(?)"
            for c in searchable
        )
        data = await self._exec(
            f"SELECT {sel_sql} FROM {target} WHERE {conds} LIMIT {request.max_hits_per_table}",
            [needle] * len(searchable), read_only=True,
        )
        cmp_q = request.query if request.case_sensitive else request.query.lower()
        for row in data["rows"]:
            rmap = dict(zip(sel_cols, row, strict=False))
            pk_obj = {k: serialize_cell(rmap[k]) for k in pk_cols}
            for col in searchable:
                val = rmap[col]
                if val is None:
                    continue
                sval = str(val)
                if cmp_q in (sval if request.case_sensitive else sval.lower()):
                    hits.append(DbSearchDataHit(schema_name="main", table=tname, column=col, pk=pk_obj, preview=sval[:200]))
                    break
    return DbSearchDataResponse(
        hits=hits, tables_scanned=scanned, truncated=truncated,
        duration_ms=round((time.monotonic() - started) * 1000, 1),
    )


SqliteConnector.describe_routine = _sq_describe_routine  # type: ignore[method-assign]
SqliteConnector.list_schema_columns = _sq_list_schema_columns  # type: ignore[method-assign]
SqliteConnector.table_action = _sq_table_action  # type: ignore[method-assign]
SqliteConnector.search_data = _sq_search_data  # type: ignore[method-assign]
