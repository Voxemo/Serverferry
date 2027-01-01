"""Abstract connector interface for Serverferry's Database tab."""

from abc import ABC, abstractmethod
from collections.abc import AsyncIterator
from dataclasses import dataclass

from app.errors import AppError
from app.schemas import (
    DbActiveQuery,
    DbBrowseRequest,
    DbCapabilities,
    DbColumnInfo,
    DbEditsPreview,
    DbEditsRequest,
    DbEditsResult,
    DbErGraph,
    DbExplainResult,
    DbExportRequest,
    DbImportRequest,
    DbImportResult,
    DbObjectKind,
    DbQueryResult,
    DbRoutineDetail,
    DbSchemaObjects,
    DbSearchDataRequest,
    DbSearchDataResponse,
    DbTableActionRequest,
    DbTableActionResult,
    DbTableStructure,
    ErrorCode,
)
from app.ssh.root_runner import RootRunner


@dataclass(frozen=True)
class DbConnectTarget:
    host: str
    port: int
    username: str
    password: str
    database: str
    read_only: bool
    container_id: str | None = None
    via: str = "tunnel"


class DbConnector(ABC):
    """One active database session managed by db_sessions.py."""

    capabilities: DbCapabilities
    server_version: str | None = None

    @abstractmethod
    async def close(self) -> None: ...

    @abstractmethod
    async def set_read_only(self, read_only: bool) -> None: ...

    @abstractmethod
    async def list_objects(self) -> DbSchemaObjects: ...

    @abstractmethod
    async def describe_table(self, schema_name: str, table: str) -> DbTableStructure: ...

    @abstractmethod
    async def er_graph(self, schema_name: str) -> DbErGraph: ...

    @abstractmethod
    async def browse_rows(self, request: DbBrowseRequest) -> DbQueryResult: ...

    @abstractmethod
    async def preview_edits(self, request: DbEditsRequest) -> DbEditsPreview: ...

    @abstractmethod
    async def commit_edits(self, request: DbEditsRequest) -> DbEditsResult: ...

    @abstractmethod
    async def run_statement(self, sql: str, *, limit: int = 500, query_id: str | None = None) -> DbQueryResult: ...

    @abstractmethod
    async def cancel_query(self, query_id: str) -> bool: ...

    @abstractmethod
    async def count_matches(self, count_sql: str) -> int | None: ...

    @abstractmethod
    async def explain(self, sql: str, *, analyze: bool = False) -> DbExplainResult: ...

    @abstractmethod
    async def active_queries(self) -> list[DbActiveQuery]: ...

    @abstractmethod
    async def terminate_query(self, pid: str, *, terminate: bool = False) -> bool: ...

    @abstractmethod
    def stream_export(self, request: DbExportRequest) -> AsyncIterator[bytes]: ...

    @abstractmethod
    async def stream_dump_command(self, runner: RootRunner, schema_name: str | None = None) -> tuple[str, str]: ...

    @abstractmethod
    async def import_rows(self, request: DbImportRequest) -> DbImportResult: ...

    async def describe_routine(
        self,
        schema_name: str,
        name: str,
        kind: DbObjectKind,
        signature: str | None = None,
    ) -> DbRoutineDetail:
        raise AppError(
            ErrorCode.invalid_request,
            f"Routine/trigger inspection is not supported for {self.capabilities.engine}.",
        )

    async def list_schema_columns(self, schema_name: str) -> dict[str, list[DbColumnInfo]]:
        return {}

    async def table_action(self, request: DbTableActionRequest) -> DbTableActionResult:
        raise AppError(
            ErrorCode.invalid_request,
            f"Action {request.action} is not supported for {self.capabilities.engine}.",
        )

    async def search_data(self, request: DbSearchDataRequest) -> DbSearchDataResponse:
        raise AppError(
            ErrorCode.invalid_request,
            f"Data search is not supported for {self.capabilities.engine}.",
        )
