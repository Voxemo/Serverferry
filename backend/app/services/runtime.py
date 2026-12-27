"""Settings an admin can change while the app runs. Read `runtime.values` at the moment of use."""

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from app.config import settings
from app.db import Db
from app.models import AppSetting
from app.schemas import RuntimeSettings


def _defaults() -> RuntimeSettings:
    return RuntimeSettings.model_construct(  # tests use values below the UI limits
        idle_timeout_minutes=settings.idle_timeout_seconds / 60,
        session_grace_minutes=settings.session_grace_seconds / 60,
        login_failure_limit=settings.login_failure_limit,
        login_failure_window_minutes=settings.login_failure_window_seconds / 60,
        only_registered_instances=False, require_name=True, retention_days=365,
        default_project_name=settings.default_project_name,
    )


class Runtime:
    def __init__(self) -> None:
        self._stored: dict = {}

    @property
    def values(self) -> RuntimeSettings:
        return _defaults().model_copy(update=self._stored)

    async def load(self) -> None:
        async with Db() as db:
            rows = await db.scalars(select(AppSetting))
            self._stored = {r.key: r.value for r in rows if r.key in RuntimeSettings.model_fields}

    async def save(self, values: RuntimeSettings) -> None:
        data = values.model_dump()
        async with Db() as db, db.begin():
            for key, value in data.items():
                stmt = insert(AppSetting).values(key=key, value=value)
                await db.execute(stmt.on_conflict_do_update(index_elements=["key"], set_={"value": value}))
        self._stored = data


runtime = Runtime()
