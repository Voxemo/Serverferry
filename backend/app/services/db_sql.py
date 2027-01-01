"""Pure SQL, escaping, safety analysis, CSV/Markdown/JSON formatting, and tunnel host checks.

No network or database calls live here so every security-sensitive rule can be exhaustively unit tested.
"""

import csv
import html
import io
import ipaddress
import json
import math
import re
from collections.abc import Iterable, Sequence
from datetime import date, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

import sqlglot
from sqlglot import exp

from app.errors import AppError
from app.schemas import DbEngine, DbRiskWarning, ErrorCode
from app.ssh import hosts

FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")
_PG_SAFE_IDENT = re.compile(r"^[a-z_][a-z0-9_$]*$")
_MUTATING_TYPES = (exp.Insert, exp.Update, exp.Delete, exp.Merge, exp.Drop, exp.Create, exp.Alter, exp.TruncateTable)


# --- tunnel SSRF validation ------------------------------------------------


def check_tunnel_target(host: str, port: int) -> str:
    """Validate a manual DB tunnel target host reachable *from the target SSH server*.

    Allows loopback on the target server (127.0.0.1 / ::1 / localhost) for local databases,
    plus anything allowed by ALLOWED_HOSTS. Blocks link-local / cloud metadata (169.254.169.254),
    unspecified, and multicast addresses always.
    """
    cleaned = host.strip().strip("[]").rstrip(".").lower()
    if not cleaned or any(ch.isspace() or ord(ch) < 32 for ch in cleaned):
        raise AppError(ErrorCode.db_tunnel_blocked, "This database host name is not valid.")
    if not (1 <= port <= 65535):
        raise AppError(ErrorCode.invalid_request, "Database port must be between 1 and 65535.")
    if cleaned == "localhost":
        return "127.0.0.1"
    try:
        ip = ipaddress.ip_address(cleaned)
    except ValueError:
        # Host name: allowed if it matches ALLOWED_HOSTS name/wildcard rules.
        if any(cleaned == pat or (pat.startswith("*.") and cleaned.endswith(pat[1:]))
               for pat in _host_patterns()):
            return cleaned
        raise AppError(
            ErrorCode.db_tunnel_blocked,
            f"Connecting to {host} through this server is not allowed.",
            hint="Use a detected container, localhost, or a host listed in ALLOWED_HOSTS.",
        ) from None
    mapped = ip.ipv4_mapped or ip if isinstance(ip, ipaddress.IPv6Address) else ip
    if mapped.is_link_local or mapped.is_unspecified or mapped.is_multicast:
        raise AppError(
            ErrorCode.db_tunnel_blocked,
            f"Connecting to {host} is blocked for security.",
            hint="Link-local and metadata addresses cannot be reached through a database tunnel.",
        )
    if mapped.is_loopback or hosts.is_allowed(cleaned, mapped):
        return str(mapped)
    raise AppError(
        ErrorCode.db_tunnel_blocked,
        f"Connecting to {host} is not allowed by ALLOWED_HOSTS.",
        hint="Ask an administrator to add this address or network to ALLOWED_HOSTS.",
    )


def _host_patterns() -> list[str]:
    from app.config import settings

    out: list[str] = []
    for entry in settings.allowed_hosts.split(","):
        item = entry.strip().lower().rstrip(".")
        if not item:
            continue
        try:
            ipaddress.ip_network(item, strict=False)
        except ValueError:
            out.append(item)
    return out


# --- dialect quoting & literals --------------------------------------------


def quote_ident(name: str, engine: DbEngine = "postgres") -> str:
    if "\0" in name:
        raise AppError(ErrorCode.invalid_request, "Identifier cannot contain a NUL character.")
    if engine in ("mysql", "mariadb", "clickhouse"):
        return "`" + name.replace("`", "``") + "`"
    return '"' + name.replace('"', '""') + '"'


def quote_table(schema: str, table: str, engine: DbEngine = "postgres") -> str:
    if engine in ("sqlite",) and not schema:
        return quote_ident(table, engine)
    return f"{quote_ident(schema, engine)}.{quote_ident(table, engine)}"


