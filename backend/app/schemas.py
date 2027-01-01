"""API and WebSocket contract. frontend/lib/types.ts mirrors this file exactly."""

from datetime import datetime
from enum import StrEnum
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import AfterValidator, BaseModel, Field, SecretStr, model_validator

Environment = Literal["production", "staging", "other"]

# Docker's own tag grammar. Also guarantees a value that never needs quoting in .env.
TAG_PATTERN = r"^[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}$"
ENV_VAR_PATTERN = r"^[A-Za-z_][A-Za-z0-9_.-]*$"
REPO_PATTERN = r"^[a-z0-9]([a-zA-Z0-9._-]*)(:[0-9]{1,5})?(/[a-z0-9]+([._-]+[a-z0-9]+)*)*$"
SERVICE_PATTERN = r"^[a-zA-Z0-9][a-zA-Z0-9._-]*$"
PLAIN_TEXT_PATTERN = r"^[^\x00-\x1f\x7f]*$"  # Postgres refuses NUL, and one line is all these are
ENV_PATH_PATTERN = r"^[^\x00\n\r]+$"  # absolute, or relative to the project folder
PROJECT_NAME_PATTERN = r"^[a-z0-9][a-z0-9_-]*$"  # what `docker compose -p` accepts
CONTAINER_PATTERN = r"^[a-zA-Z0-9][a-zA-Z0-9_.-]*$"
OWNER_PATTERN = r"^[A-Za-z0-9_][A-Za-z0-9_.@\\ -]*\$?$"  # a user or group, by name or number; like "domain users"
UNIT_PATTERN = r"^[A-Za-z0-9_:][A-Za-z0-9_:.\\@-]{0,246}\.service$"  # no wildcards, which systemctl would expand
USER_ID_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9_.-]{1,39}$"


# --- errors ---------------------------------------------------------------


class ErrorCode(StrEnum):
    # login
    host_not_allowed = "host_not_allowed"
    host_unreachable = "host_unreachable"
    auth_failed = "auth_failed"  # wrong password, code or key
    key_invalid = "key_invalid"  # not a private key we can read; nothing was sent to the server
    key_passphrase = "key_passphrase"  # missing or wrong; nothing was sent to the server
    challenge_timeout = "challenge_timeout"  # nobody answered the OTP prompt in time
    host_key_rejected = "host_key_rejected"
    login_paused = "login_paused"  # circuit breaker, see retry_after
    sudo_wrong_password = "sudo_wrong_password"
    sudo_not_permitted = "sudo_not_permitted"
    sudo_unsupported = "sudo_unsupported"  # needs a TTY, or asked something unexpected
    # session
    not_found = "not_found"
    not_connected = "not_connected"  # connection expired or dropped, log in again
    channel_limit = "channel_limit"
    command_timeout = "command_timeout"
    command_failed = "command_failed"
    # docker / env
    docker_unavailable = "docker_unavailable"
    compose_invalid = "compose_invalid"
    env_changed = "env_changed"  # .env was edited since it was read, reload
    env_invalid = "env_invalid"
    # files and git
    file_changed = "file_changed"  # someone saved it since it was opened
    file_exists = "file_exists"
    file_refused = "file_refused"  # this app does not do that to this file
    file_check_failed = "file_check_failed"  # `detail` has what the program said. See ignore_check
    git_no_access = "git_no_access"  # the server may not read the remote repository
    git_refused = "git_refused"  # nothing was changed
    # registry
    tag_not_found = "tag_not_found"
    registry_login_required = "registry_login_required"
    registry_unreachable = "registry_unreachable"
    tag_listing_unavailable = "tag_listing_unavailable"  # no crane or skopeo
    # deploy
    deploy_locked = "deploy_locked"
    second_copy = "second_copy"  # the folder's containers run under another project name
    crane_install_failed = "crane_install_failed"
    # database client
    db_connection_failed = "db_connection_failed"
    db_read_only = "db_read_only"
    db_query_failed = "db_query_failed"
    db_query_cancelled = "db_query_cancelled"
    db_conflict = "db_conflict"
    db_tunnel_blocked = "db_tunnel_blocked"
    # generic
    invalid_request = "invalid_request"
    origin_rejected = "origin_rejected"
    database_unavailable = "database_unavailable"
    internal = "internal"
    # admin & user accounts
    admin_login_required = "admin_login_required"
    admin_login_failed = "admin_login_failed"
    login_required = "login_required"
    login_failed = "login_failed"
    password_change_required = "password_change_required"
    user_disabled = "user_disabled"
    instance_disabled = "instance_disabled"


class ErrorInfo(BaseModel):
    code: ErrorCode
    message: str  # what happened, plain language, safe to show
    hint: str | None = None  # what to do next
    retry_after: int | None = None  # seconds
    detail: str | None = None  # raw command output, shown collapsed


class ErrorResponse(BaseModel):
    error: ErrorInfo


# --- connections ----------------------------------------------------------


class ConnectRequest(BaseModel):
    host: str = Field(min_length=1, max_length=253)
    port: int = Field(default=22, ge=1, le=65535)
    username: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_][A-Za-z0-9_.@\\-]*$")
    password: SecretStr  # empty = the user answers every question of the server
    private_key: SecretStr | None = Field(default=None, max_length=30_000)  # then `password` is mostly for sudo
    key_passphrase: SecretStr | None = Field(default=None, max_length=1000)
    nickname: str | None = Field(default=None, max_length=40, pattern=PLAIN_TEXT_PATTERN)  # shown to teammates


class ConnectionState(StrEnum):
    connecting = "connecting"
    awaiting_host_key = "awaiting_host_key"  # see prompt
    awaiting_challenge = "awaiting_challenge"  # see prompt
    elevating = "elevating"  # becoming root
    checking_tools = "checking_tools"
    ready = "ready"
    failed = "failed"  # see error
    closed = "closed"


class CloseReason(StrEnum):
    user = "user"  # pressed Disconnect
    idle = "idle"  # nobody used the app for the idle timeout
    tab_closed = "tab_closed"  # last browser tab closed, grace period over
    connection_lost = "connection_lost"  # network or server
    admin = "admin"  # closed from the admin panel
    login_failed = "login_failed"
    login_cancelled = "login_cancelled"
    app_stopped = "app_stopped"  # clean shutdown, or found open after a restart


class HostKeyPrompt(BaseModel):
    kind: Literal["host_key"] = "host_key"
    id: str
    fingerprint: str
    key_type: str
    previous_fingerprint: str | None = None  # set = the key CHANGED, warn loudly


class ChallengeField(BaseModel):
    prompt: str  # text the server sent, e.g. "Verification code: "
    echo: bool  # False = mask the input


class ChallengePrompt(BaseModel):
    kind: Literal["challenge"] = "challenge"
    id: str
    stage: Literal["login", "sudo"] = "login"  # who asks: the server at login, or `sudo su`
    instructions: str | None = None
    fields: list[ChallengeField]
    expires_at: datetime


class Capabilities(BaseModel):
    docker_version: str | None = None
    compose_version: str | None = None
    buildx: bool = False
    crane: str | None = None  # version
    skopeo: bool = False
    arch: str | None = None  # amd64 | arm64 | raw uname -m
    os_name: str | None = None
    tag_listing: bool = False  # crane or skopeo present
    systemd: bool = False  # it runs the services of this server, so systemctl works


