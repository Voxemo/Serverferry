"""Projects, services, tags, the .env file and tag mappings."""

from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query
from sqlalchemy import delete
from sqlalchemy.dialects.postgresql import insert

from app.db import Db
from app.events import hub
from app.models import MappingOverride
from app.routes.deps import Conn
from app.schemas import (
    ENV_PATH_PATTERN,
    ENV_VAR_PATTERN,
    REPO_PATTERN,
    TAG_PATTERN,
    Capabilities,
    ComposeFiles,
    EnvBackup,
    EnvFileInfo,
    EnvPreview,
    EnvPreviewRequest,
    MappingRequest,
    OpenProjectRequest,
    Project,
    ProjectNames,
    RestoreBackupRequest,
    SaveTagsRequest,
    ServicesChangedEvent,
    ServiceStatusInfo,
    ServicesView,
    TagCheck,
    TagList,
)
from app.services import audit, compose_service, crane_service, env_service, registry_service

router = APIRouter()
C, P = "/connections/{cid}", "/connections/{cid}/projects/{pid}"


async def _project(pid: str, conn: Conn) -> Project:
    """Unlike deps.ProjectDep this lists the projects again if needed, for example after reconnecting."""
    return await compose_service.get_project(conn, pid)


ProjectDep = Annotated[Project, Depends(_project)]
Repo = Annotated[str, Query(pattern=REPO_PATTERN, max_length=255)]
EnvVar = Annotated[str, Path(pattern=ENV_VAR_PATTERN, max_length=255)]


@router.post(C + "/crane")
async def install_crane(conn: Conn) -> Capabilities:
    return await crane_service.install(conn)


@router.get(C + "/projects")
async def list_projects(conn: Conn) -> list[Project]:
    return await compose_service.list_projects(conn)


@router.post(C + "/projects")
async def open_project(conn: Conn, request: OpenProjectRequest) -> Project:
    return await compose_service.open_project(
        conn, request.path, request.env_path, request.compose_file, request.project_name, plain=request.no_project_name)


@router.get(C + "/compose-files")
async def compose_files(conn: Conn, path: Annotated[str, Query(pattern=r"^/[^\x00\n\r]*$", max_length=1024)]) -> ComposeFiles:
    return ComposeFiles(files=await compose_service.compose_files(conn, path))


@router.get(C + "/project-names")
async def project_names(conn: Conn, path: Annotated[str, Query(pattern=r"^/[^\x00\n\r]*$", max_length=1024)],
                        env_path: Annotated[str | None, Query(pattern=ENV_PATH_PATTERN, max_length=1024)] = None,
                        compose_file: Annotated[str | None, Query(pattern=ENV_PATH_PATTERN, max_length=2048)] = None,
                        ) -> ProjectNames:
    return await compose_service.project_names(conn, path, env_path, compose_file)


@router.get(P + "/services")
async def services(conn: Conn, project: ProjectDep) -> ServicesView:
    return await compose_service.services_view(conn, project)


@router.get(P + "/status")
async def status(conn: Conn, project: ProjectDep, refresh: bool = False) -> list[ServiceStatusInfo]:
    state = await compose_service.load_state(conn, project)
    return await registry_service.statuses(conn, state, refresh=refresh)


@router.get(P + "/tags")
async def tags(conn: Conn, project: ProjectDep, repo: Repo, refresh: bool = False) -> TagList:
    return await registry_service.list_tags(conn, repo, refresh=refresh)


@router.get(P + "/tags/check")
async def check_tag(conn: Conn, project: ProjectDep, repo: Repo,
                    tag: Annotated[str, Query(pattern=TAG_PATTERN)]) -> TagCheck:
    return await registry_service.check_tag(conn, repo, tag)


@router.post(P + "/env/preview")
async def preview(conn: Conn, project: ProjectDep, request: EnvPreviewRequest) -> EnvPreview:
    return await env_service.preview(conn, project, request.changes)


@router.post(P + "/env")
async def save_tags(conn: Conn, project: ProjectDep, request: SaveTagsRequest) -> EnvFileInfo:
    return await env_service.save(conn, project, request)


@router.get(P + "/env/backups")
async def backups(conn: Conn, project: ProjectDep) -> list[EnvBackup]:
    return await env_service.backups(conn, project)


@router.post(P + "/env/restore")
async def restore(conn: Conn, project: ProjectDep, request: RestoreBackupRequest) -> EnvFileInfo:
    return await env_service.restore(conn, project, request)


@router.put(P + "/mapping/{env_var}", status_code=204)
async def set_mapping(conn: Conn, project: ProjectDep, env_var: EnvVar, request: MappingRequest) -> None:
    async with Db() as db, db.begin():
        await db.execute(
            insert(MappingOverride)
            .values(host_key=conn.host_key, working_dir=project.working_dir, env_var=env_var, **request.model_dump())
            .on_conflict_do_update(index_elements=["host_key", "working_dir", "env_var"], set_=request.model_dump(exclude_unset=True)))
    await _mapping_changed(conn, project, env_var, "mapping.set", repo=request.repo)


@router.delete(P + "/mapping/{env_var}", status_code=204)
async def delete_mapping(conn: Conn, project: ProjectDep, env_var: EnvVar) -> None:
    async with Db() as db, db.begin():
        await db.execute(delete(MappingOverride).where(
            MappingOverride.host_key == conn.host_key, MappingOverride.working_dir == project.working_dir,
            MappingOverride.env_var == env_var))
    await _mapping_changed(conn, project, env_var, "mapping.deleted")


async def _mapping_changed(conn: Conn, project: Project, env_var: str, action: str, **detail) -> None:
    await audit.record(conn, action, f"{project.name}/{env_var}", **detail)
    hub.to_host(conn.host_key, lambda cid: ServicesChangedEvent(connection_id=cid, project_id=project.id))
