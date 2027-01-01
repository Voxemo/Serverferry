"""MongoDB connector using pymongo AsyncMongoClient (Apache 2.0).

Blocks server-side JavaScript operators (`$where`, `$function`, `$accumulator`) inside filters
for safety, enforces read-only mode before any write operation, and streams JSON/JSONL exports.
"""

import json
import re
import time
from collections.abc import AsyncIterator
from contextlib import suppress
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from bson import Binary, Decimal128, ObjectId
from bson.errors import InvalidId
from pymongo import AsyncMongoClient
from pymongo.errors import PyMongoError

from app.errors import AppError
from app.schemas import (
    DbActiveQuery,
    DbBrowseRequest,
    DbCapabilities,
    DbEditsPreview,
    DbEditsRequest,
    DbEditsResult,
    DbErGraph,
    DbExplainResult,
    DbExportRequest,
    DbImportRequest,
    DbImportResult,
    DbQueryResult,
    DbSchemaObjects,
    DbTableStructure,
    ErrorCode,
    MongoCollectionInfo,
    MongoFindRequest,
    MongoFindResult,
    MongoIndexInfo,
)
from app.services.db_connectors.base import DbConnector, DbConnectTarget
from app.ssh.root_runner import RootRunner

MONGO_ERRORS = (PyMongoError, OSError, TimeoutError, RuntimeError, ValueError)
FORBIDDEN_OPS = frozenset({"$where", "$function", "$accumulator"})
_OID_RE = re.compile(r"^[0-9a-fA-F]{24}$")


def _mongo_error(exc: Exception, fallback: str = "MongoDB operation failed.") -> AppError:
    if isinstance(exc, AppError):
        return exc
    msg = str(exc)[-1500:]
    low = msg.lower()
    if "authentication failed" in low or "requires authentication" in low or "not authorized" in low:
        return AppError(ErrorCode.db_connection_failed, "MongoDB did not accept these credentials.", detail=msg)
    return AppError(ErrorCode.db_query_failed, fallback, detail=msg or None)


def _check_forbidden_ops(node: Any) -> None:
    if isinstance(node, dict):
        for k, v in node.items():
            if k in FORBIDDEN_OPS:
                raise AppError(
                    ErrorCode.invalid_request,
                    f"Operator {k} is blocked because it executes server-side JavaScript.",
                )
            _check_forbidden_ops(v)
    elif isinstance(node, list):
        for item in node:
            _check_forbidden_ops(item)


def _to_json_value(val: Any) -> Any:
    if val is None or isinstance(val, (bool, int, float, str)):
        return val
    if isinstance(val, ObjectId):
        return {"$oid": str(val)}
    if isinstance(val, datetime):
        return {"$date": val.isoformat()}
    if isinstance(val, date):
        return val.isoformat()
    if isinstance(val, Decimal128):
        return {"$numberDecimal": str(val)}
    if isinstance(val, Decimal):
        return str(val)
    if isinstance(val, (Binary, bytes)):
        return {"$binary": bytes(val).hex()}
    if isinstance(val, dict):
        return {str(k): _to_json_value(v) for k, v in val.items()}
    if isinstance(val, list):
        return [_to_json_value(v) for v in val]
    return str(val)


def _from_json_value(node: Any) -> Any:
    """Revive minimal Extended JSON ($oid, $date, $numberDecimal) into BSON types."""
    if isinstance(node, dict):
        if len(node) == 1:
            if "$oid" in node and isinstance(node["$oid"], str):
                try:
                    return ObjectId(node["$oid"])
                except InvalidId as exc:
                    raise AppError(ErrorCode.invalid_request, f"Invalid ObjectId: {node['$oid']}") from exc
            if "$date" in node and isinstance(node["$date"], str):
                text = node["$date"].replace("Z", "+00:00")
                return datetime.fromisoformat(text)
            if "$numberDecimal" in node:
                return Decimal128(str(node["$numberDecimal"]))
        return {k: _from_json_value(v) for k, v in node.items()}
    if isinstance(node, list):
        return [_from_json_value(item) for item in node]
    return node


def _parse_id(raw_id: Any) -> Any:
    if isinstance(raw_id, dict) and "$oid" in raw_id:
        try:
            return ObjectId(raw_id["$oid"])
        except InvalidId as exc:
            raise AppError(ErrorCode.invalid_request, "Invalid document _id.") from exc
    if isinstance(raw_id, str) and _OID_RE.fullmatch(raw_id):
        # Caller can pass raw 24-hex string for ObjectId _id.
        return ObjectId(raw_id)
    return _from_json_value(raw_id)


def _validate_collection_name(name: str) -> str:
    clean = name.strip()
    if not clean or "\0" in clean or clean.startswith("system."):
        raise AppError(ErrorCode.invalid_request, "Invalid MongoDB collection name.")
    return clean


class MongoConnector(DbConnector):
    capabilities = DbCapabilities(
        engine="mongodb",
        supports_sql=False,
        supports_transactions=True,
        supports_explain=True,
        supports_fk=False,
        supports_ddl=False,
        supports_cancel=False,
        supports_dump=False,
        supports_edit=True,
    )

    def __init__(
        self,
        target: DbConnectTarget,
        client: AsyncMongoClient[dict[str, Any]],
        server_version: str | None,
    ) -> None:
        self._target = target
        self._client = client
        self._db = client[target.database]
        self._read_only = target.read_only
        self.server_version = server_version

    @classmethod
    async def open(cls, target: DbConnectTarget, local_port: int) -> "MongoConnector":
        kwargs: dict[str, Any] = {
            "host": "127.0.0.1",
            "port": local_port,
            "serverSelectionTimeoutMS": 10_000,
            "connectTimeoutMS": 10_000,
            "socketTimeoutMS": 30_000,
            "directConnection": True,
        }
        if target.username and target.username.strip():
            kwargs["username"] = target.username.strip()
            kwargs["password"] = target.password
            kwargs["authSource"] = target.database if target.database else "admin"
        client: AsyncMongoClient[dict[str, Any]] = AsyncMongoClient(**kwargs)
        try:
            info = await client.admin.command("buildInfo")
            ver = info.get("version")
            version = f"MongoDB {ver}" if ver else "MongoDB"
            # Verify access to target DB (or admin if empty).
            if target.username and target.username.strip():
                with suppress(PyMongoError):
                    await client[target.database].list_collection_names()
        except MONGO_ERRORS as exc:
            with suppress(Exception):
                await client.close()
            raise _mongo_error(exc, "Could not connect to MongoDB.") from None
        return cls(target, client, version)

    async def close(self) -> None:
        with suppress(Exception):
            await self._client.close()

    async def set_read_only(self, read_only: bool) -> None:
        self._read_only = read_only

    def _require_writable(self) -> None:
        if self._read_only:
            raise AppError(
                ErrorCode.db_read_only,
                "This connection is read only. MongoDB writes are blocked.",
                hint="Switch to Read/Write mode only when you intend to modify documents.",
            )

    # --- MongoDB-native API methods ----------------------------------------

    async def list_collections(self) -> tuple[list[str], list[MongoCollectionInfo]]:
        try:
            dbs: list[str] = []
            with suppress(PyMongoError):
                dbs = sorted(await self._client.list_database_names())
            names = sorted(
                n for n in await self._db.list_collection_names()
                if not n.startswith("system.")
            )
            out: list[MongoCollectionInfo] = []
            for name in names:
                coll = self._db[name]
                count = await coll.estimated_document_count()
                size_bytes: int | None = None
                index_count: int | None = None
                with suppress(PyMongoError):
                    stats = await self._db.command("collStats", name)
                    size_bytes = int(stats.get("size", 0))
                    index_count = int(stats.get("nindexes", 0))
                out.append(MongoCollectionInfo(
                    name=name,
                    document_count=int(count),
                    size_bytes=size_bytes,
                    index_count=index_count,
                ))
            return dbs or [self._target.database], out
        except MONGO_ERRORS as exc:
            raise _mongo_error(exc, "Could not list MongoDB collections.") from None

    async def find_documents(self, req: MongoFindRequest) -> MongoFindResult:
        coll_name = _validate_collection_name(req.collection)
        _check_forbidden_ops(req.filter)
        flt = _from_json_value(req.filter or {})
        proj = req.projection or None
        sort_list = [(k, 1 if v >= 0 else -1) for k, v in (req.sort or {}).items()]
        t0 = time.monotonic()
        try:
            coll = self._db[coll_name]
            cursor = coll.find(flt, proj)
            if sort_list:
                cursor = cursor.sort(sort_list)
            cursor = cursor.skip(req.skip).limit(req.limit + 1)
            raw_docs = await cursor.to_list(length=req.limit + 1)
            total = await coll.count_documents(flt, limit=100_000)
        except MONGO_ERRORS as exc:
            raise _mongo_error(exc, f"Could not query collection {coll_name}.") from None
        has_more = len(raw_docs) > req.limit
        docs = [_to_json_value(d) for d in raw_docs[: req.limit]]
        return MongoFindResult(
            documents=docs,
            count=len(docs),
            total_count=int(total),
            has_more=has_more,
            duration_ms=round((time.monotonic() - t0) * 1000, 2),
        )

    async def list_indexes(self, collection: str) -> list[MongoIndexInfo]:
        coll_name = _validate_collection_name(collection)
        try:
            info = await self._db[coll_name].index_information()
        except MONGO_ERRORS as exc:
            raise _mongo_error(exc, f"Could not read indexes for {coll_name}.") from None
        out: list[MongoIndexInfo] = []
        for name, spec in info.items():
            out.append(MongoIndexInfo(
                name=name,
                keys=[{"field": str(k), "direction": str(v)} for k, v in spec.get("key", [])],
                unique=bool(spec.get("unique", False)),
                sparse=bool(spec.get("sparse", False)),
            ))
        return out

    async def insert_document(self, collection: str, document: dict[str, Any]) -> dict[str, Any]:
        self._require_writable()
        coll_name = _validate_collection_name(collection)
        _check_forbidden_ops(document)
        payload = _from_json_value(document)
        try:
            res = await self._db[coll_name].insert_one(payload)
            saved = await self._db[coll_name].find_one({"_id": res.inserted_id})
            return _to_json_value(saved or {"_id": res.inserted_id})
        except MONGO_ERRORS as exc:
            raise _mongo_error(exc, f"Could not insert into {coll_name}.") from None

    async def update_document(
        self,
        collection: str,
        doc_id: Any,
        document: dict[str, Any],
    ) -> dict[str, Any]:
        self._require_writable()
        coll_name = _validate_collection_name(collection)
        _check_forbidden_ops(document)
        oid = _parse_id(doc_id)
        payload = _from_json_value(document)
        payload.pop("_id", None)
        try:
            coll = self._db[coll_name]
            res = await coll.replace_one({"_id": oid}, payload)
            # Fallback if _id was stored as a plain string matching the 24-hex pattern.
            if res.matched_count == 0 and isinstance(doc_id, str) and isinstance(oid, ObjectId):
                res = await coll.replace_one({"_id": doc_id}, payload)
                oid = doc_id
            if res.matched_count == 0:
                raise AppError(ErrorCode.db_conflict, "This document no longer exists.", hint="Refresh the collection.")
            saved = await coll.find_one({"_id": oid})
            return _to_json_value(saved or {})
        except MONGO_ERRORS as exc:
            raise _mongo_error(exc, f"Could not update document in {coll_name}.") from None

    async def delete_document(self, collection: str, doc_id: Any) -> bool:
        self._require_writable()
        coll_name = _validate_collection_name(collection)
        oid = _parse_id(doc_id)
        try:
            coll = self._db[coll_name]
            res = await coll.delete_one({"_id": oid})
            if res.deleted_count == 0 and isinstance(doc_id, str) and isinstance(oid, ObjectId):
                res = await coll.delete_one({"_id": doc_id})
            return res.deleted_count > 0
        except MONGO_ERRORS as exc:
            raise _mongo_error(exc, f"Could not delete document from {coll_name}.") from None

    async def stream_collection_export(
        self,
        collection: str,
        flt_raw: dict[str, Any],
        fmt: str = "jsonl",
    ) -> AsyncIterator[bytes]:
        coll_name = _validate_collection_name(collection)
        _check_forbidden_ops(flt_raw)
        flt = _from_json_value(flt_raw or {})
        try:
            cursor = self._db[coll_name].find(flt)
            if fmt == "json":
                yield b"[\n"
                first = True
                async for doc in cursor:
                    prefix = b"" if first else b",\n"
                    first = False
                    yield prefix + json.dumps(_to_json_value(doc), ensure_ascii=False).encode("utf-8")
                yield b"\n]\n"
            else:
                async for doc in cursor:
                    yield (json.dumps(_to_json_value(doc), ensure_ascii=False) + "\n").encode("utf-8")
        except MONGO_ERRORS as exc:
            raise _mongo_error(exc, f"Could not export {coll_name}.") from None

    # --- Unused SQL abstract stubs (routes guard by engine capability) -----

    async def list_objects(self) -> DbSchemaObjects:
        raise AppError(ErrorCode.invalid_request, "Use the MongoDB collection endpoints.")

    async def describe_table(self, schema_name: str, table: str) -> DbTableStructure:
        raise AppError(ErrorCode.invalid_request, "MongoDB has no SQL table structure.")

    async def er_graph(self, schema_name: str) -> DbErGraph:
        raise AppError(ErrorCode.invalid_request, "MongoDB has no ER diagram.")

    async def browse_rows(self, request: DbBrowseRequest) -> DbQueryResult:
        raise AppError(ErrorCode.invalid_request, "Use the MongoDB find endpoint.")

    async def preview_edits(self, request: DbEditsRequest) -> DbEditsPreview:
        raise AppError(ErrorCode.invalid_request, "Use the MongoDB document endpoints.")

    async def commit_edits(self, request: DbEditsRequest) -> DbEditsResult:
        raise AppError(ErrorCode.invalid_request, "Use the MongoDB document endpoints.")

    async def run_statement(self, sql: str, *, limit: int = 500, query_id: str | None = None) -> DbQueryResult:
        raise AppError(ErrorCode.invalid_request, "SQL statements are not supported for MongoDB.")

    async def cancel_query(self, query_id: str) -> bool:
        return False

    async def count_matches(self, count_sql: str) -> int | None:
        return None

    async def explain(self, sql: str, *, analyze: bool = False) -> DbExplainResult:
        raise AppError(ErrorCode.invalid_request, "Use MongoDB find explain.")

    async def active_queries(self) -> list[DbActiveQuery]:
        return []

    async def terminate_query(self, pid: str, *, terminate: bool = False) -> bool:
        return False

    async def stream_export(self, request: DbExportRequest) -> AsyncIterator[bytes]:
        raise AppError(ErrorCode.invalid_request, "Use the MongoDB export endpoint.")
        yield b""  # pragma: no cover

    async def stream_dump_command(self, runner: RootRunner, schema_name: str | None = None) -> tuple[str, str]:
        raise AppError(ErrorCode.invalid_request, "Dump download is not supported for MongoDB.")

    async def import_rows(self, request: DbImportRequest) -> DbImportResult:
        raise AppError(ErrorCode.invalid_request, "SQL CSV import is not supported for MongoDB.")