class Connection(BaseModel):
    id: str
    host: str
    port: int
    username: str
    nickname: str | None = None
    label: str | None = None
    environment: Environment = "other"
    state: ConnectionState
    prompt: HostKeyPrompt | ChallengePrompt | None = Field(default=None, discriminator="kind")
    error: ErrorInfo | None = None
    capabilities: Capabilities | None = None
    active_deployment: "Deployment | None" = None  # on this server, by anyone
    connected_at: datetime | None = None
    # Closes at this time unless someone uses the app. None while a deployment runs or when not ready.
    idle_closes_at: datetime | None = None
    close_reason: CloseReason | None = None  # set when state is closed
    location: str | None = None
    default_project_dir: str | None = None  # set by an admin: open this project first
    default_env_path: str | None = None  # goes with default_project_dir
    default_compose_file: str | None = None  # the same
    default_project_name: str | None = None  # set by an admin for this server, for folders without a name of their own


class ChallengeAnswer(BaseModel):
    prompt_id: str
    answers: list[SecretStr]


class HostKeyAnswer(BaseModel):
    prompt_id: str
    accept: bool


class LabelRequest(BaseModel):
    label: str | None = Field(default=None, max_length=60, pattern=PLAIN_TEXT_PATTERN)
    environment: Environment = "other"


class KnownInstance(BaseModel):
    host: str
    port: int
    label: str | None
    environment: Environment
    last_username: str | None
    last_connected_at: datetime | None
    registered: bool = False
    location: str | None = None
    default_username: str | None = None


# --- projects and services --------------------------------------------------


class NameSource(StrEnum):
    """Where a project name (`docker compose -p`) comes from, in the order in which they count."""

    typed = "typed"  # by the user who opened it
    containers = "containers"  # the folder's containers have it
    file = "file"  # `name:` in the compose file
    env = "env"  # COMPOSE_PROJECT_NAME in .env
    server_default = "server_default"  # an admin set it for this server
    app_default = "app_default"  # an admin set it for every server
    folder = "folder"  # what Compose does without a name
    previous = "previous"  # its containers had it, and are gone now


class Project(BaseModel):
    id: str  # opaque, stable for a given server + folder
    name: str
    name_source: NameSource
    working_dir: str
    config_files: list[str]
    env_path: str  # absolute; default <working_dir>/.env
    status: str | None = None  # "running(7)"
    is_default: bool = False  # the one an admin set for this server


class OpenProjectRequest(BaseModel):
    path: str = Field(pattern=r"^/[^\x00\n\r]*$", max_length=1024)  # folder with a compose file
    env_path: str | None = Field(default=None, pattern=ENV_PATH_PATTERN, max_length=1024)
    # Absolute or relative to the folder; several with commas, in the order of `-f`. None: docker-compose.yml or what runs.
    compose_file: str | None = Field(default=None, pattern=ENV_PATH_PATTERN, max_length=2048)
    # For `docker compose -p`. None: found automatically, see NameSource.
    project_name: str | None = Field(default=None, pattern=PROJECT_NAME_PATTERN, max_length=63)
    # The name Compose uses without -p: from the file, .env or the folder. Ignores containers and an admin's default.
    no_project_name: bool = False

    @model_validator(mode="after")
    def _one_choice(self) -> "OpenProjectRequest":
        if self.project_name and self.no_project_name:
            raise ValueError("Give a project name or none, not both.")
        return self


class ProjectName(BaseModel):
    name: str
    source: NameSource


class ProjectNames(BaseModel):
    """GET C/project-names: what each choice would lead to, before the folder is opened."""

    automatic: ProjectName
    without: ProjectName  # with no_project_name
    existing: list[str]  # names the folder's containers have now


class ComposeFiles(BaseModel):
    """The compose files in a folder. The first one is used unless another is chosen."""

    files: list[str]


class TagSource(StrEnum):
    env = "env"  # image: repo:${VAR}
    env_image = "env_image"  # image: ${VAR}, the variable holds repo:tag
    fixed = "fixed"  # literal tag in the compose file, cannot be changed here
    build = "build"  # built on the server


class MappingSource(StrEnum):
    """Who says which repo a variable belongs to."""

    compose = "compose"  # read from the image line, nothing else applies
    project = "project"  # own mapping for this folder on this server
    server = "server"  # own mapping for the whole server
    everywhere = "everywhere"  # own mapping for every server
    file = "file"  # service_mapping.json of this app


class ContainerSummary(BaseModel):
    id: str
    name: str
    state: str  # running | exited | restarting | paused | created | dead
    health: str | None = None  # healthy | unhealthy | starting
    status_text: str  # "Up 4 hours"
    running_tag: str | None = None


class Service(BaseModel):
    name: str  # compose service name
    display_name: str
    repo: str | None
    tag_source: TagSource
    env_var: str | None = None
    tag: str | None  # effective tag from .env / compose
    running_tag: str | None = None  # tag the container was created from
    shares_tag_with: list[str] = []  # other services driven by the same variable
    image_line: str | None = None  # as written in the compose file, variables not filled in
    found_repo: str | None = None  # the repo in that line; `repo` differs when an own mapping applies
    mapping: MappingSource = MappingSource.compose
    containers: list[ContainerSummary] = []


class EnvFileInfo(BaseModel):
    path: str
    sha256: str
    exists: bool = True
    warnings: list[str] = []


class UnmappedVar(BaseModel):
    env_var: str
    tag: str


class NameConflict(BaseModel):
    """The folder has, or had, containers under another name than the open project."""

    name: str  # the one to work with instead
    second_copy: bool  # they exist now: a deploy would start everything again next to them. Needs DeployRequest.second_copy
    message: str


class ServicesView(BaseModel):
    project: Project
    name_conflict: NameConflict | None = None
    env: EnvFileInfo
    services: list[Service]
    unmapped: list[UnmappedVar] = []  # tag-like variables no service uses


class ServiceStatus(StrEnum):
    up_to_date = "up_to_date"
    update_available = "update_available"
    restart_needed = "restart_needed"
    saved_not_deployed = "saved_not_deployed"
    not_pulled = "not_pulled"
    not_running = "not_running"  # no container, or it exited by itself
    stopped = "stopped"  # stopped on purpose; not an alarm
    finished = "finished"  # ended with exit code 0 and Docker does not restart it: a job, or stopped by hand
    tag_missing = "tag_missing"
    login_required = "login_required"
    registry_unreachable = "registry_unreachable"
    built_locally = "built_locally"
    unknown = "unknown"


class ServiceStatusInfo(BaseModel):
    service: str
    status: ServiceStatus
    remote_digest: str | None = None
    local_digest: str | None = None
    message: str | None = None  # extra explanation, e.g. registry error
    checked_at: datetime


class TagList(BaseModel):
    repo: str
    tags: list[str]  # newest version first
    total: int


class TagCheckResult(StrEnum):
    exists = "exists"
    not_found = "not_found"
    auth_required = "auth_required"
    unreachable = "unreachable"


class TagCheck(BaseModel):
    repo: str
    tag: str
    result: TagCheckResult
    digest: str | None = None
    message: str | None = None


class TagChange(BaseModel):
    env_var: str = Field(pattern=ENV_VAR_PATTERN)
    tag: str = Field(pattern=TAG_PATTERN)


