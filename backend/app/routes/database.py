"""Database client routes. Every response sets Cache-Control: no-store and never audits row data or secrets."""

import re
from typing import Annotated

from fastapi import APIRouter, Depends, Response
from fastapi.responses import StreamingResponse

from app.errors import AppError
from app.routes.deps import Conn
from app.schemas import (
    DbActiveQuery,
    DbBrowseRequest,
    DbColumnDiffItem,
    DbConnection,
    DbConnectRequest,
    DbDiscovered,
    DbEditsPreview,
    DbEditsRequest,
    DbEditsResult,
    DbErGraph,
    DbExplainRequest,
    DbExplainResult,
    DbExportRequest,
    DbFormatRequest,
    DbFormatResponse,
    DbImportRequest,
    DbImportResult,
    DbModeRequest,
    DbObjectKind,
    DbQueryRequest,
    DbQueryResponse,
    DbQueryResult,
    DbRiskWarning,
    DbRoutineDetail,
    DbSchemaColumnsResponse,
    DbSchemaDiffRequest,
    DbSchemaDiffResponse,
    DbSchemaObjects,
    DbSearchDataRequest,
    DbSearchDataResponse,
    DbSwitchDatabaseRequest,
    DbTableActionRequest,
    DbTableActionResult,
    DbTableDiffItem,
    DbTableStructure,
    ErrorCode,
    MongoCollectionsResponse,
    MongoDeleteRequest,
    MongoExportRequest,
    MongoFindRequest,
    MongoFindResult,
    MongoIndexInfo,
    MongoInsertRequest,
    MongoUpdateRequest,
    RedisCommandRequest,
    RedisCommandResult,
    RedisInfoSummary,
    RedisKeyDetail,
    RedisScanResult,
    RedisSetKeyRequest,
    RedisTtlRequest,
)
from app.services import audit, docker_service
from app.services.db_connectors.mongodb import MongoConnector
from app.services.db_connectors.redis_conn import RedisConnector
from app.services.db_sessions import DbEntry, db_sessions
from app.services.db_sql import (
    classify_risks,
    dry_run_count_sql,
    format_sql_pretty,
    is_mutating_statement,
    split_statements,
)

router = APIRouter(prefix="/connections/{cid}/db")


