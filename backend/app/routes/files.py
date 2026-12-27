"""The Files tab."""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Request, Response

from app.routes.deps import Conn
from app.routes.services import C
from app.schemas import (
    FILE_NAME_PATTERN,
    CheckFileRequest,
    FileCheck,
    FileContent,
    FileEntry,
    FileOwners,
    FilePath,
    FilePathsRequest,
    FilePermissionsRequest,
    FileResult,
    FileSearch,
    FileVersion,
    Folder,
    NewFolderRequest,
    RenameFileRequest,
    SavedFile,
    SaveFileRequest,
    TransferFilesRequest,
    TrashItem,
    TrashRequest,
)
from app.services import file_moves, file_service, file_transfers

router = APIRouter()
F = C + "/files"
Path = Annotated[FilePath, Query()]


def _no_store(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store"


router.dependencies.append(Depends(_no_store))


@router.get(F)
async def folder(conn: Conn, path: Path) -> Folder:
    return await file_service.list_folder(conn, path)


@router.get(F + "/search")
async def search(conn: Conn, path: Path,
                 name: Annotated[str, Query(pattern=FILE_NAME_PATTERN, max_length=255)]) -> FileSearch:
    return await file_service.search(conn, path, name)


@router.get(F + "/content")
async def content(conn: Conn, path: Path, part: Literal["start", "end"] = "start",
                  version: Annotated[str | None, Query(pattern=r"^\d{8}_\d{6}$")] = None) -> FileContent:
    return await file_service.read(conn, path, part, version)


@router.post(F + "/check")
async def check(conn: Conn, body: CheckFileRequest) -> FileCheck:
    return await file_service.check(conn, body)


@router.post(F + "/content")
async def save(conn: Conn, body: SaveFileRequest) -> SavedFile:
    return await file_service.save(conn, body)


@router.get(F + "/versions")
async def versions(conn: Conn, path: Path) -> list[FileVersion]:
    return await file_service.versions(conn, path)


@router.post(F + "/folder")
async def new_folder(conn: Conn, body: NewFolderRequest) -> FileEntry:
    return await file_service.new_folder(conn, body.path)


@router.post(F + "/rename")
async def rename(conn: Conn, body: RenameFileRequest) -> FileEntry:
    return await file_service.rename(conn, body.path, body.name)


@router.post(F + "/transfer")
async def transfer(conn: Conn, body: TransferFilesRequest) -> list[FileResult]:
    return await file_moves.transfer(conn, body)


@router.post(F + "/delete")
async def delete(conn: Conn, body: FilePathsRequest) -> list[FileResult]:
    return await file_moves.delete(conn, body.paths)


@router.get(F + "/trash")
async def trash(conn: Conn) -> list[TrashItem]:
    return await file_moves.list_trash(conn)


@router.post(F + "/trash/restore")
async def restore(conn: Conn, body: TrashRequest) -> list[FileResult]:
    return await file_moves.restore(conn, body.ids)


@router.post(F + "/trash/empty")
async def empty(conn: Conn, body: TrashRequest) -> list[FileResult]:
    return await file_moves.empty(conn, body.ids)


@router.get(F + "/owners")
async def owners(conn: Conn) -> FileOwners:
    return await file_service.owners(conn)


@router.post(F + "/permissions")
async def permissions(conn: Conn, body: FilePermissionsRequest) -> FileEntry:
    return await file_service.set_permissions(conn, body)


@router.post(F + "/upload")
async def upload(conn: Conn, request: Request, path: Path, overwrite: bool = False) -> FileEntry:
    return await file_transfers.upload(conn, request, path, overwrite)


@router.get(F + "/download")
async def download(conn: Conn, path: Path) -> Response:
    return await file_transfers.download(conn, path)