class EnvPreviewRequest(BaseModel):
    changes: list[TagChange] = Field(min_length=1)


class DiffLine(BaseModel):
    env_var: str
    line: int
    before: str  # the full line; only ever lines being changed
    after: str
    services: list[str]


class EnvPreview(BaseModel):
    sha256: str
    lines: list[DiffLine]


class SaveTagsRequest(BaseModel):
    changes: list[TagChange] = Field(min_length=1)
    expected_sha256: str


class EnvBackup(BaseModel):
    name: str  # .env.bak.20261223_104500
    created_at: datetime
    changes: list[dict[str, str | None]] = []  # tag variables differing from now: {env_var, current, backup}


class RestoreBackupRequest(BaseModel):
    name: str = Field(pattern=r"^[^/\x00]+\.bak\.\d{8}_\d{6}$")
    expected_sha256: str


class MappingRequest(BaseModel):
    """Where to look up the tags of a variable's image. Docker still pulls what the compose file says."""

    repo: str = Field(pattern=REPO_PATTERN, max_length=255)
    service_name: str | None = Field(default=None, pattern=SERVICE_PATTERN)
    display_name: str | None = Field(default=None, max_length=80, pattern=PLAIN_TEXT_PATTERN)


# --- deployments --------------------------------------------------------------


class DeployKind(StrEnum):
    deploy = "deploy"  # `services` and/or `changes`; saves tags first
    deploy_all = "deploy_all"
    rollback = "rollback"
    compose_down = "compose_down"
    stop = "stop"  # docker compose stop <services>
    start = "start"
    restart = "restart"


class DeployState(StrEnum):
    running = "running"
    succeeded = "succeeded"
    failed = "failed"
    unknown = "unknown"  # contact lost; reconciled on the next connection


class DeployStep(StrEnum):
    save = "save"
    build = "build"
    pull = "pull"
    start = "start"
    health = "health"


class DeployRequest(BaseModel):
    kind: Literal["deploy", "deploy_all"]
    services: list[str] = []  # for "deploy": without a tag change = pull latest
    changes: list[TagChange] = []
    recreate: bool = False
    expected_sha256: str
    second_copy: bool = False  # the user knows about NameConflict.second_copy and wants it


class ServiceActionRequest(BaseModel):
    action: Literal["stop", "start", "restart"]
    services: list[str] = Field(min_length=1)


class DeployChange(BaseModel):
    env_var: str
    from_tag: str | None
    to_tag: str
    services: list[str] = []


class Deployment(BaseModel):
    id: UUID
    project: str
    working_dir: str
    kind: DeployKind
    state: DeployState
    step: DeployStep | None
    changes: list[DeployChange]
    services: list[str]
    recreate: bool = False
    nickname: str | None
    ssh_user: str
    error: str | None = None
    can_roll_back: bool = False
    can_cancel: bool = False  # running, and still building, pulling or starting
    rollback_of: UUID | None = None
    started_at: datetime
    finished_at: datetime | None = None


class DeployLog(BaseModel):
    text: str
    offset: int  # byte offset after this text


# --- containers and terminals ---------------------------------------------------


class DatabaseInfo(BaseModel):
    """Suggestions for the psql form, from POSTGRES_USER / POSTGRES_DB. Never the password."""

    engine: Literal["postgres"] = "postgres"
    username: str
    database: str


class Container(BaseModel):
    id: str
    name: str
    image: str
    state: str
    health: str | None = None
    status_text: str
    ports: str = ""
    project: str | None = None
    service: str | None = None
    database: "DatabaseInfo | None" = None  # set when this looks like a Postgres container


ContainerAction = Literal["start", "stop", "restart"]


# --- systemctl services ---------------------------------------------------------

UnitState = Literal[
    "running",
    "done",  # did its work and counts as active
    "starting",
    "stopping",
    "looping",  # ends and is started again, over and over
    "failed",
    "finished",  # a job that ran and ended well
    "waiting",  # not running; `triggered_by` starts it
    "stopped",
]
UnitAction = Literal["start", "stop", "restart", "reload", "enable", "disable"]


class Unit(BaseModel):
    """One systemd service, as systemd itself describes it."""

    name: str  # with .service
    description: str
    state: UnitState
    problem: str | None = None  # "exit code 3", for failed and looping
    restarts: int = 0  # by systemd itself, since someone last started it
    since_seconds: int | None = None  # in this state
    boot: Literal["on", "off", "fixed"]  # fixed: something else decides, so it cannot be switched
    masked: bool = False  # blocked by an administrator
    own: bool = False  # not part of the operating system
    # Would cut off the server or this app. "ssh" and "docker" may be started and restarted, "system" nothing.
    protected: Literal["ssh", "docker", "system"] | None = None
    can_start: bool = Field(default=True, exclude=True)  # these three: only to find out what is refused
    can_stop: bool = Field(default=True, exclude=True)
    can_reload: bool = Field(default=False, exclude=True)
    refused: dict[UnitAction, str] = {}  # what cannot be done now, and why
    also_stops: list[str] = []  # running services that stop or restart together with it
    triggered_by: list[str] = []  # active timers, sockets and paths that start it
    needs_daemon_reload: bool = False  # its file changed, but systemd still uses the old one


class UnitActionRequest(BaseModel):
    action: UnitAction
    names: list[Annotated[str, Field(pattern=UNIT_PATTERN)]] = Field(min_length=1, max_length=50)


class UnitActionResult(BaseModel):
    name: str
    ok: bool
    message: str  # what is true now, not what was asked for
    log_tail: str | None = None  # after a failed start
    unit: Unit | None = None


class UnitFile(BaseModel):
    name: str
    text: str  # with secrets replaced by dots
    hidden: int  # how many


# --- files ---------------------------------------------------------------------------------------

# Absolute and plain: no "..", because the server would follow links before it goes up.
FILE_PATTERN = r"^/[^\x00-\x1f\x7f]*$"
FILE_NAME_PATTERN = r"^[^\x00-\x1f\x7f/]+$"
FILE_TEXT_LIMIT = 1024 * 1024  # what can be opened and saved as text


def _plain_path(path: str) -> str:
    parts = [part for part in path.split("/") if part]
    if any(part in (".", "..") for part in parts):
        raise ValueError("must not contain . or ..")
    return "/" + "/".join(parts)


FilePath = Annotated[str, Field(pattern=FILE_PATTERN, max_length=4096), AfterValidator(_plain_path)]


def _plain_name(name: str) -> str:
    if name in (".", ".."):
        raise ValueError("is not a name")
    return name


FileName = Annotated[str, Field(pattern=FILE_NAME_PATTERN, max_length=255), AfterValidator(_plain_name)]


class FileEntry(BaseModel):
    """One file or folder. A link is described as itself, not as what it points to."""

    name: str
    path: str
    kind: Literal["file", "folder", "link", "other"]  # other: devices, pipes and sockets
    size: int | None = None  # bytes, for files
    permissions: str  # "-rw-r--r--"
    mode: str  # "0644"
    owner: str  # the number if it has no name
    group: str
    modified_at: datetime
    target: str | None = None  # of a link, as written in it
    target_kind: Literal["file", "folder", "other", "missing"] | None = None
    locked: str | None = None  # why it cannot be renamed, moved or deleted here
    project: str | None = None  # name of the Docker project that lives in this folder
    usable: bool = True  # False: its name has characters this app cannot send back, so it can only be seen


