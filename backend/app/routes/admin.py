"""Admin panel. Everything except signing in needs the admin cookie."""

from collections.abc import AsyncIterator, Callable
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Path, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import StreamingResponse
from pydantic import ValidationError

from app.config import settings
from app.errors import AppError
from app.routes.deps import Conn
from app.schemas import (
    AdminDeploymentPage,
    AdminInstance,
    AdminInstanceRequest,
    AdminLoginRequest,
    AdminMapping,
    AdminMappingRequest,
    AdminPasswordRequest,
    AdminSession,
    AdminUser,
    AdminUserCreateRequest,
    AdminUserPasswordRequest,
    AdminUserUpdateRequest,
    AuditPage,
    Connection,
    DeployLog,
    ErrorCode,
    FoundProject,
    HostKeyAnswer,
    RuntimeSettings,
    SshSessionPage,
    UsageReport,
)
from app.services import admin_data, deploy_service
from app.services.admin_auth import COOKIE, COOKIE_PATH, Admin, admins
from app.services.admin_data import AuditFilters, DeploymentFilters, Filters, SessionFilters


def _source_ip(request: Request) -> str | None:
    return request.client.host if request.client else None


async def _signed_in(request: Request, response: Response) -> Admin:
    response.headers["Cache-Control"] = "no-store"
    return await admins.get(request.cookies.get(COOKIE), _source_ip(request))


def _from_query[F: Filters](model: type[F]) -> Callable[[Request], F]:
    def read(request: Request) -> F:
        try:
            return model.model_validate(dict(request.query_params))
        except ValidationError as exc:
            raise RequestValidationError([e | {"loc": ("query", *e["loc"])} for e in exc.errors()]) from None

    return read


SessionQuery = Annotated[SessionFilters, Depends(_from_query(SessionFilters))]
AuditQuery = Annotated[AuditFilters, Depends(_from_query(AuditFilters))]
DeploymentQuery = Annotated[DeploymentFilters, Depends(_from_query(DeploymentFilters))]
SignedIn = Annotated[Admin, Depends(_signed_in)]
Limit = Annotated[int, Query(ge=1, le=200)]
Offset = Annotated[int, Query(ge=0, le=10_000_000)]
Port = Annotated[int, Path(ge=1, le=65535)]
MappingId = Annotated[int, Path(ge=1, le=2**31 - 1)]

login_router = APIRouter(prefix="/admin")
panel = APIRouter(prefix="/admin", dependencies=[Depends(_signed_in)])


# --- signing in ---


@login_router.post("/login")
async def login(body: AdminLoginRequest, request: Request, response: Response) -> AdminSession:
    source_ip = _source_ip(request)
    try:
        token, admin = await admins.login(body.username, body.password.get_secret_value(), source_ip)
    except AppError as exc:
        if exc.info.code is ErrorCode.admin_login_failed:  # further tries while paused are not recorded
            # Not the name as typed: people sometimes type the password there.
            await admin_data.record_login_failure(source_ip, paused=not admins.limiter.left(source_ip or "unknown"))
        raise
    response.set_cookie(COOKIE, token, path=COOKIE_PATH, max_age=settings.admin_session_seconds, httponly=True,
                        samesite="strict", secure=settings.cookie_secure)
    response.headers["Cache-Control"] = "no-store"
    await admin_data.record(admin, "admin.login")
    return admin.to_schema()


@panel.post("/logout", status_code=204)
async def logout(request: Request, response: Response, admin: SignedIn) -> None:
    admins.logout(request.cookies[COOKIE])
    response.delete_cookie(COOKIE, path=COOKIE_PATH, httponly=True, samesite="strict", secure=settings.cookie_secure)
    await admin_data.record(admin, "admin.logout")


@panel.get("/session")
async def get_session(admin: SignedIn) -> AdminSession:
    return admin.to_schema()


@panel.post("/password", status_code=204)
async def change_password(body: AdminPasswordRequest, request: Request, admin: SignedIn) -> None:
    try:
        await admins.change_password(request.cookies[COOKIE], admin, body)
    except AppError as exc:
        if exc.info.code is ErrorCode.admin_login_failed:
            await admin_data.record(admin, "admin.password.changed", result="failed")
        raise
    await admin_data.record(admin, "admin.password.changed")


# --- history ---


@panel.get("/usage")
async def usage(days: Annotated[int, Query(ge=1, le=365)] = 30) -> UsageReport:
    return await admin_data.usage(days)


@panel.get("/sessions")
async def list_sessions(filters: SessionQuery, limit: Limit = 50, offset: Offset = 0) -> SshSessionPage:
    return await admin_data.session_page(filters, limit, offset)


@panel.post("/sessions/{session_id}/close", status_code=204)
async def close_session(session_id: UUID, admin: SignedIn) -> None:
    await admin_data.close_session(admin, session_id)


@panel.get("/audit")
async def list_audit(filters: AuditQuery, limit: Limit = 50, offset: Offset = 0) -> AuditPage:
    return await admin_data.audit_page(filters, limit, offset)


