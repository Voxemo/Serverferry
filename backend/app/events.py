"""Fan-out of events to browser tabs (/ws/events)."""

import asyncio
from collections import defaultdict
from collections.abc import Callable, Iterable

from pydantic import BaseModel

QUEUE_SIZE = 1000


class Subscriber:
    def __init__(self) -> None:
        self.queue: asyncio.Queue[str] = asyncio.Queue(QUEUE_SIZE)
        self.too_slow = asyncio.Event()


class Hub:
    def __init__(self) -> None:
        self._subscribers: defaultdict[str, set[Subscriber]] = defaultdict(set)
        # Set by session_manager: host_key -> (session_id, connection_id) of every ready connection.
        self.recipients: Callable[[str], Iterable[tuple[str, str]]] = lambda host_key: ()

    def subscribe(self, session_id: str) -> Subscriber:
        subscriber = Subscriber()
        self._subscribers[session_id].add(subscriber)
        return subscriber

    def unsubscribe(self, session_id: str, subscriber: Subscriber) -> None:
        self._subscribers[session_id].discard(subscriber)
        if not self._subscribers[session_id]:
            del self._subscribers[session_id]

    def to_session(self, session_id: str, event: BaseModel) -> None:
        subscribers = self._subscribers.get(session_id)
        if not subscribers:
            return
        text = event.model_dump_json()
        for subscriber in subscribers:
            try:
                subscriber.queue.put_nowait(text)
            except asyncio.QueueFull:
                subscriber.too_slow.set()  # disconnected; `hello` restores its state when it returns

    def to_host(self, host_key: str, make: Callable[[str], BaseModel]) -> None:
        for session_id, connection_id in list(self.recipients(host_key)):
            self.to_session(session_id, make(connection_id))


hub = Hub()