class Folder(BaseModel):
    path: str  # without links
    entries: list[FileEntry]  # folders first, then by name
    truncated: bool = False  # it has more than the app shows
    read_only: str | None = None  # why nothing can be created or changed in here
    owner: str
    group: str
    free_bytes: int | None = None  # on its disk


class FileSearch(BaseModel):
    matches: list[FileEntry]
    truncated: bool  # more than the app shows, or it took too long
    seconds: float


class FileCheck(BaseModel):
    """What the program that uses this file says about it."""

    tool: Literal["nginx", "sshd", "compose", "sudoers", "docker", "json"] | None  # None: nothing here can check it
    ok: bool
    output: str = ""  # what it printed


class FileContent(BaseModel):
    """Everyone who logs in may see it in full, also `.env`. Never logged, stored or put into an exception."""

    entry: FileEntry  # of the file itself, if `path` was a link
    version: str | None = None  # set when this is an older version, see FileVersion.id
    text: str | None = None  # None: not text, it can only be downloaded
    part: Literal["all", "start", "end"] = "all"  # a large file is only shown in part
    sha256: str | None = None  # of the whole file, to save it again. None if it is too large
    editable: bool = False
    reason: str | None = None  # why it is not
    eol: Literal["lf", "crlf"] = "lf"  # `text` always has \n
    check: Literal["nginx", "sshd", "compose", "sudoers", "docker", "json"] | None = None  # what will check it
    project: str | None = None  # id of the open Docker project that uses it as its compose file or .env


class CheckFileRequest(BaseModel):
    path: FilePath
    text: str = Field(max_length=FILE_TEXT_LIMIT, repr=False)
    eol: Literal["lf", "crlf"] = "lf"


class SaveFileRequest(CheckFileRequest):
    expected_sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")  # None: a new file
    ignore_check: bool = False  # save although the program that uses it says it is wrong. Never possible for sudoers


class SavedFile(BaseModel):
    content: FileContent  # as it is on the server now
    backup: bool  # the version before was kept
    check: FileCheck
    next_step: str | None = None  # "nginx uses it after a reload."


class FileVersion(BaseModel):
    """What a file contained before someone saved it here."""

    id: str = Field(pattern=r"^\d{8}_\d{6}$")
    saved_at: datetime  # when it was replaced
    size: int


class NewFolderRequest(BaseModel):
    path: FilePath


class RenameFileRequest(BaseModel):
    path: FilePath
    name: FileName


class TransferFilesRequest(BaseModel):
    action: Literal["copy", "move"]
    paths: list[FilePath] = Field(min_length=1, max_length=200)
    folder: FilePath


class FilePathsRequest(BaseModel):
    paths: list[FilePath] = Field(min_length=1, max_length=200)


class FileResult(BaseModel):
    """What happened to one of them. The others are independent of it."""

    path: str  # as asked
    ok: bool
    message: str  # what is true now
    entry: FileEntry | None = None  # where it is now
    trash_id: str | None = None  # after deleting, to undo it


class TrashItem(BaseModel):
    id: str
    path: str  # where it was
    kind: Literal["file", "folder", "link", "other"]
    size: int | None  # in bytes, with everything inside
    deleted_at: datetime
    deleted_by: str


class TrashRequest(BaseModel):
    ids: list[Annotated[str, Field(pattern=r"^[0-9a-f]{8}-\d{8}_\d{6}-[0-9a-zA-Z]{6}$")]] = Field(min_length=1, max_length=200)


class FileOwners(BaseModel):
    users: list[str]
    groups: list[str]


class FilePermissionsRequest(BaseModel):
    path: FilePath
    mode: str = Field(pattern=r"^[0-7]{4}$")
    owner: str = Field(pattern=OWNER_PATTERN, max_length=100)
    group: str = Field(pattern=OWNER_PATTERN, max_length=100)


# --- git -----------------------------------------------------------------------------------------

SHA_PATTERN = r"^[0-9a-f]{40}([0-9a-f]{24})?$"


def _git_name(name: str) -> str:
    """Not a full check, git does that. It only keeps out what git could take for an option or a range."""
    if name[0] in "-/." or any(part in name for part in ("..", "@{", "//")):
        raise ValueError("is not a branch or tag")
    return name


GitName = Annotated[str, Field(pattern=r"^[^\x00-\x20\x7f~^:?*\[\\]+$", max_length=250), AfterValidator(_git_name)]
Sha = Annotated[str, Field(pattern=SHA_PATTERN)]
GitAction = Literal["fetch", "pull", "switch", "go_back", "commit", "push"]


class GitCommit(BaseModel):
    sha: str
    short: str
    author: str
    at: datetime
    subject: str
    names: list[str] = []  # branches and tags that point at it


class GitProject(BaseModel):
    id: str
    name: str


class GitRepo(BaseModel):
    path: str  # its folder
    owner: str  # git runs as this user
    author: str | None = None  # "Mira <mira@example.com>" as set up here for new commits. None: not set up
    branch: str | None = None  # None: not on a branch, a tag or commit is checked out
    head: GitCommit | None = None  # None: no commit yet
    upstream: str | None = None  # "origin/main"
    ahead: int | None = None  # commits that are only here
    behind: int | None = None  # as of the last fetch
    fetched_at: datetime | None = None  # None: never, or only when it was cloned
    changed: int | None = None  # files that differ from the last commit. None: it took too long to look
    remote: str | None = None  # its address, without a login
    busy: str | None = None  # "a merge was started and not finished"
    submodules: bool = False  # it uses them, and this app does not update them
    projects: list[GitProject] = []  # Docker projects whose folder belongs to this repository
    problem: str | None = None  # why it could not be read. Everything else is unknown then
    refused: dict[GitAction, str] = {}  # what cannot be done now, and why


class GitRepos(BaseModel):
    git: str | None  # its version. None: git is not installed on this server
    repos: list[GitRepo]  # with a Docker project first
    missing: list[str] = []  # folders that were asked for and are not a repository
    truncated: bool = False


class GitChange(BaseModel):
    path: str
    old_path: str | None = None  # before it was renamed
    state: Literal["changed", "added", "deleted", "renamed", "conflict", "untracked"]
    added: int | None = None  # lines. None for binary files, and where nobody counted
    removed: int | None = None
    secret: str | None = None  # why it probably holds a password or key, for changes and outgoing commits


class GitBranch(BaseModel):
    name: str
    current: bool = False
    local: bool  # False: only at origin so far. Switching to it creates it here
    upstream: str | None = None
    ahead: int | None = None
    behind: int | None = None
    at: datetime | None = None
    subject: str | None = None


class GitEarlier(BaseModel):
    """A commit this server was on before."""

    commit: GitCommit
    left_at: datetime
    how: str  # "Before a pull", "Before switching to main"
    refused: str | None = None  # why it is not possible to go back to it


class GitDetail(BaseModel):
    repo: GitRepo
    changes: list[GitChange]
    changes_truncated: bool = False
    branches: list[GitBranch]
    tags: list[str]  # newest first
    earlier: list[GitEarlier]  # newest first


class GitIncoming(BaseModel):
    """What a pull would bring. From the last fetch, so the UI fetches first."""

    repo: GitRepo
    to: str | None  # sha to pull. None: nothing to pull
    commits: list[GitCommit]
    commits_truncated: bool = False
    files: list[GitChange]
    files_truncated: bool = False
    blocked_by: list[str] = []  # files with changes on this server that the pull would overwrite