def _no_store(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"


NoStore = Depends(_no_store)


def _db_entry(db_id: str, conn: Conn) -> DbEntry:
    return db_sessions.get(conn.session_id, conn.id, db_id)


DbDep = Annotated[DbEntry, Depends(_db_entry)]


@router.get("/discover", dependencies=[NoStore])
async def discover(conn: Conn) -> list[DbDiscovered]:
    return await docker_service.discover_databases(conn)


@router.get("/connections", dependencies=[NoStore])
async def list_db_connections(conn: Conn) -> list[DbConnection]:
    return db_sessions.list_for(conn.session_id, conn.id)


@router.post("/connections", status_code=201, dependencies=[NoStore])
async def connect_db(body: DbConnectRequest, conn: Conn) -> DbConnection:
    entry = await db_sessions.connect(conn.session_id, conn, body)
    await audit.record(
        conn, "db.connect", f"{entry.target.host}:{entry.target.port}/{entry.target.database}",
        engine=entry.connector.capabilities.engine, read_only=body.read_only,
    )
    return entry.to_schema()


@router.delete("/connections/{db_id}", status_code=204)
async def disconnect_db(db_id: str, conn: Conn) -> None:
    entry = await db_sessions.disconnect(conn.session_id, conn.id, db_id)
    await audit.record(
        conn, "db.disconnect", f"{entry.target.host}:{entry.target.port}/{entry.target.database}",
        engine=entry.connector.capabilities.engine,
    )


@router.patch("/connections/{db_id}/mode", dependencies=[NoStore])
async def set_mode(body: DbModeRequest, db: DbDep, conn: Conn) -> DbConnection:
    await db.connector.set_read_only(body.read_only)
    await audit.record(
        conn, "db.mode", db.target.database,
        engine=db.connector.capabilities.engine, read_only=body.read_only,
    )
    return db.to_schema()


@router.get("/connections/{db_id}/objects", dependencies=[NoStore])
async def list_objects(db: DbDep) -> DbSchemaObjects:
    return await db.connector.list_objects()


@router.get("/connections/{db_id}/structure", dependencies=[NoStore])
async def describe_table(schema_name: str, table: str, db: DbDep) -> DbTableStructure:
    return await db.connector.describe_table(schema_name, table)


@router.get("/connections/{db_id}/er", dependencies=[NoStore])
async def er_graph(schema_name: str, db: DbDep) -> DbErGraph:
    return await db.connector.er_graph(schema_name)


@router.post("/connections/{db_id}/browse", dependencies=[NoStore])
async def browse(body: DbBrowseRequest, db: DbDep) -> DbQueryResult:
    return await db.connector.browse_rows(body)


@router.post("/connections/{db_id}/edits/preview", dependencies=[NoStore])
async def preview_edits(body: DbEditsRequest, db: DbDep) -> DbEditsPreview:
    return await db.connector.preview_edits(body)


@router.post("/connections/{db_id}/edits/commit", dependencies=[NoStore])
async def commit_edits(body: DbEditsRequest, db: DbDep, conn: Conn) -> DbEditsResult:
    try:
        result = await db.connector.commit_edits(body)
    except AppError as exc:
        await audit.record(
            conn, "db.commit", f"{body.schema_name}.{body.table}", "failed",
            engine=db.connector.capabilities.engine, database=db.target.database,
            ops=len(body.ops), error=exc.info.code.value,
        )
        raise
    await audit.record(
        conn, "db.commit", f"{body.schema_name}.{body.table}",
        engine=db.connector.capabilities.engine, database=db.target.database,
        affected=result.affected, ops=len(body.ops), duration_ms=result.duration_ms,
    )
    return result


@router.post("/connections/{db_id}/query", dependencies=[NoStore])
async def run_query(body: DbQueryRequest, db: DbDep, conn: Conn) -> DbQueryResponse:
    engine = db.connector.capabilities.engine
    statements = split_statements(body.sql, engine)
    if not statements:
        raise AppError(ErrorCode.invalid_request, "Write a SQL statement first.")
    read_only = getattr(db.connector, "_read_only", True)
    warnings = classify_risks(statements, engine)
    if warnings and not body.confirm_risk:
        if body.dry_run_count:
            enriched: list[DbRiskWarning] = []
            for w in warnings:
                est = None
                if count_sql := dry_run_count_sql(w.statement, engine):
                    est = await db.connector.count_matches(count_sql)
                enriched.append(w.model_copy(update={"affected_estimate": est}))
            warnings = enriched
        return DbQueryResponse(blocked=True, warnings=warnings, results=[])

    results: list[DbQueryResult] = []
    for idx, stmt in enumerate(statements):
        if read_only and is_mutating_statement(stmt, engine):
            raise AppError(
                ErrorCode.db_read_only,
                "This connection is read only. Write statements are blocked.",
                hint="Switch to Read/Write mode only when you intend to modify data.",
            )
        qid = f"{body.query_id}-{idx}" if body.query_id else None
        try:
            res = await db.connector.run_statement(stmt, limit=body.limit, query_id=qid)
        except AppError as exc:
            await audit.record(
                conn, "db.query", db.target.database, "failed",
                engine=engine, mutating=is_mutating_statement(stmt, engine),
                error=exc.info.code.value,
            )
            raise
        results.append(res)
        if is_mutating_statement(stmt, engine):
            # Never log SQL text (may contain literals/PII); metadata only.
            await audit.record(
                conn, "db.query", db.target.database,
                engine=engine, mutating=True, row_count=res.row_count, duration_ms=res.duration_ms,
            )
    return DbQueryResponse(blocked=False, warnings=warnings, results=results)


@router.post("/connections/{db_id}/query/{query_id}/cancel", dependencies=[NoStore])
async def cancel_query(query_id: str, db: DbDep, conn: Conn) -> dict[str, bool]:
    cancelled = await db.connector.cancel_query(query_id)
    await audit.record(conn, "db.cancel", db.target.database, engine=db.connector.capabilities.engine,
                       cancelled=cancelled)
    return {"cancelled": cancelled}


@router.post("/connections/{db_id}/explain", dependencies=[NoStore])
async def explain(body: DbExplainRequest, db: DbDep) -> DbExplainResult:
    engine = db.connector.capabilities.engine
    statements = split_statements(body.sql, engine)
    if len(statements) != 1:
        raise AppError(ErrorCode.invalid_request, "EXPLAIN supports one statement at a time.")
    stmt = statements[0]
    if body.analyze and is_mutating_statement(stmt, engine) and not body.confirm_write:
        return DbExplainResult(
            plan=None,
            raw="",
            warnings=[DbRiskWarning(
                kind="explain_write",
                message="EXPLAIN ANALYZE actually executes this write statement.",
                statement=stmt[:500],
            )],
        )
    return await db.connector.explain(stmt, analyze=body.analyze)


@router.get("/connections/{db_id}/activity", dependencies=[NoStore])
async def active_queries(db: DbDep) -> list[DbActiveQuery]:
    return await db.connector.active_queries()


@router.post("/connections/{db_id}/activity/{pid}/cancel", dependencies=[NoStore])
async def stop_active_query(pid: str, db: DbDep, conn: Conn, terminate: bool = False) -> dict[str, bool]:
    ok = await db.connector.terminate_query(pid, terminate=terminate)
    await audit.record(
        conn, "db.terminate" if terminate else "db.cancel", f"{db.target.database}:{pid}",
        engine=db.connector.capabilities.engine, stopped=ok,
    )
    return {"stopped": ok}


@router.post("/connections/{db_id}/export")
async def export_data(body: DbExportRequest, db: DbDep, conn: Conn) -> Response:
    label = body.table or "query"
    safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", label)
    ext = {
        "csv": "csv", "tsv": "tsv", "json": "json", "jsonl": "jsonl",
        "sql": "sql", "html": "html", "ascii": "txt",
    }[body.format]
    media = {
        "csv": "text/csv; charset=utf-8",
        "tsv": "text/tab-separated-values; charset=utf-8",
        "json": "application/json; charset=utf-8",
        "jsonl": "application/x-ndjson; charset=utf-8",
        "sql": "application/sql; charset=utf-8",
        "html": "text/html; charset=utf-8",
        "ascii": "text/plain; charset=utf-8",
    }[body.format]
    await audit.record(
        conn, "db.export", f"{db.target.database}:{label}",
        engine=db.connector.capabilities.engine, format=body.format,
    )
    return StreamingResponse(
        db.connector.stream_export(body),
        media_type=media,
        headers={
            "Content-Disposition": f'attachment; filename="{safe}.{ext}"',
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get("/connections/{db_id}/dump")
async def dump_database(db: DbDep, conn: Conn, schema_name: str | None = None) -> Response:
    from app.routes.connections import LogDownload

    script, filename = await db.connector.stream_dump_command(conn.runner, schema_name)
    await audit.record(
        conn, "db.dump", f"{db.target.database}" + (f".{schema_name}" if schema_name else ""),
        engine=db.connector.capabilities.engine,
    )
    return LogDownload(conn.runner, script, filename)


@router.post("/connections/{db_id}/import", dependencies=[NoStore])
async def import_data(body: DbImportRequest, db: DbDep, conn: Conn) -> DbImportResult:
    result = await db.connector.import_rows(body)
    if not body.dry_run:
        await audit.record(
            conn, "db.import", f"{body.schema_name}.{body.table}", "ok" if result.ok else "failed",
            engine=db.connector.capabilities.engine, database=db.target.database,
            format=body.format, row_count=result.row_count,
        )
    return result


# --- DataGrip power-tool routes -------------------------------------------


@router.get("/connections/{db_id}/routine", dependencies=[NoStore])
async def describe_routine(
    schema_name: str,
    name: str,
    kind: DbObjectKind,
    db: DbDep,
    signature: str | None = None,
) -> DbRoutineDetail:
    return await db.connector.describe_routine(schema_name, name, kind, signature)


@router.get("/connections/{db_id}/schema-columns", dependencies=[NoStore])
async def list_schema_columns(schema_name: str, db: DbDep) -> DbSchemaColumnsResponse:
    cols = await db.connector.list_schema_columns(schema_name)
    return DbSchemaColumnsResponse(schema_name=schema_name, columns=cols)


@router.post("/connections/{db_id}/format", dependencies=[NoStore])
async def format_sql_endpoint(body: DbFormatRequest, db: DbDep) -> DbFormatResponse:
    return DbFormatResponse(sql=format_sql_pretty(body.sql, db.connector.capabilities.engine))


@router.post("/connections/{db_id}/switch-database", dependencies=[NoStore])
async def switch_database(body: DbSwitchDatabaseRequest, db: DbDep, conn: Conn) -> DbConnection:
    updated = await db_sessions.switch_database(conn.session_id, conn.id, db.id, body.database)
    await audit.record(
        conn, "db.switch", f"{updated.target.host}:{updated.target.port}/{updated.target.database}",
        engine=updated.connector.capabilities.engine,
    )
    return updated.to_schema()


@router.post("/connections/{db_id}/table-action", dependencies=[NoStore])
async def table_action(body: DbTableActionRequest, db: DbDep, conn: Conn) -> DbTableActionResult:
    result = await db.connector.table_action(body)
    if result.executed:
        await audit.record(
            conn, "db.ddl", f"{body.schema_name}.{body.name}",
            engine=db.connector.capabilities.engine, action_kind=body.action,
        )
    return result


@router.post("/connections/{db_id}/search-data", dependencies=[NoStore])
async def search_data(body: DbSearchDataRequest, db: DbDep, conn: Conn) -> DbSearchDataResponse:
    result = await db.connector.search_data(body)
    # Never audit the search needle (could contain customer data/PII).
    await audit.record(
        conn, "db.search", body.schema_name,
        engine=db.connector.capabilities.engine, tables_scanned=result.tables_scanned, hits=len(result.hits),
    )
    return result


@router.post("/connections/{db_id}/schema-diff", dependencies=[NoStore])
async def schema_diff(body: DbSchemaDiffRequest, db: DbDep, conn: Conn) -> DbSchemaDiffResponse:
    target_entry = (
        db_sessions.get(conn.session_id, conn.id, body.target_db_id)
        if body.target_db_id
        else db
    )
    src_objs = await db.connector.list_objects()
    dst_objs = await target_entry.connector.list_objects()
    src_tables = sorted(o.name for o in src_objs.objects if o.schema_name == body.source_schema and o.kind == "table")
    dst_tables = sorted(o.name for o in dst_objs.objects if o.schema_name == body.target_schema and o.kind == "table")
    src_set, dst_set = set(src_tables), set(dst_tables)

    diffs: list[DbTableDiffItem] = []
    for tname in sorted(src_set - dst_set):
        diffs.append(DbTableDiffItem(table=tname, status="removed"))
    for tname in sorted(dst_set - src_set):
        diffs.append(DbTableDiffItem(table=tname, status="added"))
    for tname in sorted(src_set & dst_set):
        s_struct = await db.connector.describe_table(body.source_schema, tname)
        d_struct = await target_entry.connector.describe_table(body.target_schema, tname)
        s_cols = {c.name: c for c in s_struct.columns}
        d_cols = {c.name: c for c in d_struct.columns}
        col_diffs: list[DbColumnDiffItem] = []
        for cname in sorted(set(s_cols) - set(d_cols)):
            col_diffs.append(DbColumnDiffItem(name=cname, status="removed", source_type=s_cols[cname].data_type))
        for cname in sorted(set(d_cols) - set(s_cols)):
            col_diffs.append(DbColumnDiffItem(name=cname, status="added", target_type=d_cols[cname].data_type))
        for cname in sorted(set(s_cols) & set(d_cols)):
            sc, dc = s_cols[cname], d_cols[cname]
            reasons: list[str] = []
            if sc.data_type.lower() != dc.data_type.lower():
                reasons.append(f"type {sc.data_type} -> {dc.data_type}")
            if sc.nullable != dc.nullable:
                reasons.append(f"nullable {sc.nullable} -> {dc.nullable}")
            if (sc.default or "") != (dc.default or ""):
                reasons.append(f"default {sc.default or 'none'} -> {dc.default or 'none'}")
            if reasons:
                col_diffs.append(DbColumnDiffItem(
                    name=cname, status="changed",
                    source_type=sc.data_type, target_type=dc.data_type,
                    detail=", ".join(reasons),
                ))
        s_idx = {i.name for i in s_struct.indexes}
        d_idx = {i.name for i in d_struct.indexes}
        s_fk = {f"{f.column}->{f.ref_table}.{f.ref_column}" for f in s_struct.foreign_keys}
        d_fk = {f"{f.column}->{f.ref_table}.{f.ref_column}" for f in d_struct.foreign_keys}
        idx_add = sorted(d_idx - s_idx)
        idx_rem = sorted(s_idx - d_idx)
        fk_add = sorted(d_fk - s_fk)
        fk_rem = sorted(s_fk - d_fk)
        if col_diffs or idx_add or idx_rem or fk_add or fk_rem:
            diffs.append(DbTableDiffItem(
                table=tname, status="changed", columns=col_diffs,
                indexes_added=idx_add, indexes_removed=idx_rem,
                fks_added=fk_add, fks_removed=fk_rem,
            ))

    identical = len(diffs) == 0
    summary = (
        "Schemas match completely."
        if identical
        else f"{len(diffs)} table difference(s) found."
    )
    return DbSchemaDiffResponse(
        source_label=f"{db.label}:{body.source_schema}",
        target_label=f"{target_entry.label}:{body.target_schema}",
        tables=diffs,
        identical=identical,
        summary=summary,
    )


# --- Redis routes ---------------------------------------------------------


def _require_redis(db: DbEntry) -> RedisConnector:
    if not isinstance(db.connector, RedisConnector):
        raise AppError(ErrorCode.invalid_request, "This connection is not Redis.")
    return db.connector


@router.get("/connections/{db_id}/redis/scan", dependencies=[NoStore])
async def redis_scan(
    db: DbDep,
    cursor: int = 0,
    match: str = "*",
    count: int = 100,
    key_type: str | None = None,
) -> RedisScanResult:
    return await _require_redis(db).scan_keys(cursor=cursor, match=match, count=count, key_type=key_type)


@router.get("/connections/{db_id}/redis/key", dependencies=[NoStore])
async def redis_get_key(key: str, db: DbDep) -> RedisKeyDetail:
    return await _require_redis(db).get_key(key)


@router.put("/connections/{db_id}/redis/key", dependencies=[NoStore])
async def redis_set_key(body: RedisSetKeyRequest, db: DbDep, conn: Conn) -> RedisKeyDetail:
    detail = await _require_redis(db).set_key(body)
    await audit.record(
        conn, "db.redis.set", f"db{db.target.database}",
        engine="redis", key_type=body.type,
    )
    return detail


@router.patch("/connections/{db_id}/redis/ttl", dependencies=[NoStore])
async def redis_set_ttl(body: RedisTtlRequest, db: DbDep, conn: Conn) -> dict[str, int]:
    ttl = await _require_redis(db).set_ttl(body.key, body.ttl)
    await audit.record(
        conn, "db.redis.ttl", f"db{db.target.database}",
        engine="redis", ttl=ttl,
    )
    return {"ttl": ttl}


@router.delete("/connections/{db_id}/redis/key", dependencies=[NoStore])
async def redis_delete_key(key: str, db: DbDep, conn: Conn) -> dict[str, bool]:
    deleted = await _require_redis(db).delete_key(key)
    await audit.record(
        conn, "db.redis.delete", f"db{db.target.database}",
        engine="redis", deleted=deleted,
    )
    return {"deleted": deleted}


@router.get("/connections/{db_id}/redis/info", dependencies=[NoStore])
async def redis_info(db: DbDep) -> RedisInfoSummary:
    return await _require_redis(db).get_info()


@router.post("/connections/{db_id}/redis/command", dependencies=[NoStore])
async def redis_command(body: RedisCommandRequest, db: DbDep, conn: Conn) -> RedisCommandResult:
    rc = _require_redis(db)
    res = await rc.run_command(body.command)
    # Audit only the command verb, never arguments or values (may contain secrets/PII).
    await audit.record(
        conn, "db.redis.command", f"db{db.target.database}",
        engine="redis", verb=res.command, duration_ms=res.duration_ms,
    )
    return res


# --- MongoDB routes -------------------------------------------------------


def _require_mongo(db: DbEntry) -> MongoConnector:
    if not isinstance(db.connector, MongoConnector):
        raise AppError(ErrorCode.invalid_request, "This connection is not MongoDB.")
    return db.connector


@router.get("/connections/{db_id}/mongo/collections", dependencies=[NoStore])
async def mongo_collections(db: DbDep) -> MongoCollectionsResponse:
    dbs, colls = await _require_mongo(db).list_collections()
    return MongoCollectionsResponse(database=db.target.database, databases=dbs, collections=colls)


@router.post("/connections/{db_id}/mongo/find", dependencies=[NoStore])
async def mongo_find(body: MongoFindRequest, db: DbDep) -> MongoFindResult:
    return await _require_mongo(db).find_documents(body)


@router.get("/connections/{db_id}/mongo/indexes", dependencies=[NoStore])
async def mongo_indexes(collection: str, db: DbDep) -> list[MongoIndexInfo]:
    return await _require_mongo(db).list_indexes(collection)


@router.post("/connections/{db_id}/mongo/insert", dependencies=[NoStore])
async def mongo_insert(body: MongoInsertRequest, db: DbDep, conn: Conn) -> dict[str, object]:
    doc = await _require_mongo(db).insert_document(body.collection, body.document)
    await audit.record(
        conn, "db.mongo.insert", f"{db.target.database}.{body.collection}",
        engine="mongodb",
    )
    return doc


@router.put("/connections/{db_id}/mongo/update", dependencies=[NoStore])
async def mongo_update(body: MongoUpdateRequest, db: DbDep, conn: Conn) -> dict[str, object]:
    doc = await _require_mongo(db).update_document(body.collection, body.doc_id, body.document)
    await audit.record(
        conn, "db.mongo.update", f"{db.target.database}.{body.collection}",
        engine="mongodb",
    )
    return doc


@router.post("/connections/{db_id}/mongo/delete", dependencies=[NoStore])
async def mongo_delete(body: MongoDeleteRequest, db: DbDep, conn: Conn) -> dict[str, bool]:
    deleted = await _require_mongo(db).delete_document(body.collection, body.doc_id)
    await audit.record(
        conn, "db.mongo.delete", f"{db.target.database}.{body.collection}",
        engine="mongodb", deleted=deleted,
    )
    return {"deleted": deleted}


@router.post("/connections/{db_id}/mongo/export")
async def mongo_export(body: MongoExportRequest, db: DbDep, conn: Conn) -> Response:
    safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", body.collection)
    ext = "json" if body.format == "json" else "jsonl"
    media = "application/json; charset=utf-8" if body.format == "json" else "application/x-ndjson; charset=utf-8"
    await audit.record(
        conn, "db.export", f"{db.target.database}.{body.collection}",
        engine="mongodb", format=body.format,
    )
    return StreamingResponse(
        _require_mongo(db).stream_collection_export(body.collection, body.filter, body.format),
        media_type=media,
        headers={
            "Content-Disposition": f'attachment; filename="{safe}.{ext}"',
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )
