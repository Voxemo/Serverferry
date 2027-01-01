"""Redis / Valkey connector using redis.asyncio (MIT).

Always uses non-blocking cursor SCAN (never `KEYS *`). When read_only=True, mutating operations
and every command outside an explicit read-only allowlist are blocked before touching the server.
"""

import re
import shlex
import time
from collections.abc import AsyncIterator
from contextlib import suppress
from typing import Any

import redis.asyncio as aioredis
from redis.exceptions import RedisError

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
    RedisCommandResult,
    RedisInfoSummary,
    RedisKeyDetail,
    RedisKeySummary,
    RedisScanResult,
    RedisSetKeyRequest,
)
from app.services.db_connectors.base import DbConnector, DbConnectTarget
from app.ssh.root_runner import RootRunner

REDIS_ERRORS = (RedisError, OSError, TimeoutError, RuntimeError, ValueError)

READ_ONLY_COMMANDS = frozenset({
    "PING", "ECHO", "DBSIZE", "INFO", "TIME", "LASTSAVE", "ROLE",
    "EXISTS", "TYPE", "TTL", "PTTL", "EXPIRETIME", "PEXPIRETIME", "OBJECT", "DUMP", "TOUCH",
    "GET", "MGET", "STRLEN", "GETRANGE", "GETBIT", "BITCOUNT", "BITPOS",
    "HGET", "HMGET", "HGETALL", "HKEYS", "HVALS", "HLEN", "HEXISTS", "HSTRLEN", "HSCAN",
    "LLEN", "LRANGE", "LINDEX", "LPOS",
    "SCARD", "SMEMBERS", "SISMEMBER", "SMISMEMBER", "SRANDMEMBER", "SSCAN",
    "ZCARD", "ZSCORE", "ZMSCORE", "ZRANK", "ZREVRANK", "ZRANGE", "ZREVRANGE",
    "ZRANGEBYSCORE", "ZREVRANGEBYSCORE", "ZCOUNT", "ZLEXCOUNT", "ZSCAN",
    "XLEN", "XRANGE", "XREVRANGE", "XINFO",
    "SCAN", "MEMORY", "CONFIG", "CLIENT", "SLOWLOG",
})
# Restrict CONFIG / CLIENT / MEMORY / OBJECT subcommands when read-only.
_RO_SUBCOMMANDS: dict[str, frozenset[str]] = {
    "CONFIG": frozenset({"GET"}),
    "CLIENT": frozenset({"LIST", "INFO", "ID"}),
    "MEMORY": frozenset({"USAGE", "STATS", "MALLOC-STATS"}),
    "OBJECT": frozenset({"ENCODING", "FREQ", "IDLETIME", "REFCOUNT"}),
    "SLOWLOG": frozenset({"GET", "LEN"}),
    "XINFO": frozenset({"STREAM", "GROUPS", "CONSUMERS"}),
}
# Dangerous commands blocked even in Read/Write mode from the quick runner.
BLOCKED_ALWAYS = frozenset({"FLUSHALL", "FLUSHDB", "SHUTDOWN", "DEBUG", "SLAVEOF", "REPLICAOF", "MODULE", "SCRIPT"})


def _redis_error(exc: Exception, fallback: str = "Redis operation failed.") -> AppError:
    if isinstance(exc, AppError):
        return exc
    msg = str(exc)[-1200:]
    low = msg.lower()
    if "wrongpass" in low or "invalid username-password" in low or "authentication required" in low:
        return AppError(ErrorCode.db_connection_failed, "Redis did not accept this password or user name.")
    if "readonly" in low:
        return AppError(ErrorCode.db_read_only, "Redis is configured as read only.", detail=msg or None)
    return AppError(ErrorCode.db_query_failed, fallback, detail=msg or None)


def _decode(val: Any) -> str:
    if val is None:
        return ""
    if isinstance(val, bytes):
        try:
            return val.decode("utf-8")
        except UnicodeDecodeError:
            return "\\x" + val.hex()
    return str(val)


def _json_safe(val: Any) -> Any:
    if val is None or isinstance(val, (bool, int, float)):
        return val
    if isinstance(val, bytes):
        return _decode(val)
    if isinstance(val, dict):
        return {_decode(k): _json_safe(v) for k, v in val.items()}
    if isinstance(val, (list, tuple, set)):
        return [_json_safe(v) for v in val]
    return str(val)


def _parse_db_index(database: str) -> int:
    text = (database or "0").strip()
    if not text:
        return 0
    if re.fullmatch(r"\d+", text):
        idx = int(text)
        if 0 <= idx <= 255:
            return idx
    raise AppError(ErrorCode.invalid_request, "Redis database index must be a number between 0 and 255.")


class RedisConnector(DbConnector):
    capabilities = DbCapabilities(
        engine="redis",
        supports_sql=False,
        supports_transactions=False,
        supports_explain=False,
        supports_fk=False,
        supports_ddl=False,
        supports_cancel=False,
        supports_dump=False,
        supports_edit=True,
    )

    def __init__(self, target: DbConnectTarget, client: aioredis.Redis, server_version: str | None) -> None:
        self._target = target
        self._client = client
        self._read_only = target.read_only
        self.server_version = server_version
        self.db_index = _parse_db_index(target.database)

    @classmethod
    async def open(cls, target: DbConnectTarget, local_port: int) -> "RedisConnector":
        db_index = _parse_db_index(target.database)
        user = target.username.strip() if target.username else ""
        if user.lower() in ("", "default", "redis"):
            user = ""
        client = aioredis.Redis(
            host="127.0.0.1",
            port=local_port,
            db=db_index,
            username=user or None,
            password=target.password or None,
            decode_responses=False,
            socket_connect_timeout=10,
            socket_timeout=15,
        )
        try:
            await client.ping()
            info = await client.info("server")
            ver = info.get("redis_version") or info.get(b"redis_version")
            version = f"Redis {_decode(ver)}" if ver else "Redis"
        except REDIS_ERRORS as exc:
            with suppress(Exception):
                await client.aclose()
            raise _redis_error(exc, "Could not connect to Redis.") from None
        return cls(target, client, version)

    async def close(self) -> None:
        with suppress(Exception):
            await self._client.aclose()

    async def set_read_only(self, read_only: bool) -> None:
        self._read_only = read_only

    def _require_writable(self) -> None:
        if self._read_only:
            raise AppError(
                ErrorCode.db_read_only,
                "This connection is read only. Redis writes are blocked.",
                hint="Switch to Read/Write mode only when you intend to modify keys.",
            )

    # --- Redis-native API methods ------------------------------------------

    async def scan_keys(
        self,
        *,
        cursor: int = 0,
        match: str = "*",
        count: int = 100,
        key_type: str | None = None,
    ) -> RedisScanResult:
        safe_count = max(10, min(count, 500))
        pattern = match.strip() or "*"
        try:
            next_cursor, raw_keys = await self._client.scan(
                cursor=max(0, cursor),
                match=pattern,
                count=safe_count,
                _type=key_type or None,
            )
            keys: list[RedisKeySummary] = []
            if raw_keys:
                pipe = self._client.pipeline(transaction=False)
                for rk in raw_keys:
                    pipe.type(rk)
                    pipe.ttl(rk)
                meta = await pipe.execute()
                for idx, rk in enumerate(raw_keys):
                    ktype = _decode(meta[idx * 2])
                    ttl = int(meta[idx * 2 + 1])
                    keys.append(RedisKeySummary(key=_decode(rk), type=ktype, ttl=ttl))
            dbsize = int(await self._client.dbsize())
        except REDIS_ERRORS as exc:
            raise _redis_error(exc, "Could not scan Redis keys.") from None
        return RedisScanResult(
            cursor=int(next_cursor),
            keys=keys,
            done=(int(next_cursor) == 0),
            dbsize=dbsize,
        )

    async def get_key(self, key: str, *, max_items: int = 200) -> RedisKeyDetail:
        try:
            ktype = _decode(await self._client.type(key))
            if ktype == "none":
                raise AppError(ErrorCode.not_found, f"Key {key} does not exist.")
            ttl = int(await self._client.ttl(key))
            mem: int | None = None
            with suppress(RedisError):
                raw_mem = await self._client.memory_usage(key)
                if raw_mem is not None:
                    mem = int(raw_mem)

            size = 0
            truncated = False
            value: Any = None
            if ktype == "string":
                raw = await self._client.get(key)
                size = len(raw) if raw is not None else 0
                if raw is not None and len(raw) > 200_000:
                    value = _decode(raw[:200_000])
                    truncated = True
                else:
                    value = _decode(raw)
            elif ktype == "hash":
                size = int(await self._client.hlen(key))
                if size <= max_items:
                    raw_map = await self._client.hgetall(key)
                    value = {_decode(k): _decode(v) for k, v in raw_map.items()}
                else:
                    _, raw_part = await self._client.hscan(key, cursor=0, count=max_items)
                    value = {_decode(k): _decode(v) for k, v in raw_part.items()}
                    truncated = True
            elif ktype == "list":
                size = int(await self._client.llen(key))
                items = await self._client.lrange(key, 0, max_items - 1)
                value = [_decode(v) for v in items]
                truncated = size > max_items
            elif ktype == "set":
                size = int(await self._client.scard(key))
                if size <= max_items:
                    items = await self._client.smembers(key)
                    value = sorted(_decode(v) for v in items)
                else:
                    _, items = await self._client.sscan(key, cursor=0, count=max_items)
                    value = [_decode(v) for v in items]
                    truncated = True
            elif ktype == "zset":
                size = int(await self._client.zcard(key))
                items = await self._client.zrange(key, 0, max_items - 1, withscores=True)
                value = [{"member": _decode(m), "score": float(s)} for m, s in items]
                truncated = size > max_items
            elif ktype == "stream":
                size = int(await self._client.xlen(key))
                items = await self._client.xrevrange(key, count=min(max_items, 100))
                value = [
                    {"id": _decode(eid), "fields": {_decode(k): _decode(v) for k, v in fields.items()}}
                    for eid, fields in items
                ]
                truncated = size > len(value)
            else:
                value = f"Unsupported Redis type: {ktype}"
        except REDIS_ERRORS as exc:
            raise _redis_error(exc, f"Could not inspect key {key}.") from None
        return RedisKeyDetail(
            key=key,
            type=ktype,
            ttl=ttl,
            memory_bytes=mem,
            size=size,
            value=value,
            truncated=truncated,
        )

    async def set_key(self, req: RedisSetKeyRequest) -> RedisKeyDetail:
        self._require_writable()
        try:
            if req.type == "string":
                text = req.value if isinstance(req.value, str) else str(req.value)
                ex = req.ttl if (req.ttl is not None and req.ttl > 0) else None
                await self._client.set(req.key, text, ex=ex)
            elif req.type == "hash":
                if not isinstance(req.value, dict):
                    raise AppError(ErrorCode.invalid_request, "Hash value must be a JSON object.")
                pipe = self._client.pipeline(transaction=True)
                pipe.delete(req.key)
                if req.value:
                    pipe.hset(req.key, mapping={str(k): str(v) for k, v in req.value.items()})
                if req.ttl is not None and req.ttl > 0:
                    pipe.expire(req.key, req.ttl)
                await pipe.execute()
            elif req.type == "list":
                if not isinstance(req.value, list):
                    raise AppError(ErrorCode.invalid_request, "List value must be a JSON array.")
                pipe = self._client.pipeline(transaction=True)
                pipe.delete(req.key)
                if req.value:
                    pipe.rpush(req.key, *[str(v) for v in req.value])
                if req.ttl is not None and req.ttl > 0:
                    pipe.expire(req.key, req.ttl)
                await pipe.execute()
            elif req.type == "set":
                if not isinstance(req.value, list):
                    raise AppError(ErrorCode.invalid_request, "Set value must be a JSON array.")
                pipe = self._client.pipeline(transaction=True)
                pipe.delete(req.key)
                if req.value:
                    pipe.sadd(req.key, *[str(v) for v in req.value])
                if req.ttl is not None and req.ttl > 0:
                    pipe.expire(req.key, req.ttl)
                await pipe.execute()
            elif req.type == "zset":
                if not isinstance(req.value, list):
                    raise AppError(ErrorCode.invalid_request, "Sorted set value must be a list of {member, score}.")
                mapping: dict[str, float] = {}
                for item in req.value:
                    if not isinstance(item, dict) or "member" not in item or "score" not in item:
                        raise AppError(ErrorCode.invalid_request, "Each zset entry needs 'member' and 'score'.")
                    mapping[str(item["member"])] = float(item["score"])
                pipe = self._client.pipeline(transaction=True)
                pipe.delete(req.key)
                if mapping:
                    pipe.zadd(req.key, mapping)
                if req.ttl is not None and req.ttl > 0:
                    pipe.expire(req.key, req.ttl)
                await pipe.execute()
            else:
                raise AppError(ErrorCode.invalid_request, f"Cannot write Redis type {req.type}.")
        except REDIS_ERRORS as exc:
            raise _redis_error(exc, f"Could not save key {req.key}.") from None
        return await self.get_key(req.key)

    async def set_ttl(self, key: str, ttl: int | None) -> int:
        self._require_writable()
        try:
            exists = await self._client.exists(key)
            if not exists:
                raise AppError(ErrorCode.not_found, f"Key {key} does not exist.")
            if ttl is None or ttl < 0:
                await self._client.persist(key)
            else:
                await self._client.expire(key, ttl)
            return int(await self._client.ttl(key))
        except REDIS_ERRORS as exc:
            raise _redis_error(exc, f"Could not update TTL for {key}.") from None

    async def delete_key(self, key: str) -> bool:
        self._require_writable()
        try:
            deleted = await self._client.delete(key)
            return bool(deleted)
        except REDIS_ERRORS as exc:
            raise _redis_error(exc, f"Could not delete key {key}.") from None

    async def get_info(self) -> RedisInfoSummary:
        try:
            info = await self._client.info()
            dbsize = int(await self._client.dbsize())
        except REDIS_ERRORS as exc:
            raise _redis_error(exc, "Could not read Redis INFO.") from None

        def _val(key: str, default: Any = None) -> Any:
            return info.get(key, info.get(key.encode(), default))

        hits = int(_val("keyspace_hits", 0) or 0)
        misses = int(_val("keyspace_misses", 0) or 0)
        total = hits + misses
        hit_rate = round((hits / total) * 100, 1) if total > 0 else None
        return RedisInfoSummary(
            version=_decode(_val("redis_version", "")),
            mode=_decode(_val("redis_mode", "standalone")),
            uptime_seconds=int(_val("uptime_in_seconds", 0) or 0),
            connected_clients=int(_val("connected_clients", 0) or 0),
            used_memory_human=_decode(_val("used_memory_human", "")),
            used_memory_bytes=int(_val("used_memory", 0) or 0),
            maxmemory_human=_decode(_val("maxmemory_human", "0B")),
            dbsize=dbsize,
            hit_rate_pct=hit_rate,
            ops_per_sec=int(_val("instantaneous_ops_per_sec", 0) or 0),
            role=_decode(_val("role", "master")),
        )

    async def run_command(self, raw_command: str) -> RedisCommandResult:
        try:
            parts = shlex.split(raw_command.strip())
        except ValueError as exc:
            raise AppError(ErrorCode.invalid_request, f"Could not parse command: {exc}") from None
        if not parts:
            raise AppError(ErrorCode.invalid_request, "Enter a Redis command.")
        cmd = parts[0].upper()
        if cmd in BLOCKED_ALWAYS:
            raise AppError(
                ErrorCode.db_read_only,
                f"Command {cmd} is disabled in Serverferry for safety.",
                hint="Use the Terminal tab only if you intentionally want to run destructive server commands.",
            )
        if cmd == "KEYS":
            raise AppError(
                ErrorCode.invalid_request,
                "KEYS is blocked because it freezes Redis on large datasets.",
                hint="Use SCAN or the prefix filter above instead.",
            )
        if self._read_only:
            if cmd not in READ_ONLY_COMMANDS:
                raise AppError(
                    ErrorCode.db_read_only,
                    f"Command {cmd} is blocked in Read-only mode.",
                    hint="Switch to Read/Write mode only when you intend to modify keys.",
                )
            if cmd in _RO_SUBCOMMANDS:
                sub = parts[1].upper() if len(parts) > 1 else ""
                if sub not in _RO_SUBCOMMANDS[cmd]:
                    raise AppError(
                        ErrorCode.db_read_only,
                        f"{cmd} {sub} is blocked in Read-only mode.",
                    )
        t0 = time.monotonic()
        try:
            raw_res = await self._client.execute_command(*parts)
        except REDIS_ERRORS as exc:
            raise _redis_error(exc, f"Redis command {cmd} failed.") from None
        if cmd == "PING" and len(parts) == 1 and raw_res is True:
            result: Any = "PONG"
        else:
            result = _json_safe(raw_res)
        return RedisCommandResult(
            command=cmd,
            result=result,
            duration_ms=round((time.monotonic() - t0) * 1000, 2),
        )

    # --- Unused SQL abstract stubs (routes guard by engine capability) -----

    async def list_objects(self) -> DbSchemaObjects:
        raise AppError(ErrorCode.invalid_request, "Use the Redis key browser endpoints.")

    async def describe_table(self, schema_name: str, table: str) -> DbTableStructure:
        raise AppError(ErrorCode.invalid_request, "Redis has no table structure.")

    async def er_graph(self, schema_name: str) -> DbErGraph:
        raise AppError(ErrorCode.invalid_request, "Redis has no ER diagram.")

    async def browse_rows(self, request: DbBrowseRequest) -> DbQueryResult:
        raise AppError(ErrorCode.invalid_request, "Use the Redis key browser endpoints.")

    async def preview_edits(self, request: DbEditsRequest) -> DbEditsPreview:
        raise AppError(ErrorCode.invalid_request, "Use the Redis key editor endpoints.")

    async def commit_edits(self, request: DbEditsRequest) -> DbEditsResult:
        raise AppError(ErrorCode.invalid_request, "Use the Redis key editor endpoints.")

    async def run_statement(self, sql: str, *, limit: int = 500, query_id: str | None = None) -> DbQueryResult:
        raise AppError(ErrorCode.invalid_request, "Use the Redis command runner endpoint.")

    async def cancel_query(self, query_id: str) -> bool:
        return False

    async def count_matches(self, count_sql: str) -> int | None:
        return None

    async def explain(self, sql: str, *, analyze: bool = False) -> DbExplainResult:
        raise AppError(ErrorCode.invalid_request, "EXPLAIN is not supported for Redis.")

    async def active_queries(self) -> list[DbActiveQuery]:
        return []

    async def terminate_query(self, pid: str, *, terminate: bool = False) -> bool:
        return False

    async def stream_export(self, request: DbExportRequest) -> AsyncIterator[bytes]:
        raise AppError(ErrorCode.invalid_request, "SQL export is not supported for Redis.")
        yield b""  # pragma: no cover

    async def stream_dump_command(self, runner: RootRunner, schema_name: str | None = None) -> tuple[str, str]:
        raise AppError(ErrorCode.invalid_request, "Dump download is not supported for Redis.")

    async def import_rows(self, request: DbImportRequest) -> DbImportResult:
        raise AppError(ErrorCode.invalid_request, "CSV/JSON import is not supported for Redis.")