class GitCommitDetail(BaseModel):
    commit: GitCommit
    body: str
    files: list[GitChange]
    files_truncated: bool = False


class GitDiff(BaseModel):
    """Everyone who logs in may see it in full, like a file. Never logged, stored or put into an exception."""

    path: str
    text: str  # unified, only the parts that start with @@
    binary: bool = False
    truncated: bool = False


class GitPathRequest(BaseModel):
    path: FilePath


class GitPullRequest(GitPathRequest):
    expected_head: Sha
    to: Sha  # exactly what was shown


class GitSwitchRequest(GitPathRequest):
    expected_head: Sha
    kind: Literal["branch", "tag"]
    name: GitName


class GitGoBackRequest(GitPathRequest):
    expected_head: Sha
    to: Sha


class GitCommitRequest(GitPathRequest):
    expected_head: Sha | None  # None: the first commit of an empty repository
    files: list[Annotated[str, Field(min_length=1, max_length=4096, pattern=r"^[^\x00]+$")]] = Field(min_length=1, max_length=500)
    # as in GitChange.path. For a renamed file the old name goes along by itself
    message: str = Field(min_length=1, max_length=10_000, pattern=r"^[^\x00]*\S[^\x00]*$")
    # Only needed when GitRepo.author is None. For this commit only, unless remember_author.
    author_name: str | None = Field(default=None, min_length=1, max_length=100, pattern=r"^[^\x00-\x1f\x7f<>]+$")
    author_email: str | None = Field(default=None, max_length=200, pattern=r"^[^\x00-\x20\x7f<>@]+@[^\x00-\x20\x7f<>@]+$")
    remember_author: bool = False  # write it into the settings of this repository, never into the user's own
    allow_secrets: bool = False  # without it a file with GitChange.secret is refused


class GitOutgoing(BaseModel):
    """What a push would send. Compared with the last fetch, so the UI fetches first."""

    repo: GitRepo
    remote: str | None  # the address it goes to, without a login
    target: str | None  # "origin/main". None: it cannot be pushed, see repo.refused
    new_branch: bool = False  # the branch is not at the remote yet
    to: str | None  # sha to push. None: nothing to push
    base: str | None = None  # what the remote has already, to compare files with. None: there is no one such commit
    commits: list[GitCommit]
    commits_truncated: bool = False
    files: list[GitChange]
    files_truncated: bool = False


class GitPushRequest(GitPathRequest):
    expected_head: Sha
    to: Sha  # exactly what was shown
    target: str = Field(max_length=300)  # as shown, checked again
    allow_secrets: bool = False


class GitResult(BaseModel):
    ok: bool
    message: str  # what is true now, not what was asked for
    before: GitCommit | None = None
    after: GitCommit | None = None
    files: list[GitChange] = []  # that changed on the server
    blocked_by: list[str] = []  # files with changes on this server that stopped it. Nothing was changed then
    repo: GitRepo


class ComposeDownRequest(BaseModel):
    confirm: str  # must equal the project name


class PsqlLogin(BaseModel):
    username: str = Field(min_length=1, max_length=63, pattern=r"^[^\x00-\x1f\x7f]+$")
    database: str = Field(min_length=1, max_length=63, pattern=r"^[^\x00-\x1f\x7f]+$")
    # Only typed into psql's own prompt if it asks. Never on a command line or in an environment variable.
    password: SecretStr | None = None
    read_only: bool = True  # default_transaction_read_only=on; guards against slips, not a permission


class TerminalRequest(BaseModel):
    kind: Literal["server", "container", "psql"] = "server"
    container_id: str | None = Field(default=None, pattern=CONTAINER_PATTERN)  # for container and psql
    psql: PsqlLogin | None = None  # for psql
    root: bool = True
    cols: int = Field(default=120, ge=20, le=500)
    rows: int = Field(default=32, ge=5, le=200)
    cwd: str | None = Field(default=None, pattern=r"^/[^\x00\n\r]*$", max_length=1024)  # start in this folder
    # Typed at the prompt without pressing Enter, e.g. "docker login registry.example".
    prefill: str | None = Field(default=None, max_length=300, pattern=r"^[^\x00-\x1f\x7f]*$")


class Terminal(BaseModel):
    id: str
    connection_id: str
    title: str
    root: bool
    kind: Literal["server", "container", "psql"] = "server"
    container_id: str | None = None


class AuditEntry(BaseModel):
    id: int
    at: datetime
    nickname: str | None
    ssh_user: str | None
    source_ip: str | None
    action: str
    target: str | None
    result: str
    detail: dict[str, Any] = {}


# --- admin ---------------------------------------------------------------------


class AdminLoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: SecretStr


class AdminSession(BaseModel):
    username: str
    expires_at: datetime
    default_password: bool  # still the one from the installation: ask to change it


class AdminPasswordRequest(BaseModel):
    current_password: SecretStr
    new_password: SecretStr = Field(min_length=12, max_length=200)


# --- user accounts --------------------------------------------------------


class UserLoginRequest(BaseModel):
    user_id: str = Field(min_length=1, max_length=40)
    password: SecretStr


class UserSession(BaseModel):
    user_id: str
    display_name: str | None
    expires_at: datetime
    must_change_password: bool


class UserSessionStatus(BaseModel):
    user: UserSession | None
    has_users: bool


class UserPasswordRequest(BaseModel):
    current_password: SecretStr
    new_password: SecretStr = Field(min_length=12, max_length=200)


class AdminUser(BaseModel):
    user_id: str
    display_name: str | None
    enabled: bool
    must_change_password: bool
    created_at: datetime
    updated_at: datetime
    last_login_at: datetime | None
    active_sessions: int = 0


class AdminUserCreateRequest(BaseModel):
    user_id: str = Field(min_length=2, max_length=40, pattern=USER_ID_PATTERN)
    display_name: str | None = Field(default=None, max_length=80, pattern=PLAIN_TEXT_PATTERN)
    password: SecretStr = Field(min_length=12, max_length=200)
    must_change_password: bool = True


class AdminUserUpdateRequest(BaseModel):
    display_name: str | None = Field(default=None, max_length=80, pattern=PLAIN_TEXT_PATTERN)
    enabled: bool | None = None
    must_change_password: bool | None = None


class AdminUserPasswordRequest(BaseModel):
    new_password: SecretStr = Field(min_length=12, max_length=200)
    must_change_password: bool = True


class SshSessionEntry(BaseModel):
    id: UUID
    host: str
    host_key: str
    label: str | None
    environment: Environment
    nickname: str | None
    ssh_user: str
    source_ip: str | None
    user_agent: str | None
    opened_at: datetime
    connected_at: datetime | None
    last_activity_at: datetime | None
    closed_at: datetime | None  # None = open now
    close_reason: CloseReason | None
    error_code: str | None
    terminals_opened: int
    deployments: int  # started by this person on this server during the session


class SshSessionPage(BaseModel):
    items: list[SshSessionEntry]
    total: int


class AuditPage(BaseModel):
    items: list["AdminAuditEntry"]
    total: int


class AdminDeploymentPage(BaseModel):
    items: list["AdminDeployment"]
    total: int


