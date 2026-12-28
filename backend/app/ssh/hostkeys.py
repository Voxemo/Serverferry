"""Trust on first use. Accepted keys are shared by the whole team, so only an admin may replace one.

asyncssh's key validation callback is synchronous and cannot wait for a user, so an unknown key is
fetched first, shown, stored, and only then used as the single trusted key of the real connection.
"""

import asyncssh
from sqlalchemy.dialects.postgresql import insert

from app.db import Db
from app.models import HostKey


async def stored(ip: str, port: int) -> HostKey | None:
    async with Db() as db:
        return await db.get(HostKey, (ip, port))


async def store(ip: str, port: int, key: asyncssh.SSHKey, accepted_by: str, previous: str | None = None) -> bool:
    """`previous`: the fingerprint that this key replaces. False if another key is stored by now: nobody has compared
    that one with this."""
    values = {"public_key": key.export_public_key("openssh").decode().strip(),
              "fingerprint": key.get_fingerprint(), "accepted_by": accepted_by}
    async with Db() as db, db.begin():
        statement = insert(HostKey).values(host=ip, port=port, **values)
        stored = await db.scalar(statement.on_conflict_do_update(
            index_elements=["host", "port"], set_=values | {"accepted_at": statement.excluded.accepted_at},
            where=HostKey.fingerprint.in_([previous or "", key.get_fingerprint()])).returning(HostKey.fingerprint))
    return stored is not None


def load(row: HostKey) -> asyncssh.SSHKey:
    return asyncssh.import_public_key(row.public_key)
