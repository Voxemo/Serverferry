from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query

from app.routes.deps import Conn
from app.routes.services import C, P, ProjectDep
from app.schemas import ComposeDownRequest, DeployLog, Deployment, DeployRequest, ServiceActionRequest
from app.services import deploy_service

router = APIRouter()


@router.post(P + "/deployments", status_code=202)
async def deploy(conn: Conn, project: ProjectDep, request: DeployRequest) -> Deployment:
    return await deploy_service.deploy(conn, project, request)


@router.post(P + "/services/action", status_code=202)
async def service_action(conn: Conn, project: ProjectDep, request: ServiceActionRequest) -> Deployment:
    return await deploy_service.service_action(conn, project, request)


@router.post(P + "/down", status_code=202)
async def compose_down(conn: Conn, project: ProjectDep, request: ComposeDownRequest) -> Deployment:
    return await deploy_service.compose_down(conn, project, request.confirm)


@router.get(C + "/deployments")
async def history(conn: Conn, limit: Annotated[int, Query(ge=1, le=500)] = 50) -> list[Deployment]:
    return await deploy_service.history(conn, limit)


@router.get(C + "/deployments/{deployment_id}")
async def get_deployment(conn: Conn, deployment_id: UUID) -> Deployment:
    return deploy_service.to_schema(await deploy_service.get_row(conn, deployment_id))


@router.get(C + "/deployments/{deployment_id}/log")
async def get_log(conn: Conn, deployment_id: UUID, offset: Annotated[int, Query(ge=0)] = 0) -> DeployLog:
    return await deploy_service.read_log(conn, deployment_id, offset)


@router.post(C + "/deployments/{deployment_id}/cancel")
async def cancel(conn: Conn, deployment_id: UUID) -> Deployment:
    return await deploy_service.cancel(conn, deployment_id)


@router.post(C + "/deployments/{deployment_id}/rollback", status_code=202)
async def roll_back(conn: Conn, deployment_id: UUID) -> Deployment:
    return await deploy_service.roll_back(conn, deployment_id)