class PersonUsage(BaseModel):
    """One person as far as the app can tell: typed name + SSH user."""

    nickname: str | None
    ssh_user: str
    sessions: int
    failed_logins: int
    connected_seconds: int
    deployments: int
    servers: int
    last_seen_at: datetime


class InstanceUsage(BaseModel):
    host: str
    host_key: str
    label: str | None
    environment: Environment
    sessions: int
    failed_logins: int
    deployments: int
    failed_deployments: int
    open_now: int
    last_accessed_at: datetime | None


class DayUsage(BaseModel):
    day: str  # YYYY-MM-DD, UTC
    sessions: int
    failed_logins: int
    deployments: int
    failed_deployments: int


class UsageReport(BaseModel):
    days: list[DayUsage]
    people: list[PersonUsage]
    instances: list[InstanceUsage]
    closed_by: dict[CloseReason, int]


class AdminInstance(BaseModel):
    host: str
    port: int
    ip: str | None
    label: str | None
    environment: Environment
    location: str | None
    notes: str | None
    default_username: str | None
    project_dir: str | None
    env_path: str | None
    compose_file: str | None
    project_name: str | None
    registered: bool
    enabled: bool
    last_username: str | None
    last_connected_at: datetime | None
    host_fingerprint: str | None
    open_now: int


class AdminInstanceRequest(BaseModel):
    """PUT /admin/instances/{host}/{port}: create or replace."""

    label: str | None = Field(default=None, max_length=60, pattern=PLAIN_TEXT_PATTERN)
    environment: Environment = "other"
    location: str | None = Field(default=None, max_length=120, pattern=PLAIN_TEXT_PATTERN)
    notes: str | None = Field(default=None, max_length=2000, pattern=r"^[^\x00]*$")
    default_username: str | None = Field(default=None, max_length=64, pattern=PLAIN_TEXT_PATTERN)
    project_dir: str | None = Field(default=None, max_length=1024, pattern=r"^/[^\x00\n\r]*$")
    env_path: str | None = Field(default=None, max_length=1024, pattern=ENV_PATH_PATTERN)
    compose_file: str | None = Field(default=None, max_length=2048, pattern=ENV_PATH_PATTERN)
    project_name: str | None = Field(default=None, max_length=63, pattern=PROJECT_NAME_PATTERN)
    enabled: bool = True


class AdminMapping(BaseModel):
    id: int
    host_key: str  # "ip:port", or "" = every server
    working_dir: str  # "" = every project
    env_var: str
    repo: str
    service_name: str | None
    display_name: str | None
    updated_at: datetime


class FoundService(BaseModel):
    """One service as its compose file has it."""

    name: str
    tag_source: TagSource
    env_var: str | None
    image_line: str | None
    repo: str | None


class FoundMapping(FoundService):
    mapping: MappingSource  # what counts now
    mapping_id: int | None  # the AdminMapping that counts, unless compose or file
    own_repo: str | None  # its repo


class FoundProject(BaseModel):
    host_key: str
    working_dir: str
    project: str
    config_files: list[str]
    seen_at: datetime  # last time someone opened it
    services: list[FoundMapping]


class AdminMappingRequest(BaseModel):
    host_key: str = Field(default="", max_length=80)
    working_dir: str = Field(default="", max_length=1024, pattern=r"^(/[^\x00\n\r]*)?$")
    env_var: str = Field(pattern=ENV_VAR_PATTERN, max_length=200)
    repo: str = Field(pattern=REPO_PATTERN, max_length=255)
    service_name: str | None = Field(default=None, pattern=SERVICE_PATTERN)
    display_name: str | None = Field(default=None, max_length=80, pattern=PLAIN_TEXT_PATTERN)


class RuntimeSettings(BaseModel):
    """Editable in the admin panel, applied at once. Defaults come from the environment."""

    idle_timeout_minutes: int = Field(ge=5, le=480)
    session_grace_minutes: int = Field(ge=1, le=120)  # after the last tab closes
    login_failure_limit: int = Field(ge=1, le=20)
    login_failure_window_minutes: int = Field(ge=1, le=120)
    only_registered_instances: bool = False  # refuse servers an admin has not added
    require_name: bool = True  # "Your name" is mandatory when connecting
    retention_days: int = Field(default=365, ge=7, le=3650)  # sessions and audit events
    # `docker compose -p` for folders without containers that do not name themselves. "" = the folder's name, as Compose.
    default_project_name: str = Field(default="", max_length=63, pattern=rf"^$|{PROJECT_NAME_PATTERN}")


class PublicSettings(BaseModel):
    """GET /settings, for every visitor."""

    idle_timeout_minutes: int
    session_grace_minutes: int
    only_registered_instances: bool
    require_name: bool
    default_project_name: str


# --- /ws/events, server to browser -------------------------------------------------


class HelloEvent(BaseModel):
    type: Literal["hello"] = "hello"
    connections: list[Connection]


class ConnectionEvent(BaseModel):
    """Full replacement, sent on every change."""

    type: Literal["connection.updated"] = "connection.updated"
    connection: Connection


class ConnectionRemovedEvent(BaseModel):
    type: Literal["connection.removed"] = "connection.removed"
    connection_id: str


class DeployEvent(BaseModel):
    """Sent to every browser connected to that server, including other users."""

    type: Literal["deploy.updated"] = "deploy.updated"
    connection_id: str  # the RECIPIENT's connection to that server
    deployment: Deployment


class DeployLogEvent(BaseModel):
    type: Literal["deploy.log"] = "deploy.log"
    connection_id: str
    deployment_id: UUID
    offset: int  # byte offset where `text` starts; fill gaps from the log endpoint
    text: str


class ServicesChangedEvent(BaseModel):
    """.env or containers changed: refetch services."""

    type: Literal["services.changed"] = "services.changed"
    connection_id: str
    project_id: str | None = None


class UnitsChangedEvent(BaseModel):
    """Someone used systemctl through the app: refetch the services of the Systemctl tab."""

    type: Literal["units.changed"] = "units.changed"
    connection_id: str


class FilesChangedEvent(BaseModel):
    """Someone changed files through the app: refetch these folders. Never says what is in a file."""

    type: Literal["files.changed"] = "files.changed"
    connection_id: str
    folders: list[str]


class GitChangedEvent(BaseModel):
    """Someone used git through the app: refetch this repository."""

    type: Literal["git.changed"] = "git.changed"
    connection_id: str
    path: str


class AdminAuditEntry(AuditEntry):
    host_key: str | None


class AdminDeployment(Deployment):
    host_key: str
    label: str | None


# --- database client ------------------------------------------------------

DbEngine = Literal["postgres", "mysql", "mariadb", "sqlite", "redis", "mongodb", "clickhouse"]
DbObjectKind = Literal["table", "view", "materialized_view", "sequence", "function", "trigger"]
DbFilterOp = Literal[
    "=", "!=", ">", ">=", "<", "<=", "like", "ilike", "in", "not_in", "is_null", "is_not_null",
]
DbRiskKind = Literal["drop", "truncate", "alter", "delete_all", "update_all", "grant", "explain_write", "multi_write"]
DbExportFormat = Literal["csv", "tsv", "json", "jsonl", "sql", "html", "ascii"]
DbTableActionKind = Literal[
    "truncate",
    "refresh_mv",
    "vacuum_analyze",
    "reset_sequence",
    "add_column",
    "drop_column",
    "rename_column",
    "add_index",
    "drop_index",
]


