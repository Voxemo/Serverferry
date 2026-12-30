import re
from typing import Annotated

from fastapi import Depends, Request

from app.config import settings
from app.errors import AppError
from app.schemas import ErrorCode, Project
from app.services.user_auth import SignedInUser, users
from app.ssh.session_manager import InstanceConnection, sessions

SESSION_TOKEN = re.compile(r"[A-Za-z0-9_-]{43}")


def read_session(cookies: dict[str, str]) -> str | None:
    token = cookies.get(settings.session_cookie, "")
    return token if SESSION_TOKEN.fullmatch(token) else None


async def _auth_user(request: Request) -> SignedInUser:
    source_ip = request.client.host if request.client else None
    user = await users.get(read_session(request.cookies), source_ip)
    if request.method not in ("GET", "HEAD"):  # polling does not keep connections open
        sessions.touch(user.session_id)
    return user


AuthUser = Annotated[SignedInUser, Depends(_auth_user)]


def _session_id(user: AuthUser) -> str:
    return user.session_id


SessionId = Annotated[str, Depends(_session_id)]


def _connection(cid: str, session_id: SessionId) -> InstanceConnection:
    return sessions.get(session_id, cid)


Conn = Annotated[InstanceConnection, Depends(_connection)]


def _project(pid: str, conn: Conn) -> Project:
    if project := conn.projects.get(pid):
        return project
    raise AppError(ErrorCode.not_found, "This project is not open on this connection.",
                   hint="Go back to the project list and pick it again.")


ProjectDep = Annotated[Project, Depends(_project)]