def format_literal(value: Any, engine: DbEngine = "postgres") -> str:
    if value is None:
        return "NULL"
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if math.isnan(value):
            return "'NaN'::float8" if engine == "postgres" else "NULL"
        if math.isinf(value):
            sign = "-" if value < 0 else ""
            return f"'{sign}Infinity'::float8" if engine == "postgres" else "NULL"
        return repr(value)
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (bytes, bytearray, memoryview)):
        hex_str = bytes(value).hex()
        if engine == "postgres":
            return f"'\\x{hex_str}'::bytea"
        return f"X'{hex_str}'"
    if isinstance(value, (datetime, date, UUID)):
        return _quote_string(str(value), engine)
    if isinstance(value, (dict, list)):
        text = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
        return _quote_string(text, engine)
    return _quote_string(str(value), engine)


def _quote_string(text: str, engine: DbEngine) -> str:
    clean = text.replace("\0", "")
    if engine == "postgres":
        if "\\" in clean or "\n" in clean or "\r" in clean:
            escaped = (
                clean.replace("\\", "\\\\")
                .replace("'", "''")
                .replace("\r", "\\r")
                .replace("\n", "\\n")
            )
            return f"E'{escaped}'"
        return "'" + clean.replace("'", "''") + "'"
    if engine in ("mysql", "mariadb", "clickhouse"):
        escaped = (
            clean.replace("\\", "\\\\")
            .replace("'", "''")
            .replace("\r", "\\r")
            .replace("\n", "\\n")
        )
        return f"'{escaped}'"
    return "'" + clean.replace("'", "''") + "'"


