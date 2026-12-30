"""User sign-in, session lookup, password change and sign-out."""

from fastapi import APIRouter, Request, Response

from app.config import settings
from app.errors import AppError
from app.routes.deps import read_session
from app.schemas import ErrorCode, UserLoginRequest, UserPasswordRequest, UserSession, UserSessionStatus
from app.services import audit
from app.services.user_auth import SignedInUser, has_users, users

router = APIRouter(prefix="/auth")


def _source_ip(request: Request) -> str | None:
    return request.client.host if request.client else None


async def _record_user(user: SignedInUser | None, source_ip: str | None, action: str,
                       target: str | None = None, result: str = "ok", **detail) -> None:
    class _Actor:
        host_key = None
        username = None

        def __init__(self) -> None:
            self.nickname = user.label if user else None
            self.source_ip = source_ip

    await audit.record(_Actor(), action, target, result, **detail)  # type: ignore[arg-type]


@router.get("/session")
async def get_session(request: Request, response: Response) -> UserSessionStatus:
    response.headers["Cache-Control"] = "no-store"
    token = read_session(request.cookies)
    user: UserSession | None = None
    if token:
        try:
            signed_in = await users.get(token, _source_ip(request), allow_must_change=True)
            user = signed_in.to_schema()
        except AppError:
            response.delete_cookie(settings.session_cookie, httponly=True, samesite="strict",
                                   secure=settings.cookie_secure)
    return UserSessionStatus(user=user, has_users=await has_users())


@router.post("/login")
async def login(body: UserLoginRequest, request: Request, response: Response) -> UserSession:
    source_ip = _source_ip(request)
    try:
        token, signed_in = await users.login(body.user_id, body.password.get_secret_value(), source_ip)
    except AppError as exc:
        if exc.info.code in (ErrorCode.login_failed, ErrorCode.user_disabled):
            await _record_user(None, source_ip, "user.login", result="failed",
                               reason=exc.info.code.value)
        raise
    response.set_cookie(settings.session_cookie, token, max_age=settings.user_session_seconds,
                        httponly=True, samesite="strict", secure=settings.cookie_secure)
    response.headers["Cache-Control"] = "no-store"
    await _record_user(signed_in, source_ip, "user.login", signed_in.user_id)
    return signed_in.to_schema()


@router.post("/logout", status_code=204)
async def logout(request: Request, response: Response) -> None:
    token = read_session(request.cookies)
    removed = users.logout(token)
    response.delete_cookie(settings.session_cookie, httponly=True, samesite="strict",
                           secure=settings.cookie_secure)
    if removed:
        await _record_user(removed, _source_ip(request), "user.logout", removed.user_id)


@router.post("/password")
async def change_password(body: UserPasswordRequest, request: Request, response: Response) -> UserSession:
    response.headers["Cache-Control"] = "no-store"
    token = read_session(request.cookies)
    source_ip = _source_ip(request)
    current = await users.get(token, source_ip, allow_must_change=True)
    try:
        updated = await users.change_password(token or "", current, body)
    except AppError as exc:
        if exc.info.code is ErrorCode.login_failed:
            await _record_user(current, source_ip, "user.password.changed", current.user_id, result="failed")
        raise
    await _record_user(updated, source_ip, "user.password.changed", updated.user_id)
    return updated.to_schema()