class DbCapabilities(BaseModel):
    engine: DbEngine
    supports_sql: bool = True
    supports_transactions: bool = True
    supports_explain: bool = True
    supports_fk: bool = True
    supports_ddl: bool = True
    supports_cancel: bool = True
    supports_dump: bool = True
    supports_edit: bool = True


class DbDiscovered(BaseModel):
    container_id: str
    container_name: str
    image: str
    engine: DbEngine
    state: str
    ports: str
    suggested_user: str | None = None
    suggested_database: str | None = None
    suggested_port: int | None = None


class DbConnectRequest(BaseModel):
    engine: DbEngine = "postgres"
    container_id: str | None = Field(default=None, pattern=CONTAINER_PATTERN)
    host: str | None = Field(default=None, max_length=253)
    port: int | None = Field(default=None, ge=1, le=65535)
    username: str = Field(default="", max_length=128)
    password: SecretStr = Field(default=SecretStr(""))
    database: str = Field(min_length=1, max_length=1024)
    read_only: bool = True
    label: str | None = Field(default=None, max_length=80, pattern=PLAIN_TEXT_PATTERN)


class DbConnection(BaseModel):
    id: str
    engine: DbEngine
    label: str
    container_id: str | None = None
    host: str
    port: int
    username: str
    database: str
    read_only: bool
    server_version: str | None = None
    via: Literal["tunnel", "direct"] = "tunnel"
    connected_at: datetime
    capabilities: DbCapabilities


class DbModeRequest(BaseModel):
    read_only: bool


class DbObjectSummary(BaseModel):
    schema_name: str
    name: str
    kind: DbObjectKind
    row_estimate: int | None = None
    size_bytes: int | None = None
    index_bytes: int | None = None
    total_bytes: int | None = None
    table_name: str | None = None  # for triggers
    signature: str | None = None  # for functions/procedures
    language: str | None = None  # for functions/procedures


class DbRoutineDetail(BaseModel):
    schema_name: str
    name: str
    kind: DbObjectKind
    language: str | None = None
    return_type: str | None = None
    args: str | None = None
    table_name: str | None = None
    ddl: str


class DbSchemaColumnsResponse(BaseModel):
    schema_name: str
    columns: dict[str, list["DbColumnInfo"]]


class DbFormatRequest(BaseModel):
    sql: str = Field(min_length=1, max_length=200_000)


class DbFormatResponse(BaseModel):
    sql: str


class DbSwitchDatabaseRequest(BaseModel):
    database: str = Field(min_length=1, max_length=128)


class DbTableActionRequest(BaseModel):
    action: DbTableActionKind
    schema_name: str = Field(min_length=1, max_length=128)
    name: str = Field(min_length=1, max_length=128)
    dry_run: bool = True
    # Optional DDL parameters for Table Designer actions
    column_name: str | None = Field(default=None, max_length=128)
    new_name: str | None = Field(default=None, max_length=128)
    data_type: str | None = Field(default=None, max_length=128)
    nullable: bool = True
    default_expr: str | None = Field(default=None, max_length=256)
    index_name: str | None = Field(default=None, max_length=128)
    index_columns: list[str] = Field(default_factory=list, max_length=16)
    index_unique: bool = False
    cascade: bool = False
    sequence_value: int | None = Field(default=None, ge=1)


class DbTableActionResult(BaseModel):
    dry_run: bool
    executed: bool
    statements: list[str]
    message: str


class DbSearchDataRequest(BaseModel):
    schema_name: str = Field(min_length=1, max_length=128)
    query: str = Field(min_length=1, max_length=200)
    max_tables: int = Field(default=25, ge=1, le=60)
    max_hits_per_table: int = Field(default=10, ge=1, le=50)
    case_sensitive: bool = False


class DbSearchDataHit(BaseModel):
    schema_name: str
    table: str
    column: str
    pk: dict[str, Any] = Field(default_factory=dict)
    preview: str


class DbSearchDataResponse(BaseModel):
    hits: list[DbSearchDataHit]
    tables_scanned: int
    truncated: bool = False
    duration_ms: float = 0.0


class DbSchemaDiffRequest(BaseModel):
    source_schema: str = Field(min_length=1, max_length=128)
    target_schema: str = Field(min_length=1, max_length=128)
    target_db_id: str | None = Field(default=None, max_length=64)


class DbColumnDiffItem(BaseModel):
    name: str
    status: Literal["added", "removed", "changed"]
    source_type: str | None = None
    target_type: str | None = None
    detail: str | None = None


class DbTableDiffItem(BaseModel):
    table: str
    status: Literal["added", "removed", "changed"]
    columns: list[DbColumnDiffItem] = Field(default_factory=list)
    indexes_added: list[str] = Field(default_factory=list)
    indexes_removed: list[str] = Field(default_factory=list)
    fks_added: list[str] = Field(default_factory=list)
    fks_removed: list[str] = Field(default_factory=list)


class DbSchemaDiffResponse(BaseModel):
    source_label: str
    target_label: str
    tables: list[DbTableDiffItem]
    identical: bool
    summary: str


class DbSchemaObjects(BaseModel):
    database: str
    databases: list[str]
    schemas: list[str]
    objects: list[DbObjectSummary]


class DbColumnInfo(BaseModel):
    name: str
    data_type: str
    nullable: bool
    default: str | None = None
    is_pk: bool = False
    is_unique: bool = False
    is_generated: bool = False
    comment: str | None = None


class DbForeignKey(BaseModel):
    name: str
    column: str
    ref_schema: str
    ref_table: str
    ref_column: str
    on_update: str | None = None
    on_delete: str | None = None


class DbIndexInfo(BaseModel):
    name: str
    columns: list[str]
    unique: bool
    primary: bool
    method: str
    size_bytes: int | None = None
    scans: int | None = None
    definition: str


class DbConstraintInfo(BaseModel):
    name: str
    kind: str  # PRIMARY KEY | FOREIGN KEY | UNIQUE | CHECK
    definition: str


class DbTableStructure(BaseModel):
    schema_name: str
    name: str
    kind: DbObjectKind
    columns: list[DbColumnInfo]
    primary_key: list[str]
    foreign_keys: list[DbForeignKey]
    referenced_by: list[DbForeignKey]
    indexes: list[DbIndexInfo]
    constraints: list[DbConstraintInfo]
    ddl: str
    row_estimate: int | None = None
    total_bytes: int | None = None


class DbErEdge(BaseModel):
    name: str
    from_schema: str
    from_table: str
    from_column: str
    to_schema: str
    to_table: str
    to_column: str


class DbErTable(BaseModel):
    schema_name: str
    name: str
    columns: list[DbColumnInfo]


class DbErGraph(BaseModel):
    schema_name: str
    tables: list[DbErTable]
    edges: list[DbErEdge]
    mermaid: str


class DbFilter(BaseModel):
    column: str = Field(min_length=1, max_length=128)
    op: DbFilterOp
    value: Any = None


class DbSort(BaseModel):
    column: str = Field(min_length=1, max_length=128)
    direction: Literal["asc", "desc"] = "asc"


