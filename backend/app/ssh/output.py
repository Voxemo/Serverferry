"""One remote output shared by several browser sockets, with replay for those who join later."""

import asyncio

REPLAY_BYTES = 256 * 1024
SLOW_READER_SECONDS = 15


class Broadcast:
    def __init__(self) -> None:
        self._replay = bytearray()
        self._readers: set[asyncio.Queue[bytes | None]] = set()
        self.finished = False

    @property
    def readers(self) -> int:
        return len(self._readers)

    def subscribe(self) -> tuple[bytes, asyncio.Queue[bytes | None]]:
        """(recent output, queue of what follows). None in the queue = the end."""
        queue: asyncio.Queue[bytes | None] = asyncio.Queue(16)
        if self.finished:
            queue.put_nowait(None)
        else:
            self._readers.add(queue)
        return bytes(self._replay), queue

    def unsubscribe(self, queue: asyncio.Queue[bytes | None]) -> None:
        self._readers.discard(queue)
        while not queue.empty():  # release a publisher waiting on this reader
            queue.get_nowait()

    async def publish(self, data: bytes) -> None:
        """Waits for the slowest reader, so the SSH channel stops reading instead of filling memory."""
        self._replay += data
        if len(self._replay) > REPLAY_BYTES:
            del self._replay[: len(self._replay) - REPLAY_BYTES]
            line_end = self._replay.find(b"\n", 0, 4096)
            del self._replay[: line_end + 1]
        await self._send(data)

    async def finish(self) -> None:
        self.finished = True
        await self._send(None)
        self._readers.clear()

    async def _send(self, data: bytes | None) -> None:
        for queue in list(self._readers):
            try:
                await asyncio.wait_for(queue.put(data), SLOW_READER_SECONDS)
            except TimeoutError:
                self.unsubscribe(queue)
                queue.put_nowait(None)
