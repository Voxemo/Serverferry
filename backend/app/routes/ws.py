import asyncio
import codecs
import json
from collections.abc import Awaitable, Callable, Coroutine
from contextlib import suppress
from typing import Literal

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from app.errors import AppError
from app.events import hub
from app.routes.deps import read_session
from app.schemas import ErrorCode, HelloEvent
from app.services.user_auth import users
from app.ssh.log_streams import ContainerLogQuery, LogQuery, UnitLogQuery
from app.ssh.session_manager import sessions

router = APIRouter()

NO_SESSION, PASSWORD_CHANGE, UNKNOWN, CHANNEL_LIMIT, TRY_AGAIN = 4401, 4403, 4404, 4429, 1013
CLOSE_CODES = {
    ErrorCode.invalid_request: 1008, ErrorCode.not_found: UNKNOWN, ErrorCode.not_connected: UNKNOWN,
    ErrorCode.channel_limit: CHANNEL_LIMIT, ErrorCode.login_required: NO_SESSION,
    ErrorCode.password_change_required: PASSWORD_CHANGE,
}


async def _open(ws: WebSocket) -> str | None:
    # Accepted before it is refused, because browsers hide the reason of a refused handshake.
    await ws.accept()
    token = read_session(ws.cookies)
    if token is None:
        await ws.close(NO_SESSION, "no session")
        return None
    try:
        user = await users.get(token, ws.client.host if ws.client else None)
    except AppError as error:
        await _close_for(ws, error)
        return None
    return user.session_id


async def _close_for(ws: WebSocket, error: AppError) -> None:
    await ws.close(CLOSE_CODES.get(error.info.code, 1011), error.info.message[:120])


async def _run_until_first(*coros: Coroutine) -> None:
    """Run the sending and receiving side together; when one ends, stop the other."""
    tasks = [asyncio.create_task(coro) for coro in coros]
    try:
        done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for task in done:
            with suppress(WebSocketDisconnect, RuntimeError):  # RuntimeError: sending on a closed socket
                task.result()
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


async def _close(ws: WebSocket, code: int = 1000) -> None:
    with suppress(RuntimeError, WebSocketDisconnect):
        await ws.close(code)


async def _until_disconnect(ws: WebSocket) -> None:
    while (await ws.receive())["type"] != "websocket.disconnect":
        pass


@router.websocket("/ws/events")
async def events(ws: WebSocket) -> None:
    if (session_id := await _open(ws)) is None:
        return
    subscriber = hub.subscribe(session_id)
    sessions.socket_opened(session_id)
    # Taken together with the subscription, so no older event can follow it.
    hello = HelloEvent(connections=[conn.to_schema() for conn in sessions.connections(session_id)])

    async def send() -> None:
        await ws.send_text(hello.model_dump_json())
        while True:
            await ws.send_text(await subscriber.queue.get())

    try:
        await _run_until_first(send(), _until_disconnect(ws), subscriber.too_slow.wait())
    finally:
        hub.unsubscribe(session_id, subscriber)
        sessions.socket_closed(session_id)
        await _close(ws, TRY_AGAIN)


@router.websocket("/ws/logs/{cid}/{container_id}")
async def logs(ws: WebSocket, cid: str, container_id: str, mode: Literal["tail", "head"] = "tail", lines: int = 200,
               follow: bool = True, timestamps: bool = False, since: str = "", search: str = "") -> None:
    await _send_log(ws, cid, ContainerLogQuery(container_id, mode, lines, follow and mode == "tail", timestamps,
                                               since, search))


@router.websocket("/ws/unit-logs/{cid}/{name}")
async def unit_logs(ws: WebSocket, cid: str, name: str, mode: Literal["tail", "head"] = "tail", lines: int = 200,
                    follow: bool = True, timestamps: bool = False, since: str = "", search: str = "") -> None:
    await _send_log(ws, cid, UnitLogQuery(name, mode, lines, follow and mode == "tail", timestamps, since, search))


async def _send_log(ws: WebSocket, cid: str, query: LogQuery) -> None:
    if (session_id := await _open(ws)) is None:
        return
    try:
        conn = sessions.get(session_id, cid)
        stream = conn.logs.attach(conn.runner, query)
        recent, queue = stream.subscribe()
        try:
            await asyncio.shield(stream.opened)
        except BaseException:
            stream.unsubscribe(queue)
            conn.logs.release(stream)
            raise
    except AppError as error:
        return await _close_for(ws, error)
    decoder = codecs.getincrementaldecoder("utf-8")("replace")

    async def send_text(data: bytes) -> None:
        if text := decoder.decode(data):
            await ws.send_text(text)

    try:
        await _run_until_first(_forward(recent, queue, send_text), _until_disconnect(ws))
    finally:
        stream.unsubscribe(queue)
        conn.logs.release(stream)
        await _close(ws)


@router.websocket("/ws/terminal/{cid}/{tid}")
async def terminal(ws: WebSocket, cid: str, tid: str) -> None:
    if (session_id := await _open(ws)) is None:
        return
    try:
        session = sessions.get(session_id, cid).terminals.get(tid)
    except AppError as error:
        return await _close_for(ws, error)
    if session is None:
        return await ws.close(UNKNOWN)
    recent, queue = session.replay()

    async def receive() -> None:
        while (message := await ws.receive())["type"] != "websocket.disconnect":
            if data := message.get("bytes"):
                sessions.touch(session_id)
                await session.write(data)
            elif text := message.get("text"):
                _resize(session.resize, text)

    try:
        await _run_until_first(_forward(recent, queue, ws.send_bytes), receive())
    finally:
        session.unsubscribe(queue)
        await _close(ws)


async def _forward(recent: bytes, queue: asyncio.Queue[bytes | None], send: Callable[[bytes], Awaitable]) -> None:
    if recent:
        await send(recent)
    while (data := await queue.get()) is not None:
        await send(data)


def _resize(resize: Callable[[int, int], None], text: str) -> None:
    with suppress(ValueError, KeyError, TypeError):
        message = json.loads(text)
        if message["type"] == "resize":
            resize(min(max(int(message["cols"]), 20), 500), min(max(int(message["rows"]), 5), 200))
