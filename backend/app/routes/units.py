"""systemctl services."""

from datetime import UTC, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Path, Response

from app.routes.connections import LogDownload
from app.routes.deps import Conn
from app.routes.services import C
from app.schemas import UNIT_PATTERN, Unit, UnitActionRequest, UnitActionResult, UnitFile
from app.services import systemd_service
from app.ssh.log_streams import UnitLogQuery

router = APIRouter()
UnitName = Annotated[str, Path(pattern=UNIT_PATTERN)]


@router.get(C + "/units")
async def units(conn: Conn) -> list[Unit]:
    return await systemd_service.list_units(conn)


@router.post(C + "/units/actions")
async def act(body: UnitActionRequest, conn: Conn) -> list[UnitActionResult]:
    return await systemd_service.act(conn, body.action, body.names)


@router.get(C + "/units/{name}/file")
async def file(conn: Conn, name: UnitName) -> UnitFile:
    return await systemd_service.read_file(conn, name)


@router.get(C + "/units/{name}/logs.txt")
async def download_logs(conn: Conn, name: UnitName, mode: Literal["tail", "head"] = "tail", lines: int = 0,
                        timestamps: bool = False, since: str = "", search: str = "") -> Response:
    query = UnitLogQuery(name, mode, lines, False, timestamps, since, search)
    query.check(download=True)
    safe = name.removesuffix(".service").replace("\\", "_").replace(":", "_")
    return LogDownload(conn.runner, query.script(), f"{safe}_{datetime.now(UTC):%Y%m%d_%H%M%S}.txt")
