"""`docker logs` and `journalctl`: live views, one remote process per log, options and browser, and downloads."""

import asyncio
import re
from contextlib import suppress
from dataclasses import dataclass
from shlex import quote
from typing import Literal

from app.errors import AppError
from app.schemas import CONTAINER_PATTERN, UNIT_PATTERN, ErrorCode
from app.ssh.output import Broadcast
from app.ssh.root_runner import RootRunner, not_connected

MAX_LINES = 50_000
# What `docker logs --since` understands: 90m, 1h30m, a Unix time, or an ISO date. "2d" is our addition.
SINCE = re.compile(r"\d{1,6}d|(\d{1,9}[hms]){1,3}|\d{1,12}(\.\d{1,9})?"
                   r"|\d{4}-\d\d-\d\d(T\d\d:\d\d(:\d\d(\.\d{1,9})?)?(Z|[+-]\d\d:\d\d)?)?")
DURATION = re.compile(r"\d{1,6}d|(\d{1,9}[hms]){1,3}")


@dataclass(frozen=True)
class LogQuery:
    """Which part of a log. The subclasses know how to read it."""

    target: str
    mode: Literal["tail", "head"] = "tail"
    lines: int = 200  # 0 = all of them, for downloads
    follow: bool = True
    timestamps: bool = False
    since: str = ""
    search: str = ""

    def check(self, *, download: bool = False) -> None:
        self.check_target()
        if not (0 if download else 1) <= self.lines <= MAX_LINES:
            raise AppError(ErrorCode.invalid_request, f"Choose between 1 and {MAX_LINES} lines.")
        if len(self.search) > 200 or any(ord(character) < 32 and character != "\t" for character in self.search):
            raise AppError(ErrorCode.invalid_request, "The search text is too long or contains line breaks.")

    def check_target(self) -> None:
        raise NotImplementedError

    def script(self) -> str:
        raise NotImplementedError

    @property
    def find(self) -> str:
        return f"LC_ALL=C.UTF-8 grep -a -i -F --line-buffered -- {quote(self.search)}" if self.search else "cat"


@dataclass(frozen=True)
class ContainerLogQuery(LogQuery):
    def check_target(self) -> None:
        if not re.fullmatch(CONTAINER_PATTERN, self.target):
            raise AppError(ErrorCode.not_found, "This is not a container id.")
        if self.since and not SINCE.fullmatch(self.since):
            raise AppError(ErrorCode.invalid_request, "The start time must be like 30m, 2h, 1d or 2026-12-23T10:00:00Z.")

    def script(self) -> str:
        container, find = quote(self.target), self.find
        since = f"{int(self.since[:-1]) * 24}h" if self.since.endswith("d") else self.since
        only = f" --since {quote(since)}" if since else ""
        logs = "docker logs" + (" --timestamps" if self.timestamps else "")
        # Without this check a search would filter out Docker's own error message.
        start = f"docker container inspect --format ok {container} 2>&1 >/dev/null || exit 1\n"
        if self.mode == "head":
            return f"{start}{logs}{only} {container} 2>&1 | {find}" + (f" | head -n {self.lines}" if self.lines else "")
        last = f" | tail -n {self.lines}" if self.lines else ""
        if not self.search:
            follow = " -f" if self.follow else ""
            return f"{start}exec {logs}{follow} --tail {self.lines or 'all'}{only} {container} 2>&1"
        if not self.follow:
            return f"{start}{logs}{only} {container} 2>&1 | {find}{last}"
        # The last matches of the whole log first, then new ones from exactly that moment on.
        return (f"{start}now=$(date +%s.%N)\n{logs}{only} --until $now {container} 2>&1 | {find}{last}\n"
                f"{logs} -f --since $now {container} 2>&1 | {find}")


@dataclass(frozen=True)
class UnitLogQuery(LogQuery):
    """`journalctl -u`. Only options that old versions know too."""

    def check_target(self) -> None:
        if not re.fullmatch(UNIT_PATTERN, self.target):
            raise AppError(ErrorCode.not_found, "This is not the name of a service.")
        if self.since and not DURATION.fullmatch(self.since):
            raise AppError(ErrorCode.invalid_request, "The start time must be like 30m, 2h or 1d.")

    def script(self) -> str:
        # -a: without it a line with colours is shown as "[42B blob data]". -q: no "-- No entries --" as a log line.
        journal = (f"journalctl -q --no-pager -a -o {'short-iso' if self.timestamps else 'cat'} "
                   f"-u {quote(self.target)}")
        only, find = f" --since=-{self.since}" if self.since else "", self.find
        if self.mode == "head":
            return f"{journal}{only} 2>&1 | {find}" + (f" | head -n {self.lines}" if self.lines else "")
        last = f" | tail -n {self.lines}" if self.lines else ""
        if not self.search:
            follow = " -f" if self.follow else ""
            return f"exec {journal}{follow} -n {self.lines or 'all'}{only} 2>&1"
        if not self.follow:
            return f"{journal}{only} 2>&1 | {find}{last}"
        # `-n all`, because -f alone starts with the last ten lines only.
        return (f"now=$(date +%s.%N)\n{journal}{only} --until=@$now 2>&1 | {find}{last}\n"
                f"{journal} -f -n all --since=@$now 2>&1 | {find}")


class LogStream(Broadcast):
    def __init__(self) -> None:
        super().__init__()
        self.opened: asyncio.Future[None] = asyncio.get_running_loop().create_future()
        self.opened.add_done_callback(lambda f: f.exception())  # may have nobody left to read it
        self.task: asyncio.Task[None] | None = None


class LogStreams:
    def __init__(self) -> None:
        self._shared: dict[LogQuery, LogStream] = {}
        self._running: set[LogStream] = set()

    def attach(self, runner: RootRunner, query: LogQuery) -> LogStream:
        """Await `.opened` before use: it raises channel_limit and similar errors."""
        query.check()
        stream = self._shared.get(query)
        if stream is None:
            stream = LogStream()
            self._running.add(stream)
            if query.follow:  # the others end by themselves, and someone joining late would miss the start
                self._shared[query] = stream
            stream.task = asyncio.create_task(self._pump(stream, runner, query.script()))
        return stream

    def release(self, stream: LogStream) -> None:
        """Call after unsubscribing. The last one out stops the remote process."""
        if not stream.readers and stream.task:
            self._forget(stream)
            stream.task.cancel()

    def close(self) -> None:
        for stream in list(self._running):
            if stream.task:
                stream.task.cancel()

    def _forget(self, stream: LogStream) -> None:
        self._running.discard(stream)
        for query, value in list(self._shared.items()):
            if value is stream:
                del self._shared[query]

    async def _pump(self, stream: LogStream, runner: RootRunner, script: str) -> None:
        try:
            async with runner.stream(script) as chunks:
                stream.opened.set_result(None)
                async for chunk in chunks:
                    await stream.publish(chunk)
        except AppError as exc:
            if not stream.opened.done():
                stream.opened.set_exception(exc)
        finally:
            self._forget(stream)
            if not stream.opened.done():  # cancelled because the connection is closing
                stream.opened.set_exception(not_connected())
            with suppress(asyncio.CancelledError):
                await stream.finish()
