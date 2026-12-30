"""Shared, durable state. Never store passwords, OTPs or .env contents here."""

from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import DateTime, Index, Integer, Text, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    type_annotation_map = {dict[str, Any]: JSONB, list[Any]: JSONB, str: Text, datetime: DateTime(timezone=True)}


class HostKey(Base):
    __tablename__ = "host_keys"
    host: Mapped[str] = mapped_column(primary_key=True)  # as resolved IP
    port: Mapped[int] = mapped_column(primary_key=True)
    public_key: Mapped[str]  # OpenSSH format
    fingerprint: Mapped[str]  # SHA256:...
    accepted_by: Mapped[str | None]
    accepted_at: Mapped[datetime] = mapped_column(server_default=func.now())


class Instance(Base):
    """A server someone connected to before. Offered for quick reconnect."""

    __tablename__ = "instances"
    host: Mapped[str] = mapped_column(primary_key=True)  # as typed by the user
    port: Mapped[int] = mapped_column(primary_key=True)
    label: Mapped[str | None]
    environment: Mapped[str] = mapped_column(default="other")  # production | staging | other
    last_username: Mapped[str | None]
    last_connected_at: Mapped[datetime | None]
    # Below: maintained in the admin panel.
    registered: Mapped[bool] = mapped_column(default=False, server_default="false")  # added by an admin
    enabled: Mapped[bool] = mapped_column(default=True, server_default="true")  # False = connecting is refused
    ip: Mapped[str | None]  # last resolved address; joins to host_key "ip:port"
    location: Mapped[str | None]  # "Mumbai, ap-south-1a"
    notes: Mapped[str | None]
    default_username: Mapped[str | None]
    project_dir: Mapped[str | None]  # where the app goes after `sudo su`; opened automatically
    env_path: Mapped[str | None]  # .env for project_dir if elsewhere; absolute, or relative to project_dir
    compose_file: Mapped[str | None]  # for project_dir; several with commas. None = docker-compose.yml or what runs
    project_name: Mapped[str | None]  # `docker compose -p` on this server


class MappingOverride(Base):
    """Which repo a variable belongs to. Most specific scope wins:
    this project > whole server (working_dir "") > every server (host_key "" too) > JSON file > detection."""

    __tablename__ = "mapping_overrides"
    __table_args__ = (UniqueConstraint("host_key", "working_dir", "env_var"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    host_key: Mapped[str]  # "ip:port"
    working_dir: Mapped[str]
    env_var: Mapped[str]
    repo: Mapped[str]
    service_name: Mapped[str | None]
    display_name: Mapped[str | None]
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())


class ComposeSnapshot(Base):
    """What the compose file of a project said when someone last opened it: which variable sets the tag of which
    image. The admin panel has no connection of its own to look it up. No tags and no .env values."""

    __tablename__ = "compose_snapshots"
    host_key: Mapped[str] = mapped_column(primary_key=True)  # "ip:port"
    working_dir: Mapped[str] = mapped_column(primary_key=True)
    project: Mapped[str] = mapped_column(primary_key=True)
    config_files: Mapped[list[Any]]
    services: Mapped[list[Any]]  # schemas.FoundService
    seen_at: Mapped[datetime] = mapped_column(server_default=func.now())


class SshSession(Base):
    """One row per connection attempt: who, from where, when, and how it ended."""

    __tablename__ = "ssh_sessions"
    __table_args__ = (Index("ix_ssh_sessions_opened", "opened_at"), Index("ix_ssh_sessions_host", "host_key"))
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    connection_id: Mapped[str]
    host: Mapped[str]
    host_key: Mapped[str]
    nickname: Mapped[str | None]
    ssh_user: Mapped[str]
    source_ip: Mapped[str | None]
    user_agent: Mapped[str | None]
    opened_at: Mapped[datetime] = mapped_column(server_default=func.now())  # attempt started
    connected_at: Mapped[datetime | None]  # NULL = login never succeeded
    last_activity_at: Mapped[datetime | None]
    closed_at: Mapped[datetime | None]
    close_reason: Mapped[str | None]  # schemas.CloseReason
    error_code: Mapped[str | None]  # schemas.ErrorCode when login failed
    terminals_opened: Mapped[int] = mapped_column(default=0, server_default="0")


class AdminAccount(Base):
    """Seeded once from ADMIN_USERNAME / ADMIN_PASSWORD, then changed in the admin panel."""

    __tablename__ = "admin_accounts"
    username: Mapped[str] = mapped_column(primary_key=True)
    password_hash: Mapped[str]  # scrypt$n$r$p$salt$hash
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())


class UserAccount(Base):
    """Created by an admin. Users can only log in and change their own password."""

    __tablename__ = "users"
    user_id: Mapped[str] = mapped_column(primary_key=True)
    display_name: Mapped[str | None]
    password_hash: Mapped[str]  # scrypt$n$r$p$salt$hash
    must_change_password: Mapped[bool] = mapped_column(default=True, server_default="true")
    enabled: Mapped[bool] = mapped_column(default=True, server_default="true")
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())
    last_login_at: Mapped[datetime | None]


class AppSetting(Base):
    """Overrides for the values in schemas.RuntimeSettings."""

    __tablename__ = "app_settings"
    key: Mapped[str] = mapped_column(primary_key=True)
    value: Mapped[Any] = mapped_column(JSONB)
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())


class Deployment(Base):
    __tablename__ = "deployments"
    __table_args__ = (Index("ix_deployments_host_started", "host_key", "started_at"),)
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    host_key: Mapped[str]
    project: Mapped[str]
    working_dir: Mapped[str]
    config_files: Mapped[list[Any] | None]  # which compose files it used; None in old rows
    kind: Mapped[str]  # schemas.DeployKind
    state: Mapped[str]  # schemas.DeployState
    step: Mapped[str | None]  # schemas.DeployStep
    changes: Mapped[list[Any]] = mapped_column(default=list)  # [{env_var, from_tag, to_tag}]
    services: Mapped[list[Any]] = mapped_column(default=list)
    recreate: Mapped[bool] = mapped_column(default=False)
    nickname: Mapped[str | None]
    ssh_user: Mapped[str]
    error: Mapped[str | None]
    log: Mapped[str | None]  # last 256 KB, written when finished
    rollback_of: Mapped[UUID | None]
    started_at: Mapped[datetime] = mapped_column(server_default=func.now())
    finished_at: Mapped[datetime | None]


class AuditEvent(Base):
    __tablename__ = "audit_events"
    __table_args__ = (Index("ix_audit_host_at", "host_key", "at"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    at: Mapped[datetime] = mapped_column(server_default=func.now())
    host_key: Mapped[str | None]
    nickname: Mapped[str | None]
    ssh_user: Mapped[str | None]
    source_ip: Mapped[str | None]
    action: Mapped[str]
    target: Mapped[str | None]
    result: Mapped[str]  # ok | failed | denied
    detail: Mapped[dict[str, Any]] = mapped_column(default=dict)
