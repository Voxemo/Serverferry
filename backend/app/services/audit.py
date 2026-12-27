import logging
from typing import TYPE_CHECKING

from sqlalchemy import select

from app.db import Db
from app.models import AuditEvent
from app.schemas import AuditEntry

if TYPE_CHECKING:
    from app.ssh.session_manager import InstanceConnection

log = logging.getLogger(__name__)


def storable(value):
    """Without the characters Postgres refuses, NUL and broken UTF-8, so that they can never cost us a row."""
    if isinstance(value, str):
        return value.replace("\0", "").encode("utf-8", "replace").decode()
    if isinstance(value, dict):
        return {storable(key): storable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [storable(item) for item in value]
    return value


async def record(conn: "InstanceConnection | None", action: str, target: str | None = None,
                 result: str = "ok", **detail) -> None:
    """Never raises: losing an audit row must not break the action. Never pass secrets."""
    try:
        async with Db() as db, db.begin():
            db.add(AuditEvent(**storable({
                "host_key": conn and conn.host_key, "nickname": conn and conn.nickname,
                "ssh_user": conn and conn.username, "source_ip": conn and conn.source_ip,
                "action": action, "target": target, "result": result, "detail": detail,
            })))
    except Exception as exc:  # noqa: BLE001
        log.warning("audit record %s (%s) was not stored: %s", action, result, type(exc).__name__)


async def recent(host_key: str, limit: int = 100) -> list[AuditEntry]:
    async with Db() as db:
        rows = await db.scalars(select(AuditEvent).where(AuditEvent.host_key == host_key)
                                .order_by(AuditEvent.at.desc(), AuditEvent.id.desc()).limit(limit))
        return [AuditEntry.model_validate(row, from_attributes=True) for row in rows]
