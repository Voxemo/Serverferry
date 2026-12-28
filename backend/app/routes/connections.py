import asyncio
import logging
import secrets
from collections.abc import AsyncIterator, Iterable
from datetime import UTC, datetime
from typing import Literal

from fastapi import APIRouter, Request, Response
from sqlalchemy import or_, select, text
from sqlalchemy.dialects.postgresql import insert
from starlette.types import Receive, Scope, Send

from app.config import settings
from app.db import Db
from app.errors import AppError
from app.models import Instance
from app.routes.deps import Conn, SessionId, read_session
from app.schemas import (
    ChallengeAnswer,
    Connection,
    ConnectRequest,
    ErrorCode,
    HostKeyAnswer,
    KnownInstance,
    LabelRequest,
    PublicSettings,
    Terminal,
    TerminalRequest,
)
from app.services.admin_data import current_settings
from app.ssh.container_shell import container_name
from app.ssh.log_streams import ContainerLogQuery
from app.ssh.root_runner import RootRunner
from app.ssh.session_manager import sessions

router = APIRouter()
log = logging.getLogger(__name__)

MAX_DOWNLOAD = 100 * 1024 * 1024
SEND_TIMEOUT = 60  # a browser that takes nothing for this long is gone


@router.get("/health")
async def health() -> dict[str, str]:
    try:
        async with Db() as db:
            await db.execute(text("SELECT 1"))
        database = "ok"
    except Exception as exc:  # noqa: BLE001
        log.warning("database check failed: %s", type(exc).__name__)
        database = "unavailable"
    # Still 200 without a database: open connections and terminals keep working.
    return {"status": "ok", "database": database}


@router.get("/session", status_code=204)
async def start_session(request: Request, response: Response) -> None:
    token = read_session(request.cookies) or secrets.token_urlsafe(32)
    response.set_cookie(settings.session_cookie, token, httponly=True, samesite="strict", secure=settings.cookie_secure)


@router.post("/activity", status_code=204)
async def activity(_: SessionId) -> None:
    """The UI reports real mouse, keyboard or touch use. SessionId does the rest."""


@router.get("/settings")
async def public_settings() -> PublicSettings:
    return PublicSettings.model_validate(current_settings().model_dump())


def _refuse_if_managed(rows: Iterable[Instance]) -> None:
    if any(row.registered or not row.enabled for row in rows):
        error = AppError(ErrorCode.invalid_request, "This server is managed by an administrator.",
                         hint="Ask them to change it in the admin panel.")
        error.status = 403
        raise error


@router.get("/instances")
async def list_instances(_: SessionId) -> list[KnownInstance]:
    async with Db() as db:
        rows = await db.scalars(select(Instance).order_by(Instance.last_connected_at.desc().nulls_last()))
        return [KnownInstance.model_validate(row, from_attributes=True) for row in rows]


@router.delete("/instances/{host}/{port}", status_code=204)
async def forget_instance(host: str, port: int, _: SessionId) -> None:
    async with Db() as db, db.begin():
        row = await db.get(Instance, (host, port), with_for_update=True)
        if row:
            _refuse_if_managed([row])  # deleting it would also lift a block
            await db.delete(row)


@router.get("/connections")
async def list_connections(session_id: SessionId) -> list[Connection]:
    return [conn.to_schema() for conn in sessions.connections(session_id)]


@router.post("/connections", status_code=202)
async def connect(body: ConnectRequest, request: Request, session_id: SessionId) -> Connection:
    source_ip = request.client.host if request.client else None
    return (await sessions.connect(session_id, body, source_ip, request.headers.get("user-agent"))).to_schema()


@router.delete("/connections/{cid}", status_code=204)
async def disconnect(conn: Conn) -> None:
    sessions.remove(conn)


@router.post("/connections/{cid}/challenge")
async def answer_challenge(body: ChallengeAnswer, conn: Conn) -> Connection:
    conn.answer_challenge(body)
    return conn.to_schema()


