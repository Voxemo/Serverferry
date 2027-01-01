"""In-memory registry of active database connections and SSH tunnels.

Passwords, pools, and tunnels exist strictly inside this single process, keyed by
(session_id, connection_id, db_id). Everything closes automatically when the parent SSH
connection, user session, or app stops.
"""

import asyncio
import secrets
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from shlex import quote

import asyncssh

from app.errors import AppError
from app.schemas import DbConnection, DbConnectRequest, ErrorCode
from app.services.db_connectors import get_connector_class
from app.services.db_connectors.base import DbConnector, DbConnectTarget
from app.services.db_connectors.clickhouse import ClickHouseConnector
from app.services.db_connectors.mongodb import MongoConnector
from app.services.db_connectors.mysql import MySqlConnector
from app.services.db_connectors.postgres import PostgresConnector
from app.services.db_connectors.redis_conn import RedisConnector
from app.services.db_connectors.sqlite import SqliteConnector
from app.services.db_sql import check_tunnel_target
from app.services.docker_service import DEFAULT_PORTS
from app.ssh.session_manager import InstanceConnection, spawn

MAX_PER_CONNECTION = 5


@dataclass
class DbEntry:
    id: str
    session_id: str
    connection_id: str
    target: DbConnectTarget
    label: str
    connector: DbConnector
    listener: asyncssh.SSHListener | None
    connected_at: datetime

    def to_schema(self) -> DbConnection:
        return DbConnection(
            id=self.id,
            engine=self.connector.capabilities.engine,
            label=self.label,
            container_id=self.target.container_id,
            host=self.target.host,
            port=self.target.port,
            username=self.target.username,
            database=self.target.database,
            read_only=getattr(self.connector, "_read_only", self.target.read_only),
            server_version=self.connector.server_version,
            via="tunnel" if self.target.via == "tunnel" else "direct",
            connected_at=self.connected_at,
            capabilities=self.connector.capabilities,
        )

    async def close(self) -> None:
        with suppress(Exception):
            await self.connector.close()
        if self.listener:
            with suppress(Exception):
                self.listener.close()
                await self.listener.wait_closed()


