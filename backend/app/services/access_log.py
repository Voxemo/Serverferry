"""Who was connected to which server, when, and how it ended: one `ssh_sessions` row per attempt.

Nothing here may delay or break a login. Every write stores the whole row, so if the database was
away for a while the next write puts things right. The last write of a connection is repeated until it works.
"""

import asyncio
import logging
import time
import uuid
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from sqlalchemy import delete, func, update
from sqlalchemy.dialects.postgresql import insert

from app.db import Db
from app.errors import is_database_down
from app.models import AuditEvent, ComposeSnapshot, SshSession
from app.schemas import CloseReason
from app.services import admin_auth, audit
from app.services.runtime import runtime

if TYPE_CHECKING:
    from app.ssh.session_manager import InstanceConnection

log = logging.getLogger(__name__)

APP_STARTED = datetime.now(UTC)
RETRY_SECONDS = 10
DAY = 24 * 3600
MAX_UNSAVED = 5000

_unsaved: dict[uuid.UUID, dict] = {}  # rows of ended connections that could not be written


async def save(conn: "InstanceConnection") -> None:
    """Writes of one connection happen in the order they were requested, see InstanceConnection.record."""
    row = audit.storable({
        "id": conn.session_row, "connection_id": conn.id, "host": conn.host, "host_key": conn.host_key,
        "nickname": conn.nickname, "ssh_user": conn.username, "source_ip": conn.source_ip,
        "user_agent": conn.user_agent, "opened_at": conn.opened_at, "connected_at": conn.connected_at,
        "last_activity_at": conn.last_activity_at, "closed_at": conn.closed_at, "close_reason": conn.close_reason,
        "error_code": conn.error.code if conn.error and conn.close_reason is CloseReason.login_failed else None,
        "terminals_opened": conn.terminals_opened,
    })
    async with conn.record_lock:
        try:
            await _write(row)
        except Exception as exc:  # noqa: BLE001
            log.warning("access record of %s was not stored: %s", conn.host_key, type(exc).__name__)
            if row["closed_at"] and len(_unsaved) < MAX_UNSAVED:
                _unsaved[row["id"]] = row


async def _write(row: dict) -> None:
    async with Db() as db, db.begin():
        await db.execute(insert(SshSession).values(**row).on_conflict_do_update(index_elements=["id"], set_=row))


async def retry() -> None:
    for key, row in list(_unsaved.items()):
        try:
            await _write(row)
        except Exception as exc:  # noqa: BLE001
            if is_database_down(exc):
                return
        else:
            del _unsaved[key]


async def close_leftovers() -> None:
    """Rows a previous run left open. Its last sign of life is the best known end."""
    ended = func.coalesce(SshSession.last_activity_at, SshSession.connected_at, SshSession.opened_at)
    async with Db() as db, db.begin():
        await db.execute(update(SshSession).where(SshSession.closed_at.is_(None), SshSession.opened_at < APP_STARTED)
                         .values(closed_at=ended, close_reason=CloseReason.app_stopped))


async def prune() -> None:
    oldest = datetime.now(UTC) - timedelta(days=runtime.values.retention_days)
    async with Db() as db, db.begin():
        await db.execute(delete(SshSession).where(SshSession.opened_at < oldest, SshSession.closed_at.is_not(None)))
        await db.execute(delete(AuditEvent).where(AuditEvent.at < oldest))
        await db.execute(delete(ComposeSnapshot).where(ComposeSnapshot.seen_at < oldest))


async def start_up() -> bool:
    try:
        await runtime.load()
        await admin_auth.ensure_admin()
        await close_leftovers()
        return True
    except Exception as exc:  # noqa: BLE001 - the app also starts without a database
        log.warning("start-up tasks failed, trying again: %s", type(exc).__name__)
        return False


async def maintain(started: bool) -> None:
    """Runs as long as the app does."""
    while not started:
        await asyncio.sleep(RETRY_SECONDS)
        started = await start_up()
    pruned_at = None
    while True:
        await retry()
        if pruned_at is None or time.monotonic() - pruned_at > DAY:
            pruned_at = time.monotonic()
            try:
                await prune()
            except Exception as exc:  # noqa: BLE001
                log.warning("removing old records failed: %s", type(exc).__name__)
        await asyncio.sleep(RETRY_SECONDS)