def serialize_cell(value: Any) -> Any:
    """Turn driver values into JSON-safe values without losing 64-bit integer precision."""
    if value is None or isinstance(value, (bool, str)):
        return value
    if isinstance(value, int):
        # JS Number loses precision beyond 2^53 - 1. Send huge ints as strings.
        return str(value) if abs(value) > 9_007_199_254_740_991 else value
    if isinstance(value, float):
        if math.isnan(value):
            return "NaN"
        if math.isinf(value):
            return "-Infinity" if value < 0 else "Infinity"
        return value
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, (bytes, bytearray, memoryview)):
        return "\\x" + bytes(value).hex()
    if isinstance(value, dict):
        return {str(k): serialize_cell(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [serialize_cell(v) for v in value]
    return str(value)


# --- SQL script generators -------------------------------------------------


def format_insert_statements(
    schema: str,
    table: str,
    columns: Sequence[str],
    rows: Sequence[Sequence[Any]],
    *,
    engine: DbEngine = "postgres",
    batch_size: int = 1,
    on_conflict_nothing: bool = False,
) -> list[str]:
    if not rows or not columns:
        return []
    target = quote_table(schema, table, engine)
    cols = ", ".join(quote_ident(col, engine) for col in columns)
    size = max(1, min(batch_size, 500))
    prefix = "INSERT IGNORE INTO" if (on_conflict_nothing and engine in ("mysql", "mariadb")) else "INSERT INTO"
    suffix = " ON CONFLICT DO NOTHING" if (on_conflict_nothing and engine in ("postgres", "sqlite")) else ""
    out: list[str] = []
    for start in range(0, len(rows), size):
        chunk = rows[start : start + size]
        tuples = [
            "(" + ", ".join(format_literal(cell, engine) for cell in row) + ")"
            for row in chunk
        ]
        out.append(f"{prefix} {target} ({cols}) VALUES {', '.join(tuples)}{suffix};")
    return out


def format_update_statement(
    schema: str,
    table: str,
    pk: dict[str, Any],
    changes: dict[str, Any],
    *,
    engine: DbEngine = "postgres",
    original: dict[str, Any] | None = None,
) -> str:
    target = quote_table(schema, table, engine)
    sets = ", ".join(f"{quote_ident(col, engine)} = {format_literal(val, engine)}" for col, val in changes.items())
    where = _build_where_clause(pk, original or {}, engine)
    return f"UPDATE {target} SET {sets} WHERE {where};"


def format_delete_statement(
    schema: str,
    table: str,
    pk: dict[str, Any],
    *,
    engine: DbEngine = "postgres",
    original: dict[str, Any] | None = None,
) -> str:
    target = quote_table(schema, table, engine)
    where = _build_where_clause(pk, original or {}, engine)
    return f"DELETE FROM {target} WHERE {where};"


def format_select_in(
    schema: str,
    table: str,
    column: str,
    values: Sequence[Any],
    *,
    engine: DbEngine = "postgres",
) -> str:
    target = quote_table(schema, table, engine)
    col = quote_ident(column, engine)
    non_null = [v for v in values if v is not None]
    has_null = len(non_null) != len(values)
    parts: list[str] = []
    if non_null:
        literals = ", ".join(format_literal(v, engine) for v in dict.fromkeys(
            v if isinstance(v, (str, int, float, bool)) else json.dumps(v, sort_keys=True) for v in non_null
        ))
        parts.append(f"{col} IN ({literals})")
    if has_null:
        parts.append(f"{col} IS NULL")
    where = " OR ".join(parts) if parts else "1 = 0"
    return f"SELECT * FROM {target} WHERE {where};"


def _build_where_clause(pk: dict[str, Any], original: dict[str, Any], engine: DbEngine) -> str:
    checks: list[str] = []
    seen: set[str] = set()
    for col, val in pk.items():
        seen.add(col)
        checks.append(_eq_expr(col, val, engine))
    for col, val in original.items():
        if col in seen:
            continue
        checks.append(_eq_expr(col, val, engine))
    return " AND ".join(checks)


def _eq_expr(col: str, val: Any, engine: DbEngine) -> str:
    ident = quote_ident(col, engine)
    if val is None:
        return f"{ident} IS NULL"
    lit = format_literal(val, engine)
    if engine == "postgres":
        return f"{ident} IS NOT DISTINCT FROM {lit}"
    return f"{ident} = {lit}"


# --- CSV / TSV / Markdown / JSONL export -----------------------------------


def neutralize_csv_cell(value: Any) -> Any:
    if isinstance(value, str) and value and value[0] in FORMULA_PREFIXES:
        return "'" + value
    return value


def format_csv_row(values: Sequence[Any], *, delimiter: str = ",", neutralize: bool = True) -> str:
    buf = io.StringIO()
    writer = csv.writer(buf, delimiter=delimiter, lineterminator="\n")
    cells = []
    for raw in values:
        val = serialize_cell(raw)
        if val is None:
            cell: Any = ""
        elif isinstance(val, (dict, list)):
            cell = json.dumps(val, ensure_ascii=False)
        else:
            cell = str(val)
        cells.append(neutralize_csv_cell(cell) if neutralize else cell)
    writer.writerow(cells)
    return buf.getvalue()


def format_markdown_table(columns: Sequence[str], rows: Iterable[Sequence[Any]]) -> str:
    def esc(val: Any) -> str:
        if val is None:
            return "NULL"
        text = json.dumps(val, ensure_ascii=False) if isinstance(val, (dict, list)) else str(val)
        return text.replace("|", "\\|").replace("\r\n", "<br>").replace("\n", "<br>")

    lines = [
        "| " + " | ".join(esc(c) for c in columns) + " |",
        "| " + " | ".join("---" for _ in columns) + " |",
    ]
    for row in rows:
        lines.append("| " + " | ".join(esc(v) for v in row) + " |")
    return "\n".join(lines)


def format_html_table(columns: Sequence[str], rows: Iterable[Sequence[Any]]) -> str:
    def cell(val: Any) -> str:
        if val is None:
            return "<em>NULL</em>"
        text = json.dumps(val, ensure_ascii=False) if isinstance(val, (dict, list)) else str(val)
        return html.escape(text)

    head = "".join(f"<th>{html.escape(c)}</th>" for c in columns)
    body = "\n".join("<tr>" + "".join(f"<td>{cell(v)}</td>" for v in row) + "</tr>" for row in rows)
    return f"<table>\n<thead><tr>{head}</tr></thead>\n<tbody>\n{body}\n</tbody>\n</table>\n"


def format_ascii_table(columns: Sequence[str], rows: Sequence[Sequence[Any]]) -> str:
    def s(val: Any) -> str:
        if val is None:
            return "NULL"
        text = json.dumps(val, ensure_ascii=False) if isinstance(val, (dict, list)) else str(val)
        return text.replace("\r\n", " ").replace("\n", " ")

    str_rows = [[s(v) for v in row] for row in rows]
    widths = [len(c) for c in columns]
    for r in str_rows:
        for i, val in enumerate(r):
            if i < len(widths):
                widths[i] = min(max(widths[i], len(val)), 60)
    sep = "+" + "+".join("-" * (w + 2) for w in widths) + "+"
    def fmt_row(vals: Sequence[str]) -> str:
        cells = []
        for i, w in enumerate(widths):
            raw = vals[i] if i < len(vals) else ""
            txt = raw if len(raw) <= w else raw[: max(0, w - 1)] + "…"
            cells.append(" " + txt.ljust(w) + " ")
        return "|" + "|".join(cells) + "|"
    out = [sep, fmt_row(columns), sep]
    out.extend(fmt_row(r) for r in str_rows)
    out.append(sep)
    return "\n".join(out) + "\n"


def format_sql_pretty(sql: str, engine: DbEngine = "postgres") -> str:
    """Format SQL with sqlglot pretty-printing for the selected dialect."""
    dialect = _dialect(engine)
    try:
        formatted = sqlglot.transpile(sql, read=dialect, write=dialect, pretty=True)
    except sqlglot.errors.ParseError as exc:
        raise AppError(
            ErrorCode.invalid_request,
            "Could not format this SQL statement.",
            hint="Fix the syntax error first, then format again.",
            detail=str(exc)[:400],
        ) from None
    cleaned = [part.strip() for part in formatted if part and part.strip()]
    return ";\n\n".join(cleaned) + (";" if cleaned else "")


_SAFE_DDL_TYPE = re.compile(r"^[A-Za-z][A-Za-z0-9_(),.\s\[\]]*$")


def validate_ddl_type(data_type: str) -> str:
    cleaned = data_type.strip()
    if not cleaned or not _SAFE_DDL_TYPE.fullmatch(cleaned) or ";" in cleaned:
        raise AppError(ErrorCode.invalid_request, f"Invalid column data type: {data_type!r}.")
    return cleaned


def validate_default_expr(expr: str) -> str:
    cleaned = expr.strip()
    if not cleaned or ";" in cleaned or "--" in cleaned or "/*" in cleaned:
        raise AppError(ErrorCode.invalid_request, "Default expression cannot contain ';', '--', or '/*'.")
    return cleaned


# --- sqlglot statement splitting & safety classification -------------------


def _dialect(engine: DbEngine) -> str:
    return {
        "postgres": "postgres",
        "mysql": "mysql",
        "mariadb": "mysql",
        "sqlite": "sqlite",
        "clickhouse": "clickhouse",
    }.get(engine, "postgres")


def split_statements(sql: str, engine: DbEngine = "postgres") -> list[str]:
    """Split SQL text into executable statements respecting quotes, comments, and $$ blocks."""
    dialect = _dialect(engine)
    try:
        parsed = sqlglot.parse(sql, read=dialect)
    except sqlglot.errors.ParseError:
        return _fallback_split(sql)
    result: list[str] = []
    for stmt in parsed:
        if stmt is None or isinstance(stmt, exp.Comment):
            continue
        rendered = stmt.sql(dialect=dialect).strip()
        if not rendered or re.fullmatch(r"(?:/\*.*?\*/|--[^\n]*\n?|\s)+", rendered, flags=re.DOTALL):
            continue
        result.append(rendered)
    if result:
        return result
    stripped = sql.strip().rstrip(";").strip()
    if not stripped or re.fullmatch(r"(?:/\*.*?\*/|--[^\n]*\n?|\s)+", stripped, flags=re.DOTALL):
        return []
    return [stripped]


def _fallback_split(sql: str) -> list[str]:
    """Simple quote-aware splitter used when sqlglot hits dialect-specific extensions."""
    parts: list[str] = []
    buf: list[str] = []
    i, n = 0, len(sql)
    in_single = in_double = False
    dollar_tag: str | None = None
    while i < n:
        ch = sql[i]
        if dollar_tag:
            if sql.startswith(dollar_tag, i):
                buf.append(dollar_tag)
                i += len(dollar_tag)
                dollar_tag = None
                continue
            buf.append(ch)
            i += 1
            continue
        if not in_single and not in_double and sql.startswith("--", i):
            end = sql.find("\n", i)
            end = n if end < 0 else end + 1
            buf.append(sql[i:end])
            i = end
            continue
        if not in_single and not in_double and sql.startswith("/*", i):
            end = sql.find("*/", i + 2)
            end = n if end < 0 else end + 2
            buf.append(sql[i:end])
            i = end
            continue
        if not in_double and ch == "'":
            if in_single and i + 1 < n and sql[i + 1] == "'":
                buf.append("''")
                i += 2
                continue
            in_single = not in_single
        elif not in_single and ch == '"':
            if in_double and i + 1 < n and sql[i + 1] == '"':
                buf.append('""')
                i += 2
                continue
            in_double = not in_double
        elif not in_single and not in_double and ch == "$":
            match = re.match(r"\$[A-Za-z0-9_]*\$", sql[i:])
            if match:
                dollar_tag = match.group(0)
                buf.append(dollar_tag)
                i += len(dollar_tag)
                continue
        if not in_single and not in_double and ch == ";":
            chunk = "".join(buf).strip()
            if chunk:
                parts.append(chunk)
            buf = []
            i += 1
            continue
        buf.append(ch)
        i += 1
    tail = "".join(buf).strip()
    if tail:
        parts.append(tail)
    return parts


def classify_risks(statements: Sequence[str], engine: DbEngine = "postgres") -> list[DbRiskWarning]:
    """Identify destructive or broad statements using SQL AST analysis."""
    dialect = _dialect(engine)
    warnings: list[DbRiskWarning] = []
    for raw in statements:
        try:
            tree = sqlglot.parse_one(raw, read=dialect)
        except sqlglot.errors.ParseError:
            # Be conservative on unparseable statements containing destructive leading keywords.
            lead = raw.lstrip().split(None, 1)[0].upper() if raw.strip() else ""
            if lead in ("DROP", "TRUNCATE", "GRANT", "REVOKE"):
                kind = "drop" if lead == "DROP" else "truncate" if lead == "TRUNCATE" else "grant"
                warnings.append(DbRiskWarning(
                    kind=kind,
                    message=f"This runs a {lead} statement.",
                    statement=raw[:500],
                ))
            continue
        if tree is None:
            continue
        warnings.extend(_risks_in_tree(tree, raw))
    return warnings


def is_mutating_statement(sql: str, engine: DbEngine = "postgres") -> bool:
    dialect = _dialect(engine)
    try:
        tree = sqlglot.parse_one(sql, read=dialect)
    except sqlglot.errors.ParseError:
        lead = sql.lstrip().split(None, 1)[0].upper() if sql.strip() else ""
        return lead in ("INSERT", "UPDATE", "DELETE", "DROP", "TRUNCATE", "ALTER", "CREATE", "GRANT", "REVOKE")
    if tree is None:
        return False
    return isinstance(tree, _MUTATING_TYPES) or any(isinstance(node, _MUTATING_TYPES) for node in tree.walk())


def _risks_in_tree(tree: exp.Expression, raw: str) -> list[DbRiskWarning]:
    out: list[DbRiskWarning] = []
    snippet = raw[:500]
    if isinstance(tree, exp.Drop):
        out.append(DbRiskWarning(kind="drop", message="This permanently drops a database object.", statement=snippet))
    elif isinstance(tree, exp.TruncateTable):
        out.append(DbRiskWarning(kind="truncate", message="This removes every row in the table.", statement=snippet))
    elif isinstance(tree, exp.Alter):
        out.append(DbRiskWarning(kind="alter", message="This changes the structure of a table or object.",
                                 statement=snippet))
    elif isinstance(tree, (exp.Grant, exp.Revoke)):
        out.append(DbRiskWarning(kind="grant", message="This changes database permissions.", statement=snippet))
    else:
        for node in tree.walk():
            if isinstance(node, exp.Delete) and not node.args.get("where"):
                out.append(DbRiskWarning(
                    kind="delete_all",
                    message="DELETE has no WHERE clause — it will delete every row in the table.",
                    statement=snippet,
                ))
            elif isinstance(node, exp.Update) and not node.args.get("where"):
                out.append(DbRiskWarning(
                    kind="update_all",
                    message="UPDATE has no WHERE clause — it will change every row in the table.",
                    statement=snippet,
                ))
    return out


def dry_run_count_sql(sql: str, engine: DbEngine = "postgres") -> str | None:
    """For a top-level UPDATE or DELETE, build a SELECT COUNT(*) showing how many rows match."""
    dialect = _dialect(engine)
    try:
        tree = sqlglot.parse_one(sql, read=dialect)
    except sqlglot.errors.ParseError:
        return None
    if not isinstance(tree, (exp.Delete, exp.Update)):
        return None
    target = tree.this
    if target is None:
        return None
    query = exp.select(exp.func("count", exp.Star())).from_(target.copy())
    where = tree.args.get("where")
    if where is not None:
        query = query.where(where.this.copy())
    return query.sql(dialect=dialect)
