"""What the admin panel shows and edits: access history, usage, servers, mappings, settings."""

import csv
import io
import ipaddress
import json
import posixpath
import re
from collections.abc import AsyncIterator, Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any
from uuid import UUID

from pydantic import BaseModel, Field, field_validator, model_validator
from sqlalchemy import (
    ARRAY,
    ColumnElement,
    Select,
    Text,
    delete,
    extract,
    func,
    literal_column,
    or_,
    select,
    update,
)
from sqlalchemy.dialects.postgresql import aggregate_order_by, insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import defer

from app.db import Db
from app.errors import AppError
from app.events import hub
from app.models import (
    AuditEvent,
    ComposeSnapshot,
    Deployment,
    HostKey,
    Instance,
    MappingOverride,
    SshSession,
    UserAccount,
)
from app.schemas import (
    AdminAuditEntry,
    AdminDeployment,
    AdminDeploymentPage,
    AdminInstance,
    AdminInstanceRequest,
    AdminMapping,
    AdminMappingRequest,
    AdminUser,
    AdminUserCreateRequest,
    AdminUserPasswordRequest,
    AdminUserUpdateRequest,
    AuditPage,
    CloseReason,
    DayUsage,
    DeployState,
    ErrorCode,
    FoundMapping,
    FoundProject,
    InstanceUsage,
    MappingSource,
    PersonUsage,
    RuntimeSettings,
    ServicesChangedEvent,
    SshSessionEntry,
    SshSessionPage,
    UsageReport,
)
from app.services import access_log, audit
from app.services.admin_auth import Admin, hash_password
from app.services.compose_service import file_overrides, override_for, rank_overrides
from app.services.deploy_service import to_schema as deployment_schema
from app.services.runtime import runtime
from app.services.user_auth import normalize_user_id
from app.services.user_auth import users as user_sessions
from app.ssh import hosts
from app.ssh.session_manager import DEAD, sessions

HOST = re.compile(r"[a-z0-9_]([a-z0-9_.-]{0,251}[a-z0-9_])?")
USERNAME = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.@\\-]*")  # as in ConnectRequest
DAY_ONLY = re.compile(r"\d{4}-\d{2}-\d{2}")


def invalid(message: str, hint: str | None = None) -> AppError:
    return AppError(ErrorCode.invalid_request, message, hint=hint)


@dataclass
class _Actor:
    """Stands in for the connection that audit.record normally describes."""

    nickname: str | None
    source_ip: str | None
    host_key: str | None = None
    username: str | None = None


async def record(admin: Admin, action: str, target: str | None = None, *, host_key: str | None = None,
                 result: str = "ok", **detail) -> None:
    await audit.record(_Actor(admin.username, admin.source_ip, host_key), action, target, result, **detail)  # type: ignore[arg-type]


async def record_login_failure(source_ip: str | None, *, paused: bool) -> None:
    await audit.record(_Actor(None, source_ip), "admin.login", result="failed", paused=paused)  # type: ignore[arg-type]


