from socket import gaierror

from asyncpg.exceptions import CannotConnectNowError, PostgresConnectionError
from sqlalchemy.exc import InterfaceError, OperationalError

from app.schemas import ErrorCode, ErrorInfo

STATUS = {
    ErrorCode.not_found: 404,
    ErrorCode.not_connected: 409,
    ErrorCode.deploy_locked: 409,
    ErrorCode.second_copy: 409,
    ErrorCode.env_changed: 409,
    ErrorCode.file_changed: 409,
    ErrorCode.file_exists: 409,
    ErrorCode.git_no_access: 502,
    ErrorCode.git_refused: 409,
    ErrorCode.host_not_allowed: 403,
    ErrorCode.origin_rejected: 403,
    ErrorCode.sudo_not_permitted: 403,
    ErrorCode.instance_disabled: 403,
    ErrorCode.admin_login_required: 401,
    ErrorCode.admin_login_failed: 401,
    ErrorCode.login_required: 401,
    ErrorCode.login_failed: 401,
    ErrorCode.password_change_required: 403,
    ErrorCode.user_disabled: 403,
    ErrorCode.login_paused: 429,
    ErrorCode.channel_limit: 429,
    ErrorCode.command_timeout: 504,
    ErrorCode.registry_unreachable: 502,
    ErrorCode.docker_unavailable: 502,
    ErrorCode.command_failed: 502,
    ErrorCode.database_unavailable: 503,
    ErrorCode.internal: 500,
    ErrorCode.db_connection_failed: 502,
    ErrorCode.db_read_only: 403,
    ErrorCode.db_query_failed: 400,
    ErrorCode.db_query_cancelled: 409,
    ErrorCode.db_conflict: 409,
    ErrorCode.db_tunnel_blocked: 403,
}


class AppError(Exception):
    """Raise anywhere; main.py turns it into an ErrorResponse. Never put secrets in it."""

    def __init__(self, code: ErrorCode, message: str, *, hint: str | None = None,
                 retry_after: int | None = None, detail: str | None = None):
        super().__init__(message)
        self.info = ErrorInfo(code=code, message=message, hint=hint, retry_after=retry_after, detail=detail)
        self.status = STATUS.get(code, 400)


def is_database_down(exc: BaseException) -> bool:
    """True for "cannot reach Postgres" as opposed to a bug in a query."""
    return isinstance(exc, (OperationalError, InterfaceError, PostgresConnectionError, CannotConnectNowError,
                            ConnectionError, TimeoutError, gaierror))


def database_down() -> AppError:
    return AppError(ErrorCode.database_unavailable, "The app cannot reach its database.",
                    hint="Open connections keep working. Try again in a moment.")
