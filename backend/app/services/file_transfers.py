"""The Files tab: uploads and downloads. Nothing is ever held in memory as a whole."""

import asyncio
import hashlib
import logging
import re
import secrets
from collections.abc import AsyncIterator
from contextlib import suppress
from dataclasses import replace
from shlex import quote
from urllib.parse import quote as url_quote

from starlette.requests import ClientDisconnect, Request
from starlette.responses import Response
from starlette.types import Receive, Scope, Send

from app.errors import AppError
from app.schemas import ErrorCode, FileEntry
from app.services import audit, file_checks, file_look
from app.services.file_look import LOOK, Fields, Spot, failure, gone, parse_spot
from app.services.file_rules import (
    KERNEL,
    TRASH,
    Server,
    base,
    clean,
    drop_refused,
    inside,
    is_trash,
    locked,
    make_entry,
    parent,
    read_only,
    refused,
)
from app.services.file_service import (
    KEEP_BYTES,
    announce,
    exists,
    free_bytes,
    keep_as,
    look_for_project,
    new_mode,
    not_editable,
    project_lock,
    replace_functions,
)
from app.ssh.session_manager import InstanceConnection

log = logging.getLogger(__name__)

MAX_UPLOAD = 2 * 1024 ** 3
STALLED = 60  # seconds without anything from or to the browser
KERNEL_SECONDS, KERNEL_BYTES = 20, 100 * 1024 * 1024  # what the kernel makes has no size and may never end
SMALL = 32 * 1024 * 1024


# --- upload -----------------------------------------------------------------------------

# The end of the input can also mean that the browser or the connection is gone. So the checksum comes last, as 65 more
# bytes, and without it everything is thrown away. dd cuts them off without copying the file again.
RECEIVE = """
cat >"$tmp" || exit 12
size=$(($(stat -c %s "$tmp") - 65)); [ "$size" -ge 0 ] || exit 11
sum=$(tail -c 65 "$tmp" | tr -cd 0-9a-f)
dd if=/dev/null of="$tmp" bs=1 seek="$size" 2>/dev/null || exit 12
[ "$(sha "$tmp")" = "$sum" ] || exit 11
finish
"""


class Received:
    """What the browser sends, with the checksum at the end."""

    def __init__(self, request: Request):
        self._stream = request.stream()
        self.size = 0

    async def chunks(self) -> AsyncIterator[bytes]:
        digest = hashlib.sha256()
        while True:
            try:
                async with asyncio.timeout(STALLED):
                    chunk = await anext(self._stream, None)
            except TimeoutError:
                raise AppError(ErrorCode.command_timeout, "The browser stopped sending, so the upload was ended.",
                               hint="Try again.") from None
            if chunk is None:
                break
            self.size += len(chunk)
            if self.size > MAX_UPLOAD:
                raise too_large()
            digest.update(chunk)
            if chunk:
                yield chunk
        yield f"{digest.hexdigest()}\n".encode()


def too_large() -> AppError:
    return refused("Files larger than 2 GB cannot be uploaded here.", "Copy it with scp or rsync.")


async def _finish_reading(request: Request) -> None:
    """A browser only shows our answer when it has sent everything. For a large file that would take too long."""
    left = SMALL
    with suppress(ClientDisconnect, TimeoutError):
        async with asyncio.timeout(20):
            async for chunk in request.stream():
                if (left := left - len(chunk)) < 0:
                    return


async def upload(conn: InstanceConnection, request: Request, path: str, overwrite: bool) -> FileEntry:
    try:
        server, spot = await _to_upload(conn, request, path, overwrite)
    except AppError:
        await _finish_reading(request)
        raise
    received, target = Received(request), spot.path
    keep = f"keep {keep_as(target, server)}" if spot.raw and spot.raw.size <= KEEP_BYTES else ""
    result, cancelled = None, False
    try:
        with conn.hold():
            async with project_lock(conn, server, target) as lock:
                result = await conn.runner.feed(lock + replace_functions() + f"""
f={quote(target)}
stage {new_mode(target)}
{RECEIVE}
[ -z "$old" ] || plain "$F" || exit 17
if [ "$old" ] && [ {int(overwrite)} = 0 ]; then exit 17; fi
{keep}
replace
entry "$F"
""", received.chunks())
    except ClientDisconnect:
        cancelled = True
        raise AppError(ErrorCode.invalid_request, "The upload was cancelled. Nothing was saved.") from None
    finally:
        # Without an answer nobody knows whether it arrived. If the browser went away the checksum was never sent.
        outcome = "failed" if cancelled or (result and result.exit_code) else "ok" if result else "unknown"
        await audit.record(conn, "file.upload", target, outcome, size=received.size)
    if result.exit_code:
        raise failure(result.exit_code, result.stderr, "The file was not uploaded.")
    announce(conn, server, [target])
    fields = Fields(result)
    [raw] = file_look.parse_records(fields.next()) or [None]
    if not raw:
        raise gone(target)
    return make_entry(replace(raw, path=target), server)  # the script looked at it through the open folder


