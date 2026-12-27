from typing import Annotated

from fastapi import APIRouter, Path, Query

from app.routes.deps import Conn
from app.routes.services import C
from app.schemas import CONTAINER_PATTERN, AuditEntry, Container, ContainerAction
from app.services import audit, docker_service

router = APIRouter()


@router.get(C + "/containers")
async def containers(conn: Conn) -> list[Container]:
    return await docker_service.list_containers(conn)


@router.post(C + "/containers/{container_id}/{action}")
async def container_action(conn: Conn, action: ContainerAction,
                           container_id: Annotated[str, Path(pattern=CONTAINER_PATTERN, max_length=128)]) -> Container:
    return await docker_service.act(conn, container_id, action)


@router.get(C + "/audit")
async def audit_log(conn: Conn, limit: Annotated[int, Query(ge=1, le=1000)] = 100) -> list[AuditEntry]:
    return await audit.recent(conn.host_key, limit)
