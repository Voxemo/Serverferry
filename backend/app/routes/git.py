"""git repositories."""

from typing import Annotated

from fastapi import APIRouter, Query, Response
from pydantic import TypeAdapter, ValidationError

from app.errors import AppError
from app.routes.deps import Conn
from app.routes.services import C
from app.schemas import (
    ErrorCode,
    FilePath,
    GitCommit,
    GitCommitDetail,
    GitCommitRequest,
    GitDetail,
    GitDiff,
    GitGoBackRequest,
    GitIncoming,
    GitOutgoing,
    GitPathRequest,
    GitPullRequest,
    GitPushRequest,
    GitRepo,
    GitRepos,
    GitResult,
    GitSwitchRequest,
    Sha,
)
from app.services import git_send, git_service, git_state

router = APIRouter()
Folder = Annotated[FilePath, Query()]
CommitSha = Annotated[Sha, Query()]
_path = TypeAdapter(FilePath)


@router.get(C + "/git/repos")
async def repos(conn: Conn, also: Annotated[list[str] | None, Query(max_length=20)] = None) -> GitRepos:
    try:
        folders = {folder: _path.validate_python(folder) for folder in also or []}
    except ValidationError:
        raise AppError(ErrorCode.invalid_request, "This is not the path of a folder.",
                       hint="It starts with / and has no . or .. in it.") from None
    return await git_state.list_repos(conn, folders)


@router.get(C + "/git/repo")
async def repo(conn: Conn, path: Folder) -> GitDetail:
    return await git_service.detail(conn, path)


@router.post(C + "/git/fetch")
async def fetch(body: GitPathRequest, conn: Conn) -> GitRepo:
    return await git_service.fetch(conn, body.path)


@router.get(C + "/git/incoming")
async def incoming(conn: Conn, path: Folder) -> GitIncoming:
    return await git_service.incoming(conn, path)


@router.post(C + "/git/pull")
async def pull(body: GitPullRequest, conn: Conn) -> GitResult:
    return await git_service.pull(conn, body)


@router.post(C + "/git/switch")
async def switch(body: GitSwitchRequest, conn: Conn) -> GitResult:
    return await git_service.switch(conn, body)


@router.post(C + "/git/go-back")
async def go_back(body: GitGoBackRequest, conn: Conn) -> GitResult:
    return await git_service.go_back(conn, body)


@router.post(C + "/git/commit")
async def commit(body: GitCommitRequest, conn: Conn) -> GitResult:
    return await git_send.commit(conn, body)


@router.get(C + "/git/outgoing")
async def outgoing(conn: Conn, path: Folder) -> GitOutgoing:
    return await git_send.outgoing(conn, path)


@router.post(C + "/git/push")
async def push(body: GitPushRequest, conn: Conn) -> GitResult:
    return await git_send.push(conn, body)


@router.get(C + "/git/history")
async def history(conn: Conn, path: Folder, skip: Annotated[int, Query(ge=0, le=1_000_000)] = 0) -> list[GitCommit]:
    return await git_service.history(conn, path, skip)


@router.get(C + "/git/commit")
async def commit_detail(conn: Conn, path: Folder, sha: CommitSha) -> GitCommitDetail:
    return await git_service.commit_detail(conn, path, sha)


@router.get(C + "/git/diff")
async def diff(conn: Conn, response: Response, path: Folder, file: Annotated[str, Query(min_length=1, max_length=4096)],
               sha: Annotated[Sha | None, Query()] = None,
               start: Annotated[Sha | None, Query(alias="from")] = None) -> GitDiff:
    response.headers["Cache-Control"] = "no-store"
    return await git_service.diff(conn, path, file, sha, start)