async def _to_upload(conn: InstanceConnection, request: Request, path: str, overwrite: bool) -> tuple[Server, Spot]:
    length = request.headers.get("content-length", "")
    size = int(length) if length.isdigit() else 0
    if size > MAX_UPLOAD:
        raise too_large()
    server, spot = await look_for_project(conn, path)
    result = await conn.runner.run(f"""{LOOK}{file_checks.LINKED}
f={quote(spot.path)}; linked; z "$(free_kb {quote(parent(spot.path))})\"
""", timeout=30)
    fields = Fields(result)
    names = [spot.path, path, *filter(None, [fields.next()])]
    if why := not_editable(spot.path, server) or next(filter(None, (drop_refused(parent(name)) for name in names)), None):
        raise refused(why)
    if spot.raw:
        if not overwrite:
            raise exists(base(spot.path))
        if not spot.raw.is_file:
            raise refused(f"{base(spot.path)} is not a file, so it cannot be replaced by one.")
        if any(locked(name, server) for name in names):
            raise refused("The server needs this file to start or to let people in, so it is not replaced as a whole.",
                          "Open it here and change it there.")
    free = free_bytes(fields.next())
    if free is not None and size >= free:
        raise failure(28, "", "The file was not uploaded.")
    return server, spot


# --- download ---------------------------------------------------------------------------


def disposition(name: str) -> str:
    plain = re.sub(r'[^\x20-\x7e]|["\\%]', "_", name)
    return f"attachment; filename=\"{plain}\"; filename*=UTF-8''{url_quote(name, safe='')}"


class Broken(Exception):
    """The bytes that were sent are not the whole file."""


class FileDownload(Response):
    """Sends what `script` prints. It ends with `mark` if it is complete, which is not passed on. If anything goes wrong
    the response has no end, so that the browser does not take a part for the whole."""

    def __init__(self, conn: InstanceConnection, path: str, script: str, name: str, size: int | None):
        super().__init__(media_type="application/octet-stream", headers={
            "Content-Disposition": disposition(name), "X-Content-Type-Options": "nosniff", "Cache-Control": "no-store"})
        if size is None:
            del self.headers["content-length"]
        else:
            self.headers["content-length"] = str(size)
        self._conn, self._path, self._size = conn, path, size
        self._mark = f"serverferry-{secrets.token_hex(12)}".encode()
        # What goes wrong must not get in between the bytes.
        self._script = f"exec 2>/dev/null\n{LOOK}{{ {script}\n}} && printf %s {self._mark.decode()}"

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        sent = 0

        async def copy(chunks: AsyncIterator[bytes]) -> None:
            nonlocal sent
            held = b""  # may be the start of the mark
            async for chunk in chunks:
                held += chunk
                if len(held) > len(self._mark):
                    data, held = held[: -len(self._mark)], held[-len(self._mark):]
                    sent += len(data)
                    if self._size is not None and sent > self._size:
                        raise Broken
                    async with asyncio.timeout(STALLED):
                        await send({"type": "http.response.body", "body": data, "more_body": True})
            if held != self._mark or self._size not in (None, sent):
                raise Broken
            async with asyncio.timeout(STALLED):
                await send({"type": "http.response.body", "body": b"", "more_body": False})

        async def cancelled() -> None:
            while (await receive())["type"] != "http.disconnect":
                pass

        complete = False
        # Errors up to the start still become a normal ErrorResponse.
        with self._conn.hold():
            async with self._conn.runner.stream(self._script, download=True) as chunks:
                await send({"type": "http.response.start", "status": 200, "headers": self.raw_headers})
                work, gone_away = asyncio.create_task(copy(chunks)), asyncio.create_task(cancelled())
                try:
                    await asyncio.wait([work, gone_away], return_when=asyncio.FIRST_COMPLETED)
                    complete = work.done() and not work.cancelled() and work.exception() is None
                finally:
                    for task in (work, gone_away):
                        task.cancel()
                    await asyncio.gather(work, gone_away, return_exceptions=True)
        await audit.record(self._conn, "file.download", self._path, "ok" if complete else "failed", size=sent)
        # Returning without the last part makes the server close the connection.


async def download(conn: InstanceConnection, path: str) -> FileDownload:
    _, fields, server = await file_look.run(conn, f"follow {quote(path)}")
    spot = parse_spot(fields)
    if not spot.raw:
        raise gone(path)
    if is_trash(spot.path):
        raise refused(read_only(spot.path, server) or "")
    file, kernel = quote(spot.path), any(inside(spot.path, item) for item in KERNEL)
    if spot.raw.is_file:
        if kernel:
            script = f"limited {KERNEL_SECONDS} head -c {KERNEL_BYTES} <{file}"
        else:
            script = f"head -c {spot.raw.size} <{file}"
        return FileDownload(conn, spot.path, script, base(path) or "file", None if kernel else spot.raw.size)
    if not spot.raw.is_folder:
        raise refused("This is a device, pipe or socket. It cannot be downloaded.")
    if kernel or spot.path == "/":
        raise refused("This folder cannot be downloaded as a whole.", f"Pick one of the folders in {clean(spot.path)}.")
    if "tar" not in server.programs:
        raise refused("tar is missing on this server, so folders cannot be downloaded.", "Download the files one by one.")
    # GNU tar ends with 1 if a file changed while it was read. The archive is good then; for others 1 is an error.
    script = f"""gnu=; if tar --version | grep -q GNU; then gnu=1; fi
tar -czf - -C {quote(parent(spot.path))} --exclude={TRASH} ./{quote(base(spot.path))}; code=$?
[ $code = 0 ] || [ "$code$gnu" = 11 ]"""
    return FileDownload(conn, spot.path, script, f"{base(path)}.tar.gz", None)