@panel.get("/deployments")
async def list_deployments(filters: DeploymentQuery, limit: Limit = 50, offset: Offset = 0) -> AdminDeploymentPage:
    return await admin_data.deployment_page(filters, limit, offset)


@panel.get("/deployments/{deployment_id}/log")
async def deployment_log(deployment_id: UUID, offset: Offset = 0) -> DeployLog:
    return await deploy_service.read_log(None, deployment_id, offset)


async def _download(admin: Admin, name: str, rows: AsyncIterator[bytes], filters: Filters) -> Response:
    used = filters.model_dump(mode="json", exclude_none=True, by_alias=True)
    await admin_data.record(admin, "admin.exported", name, filters=used)
    return StreamingResponse(rows, media_type="text/csv; charset=utf-8", headers={
        "Content-Disposition": f'attachment; filename="{name}.csv"', "Cache-Control": "no-store",
        "X-Content-Type-Options": "nosniff"})


@panel.get("/export/sessions.csv")
async def export_sessions(admin: SignedIn, filters: SessionQuery) -> Response:
    return await _download(admin, "sessions", await admin_data.sessions_csv(filters), filters)


@panel.get("/export/audit.csv")
async def export_audit(admin: SignedIn, filters: AuditQuery) -> Response:
    return await _download(admin, "audit", await admin_data.audit_csv(filters), filters)


@panel.get("/export/deployments.csv")
async def export_deployments(admin: SignedIn, filters: DeploymentQuery) -> Response:
    return await _download(admin, "deployments", await admin_data.deployments_csv(filters), filters)


# --- servers ---


@panel.get("/instances")
async def list_instances() -> list[AdminInstance]:
    return await admin_data.instances()


@panel.put("/instances/{host}/{port}")
async def save_instance(host: str, port: Port, body: AdminInstanceRequest, admin: SignedIn) -> AdminInstance:
    return await admin_data.save_instance(admin, host, port, body)


@panel.delete("/instances/{host}/{port}", status_code=204)
async def delete_instance(host: str, port: Port, admin: SignedIn) -> None:
    await admin_data.delete_instance(admin, host, port)


@panel.delete("/instances/{host}/{port}/host-key", status_code=204)
async def forget_host_key(host: str, port: Port, admin: SignedIn) -> None:
    await admin_data.forget_host_key(admin, host, port)


@panel.post("/connections/{cid}/host-key")
async def answer_changed_host_key(body: HostKeyAnswer, conn: Conn, admin: SignedIn) -> Connection:
    """The same question as `POST C/host-key`, for the admin's own connection. Here a changed key can be accepted."""
    conn.answer_host_key(body, admin.username)
    return conn.to_schema()


# --- mappings ---


@panel.get("/mappings")
async def list_mappings() -> list[AdminMapping]:
    return await admin_data.mappings()


@panel.get("/mappings/found")
async def found_mappings() -> list[FoundProject]:
    return await admin_data.found_mappings()


@panel.post("/mappings")
async def add_mapping(body: AdminMappingRequest, admin: SignedIn) -> AdminMapping:
    return await admin_data.save_mapping(admin, body)


@panel.put("/mappings/{mapping_id}")
async def save_mapping(mapping_id: MappingId, body: AdminMappingRequest, admin: SignedIn) -> AdminMapping:
    return await admin_data.save_mapping(admin, body, mapping_id)


@panel.delete("/mappings/{mapping_id}", status_code=204)
async def delete_mapping(mapping_id: MappingId, admin: SignedIn) -> None:
    await admin_data.delete_mapping(admin, mapping_id)


# --- settings ---


@panel.get("/settings")
async def get_settings() -> RuntimeSettings:
    return admin_data.current_settings()


@panel.put("/settings")
async def save_settings(body: RuntimeSettings, admin: SignedIn) -> RuntimeSettings:
    return await admin_data.save_settings(admin, body)


# --- users ---


@panel.get("/users")
async def list_users() -> list[AdminUser]:
    return await admin_data.list_users()


@panel.post("/users", status_code=201)
async def create_user(body: AdminUserCreateRequest, admin: SignedIn) -> AdminUser:
    return await admin_data.create_user(admin, body)


@panel.patch("/users/{user_id}")
async def update_user(user_id: str, body: AdminUserUpdateRequest, admin: SignedIn) -> AdminUser:
    return await admin_data.update_user(admin, user_id, body)


@panel.post("/users/{user_id}/password")
async def reset_user_password(user_id: str, body: AdminUserPasswordRequest, admin: SignedIn) -> AdminUser:
    return await admin_data.reset_user_password(admin, user_id, body)


@panel.delete("/users/{user_id}", status_code=204)
async def delete_user(user_id: str, admin: SignedIn) -> None:
    await admin_data.delete_user(admin, user_id)


router = APIRouter()
router.include_router(login_router)
router.include_router(panel)