@router.post("/connections/{cid}/host-key")
async def answer_host_key(body: HostKeyAnswer, conn: Conn) -> Connection:
    conn.answer_host_key(body)
    return conn.to_schema()


@router.patch("/connections/{cid}/label")
async def set_label(body: LabelRequest, conn: Conn) -> Connection:
    values = {"label": (body.label or "").strip() or None, "environment": body.environment}
    async with Db() as db, db.begin():
        _refuse_if_managed(await db.scalars(select(Instance).where(Instance.port == conn.port, or_(
            Instance.host.in_([conn.host, conn.ip]), Instance.ip == conn.ip))))
        await db.execute(insert(Instance).values(host=conn.host, port=conn.port, **values)
                         .on_conflict_do_update(index_elements=["host", "port"], set_=values))
    for other in sessions.everywhere():  # the label is shared by everyone
        if (other.host, other.port) == (conn.host, conn.port):
            other.label, other.environment = values["label"], body.environment
            other.publish()
    return conn.to_schema()


@router.get("/connections/{cid}/terminals")
async def list_terminals(conn: Conn) -> list[Terminal]:
    return [terminal.to_schema() for terminal in conn.terminals.values()]


@router.post("/connections/{cid}/terminals")
async def open_terminal(body: TerminalRequest, conn: Conn) -> Terminal:
    return (await conn.open_terminal(body)).to_schema()


@router.delete("/connections/{cid}/terminals/{tid}", status_code=204)
async def close_terminal(tid: str, conn: Conn) -> None:
    if terminal := conn.terminals.pop(tid, None):
        terminal.close()


class LogDownload(Response):
    """Streams a command's output. Not Starlette's StreamingResponse: that never cleans up a generator which
    is cancelled before its first chunk, and the remote process would keep running."""

    def __init__(self, runner: RootRunner, script: str, file_name: str):
        super().__init__(media_type="text/plain", headers={
            "Content-Disposition": f'attachment; filename="{file_name}"', "X-Content-Type-Options": "nosniff",
            "Cache-Control": "no-store"})
        del self.headers["content-length"]
        self._runner, self._script = runner, script

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        # Errors up to here still become a normal ErrorResponse.
        async with self._runner.stream(self._script, download=True) as chunks:
            await send({"type": "http.response.start", "status": 200, "headers": self.raw_headers})
            tasks = [asyncio.create_task(self._copy(chunks, send)), asyncio.create_task(self._cancelled(receive))]
            try:
                await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            finally:
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)

    @staticmethod
    async def _cancelled(receive: Receive) -> None:
        while (await receive())["type"] != "http.disconnect":
            pass

    @staticmethod
    async def _copy(chunks: AsyncIterator[bytes], send: Send) -> None:
        async def write(data: bytes, *, more: bool = True) -> None:
            # On a timeout the server closes the connection without a proper end, so the browser reports a
            # failed download instead of a complete one.
            async with asyncio.timeout(SEND_TIMEOUT):
                await send({"type": "http.response.body", "body": data, "more_body": more})

        left, end = MAX_DOWNLOAD, b""
        try:
            async for chunk in chunks:
                await write(chunk[:left])
                left -= len(chunk)
                if left < 0:
                    end = b"\n[Cut off here: a download holds at most 100 MB. Use fewer lines, a search or a time.]\n"
                    break
        except AppError as error:
            end = f"\n[Incomplete: {error.info.message}]\n".encode()
        await write(end, more=False)


@router.get("/connections/{cid}/containers/{container_id}/logs.txt")
async def download_logs(conn: Conn, container_id: str, mode: Literal["tail", "head"] = "tail", lines: int = 0,
                        timestamps: bool = False, since: str = "", search: str = "") -> Response:
    query = ContainerLogQuery(container_id, mode, lines, False, timestamps, since, search)
    query.check(download=True)
    name = await container_name(conn.runner, container_id)
    return LogDownload(conn.runner, query.script(), f"{name}_{datetime.now(UTC):%Y%m%d_%H%M%S}.txt")