class DbSessionManager:
    def __init__(self) -> None:
        self._entries: dict[str, DbEntry] = {}

    def list_for(self, session_id: str, connection_id: str) -> list[DbConnection]:
        return [
            entry.to_schema()
            for entry in self._entries.values()
            if entry.session_id == session_id and entry.connection_id == connection_id
        ]

    def get(self, session_id: str, connection_id: str, db_id: str) -> DbEntry:
        entry = self._entries.get(db_id)
        if not entry or entry.session_id != session_id or entry.connection_id != connection_id:
            raise AppError(ErrorCode.not_found, "This database connection is closed.", hint="Connect again.")
        return entry

    async def connect(self, session_id: str, conn: InstanceConnection, request: DbConnectRequest) -> DbEntry:
        existing = self.list_for(session_id, conn.id)
        if len(existing) >= MAX_PER_CONNECTION:
            raise AppError(
                ErrorCode.channel_limit,
                f"{MAX_PER_CONNECTION} database connections are already open on this server.",
                hint="Disconnect one and try again.",
            )
        if conn._ssh is None or conn._ssh.is_closed():
            raise AppError(ErrorCode.not_connected, "The SSH connection is closed.")

        # Validate connector engine before opening tunnel.
        connector_cls = get_connector_class(request.engine)

        # SQLite runs over SSH via stdlib sqlite3 (no TCP tunnel needed).
        if request.engine == "sqlite":
            db_path = request.database.strip()
            if not db_path.startswith("/") or "\0" in db_path or "\n" in db_path:
                raise AppError(ErrorCode.invalid_request, "Enter an absolute path to the SQLite database file.")
            label = request.label.strip() if (request.label and request.label.strip()) else db_path.rsplit("/", 1)[-1]
            target = DbConnectTarget(
                host="local",
                port=0,
                username="",
                password="",
                database=db_path,
                read_only=request.read_only,
                container_id=None,
                via="direct",
            )
            connector: DbConnector = await SqliteConnector.open(target, conn.runner)
            entry = DbEntry(
                id=secrets.token_urlsafe(9),
                session_id=session_id,
                connection_id=conn.id,
                target=target,
                label=label,
                connector=connector,
                listener=None,
                connected_at=datetime.now(UTC),
            )
            self._entries[entry.id] = entry
            return entry

        default_port = DEFAULT_PORTS.get(request.engine, 5432)
        if request.container_id:
            target_host, target_port, label = await _resolve_container_target(
                conn, request.container_id, request.port or default_port,
            )
        else:
            raw_host = (request.host or "").strip()
            if not raw_host:
                raise AppError(ErrorCode.invalid_request, "Choose a container or enter a database host.")
            target_port = request.port or default_port
            target_host = check_tunnel_target(raw_host, target_port)
            label = request.label or f"{target_host}:{target_port}"

        if request.label and request.label.strip():
            label = request.label.strip()

        try:
            listener = await conn._ssh.forward_local_port("127.0.0.1", 0, target_host, target_port)
        except asyncssh.ChannelOpenError as exc:
            raise AppError(
                ErrorCode.db_tunnel_blocked,
                "This server did not allow opening a database tunnel over SSH.",
                hint="AllowTcpForwarding may be disabled in sshd_config.",
                detail=exc.reason,
            ) from None
        except (asyncssh.Error, OSError) as exc:
            raise AppError(
                ErrorCode.db_connection_failed,
                "Could not open an SSH tunnel to the database.",
                detail=str(exc)[-500:] or None,
            ) from None

        local_port = listener.get_port()
        target = DbConnectTarget(
            host=target_host,
            port=target_port,
            username=request.username,
            password=request.password.get_secret_value(),
            database=request.database,
            read_only=request.read_only,
            container_id=request.container_id,
            via="tunnel",
        )
        try:
            if connector_cls is PostgresConnector:
                connector = await PostgresConnector.open(target, local_port)
            elif connector_cls is MySqlConnector:
                connector = await MySqlConnector.open(target, local_port, engine=request.engine)
            elif connector_cls is ClickHouseConnector:
                connector = await ClickHouseConnector.open(target, local_port)
            elif connector_cls is RedisConnector:
                connector = await RedisConnector.open(target, local_port)
            elif connector_cls is MongoConnector:
                connector = await MongoConnector.open(target, local_port)
            else:
                raise AppError(ErrorCode.invalid_request, f"Unsupported engine {request.engine}.")
        except BaseException:
            listener.close()
            raise

        entry = DbEntry(
            id=secrets.token_urlsafe(9),
            session_id=session_id,
            connection_id=conn.id,
            target=target,
            label=label,
            connector=connector,
            listener=listener,
            connected_at=datetime.now(UTC),
        )
        self._entries[entry.id] = entry
        return entry

    async def switch_database(self, session_id: str, connection_id: str, db_id: str, database: str) -> DbEntry:
        """Reconnect to another database on the same server reusing the existing SSH tunnel."""
        entry = self.get(session_id, connection_id, db_id)
        engine = entry.connector.capabilities.engine
        if engine == "sqlite":
            raise AppError(ErrorCode.invalid_request, "SQLite uses a single database file per connection.")
        if not entry.listener:
            raise AppError(ErrorCode.invalid_request, "Cannot switch database without an active tunnel.")
        local_port = entry.listener.get_port()
        new_target = DbConnectTarget(
            host=entry.target.host,
            port=entry.target.port,
            username=entry.target.username,
            password=entry.target.password,
            database=database.strip(),
            read_only=getattr(entry.connector, "_read_only", entry.target.read_only),
            container_id=entry.target.container_id,
            via=entry.target.via,
        )
        connector_cls = get_connector_class(engine)
        if connector_cls is PostgresConnector:
            new_conn: DbConnector = await PostgresConnector.open(new_target, local_port)
        elif connector_cls is MySqlConnector:
            new_conn = await MySqlConnector.open(new_target, local_port, engine=engine)
        elif connector_cls is ClickHouseConnector:
            new_conn = await ClickHouseConnector.open(new_target, local_port)
        elif connector_cls is RedisConnector:
            new_conn = await RedisConnector.open(new_target, local_port)
        elif connector_cls is MongoConnector:
            new_conn = await MongoConnector.open(new_target, local_port)
        else:
            raise AppError(ErrorCode.invalid_request, f"Unsupported engine {engine}.")
        old_conn = entry.connector
        entry.target = new_target
        entry.connector = new_conn
        with suppress(Exception):
            await old_conn.close()
        return entry

    async def disconnect(self, session_id: str, connection_id: str, db_id: str) -> DbEntry:
        entry = self.get(session_id, connection_id, db_id)
        self._entries.pop(db_id, None)
        await entry.close()
        return entry

    def close_for_connection(self, connection_id: str) -> None:
        """Schedule closing all DB pools & tunnels for a closing SSH connection."""
        removed = [
            self._entries.pop(key)
            for key, entry in list(self._entries.items())
            if entry.connection_id == connection_id
        ]
        for entry in removed:
            with suppress(RuntimeError):
                asyncio.get_running_loop()
                spawn(entry.close())

    async def close_all(self) -> None:
        removed = list(self._entries.values())
        self._entries.clear()
        for entry in removed:
            await entry.close()


async def _resolve_container_target(
    conn: InstanceConnection,
    container_id: str,
    default_port: int,
) -> tuple[str, int, str]:
    result = await conn.runner.run(
        f"docker container inspect --format "
        f"'{{{{.State.Status}}}}|{{{{.Name}}}}|{{{{.HostConfig.NetworkMode}}}}|"
        f"{{{{range .NetworkSettings.Networks}}}}{{{{.IPAddress}}}} {{{{end}}}}' {quote(container_id)}",
        timeout=20,
    )
    if result.exit_code:
        if "no such container" in result.stderr.lower():
            raise AppError(ErrorCode.not_found, "This database container no longer exists.")
        raise AppError(ErrorCode.docker_unavailable, "Could not inspect the database container.",
                       detail=result.stderr.strip()[-1000:] or None)
    parts = result.stdout.strip().split("|", 3)
    if len(parts) != 4:
        raise AppError(ErrorCode.command_failed, "Unexpected response while inspecting container.")
    state, raw_name, net_mode, ips_text = parts
    name = raw_name.lstrip("/")
    if state != "running":
        raise AppError(ErrorCode.command_failed, f"{name} is not running (it is {state}).", hint="Start it first.")
    ips = [ip for ip in ips_text.split() if ip]
    target_host = "127.0.0.1" if net_mode == "host" or not ips else ips[0]
    return target_host, default_port, name


db_sessions = DbSessionManager()