def _changes(old: dict[str, Any], new: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {key: {"old": old.get(key), "new": value} for key, value in new.items() if old.get(key) != value}


# --- filters ---


class Filters(BaseModel):
    host_key: str | None = Field(default=None, max_length=100)
    person: str | None = Field(default=None, max_length=100)
    since: datetime | None = Field(default=None, alias="from")
    until: datetime | None = Field(default=None, alias="to")  # exclusive; a plain date includes that day

    @model_validator(mode="before")
    @classmethod
    def _drop_empty(cls, values: Any) -> Any:
        """`?person=&reason=` means no filter."""
        return {k: v for k, v in values.items() if v not in ("", None)} if isinstance(values, dict) else values

    @field_validator("*", mode="before")
    @classmethod
    def _no_null_bytes(cls, value: Any) -> Any:
        if isinstance(value, str) and "\0" in value:
            raise ValueError("contains a null character")
        return value

    @field_validator("until", mode="before")
    @classmethod
    def _whole_day(cls, value: Any) -> Any:
        if isinstance(value, str) and DAY_ONLY.fullmatch(value) and value < "2200":
            return datetime.combine(date.fromisoformat(value) + timedelta(days=1), datetime.min.time(), UTC)
        return value

    @field_validator("since", "until")
    @classmethod
    def _in_utc(cls, value: datetime | None) -> datetime | None:
        if value and not 1970 < value.year < 2200:
            raise ValueError("is out of range")
        return value.replace(tzinfo=UTC) if value and value.tzinfo is None else value

    def _common(self, model: type, at: Any) -> list[ColumnElement[bool]]:
        conditions = []
        if self.host_key:
            conditions.append(model.host_key == self.host_key)
        if person := (self.person or "").strip():
            conditions.append(or_(model.nickname.icontains(person, autoescape=True),
                                  model.ssh_user.icontains(person, autoescape=True)))
        if self.since:
            conditions.append(at >= self.since)
        if self.until:
            conditions.append(at < self.until)
        return conditions


class SessionFilters(Filters):
    open: bool | None = None
    reason: CloseReason | None = None

    def conditions(self) -> list[ColumnElement[bool]]:
        conditions = self._common(SshSession, SshSession.opened_at)
        if self.open is not None:
            conditions.append(SshSession.closed_at.is_(None) if self.open else SshSession.closed_at.is_not(None))
        if self.reason:
            conditions.append(SshSession.close_reason == self.reason)
        return conditions


class AuditFilters(Filters):
    action: str | None = Field(default=None, max_length=100)  # "admin" also finds "admin.login"
    result: str | None = Field(default=None, max_length=20)

    def conditions(self) -> list[ColumnElement[bool]]:
        conditions = self._common(AuditEvent, AuditEvent.at)
        if self.action:
            conditions.append(or_(AuditEvent.action == self.action,
                                  AuditEvent.action.startswith(f"{self.action}.", autoescape=True)))
        if self.result:
            conditions.append(AuditEvent.result == self.result)
        return conditions


class DeploymentFilters(Filters):
    state: DeployState | None = None

    def conditions(self) -> list[ColumnElement[bool]]:
        conditions = self._common(Deployment, Deployment.started_at)
        if self.state:
            conditions.append(Deployment.state == self.state)
        return conditions


# --- history ---


class _Servers:
    """Labels of all known servers, read once per request."""

    def __init__(self, rows: Iterable[Instance]):
        self.rows = list(rows)
        self._by_name = {(row.host, str(row.port)): row for row in self.rows}
        self._by_key = {f"{row.ip}:{row.port}": row for row in self.rows if row.ip}

    @classmethod
    async def load(cls) -> "_Servers":
        async with Db() as db:
            # The last one wins where two names lead to one address: prefer one with a label, then the latest.
            return cls(await db.scalars(select(Instance).order_by(
                Instance.label.is_not(None), Instance.last_connected_at.nulls_first(), Instance.host)))

    def find(self, host_key: str, host: str | None = None) -> Instance | None:
        port = host_key.rpartition(":")[2]
        return self._by_name.get((host or "", port)) or self._by_key.get(host_key)

    def label(self, host_key: str, host: str | None = None) -> str | None:
        row = self.find(host_key, host)
        return row.label if row else None


def _session_query(filters: SessionFilters) -> Select:
    deployments = (
        select(func.count()).select_from(Deployment)
        .where(Deployment.host_key == SshSession.host_key, Deployment.ssh_user == SshSession.ssh_user,
               Deployment.nickname.is_not_distinct_from(SshSession.nickname),
               Deployment.started_at >= SshSession.opened_at,
               Deployment.started_at <= func.coalesce(SshSession.closed_at, func.now()))
        .correlate(SshSession).scalar_subquery())
    return (select(SshSession, deployments).where(*filters.conditions())
            .order_by(SshSession.opened_at.desc(), SshSession.id.desc()))


def _audit_query(filters: AuditFilters) -> Select:
    return select(AuditEvent).where(*filters.conditions()).order_by(AuditEvent.at.desc(), AuditEvent.id.desc())


def _deployment_query(filters: DeploymentFilters) -> Select:
    return (select(Deployment).options(defer(Deployment.log, raiseload=True)).where(*filters.conditions())
            .order_by(Deployment.started_at.desc(), Deployment.id.desc()))


def _session_entry(servers: _Servers, row: SshSession, deployments: int) -> SshSessionEntry:
    server = servers.find(row.host_key, row.host)
    return SshSessionEntry(
        id=row.id, host=row.host, host_key=row.host_key, label=server.label if server else None,
        environment=server.environment if server else "other",  # type: ignore[arg-type]
        nickname=row.nickname, ssh_user=row.ssh_user, source_ip=row.source_ip, user_agent=row.user_agent,
        opened_at=row.opened_at, connected_at=row.connected_at, last_activity_at=row.last_activity_at,
        closed_at=row.closed_at, close_reason=CloseReason(row.close_reason) if row.close_reason else None,
        error_code=row.error_code, terminals_opened=row.terminals_opened, deployments=deployments)


def _deployment_entry(servers: _Servers, row: Deployment) -> AdminDeployment:
    return AdminDeployment(**dict(deployment_schema(row)), host_key=row.host_key, label=servers.label(row.host_key))


async def _page(query: Select, model: type, filters: Any, limit: int, offset: int) -> tuple[list, int]:
    async with Db() as db:
        rows = list(await db.execute(query.limit(limit).offset(offset)))
        total = await db.scalar(select(func.count()).select_from(model).where(*filters.conditions()))
    return rows, total or 0


async def session_page(filters: SessionFilters, limit: int, offset: int) -> SshSessionPage:
    servers = await _Servers.load()
    rows, total = await _page(_session_query(filters), SshSession, filters, limit, offset)
    return SshSessionPage(items=[_session_entry(servers, *row) for row in rows], total=total)


async def audit_page(filters: AuditFilters, limit: int, offset: int) -> AuditPage:
    rows, total = await _page(_audit_query(filters), AuditEvent, filters, limit, offset)
    return AuditPage(items=[AdminAuditEntry.model_validate(row, from_attributes=True) for (row,) in rows], total=total)


async def deployment_page(filters: DeploymentFilters, limit: int, offset: int) -> AdminDeploymentPage:
    servers = await _Servers.load()
    rows, total = await _page(_deployment_query(filters), Deployment, filters, limit, offset)
    return AdminDeploymentPage(items=[_deployment_entry(servers, row) for (row,) in rows], total=total)


async def close_session(admin: Admin, session_id: UUID) -> None:
    async with Db() as db:
        row = await db.get(SshSession, session_id)
    if not row:
        raise AppError(ErrorCode.not_found, "This session is not in the history.")
    if row.closed_at:
        return
    conn = next((c for c in sessions.everywhere() if c.id == row.connection_id), None)
    if conn and conn.state not in DEAD:
        sessions.close(conn.id, CloseReason.admin)
    if conn:
        await access_log.save(conn)  # so that the list is right when the panel reloads it
    else:
        # Nothing is connected any more, only the row says so. Its last sign of life is the best known end.
        ended = func.coalesce(SshSession.last_activity_at, SshSession.connected_at, SshSession.opened_at)
        async with Db() as db, db.begin():
            await db.execute(update(SshSession).where(SshSession.id == row.id, SshSession.closed_at.is_(None))
                             .values(closed_at=ended, close_reason=CloseReason.app_stopped))
    await record(admin, "admin.session.closed", row.host, host_key=row.host_key, nickname=row.nickname,
                 ssh_user=row.ssh_user, session=str(row.id))


# --- CSV ---


def csv_cell(value: Any) -> str:
    """Text that a spreadsheet would run as a formula gets a leading apostrophe."""
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    if isinstance(value, (bool, int)):
        return str(value).lower()
    text = str(value).replace("\0", "")
    if text[:1] in ("\t", "\r", "\n") or text.lstrip()[:1] in tuple("=+-@\uff1d\uff0b\uff0d\uff20"):
        return f"'{text}"
    return text


async def _csv(columns: list[str], query: Select, cells: Callable[..., list]) -> AsyncIterator[bytes]:
    buffer = io.StringIO()
    writer = csv.writer(buffer)

    def take() -> bytes:
        text = buffer.getvalue()
        buffer.seek(0)
        buffer.truncate()
        return text.encode("utf-8", "replace")

    writer.writerow(columns)
    yield b"\xef\xbb\xbf" + take()  # Excel needs the mark to read UTF-8
    async with Db() as db:
        rows = await db.stream(query.execution_options(yield_per=500))
        async for part in rows.partitions():
            writer.writerows([csv_cell(cell) for cell in cells(*row)] for row in part)
            yield take()


def _seconds(start: datetime | None, end: datetime | None) -> int | None:
    return max(0, round((end - start).total_seconds())) if start and end else None


async def sessions_csv(filters: SessionFilters) -> AsyncIterator[bytes]:
    servers = await _Servers.load()

    def cells(row: SshSession, deployments: int) -> list:
        entry = _session_entry(servers, row, deployments)
        return [entry.opened_at, entry.connected_at, entry.last_activity_at, entry.closed_at,
                _seconds(entry.connected_at, entry.closed_at), entry.close_reason, entry.error_code, entry.nickname,
                entry.ssh_user, entry.source_ip, entry.label, entry.environment, entry.host, entry.host_key,
                entry.deployments, entry.terminals_opened, entry.user_agent, entry.id]

    return _csv(["opened_at", "connected_at", "last_activity_at", "closed_at", "connected_seconds", "close_reason",
                 "error_code", "name", "ssh_user", "source_ip", "server_label", "environment", "host", "address",
                 "deployments", "terminals_opened", "browser", "id"], _session_query(filters), cells)


async def audit_csv(filters: AuditFilters) -> AsyncIterator[bytes]:
    servers = await _Servers.load()

    def cells(row: AuditEvent) -> list:
        return [row.at, row.action, row.target, row.result, row.nickname, row.ssh_user, row.source_ip,
                servers.label(row.host_key) if row.host_key else None, row.host_key,
                json.dumps(row.detail, ensure_ascii=False) if row.detail else None, row.id]

    return _csv(["at", "action", "target", "result", "name", "ssh_user", "source_ip", "server_label", "address",
                 "detail", "id"], _audit_query(filters), cells)


async def deployments_csv(filters: DeploymentFilters) -> AsyncIterator[bytes]:
    servers = await _Servers.load()

    def cells(row: Deployment) -> list:
        entry = _deployment_entry(servers, row)
        changes = "; ".join(f"{c.env_var}: {c.from_tag or '(none)'} -> {c.to_tag}" for c in entry.changes)
        return [entry.started_at, entry.finished_at, _seconds(entry.started_at, entry.finished_at), entry.kind,
                entry.state, entry.step, entry.project, entry.working_dir, changes, ", ".join(entry.services),
                entry.recreate, entry.nickname, entry.ssh_user, entry.label, entry.host_key, entry.error,
                entry.rollback_of, entry.id]

    return _csv(["started_at", "finished_at", "duration_seconds", "kind", "state", "step", "project", "folder",
                 "tag_changes", "services", "recreate", "name", "ssh_user", "server_label", "address", "error",
                 "rollback_of", "id"], _deployment_query(filters), cells)


# --- usage ---


async def usage(days: int) -> UsageReport:
    """Covers sessions and deployments that started in the last `days` days, today (UTC) included.

    `sessions` are successful logins and `failed_logins` rejected ones, so they do not overlap.
    `open_now` and `last_accessed_at` do not depend on the period.
    """
    today = datetime.now(UTC).date()
    first = today - timedelta(days=days - 1)
    start = datetime.combine(first, datetime.min.time(), UTC)

    s, d = SshSession, Deployment
    recent = s.opened_at >= start
    connected, rejected = s.connected_at.is_not(None), s.close_reason == CloseReason.login_failed
    count = func.count()
    seconds = func.greatest(0, extract("epoch", func.coalesce(s.closed_at, func.now()) - s.connected_at))
    broken = count.filter(d.state == DeployState.failed)
    utc = literal_column("'UTC'")
    session_day = func.date(func.timezone(utc, s.opened_at))
    deploy_day = func.date(func.timezone(utc, d.started_at))

    async with Db() as db:
        session_days = {day: rest for day, *rest in await db.execute(
            select(session_day, count.filter(connected), count.filter(rejected)).where(recent).group_by(session_day))}
        deploy_days = {day: rest for day, *rest in await db.execute(
            select(deploy_day, count, broken).where(d.started_at >= start).group_by(deploy_day))}
        people = {(name, user): rest for name, user, *rest in await db.execute(
            select(s.nickname, s.ssh_user, count.filter(connected), count.filter(rejected),
                   func.coalesce(func.sum(seconds), 0), func.count(s.host_key.distinct()).filter(connected),
                   func.max(func.greatest(s.opened_at, s.connected_at, s.last_activity_at)))
            .where(recent).group_by(s.nickname, s.ssh_user))}
        deployers = {(name, user): rest for name, user, *rest in await db.execute(
            select(d.nickname, d.ssh_user, count, func.count(d.host_key.distinct()), func.max(d.started_at))
            .where(d.started_at >= start).group_by(d.nickname, d.ssh_user))}
        in_period = count.filter(recent)
        open_now = count.filter(s.closed_at.is_(None))
        accessed = {key: rest for key, *rest in await db.execute(
            select(s.host_key, func.array_agg(aggregate_order_by(s.host, s.opened_at.desc()), type_=ARRAY(Text))[1],
                   count.filter(recent, connected), count.filter(recent, rejected), open_now, func.max(s.connected_at))
            .group_by(s.host_key).having(or_(in_period > 0, open_now > 0)))}
        deployed = {key: rest for key, *rest in await db.execute(
            select(d.host_key, count, broken).where(d.started_at >= start).group_by(d.host_key))}
        reasons = {reason: number for reason, number in await db.execute(
            select(s.close_reason, count).where(recent).group_by(s.close_reason))}
    servers = await _Servers.load()

    day_rows = []
    for number in range(days):
        day = first + timedelta(days=number)
        opened, failed = session_days.get(day, (0, 0))
        deployments, failed_deployments = deploy_days.get(day, (0, 0))
        day_rows.append(DayUsage(day=day.isoformat(), sessions=opened, failed_logins=failed, deployments=deployments,
                                 failed_deployments=failed_deployments))

    people_rows = []
    for person in people.keys() | deployers.keys():
        opened, failed, connected_seconds, server_count, seen = people.get(person, (0, 0, 0, 0, None))
        deployments, deployed_on, last_deployed = deployers.get(person, (0, 0, None))
        people_rows.append(PersonUsage(
            nickname=person[0], ssh_user=person[1], sessions=opened, failed_logins=failed,
            connected_seconds=int(connected_seconds), deployments=deployments,
            servers=max(server_count, deployed_on), last_seen_at=max(filter(None, (seen, last_deployed)))))
    people_rows.sort(key=lambda p: (p.last_seen_at, p.ssh_user, p.nickname or ""), reverse=True)

    # Servers an admin has added are listed even if nobody used them.
    keys = accessed.keys() | deployed.keys()
    keys |= {key for row in servers.rows if row.registered and (key := f"{row.ip or row.host}:{row.port}") not in keys}
    instance_rows = []
    for key in keys:
        host, opened, failed, open_count, last = accessed.get(key, (None, 0, 0, 0, None))
        server = servers.find(key, host or key.rpartition(":")[0])
        deployments, failed_deployments = deployed.get(key, (0, 0))
        instance_rows.append(InstanceUsage(
            host=host or (server.host if server else key.rpartition(":")[0]), host_key=key,
            label=server.label if server else None,
            environment=server.environment if server else "other",  # type: ignore[arg-type]
            sessions=opened, failed_logins=failed, deployments=deployments, failed_deployments=failed_deployments,
            open_now=open_count, last_accessed_at=last or (server.last_connected_at if server else None)))
    instance_rows.sort(key=lambda i: (-i.sessions, -i.deployments, i.label or i.host, i.host_key))

    return UsageReport(days=day_rows, people=people_rows, instances=instance_rows,
                       closed_by={reason: reasons.get(reason, 0) for reason in CloseReason})


# --- servers ---


def normalise_host(host: str) -> str:
    """Written as session_manager writes it, so that connecting finds the entry."""
    host = host.strip().strip("[]").rstrip(".").lower()
    try:
        address = ipaddress.ip_address(host)
        if "%" not in host:
            return hosts.canonical(host)
        raise invalid(f"{address} has a zone index, which this app does not support.")
    except ValueError:
        if HOST.fullmatch(host):
            return host
    raise invalid("This is not a valid host name or IP address.", "Enter only the name or the IP, without the port.")


async def _look_up(host: str, port: int) -> str | None:
    """The address the server has now, None if the name is unknown. Raises host_not_allowed."""
    try:
        addresses = await hosts.lookup(host, port)
    except AppError:
        return None
    try:
        return hosts.choose(host, addresses, registered=True)
    except AppError as exc:
        raise AppError(exc.info.code, f"{host} leads to this app's own machine or to a link-local address.",
                       hint="The app does not connect there. Enter the address the server has in your network.",
                       ) from None


def _text(value: str | None) -> str | None:
    return (value or "").replace("\0", "").strip() or None


def _path(value: str) -> str:
    return re.sub("^/+", "/", posixpath.normpath(value))


async def instances(only: tuple[str, int] | None = None) -> list[AdminInstance]:
    port = func.split_part(SshSession.host_key, ":", -1)
    query = select(Instance).order_by(Instance.registered.desc(), func.coalesce(Instance.label, Instance.host),
                                      Instance.host, Instance.port)
    if only:
        query = query.where(Instance.host == only[0], Instance.port == only[1])
    async with Db() as db:
        rows = list(await db.scalars(query))
        prints = {(host, port): value for host, port, value in await db.execute(
            select(HostKey.host, HostKey.port, HostKey.fingerprint))}
        open_now = {(host, port): number for host, port, number in await db.execute(
            select(SshSession.host, port, func.count()).where(SshSession.closed_at.is_(None))
            .group_by(SshSession.host, literal_column("2")))}
    return [AdminInstance(
        host=row.host, port=row.port, ip=row.ip, label=row.label,
        environment=row.environment,  # type: ignore[arg-type]
        location=row.location, notes=row.notes, default_username=row.default_username, project_dir=row.project_dir,
        env_path=row.env_path, compose_file=row.compose_file, project_name=row.project_name, registered=row.registered, enabled=row.enabled, last_username=row.last_username,
        last_connected_at=row.last_connected_at, host_fingerprint=prints.get((row.ip, row.port)),
        open_now=open_now.get((row.host, str(row.port)), 0)) for row in rows]


async def save_instance(admin: Admin, host: str, port: int, request: AdminInstanceRequest) -> AdminInstance:
    host = normalise_host(host)
    values = {name: _text(value) if isinstance(value, str) else value for name, value in request.model_dump().items()}
    if values["default_username"] and not USERNAME.fullmatch(values["default_username"]):
        raise invalid("The default user name has characters that SSH user names cannot have.")
    if values["env_path"] and not values["project_dir"]:
        raise invalid("The .env path needs a project folder.", "Fill in the project folder too.")
    if values["compose_file"] and not values["project_dir"]:
        raise invalid("The compose file needs a project folder.", "Fill in the project folder too.")
    for name in ("project_dir", "env_path"):
        values[name] = values[name] and _path(values[name])
    if values["compose_file"]:
        values["compose_file"] = ",".join(_path(file.strip()) for file in values["compose_file"].split(",") if file.strip()) or None
    values |= {"registered": True}
    if ip := await _look_up(host, port):
        values["ip"] = ip
    async with Db() as db, db.begin():
        old = await db.get(Instance, (host, port), with_for_update=True)
        before = {name: getattr(old, name) for name in values} if old else {}
        row = (await db.scalars(insert(Instance).values(host=host, port=port, **values)
                                .on_conflict_do_update(index_elements=["host", "port"], set_=values)
                                .returning(Instance), execution_options={"populate_existing": True})).one()
    sessions.instance_changed(row)
    saved = (await instances((host, port)))[0]
    await record(admin, "admin.instance.saved" if old else "admin.instance.added", f"{host}:{port}",
                 host_key=saved.ip and f"{saved.ip}:{port}", changes=_changes(before, values))
    return saved


async def _get_instance(host: str, port: int) -> Instance:
    async with Db() as db:
        if row := await db.get(Instance, (normalise_host(host), port)):
            return row
    raise AppError(ErrorCode.not_found, "This server is not in the list.", hint="Reload the page.")


async def delete_instance(admin: Admin, host: str, port: int) -> None:
    row = await _get_instance(host, port)
    async with Db() as db, db.begin():
        await db.execute(delete(Instance).where(Instance.host == row.host, Instance.port == port))
    await record(admin, "admin.instance.deleted", f"{row.host}:{port}", host_key=row.ip and f"{row.ip}:{port}",
                 label=row.label)


async def forget_host_key(admin: Admin, host: str, port: int) -> None:
    row = await _get_instance(host, port)
    async with Db() as db, db.begin():
        ip = row.ip or await db.scalar(  # not stored for servers used before the app kept it
            select(func.regexp_replace(SshSession.host_key, ":[0-9]+$", ""))
            .where(SshSession.host == row.host, func.split_part(SshSession.host_key, ":", -1) == str(port))
            .order_by(SshSession.opened_at.desc()).limit(1)) or row.host
        old = await db.scalar(delete(HostKey).where(HostKey.host == ip, HostKey.port == port)
                              .returning(HostKey.fingerprint))
    if not old:
        raise AppError(ErrorCode.not_found, "No fingerprint is stored for this server.",
                       hint="The next login asks to confirm it.")
    await record(admin, "admin.host_key.deleted", f"{row.host}:{port}", host_key=f"{ip}:{port}", fingerprint=old)


# --- mappings ---


def _mapping_schema(row: MappingOverride) -> AdminMapping:
    return AdminMapping.model_validate(row, from_attributes=True)


async def mappings() -> list[AdminMapping]:
    async with Db() as db:
        rows = await db.scalars(select(MappingOverride).order_by(
            MappingOverride.host_key, MappingOverride.working_dir, MappingOverride.env_var))
        return [_mapping_schema(row) for row in rows]


async def found_mappings() -> list[FoundProject]:
    """What the compose files said when the projects were last opened, and which own mapping replaces it."""
    async with Db() as db:
        snapshots = list(await db.scalars(select(ComposeSnapshot).order_by(
            ComposeSnapshot.host_key, ComposeSnapshot.project, ComposeSnapshot.working_dir)))
        rows = list(await db.scalars(select(MappingOverride)))
    projects = []
    for snapshot in snapshots:
        overrides = (rank_overrides(rows, snapshot.host_key, snapshot.working_dir) + file_overrides(snapshot.project))
        services = []
        for item in snapshot.services:
            own = override_for(overrides, item["env_var"], item["name"])
            services.append(FoundMapping(**item, mapping=own.source if own else MappingSource.compose,
                                         mapping_id=own.id if own else None, own_repo=own.repo if own else None))
        projects.append(FoundProject(
            host_key=snapshot.host_key, working_dir=snapshot.working_dir, project=snapshot.project,
            config_files=snapshot.config_files, seen_at=snapshot.seen_at, services=services))
    return projects


def _mapping_values(request: AdminMappingRequest) -> dict[str, Any]:
    values = request.model_dump()
    values["display_name"] = _text(request.display_name)
    values["host_key"] = host_key = request.host_key.strip()
    if request.working_dir and not host_key:
        raise invalid("A mapping for one project also needs its server.", "Choose the server, or clear the folder.")
    if host_key:
        ip, _, port = host_key.rpartition(":")
        try:
            ipaddress.ip_address(ip)
            valid = port.isascii() and port.isdigit() and 0 < int(port) < 65536
        except ValueError:
            valid = False
        if not valid:
            raise invalid(f"{host_key} is not a server address like 10.0.0.5:22.",
                          "Choose a server from the list. It needs an IP address, so connect to it once first.")
    if request.working_dir:
        values["working_dir"] = _path(request.working_dir)
    return values


def _scope(values: dict[str, Any]) -> str:
    if not values["host_key"]:
        return "every server"
    return f"{values['host_key']} {values['working_dir'] or '(whole server)'}"


async def save_mapping(admin: Admin, request: AdminMappingRequest, mapping_id: int | None = None) -> AdminMapping:
    values = _mapping_values(request)
    before: dict[str, Any] = {}
    try:
        async with Db() as db, db.begin():
            if mapping_id is None:
                row = MappingOverride(**values)
                db.add(row)
            else:
                row = await db.get(MappingOverride, mapping_id, with_for_update=True)
                if not row:
                    raise _no_mapping()
                before = {name: getattr(row, name) for name in values}
                for name, value in values.items():
                    setattr(row, name, value)
            await db.flush()
            await db.refresh(row)
    except IntegrityError:
        raise invalid(f"{values['env_var']} already has a mapping for {_scope(values)}.",
                      "Edit the existing one instead.") from None
    await record(admin, "admin.mapping.saved" if before else "admin.mapping.added", values["env_var"],
                 host_key=values["host_key"] or None, scope=_scope(values), changes=_changes(before, values))
    _mapping_changed({values["host_key"], before.get("host_key", values["host_key"])})
    return _mapping_schema(row)


async def delete_mapping(admin: Admin, mapping_id: int) -> None:
    async with Db() as db, db.begin():
        row = await db.scalar(delete(MappingOverride).where(MappingOverride.id == mapping_id)
                              .returning(MappingOverride))
    if not row:
        raise _no_mapping()
    await record(admin, "admin.mapping.deleted", row.env_var, host_key=row.host_key or None,
                 scope=_scope({"host_key": row.host_key, "working_dir": row.working_dir}), repo=row.repo)
    _mapping_changed({row.host_key})


def _no_mapping() -> AppError:
    return AppError(ErrorCode.not_found, "This mapping no longer exists.", hint="Reload the page.")


def _mapping_changed(host_keys: set[str]) -> None:
    if "" in host_keys:  # applies to every server
        host_keys = {conn.host_key for conn in sessions.everywhere()}
    for host_key in host_keys:
        hub.to_host(host_key, lambda cid: ServicesChangedEvent(connection_id=cid))


# --- settings ---


def current_settings() -> RuntimeSettings:
    """What is in force, as whole numbers inside the limits of the form. Values from the
    environment are in seconds and may be outside them."""
    values = runtime.values.model_dump(warnings=False)
    for name, field in RuntimeSettings.model_fields.items():
        if field.annotation is int:
            low, high = (next(getattr(rule, key) for rule in field.metadata if hasattr(rule, key))
                         for key in ("ge", "le"))
            values[name] = min(high, max(low, round(values[name])))
    return RuntimeSettings(**values)


async def save_settings(admin: Admin, new: RuntimeSettings) -> RuntimeSettings:
    before = runtime.values.model_dump(warnings=False)
    await runtime.save(new)
    if changes := _changes(before, new.model_dump()):
        await record(admin, "admin.settings.saved", changes=changes)
    return new


# --- users ---


def _user_schema(row: UserAccount) -> AdminUser:
    return AdminUser(
        user_id=row.user_id,
        display_name=row.display_name,
        enabled=row.enabled,
        must_change_password=row.must_change_password,
        created_at=row.created_at,
        updated_at=row.updated_at,
        last_login_at=row.last_login_at,
        active_sessions=user_sessions.active_count(row.user_id),
    )


def _no_user() -> AppError:
    return AppError(ErrorCode.not_found, "This user no longer exists.", hint="Reload the list.")


async def list_users() -> list[AdminUser]:
    async with Db() as db:
        rows = await db.scalars(select(UserAccount).order_by(UserAccount.user_id))
        return [_user_schema(row) for row in rows]


async def create_user(admin: Admin, body: AdminUserCreateRequest) -> AdminUser:
    import asyncio

    user_id = normalize_user_id(body.user_id)
    display_name = (body.display_name or "").strip() or None
    password_hash = await asyncio.to_thread(hash_password, body.password.get_secret_value())
    row = UserAccount(
        user_id=user_id,
        display_name=display_name,
        password_hash=password_hash,
        must_change_password=body.must_change_password,
        enabled=True,
    )
    async with Db() as db, db.begin():
        db.add(row)
        try:
            await db.flush()
        except IntegrityError:
            error = AppError(ErrorCode.invalid_request, f"A user with ID {user_id} already exists.",
                             hint="Pick a different user ID.")
            error.status = 409
            raise error from None
        await db.refresh(row)
    await record(admin, "admin.user.created", user_id, must_change_password=body.must_change_password)
    return _user_schema(row)


async def update_user(admin: Admin, raw_user_id: str, body: AdminUserUpdateRequest) -> AdminUser:
    user_id = normalize_user_id(raw_user_id)
    async with Db() as db, db.begin():
        row = await db.get(UserAccount, user_id, with_for_update=True)
        if not row:
            raise _no_user()
        before = {
            "display_name": row.display_name,
            "enabled": row.enabled,
            "must_change_password": row.must_change_password,
        }
        if "display_name" in body.model_fields_set:
            row.display_name = (body.display_name or "").strip() or None
        if body.enabled is not None:
            row.enabled = body.enabled
        if body.must_change_password is not None:
            row.must_change_password = body.must_change_password
        await db.flush()
        await db.refresh(row)
    after = {
        "display_name": row.display_name,
        "enabled": row.enabled,
        "must_change_password": row.must_change_password,
    }
    if not row.enabled:
        user_sessions.revoke_user(user_id, close_connections=True)
    if changes := _changes(before, after):
        await record(admin, "admin.user.updated", user_id, changes=changes)
    return _user_schema(row)


async def reset_user_password(admin: Admin, raw_user_id: str, body: AdminUserPasswordRequest) -> AdminUser:
    import asyncio

    user_id = normalize_user_id(raw_user_id)
    password_hash = await asyncio.to_thread(hash_password, body.new_password.get_secret_value())
    async with Db() as db, db.begin():
        row = await db.get(UserAccount, user_id, with_for_update=True)
        if not row:
            raise _no_user()
        row.password_hash = password_hash
        row.must_change_password = body.must_change_password
        await db.flush()
        await db.refresh(row)
    revoked = user_sessions.revoke_user(user_id, close_connections=True)
    await record(admin, "admin.user.password_reset", user_id,
                 must_change_password=body.must_change_password, revoked=revoked)
    return _user_schema(row)


async def delete_user(admin: Admin, raw_user_id: str) -> None:
    user_id = normalize_user_id(raw_user_id)
    async with Db() as db, db.begin():
        row = await db.get(UserAccount, user_id, with_for_update=True)
        if not row:
            raise _no_user()
        await db.delete(row)
    revoked = user_sessions.revoke_user(user_id, close_connections=True)
    await record(admin, "admin.user.deleted", user_id, revoked=revoked)
