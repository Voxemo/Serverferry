"""Everything that must be coordinated per server (resolved ip:port) across all users."""

import asyncio
import math
import time
from collections import defaultdict, deque
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager

from app.errors import AppError
from app.schemas import Deployment, ErrorCode
from app.services.runtime import runtime

MAX_HANDSHAKES = 3
HANDSHAKE_SPACING = 0.4


class ActiveDeployments(dict[str, Deployment]):
    """host_key -> running deployment. Every change is announced, because it is part of Connection."""

    def __init__(self) -> None:
        super().__init__()
        self.on_change: Callable[[str], None] = lambda host_key: None

    def __setitem__(self, host_key: str, deployment: Deployment) -> None:
        super().__setitem__(host_key, deployment)
        self.on_change(host_key)

    def __delitem__(self, host_key: str) -> None:
        super().__delitem__(host_key)
        self.on_change(host_key)

    def pop(self, host_key: str, *default):  # type: ignore[override]
        present = host_key in self
        value = super().pop(host_key, *default)
        if present:
            self.on_change(host_key)
        return value


class _Host:
    def __init__(self) -> None:
        self.failures: deque[float] = deque()
        self.in_flight = 0
        self.next_start = 0.0
        self.changed = asyncio.Condition()


class Coordinator:
    def __init__(self) -> None:
        self.active = ActiveDeployments()
        self._locks: defaultdict[str, asyncio.Lock] = defaultdict(asyncio.Lock)
        self._hosts: defaultdict[str, _Host] = defaultdict(_Host)

    def deploy_lock(self, host_key: str) -> asyncio.Lock:
        return self._locks[host_key]

    def check_login(self, host_key: str) -> int:
        """Failed logins still allowed. Raises login_paused when there are none."""
        failures = self._hosts[host_key].failures
        limit = runtime.values.login_failure_limit
        now, window = time.monotonic(), runtime.values.login_failure_window_minutes * 60
        while failures and failures[0] <= now - window:
            failures.popleft()
        left = limit - len(failures)
        if left <= 0:
            wait = max(1, math.ceil(failures[-limit] + window - now))
            raise AppError(
                ErrorCode.login_paused,
                f"Logins to this server are paused after {len(failures)} failed attempts.",
                hint="This stops the server from banning the whole team. Existing connections keep working.",
                retry_after=wait,
            )
        return left

    def login_rejected(self, host_key: str) -> None:
        self._hosts[host_key].failures.append(time.monotonic())

    @asynccontextmanager
    async def handshake(self, host_key: str, *, login: bool = True) -> AsyncIterator[None]:
        """Limits unauthenticated connections. With login=True, simultaneous logins can never
        exceed the failure limit together: each one in flight is counted as a possible failure."""
        host = self._hosts[host_key]
        async with host.changed:
            while host.in_flight >= (min(MAX_HANDSHAKES, self.check_login(host_key)) if login else MAX_HANDSHAKES):
                await host.changed.wait()
            host.in_flight += 1
            now = time.monotonic()
            start = max(now, host.next_start)
            host.next_start = start + HANDSHAKE_SPACING
        try:
            await asyncio.sleep(start - now)
            yield
        finally:
            host.in_flight -= 1
            async with host.changed:
                host.changed.notify_all()


coordinator = Coordinator()
