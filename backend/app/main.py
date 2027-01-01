import asyncio
import ipaddress
import logging
from contextlib import asynccontextmanager
from urllib.parse import urlsplit

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.datastructures import Headers
from starlette.exceptions import HTTPException
from starlette.types import ASGIApp, Receive, Scope, Send

from app.config import settings
from app.db import engine
from app.errors import AppError, database_down, is_database_down
from app.routes import (
    admin,
    auth,
    connections,
    containers,
    database,
    deployments,
    files,
    git,
    services,
    units,
    ws,
)
from app.schemas import ErrorCode, ErrorResponse
from app.services import access_log
from app.services.db_sessions import db_sessions
from app.ssh.session_manager import sessions

log = logging.getLogger(__name__)

SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
DEFAULT_PORT = {"http": ":80", "https": ":443"}


def origin_allowed(origin: str | None, host: str | None) -> bool:
    """The page must come from the same host the request went to, or from allowed_origins."""
    if not origin or not host:
        return False
    parts = urlsplit(origin.lower())
    if parts.scheme not in DEFAULT_PORT or not parts.netloc:
        return False
    default = DEFAULT_PORT[parts.scheme]
    if parts.netloc.removesuffix(default) == host.lower().removesuffix(default):
        return True
    allowed = (entry.strip().lower().rstrip("/") for entry in settings.allowed_origins.split(","))
    return f"{parts.scheme}://{parts.netloc}" in allowed


def host_allowed(host: str | None) -> bool:
    """A hostile site can point its own name at this app (DNS rebinding); then Origin and Host agree. So a name
    must be ours. An address or localhost cannot be used for that."""
    try:
        name = (urlsplit(f"//{host or ''}").hostname or "").rstrip(".")
    except ValueError:
        return False
    ours = (entry.strip().lower().rstrip(".") for entry in settings.site_hosts.split(","))
    if name == "localhost" or (name and name in ours):
        return True
    try:
        ipaddress.ip_address(name)
        return True
    except ValueError:
        return False


class OriginCheck:
    """Stops other web pages from using this app through a visitor's browser."""

    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "lifespan" or scope["path"] == "/api/health":
            return await self.app(scope, receive, send)
        ours = host_allowed(Headers(scope=scope).get("host"))
        if ours and self._passes(scope):
            return await self.app(scope, receive, send)
        if scope["type"] == "websocket":
            # Accept first: browsers do not show the close code of a refused handshake.
            await receive()
            await send({"type": "websocket.accept"})
            return await send({"type": "websocket.close", "code": 4403, "reason": "origin" if ours else "host"})
        if not ours:
            error = AppError(ErrorCode.origin_rejected, "This app was opened under a name it does not know.",
                             hint="Open it by the name set as SITE_HOST in the server's .env file, or by its IP address. "
                                  "If the name is right, an administrator must set SITE_HOST to it.")
            return await error_response(error)(scope, receive, send)
        error = AppError(ErrorCode.origin_rejected, "This request did not come from the app's own page.",
                         hint="Open the app at its normal address. If it is behind a proxy, set ALLOWED_ORIGINS.")
        await error_response(error)(scope, receive, send)

    @staticmethod
    def _passes(scope: Scope) -> bool:
        headers = Headers(scope=scope)
        origin = headers.get("origin")
        if scope["type"] == "http" and scope["method"] in SAFE_METHODS:
            return True
        return origin_allowed(origin, headers.get("host"))


def error_response(error: AppError) -> JSONResponse:
    headers = {"Retry-After": str(error.info.retry_after)} if error.info.retry_after else None
    return JSONResponse(ErrorResponse(error=error.info).model_dump(mode="json"), error.status, headers)


@asynccontextmanager
async def lifespan(_: FastAPI):
    maintenance = asyncio.create_task(access_log.maintain(await access_log.start_up()))
    yield
    maintenance.cancel()
    await db_sessions.close_all()
    await sessions.close_all()
    await engine.dispose()


app = FastAPI(title="Serverferry", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(OriginCheck)

for module in (auth, connections, services, deployments, containers, database, units, files, git, admin):
    app.include_router(module.router, prefix="/api")
app.include_router(ws.router)


@app.exception_handler(AppError)
async def on_app_error(_: Request, error: AppError) -> JSONResponse:
    return error_response(error)


@app.exception_handler(RequestValidationError)
async def on_invalid(_: Request, exc: RequestValidationError) -> JSONResponse:
    # Only the field and the rule. pydantic's error also has the input, which may be a password.
    problems = [f"{'.'.join(str(part) for part in e['loc'][1:]) or 'request'}: {e['msg']}" for e in exc.errors()]
    error = AppError(ErrorCode.invalid_request, "Some values are not valid.", detail="\n".join(problems))
    error.status = 422
    return error_response(error)


@app.exception_handler(HTTPException)
async def on_http_error(_: Request, exc: HTTPException) -> JSONResponse:
    code = ErrorCode.not_found if exc.status_code == 404 else ErrorCode.invalid_request
    error = AppError(code, str(exc.detail))
    error.status = exc.status_code
    return error_response(error)


@app.exception_handler(Exception)
async def on_unexpected(request: Request, exc: Exception) -> JSONResponse:
    if is_database_down(exc):
        return error_response(database_down())
    log.error("%s %s failed", request.method, request.url.path, exc_info=exc)
    return error_response(AppError(ErrorCode.internal, "Something went wrong in this app.",
                                   hint="Try again. If it keeps happening, check the backend log."))