class DbBrowseRequest(BaseModel):
    schema_name: str = Field(min_length=1, max_length=128)
    table: str = Field(min_length=1, max_length=128)
    filters: list[DbFilter] = Field(default_factory=list, max_length=25)
    where_sql: str | None = Field(default=None, max_length=2000)
    sorts: list[DbSort] = Field(default_factory=list, max_length=10)
    limit: int = Field(default=100, ge=1, le=1000)
    offset: int = Field(default=0, ge=0, le=10_000_000)
    count_exact: bool = False


class DbResultColumn(BaseModel):
    name: str
    data_type: str


class DbQueryResult(BaseModel):
    columns: list[DbResultColumn]
    rows: list[list[Any]]
    row_count: int
    total_count: int | None = None
    has_more: bool = False
    duration_ms: float
    command_tag: str | None = None
    truncated: bool = False
    query_id: str | None = None
    notice: str | None = None


class DbEditInsert(BaseModel):
    kind: Literal["insert"] = "insert"
    values: dict[str, Any]


class DbEditUpdate(BaseModel):
    kind: Literal["update"] = "update"
    pk: dict[str, Any]
    original: dict[str, Any]
    changes: dict[str, Any]


class DbEditDelete(BaseModel):
    kind: Literal["delete"] = "delete"
    pk: dict[str, Any]
    original: dict[str, Any]


DbEditOp = Annotated[DbEditInsert | DbEditUpdate | DbEditDelete, Field(discriminator="kind")]


class DbEditsRequest(BaseModel):
    schema_name: str = Field(min_length=1, max_length=128)
    table: str = Field(min_length=1, max_length=128)
    ops: list[DbEditOp] = Field(min_length=1, max_length=500)


class DbEditsPreview(BaseModel):
    statements: list[str]
    count: int


class DbEditsResult(BaseModel):
    committed: bool
    affected: int
    statements: list[str]
    duration_ms: float


class DbQueryRequest(BaseModel):
    sql: str = Field(min_length=1, max_length=200_000)
    query_id: str | None = Field(default=None, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")
    limit: int = Field(default=500, ge=1, le=5000)
    confirm_risk: bool = False
    dry_run_count: bool = False


class DbRiskWarning(BaseModel):
    kind: DbRiskKind
    message: str
    statement: str
    affected_estimate: int | None = None


class DbQueryResponse(BaseModel):
    blocked: bool = False
    warnings: list[DbRiskWarning] = Field(default_factory=list)
    results: list[DbQueryResult] = Field(default_factory=list)


class DbExplainRequest(BaseModel):
    sql: str = Field(min_length=1, max_length=200_000)
    analyze: bool = False
    confirm_write: bool = False


class DbExplainResult(BaseModel):
    plan: Any
    raw: str
    execution_ms: float | None = None
    planning_ms: float | None = None
    warnings: list[DbRiskWarning] = Field(default_factory=list)


class DbActiveQuery(BaseModel):
    pid: str
    username: str | None = None
    database: str | None = None
    state: str | None = None
    wait_event: str | None = None
    duration_seconds: float | None = None
    client_addr: str | None = None
    blocked_by: list[str] = Field(default_factory=list)
    query: str
    is_self: bool = False


class DbExportRequest(BaseModel):
    schema_name: str | None = Field(default=None, max_length=128)
    table: str | None = Field(default=None, max_length=128)
    sql: str | None = Field(default=None, max_length=200_000)
    filters: list[DbFilter] = Field(default_factory=list, max_length=25)
    where_sql: str | None = Field(default=None, max_length=2000)
    sorts: list[DbSort] = Field(default_factory=list, max_length=10)
    format: DbExportFormat = "csv"
    neutralize_formulas: bool = True
    on_conflict_nothing: bool = False
    batch_size: int = Field(default=1, ge=1, le=500)


class DbImportRequest(BaseModel):
    schema_name: str = Field(min_length=1, max_length=128)
    table: str = Field(min_length=1, max_length=128)
    format: Literal["csv", "json"] = "csv"
    content: str = Field(min_length=1, max_length=5_000_000)
    column_map: dict[str, str] = Field(default_factory=dict)  # source_col -> target_col
    dry_run: bool = True
    empty_as_null: bool = True


class DbImportResult(BaseModel):
    ok: bool
    dry_run: bool
    row_count: int
    columns: list[str]
    preview_rows: list[list[Any]] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
    duration_ms: float = 0.0


# --- redis ----------------------------------------------------------------


class RedisKeySummary(BaseModel):
    key: str
    type: str
    ttl: int  # -1 = no expiry, -2 = missing


class RedisScanResult(BaseModel):
    cursor: int
    keys: list[RedisKeySummary]
    done: bool
    dbsize: int


class RedisKeyDetail(BaseModel):
    key: str
    type: str
    ttl: int
    memory_bytes: int | None = None
    size: int = 0
    value: Any = None
    truncated: bool = False


class RedisSetKeyRequest(BaseModel):
    key: str = Field(min_length=1, max_length=512)
    type: Literal["string", "hash", "list", "set", "zset"] = "string"
    value: Any
    ttl: int | None = Field(default=None, ge=-1, le=315_360_000)


class RedisTtlRequest(BaseModel):
    key: str = Field(min_length=1, max_length=512)
    ttl: int | None = Field(default=None, ge=-1, le=315_360_000)


class RedisInfoSummary(BaseModel):
    version: str
    mode: str
    uptime_seconds: int
    connected_clients: int
    used_memory_human: str
    used_memory_bytes: int
    maxmemory_human: str
    dbsize: int
    hit_rate_pct: float | None = None
    ops_per_sec: int = 0
    role: str = "master"


class RedisCommandRequest(BaseModel):
    command: str = Field(min_length=1, max_length=4000)


class RedisCommandResult(BaseModel):
    command: str
    result: Any = None
    duration_ms: float = 0.0


# --- mongodb --------------------------------------------------------------


class MongoCollectionInfo(BaseModel):
    name: str
    document_count: int
    size_bytes: int | None = None
    index_count: int | None = None


class MongoCollectionsResponse(BaseModel):
    database: str
    databases: list[str]
    collections: list[MongoCollectionInfo]


class MongoFindRequest(BaseModel):
    collection: str = Field(min_length=1, max_length=256)
    filter: dict[str, Any] = Field(default_factory=dict)
    projection: dict[str, Any] | None = None
    sort: dict[str, int] = Field(default_factory=dict)
    skip: int = Field(default=0, ge=0, le=10_000_000)
    limit: int = Field(default=50, ge=1, le=500)


class MongoFindResult(BaseModel):
    documents: list[dict[str, Any]]
    count: int
    total_count: int
    has_more: bool
    duration_ms: float


class MongoIndexInfo(BaseModel):
    name: str
    keys: list[dict[str, str]]
    unique: bool = False
    sparse: bool = False


class MongoInsertRequest(BaseModel):
    collection: str = Field(min_length=1, max_length=256)
    document: dict[str, Any]


class MongoUpdateRequest(BaseModel):
    collection: str = Field(min_length=1, max_length=256)
    doc_id: Any
    document: dict[str, Any]


class MongoDeleteRequest(BaseModel):
    collection: str = Field(min_length=1, max_length=256)
    doc_id: Any


class MongoExportRequest(BaseModel):
    collection: str = Field(min_length=1, max_length=256)
    filter: dict[str, Any] = Field(default_factory=dict)
    format: Literal["json", "jsonl"] = "jsonl"


Connection.model_rebuild()
AuditPage.model_rebuild()
AdminDeploymentPage.model_rebuild()
