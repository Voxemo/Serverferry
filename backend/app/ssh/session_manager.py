"""SSH connections, grouped by browser session. Passwords exist only here, in memory, while connected. A private key
is forgotten as soon as the login is over."""

import asyncio
import logging
import secrets
import socket
import time
import uuid
from collections import Counter
from collections.abc import Awaitable, Callable, Coroutine, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from typing import Literal

import asyncssh
from pydantic import SecretStr
from sqlalchemy import or_, select
from sqlalchemy.dialects.postgresql import insert

from app.config import settings
from app.db import Db
from app.errors import AppError, database_down, is_database_down
from app.events import hub
from app.models import Instance
from app.schemas import (
    Capabilities,
    ChallengeAnswer,
    ChallengeField,
    ChallengePrompt,
    CloseReason,
    Connection,
    ConnectionEvent,
    ConnectionRemovedEvent,
    ConnectionState,
    ConnectRequest,
    Environment,
    ErrorCode,
    ErrorInfo,
    HostKeyAnswer,
    HostKeyPrompt,
    Project,
    TerminalRequest,
)
from app.services import access_log, audit
from app.services.runtime import runtime
from app.ssh import container_shell, hostkeys, hosts, private_key
from app.ssh.auth_client import AuthClient
from app.ssh.coordinator import coordinator
from app.ssh.log_streams import LogStreams
from app.ssh.root_runner import RootRunner, not_connected
from app.ssh.terminals import TerminalSession

log = logging.getLogger(__name__)

# asyncssh can dump raw packets, which contain passwords, at debug level 3. Never allow it.
asyncssh.set_debug_level(1)
asyncssh.set_log_level(logging.WARNING)

TCP_TIMEOUT = 10
HANDSHAKE_TIMEOUT = 20  # until the server asks for credentials
LOGIN_TIMEOUT = 300  # whole login, including waiting for the user
HOST_KEY_TIMEOUT = 300
KEEPALIVE_SECONDS = 15  # a dead connection is noticed after three missed answers
SWEEP_SECONDS = 5  # how often inactivity is checked
RECORD_SECONDS = 60  # how often the last activity is written to the access log
CLOSED_KEPT_SECONDS = 12 * 3600  # how long an abandoned browser session remembers its closed connections

DEAD = (ConnectionState.failed, ConnectionState.closed)

PROBE = r"""
t=; command -v timeout >/dev/null && t="timeout 8"
show() { printf '%s=%s\n' "$1" "$(shift; "$@" 2>/dev/null | head -n 1)"; }
show arch uname -m
show os sh -c '. /etc/os-release; echo "$PRETTY_NAME"'
if command -v docker >/dev/null; then
  show docker $t docker version --format '{{.Server.Version}}'
  show compose $t docker compose version --short
  show buildx $t docker buildx version
fi
command -v crane >/dev/null && show crane $t crane version
command -v skopeo >/dev/null && echo skopeo=yes
[ -d /run/systemd/system ] && command -v systemctl >/dev/null && echo systemd=yes
:
"""

def _explain(reason: CloseReason) -> ErrorInfo:
    minutes = f"{runtime.values.idle_timeout_minutes:g} minutes"
    message, hint = {
        CloseReason.idle: (f"Disconnected because nobody used the app for {minutes}.", "Connect again to continue."),
        CloseReason.tab_closed: ("Disconnected because the app was not open in any browser tab.",
                                 "Connect again to continue."),
        CloseReason.connection_lost: ("The connection to this server was lost.",
                                      "Check your network or VPN, then connect again."),
        CloseReason.admin: ("This connection was closed by an administrator.",
                            "Ask them before you connect again."),
        CloseReason.app_stopped: ("This app was restarted.", "Connect again to continue."),
    }.get(reason, ("You disconnected from this server.", "Connect again to continue."))
    return ErrorInfo(code=ErrorCode.not_connected, message=message,
                     hint=f"{hint} Deployments that were running continue on the server.")


_background: set[asyncio.Task] = set()


def spawn(coro: Coroutine) -> asyncio.Task:
    """create_task that keeps a reference, so the task is not garbage collected midway."""
    task = asyncio.create_task(coro)
    _background.add(task)
    task.add_done_callback(_background.discard)
    return task


class _HostKeyMismatch(Exception):
    pass


class InstanceConnection:
    def __init__(self, session_id: str, host: str, request: ConnectRequest,
                 source_ip: str | None = None, user_agent: str | None = None, key: asyncssh.SSHKey | None = None):
        self.id = secrets.token_urlsafe(9)
        self.session_id = session_id
        self.host = host
        self.ip = host  # until the name is resolved
        self.port = request.port
        self.username = request.username
        self.nickname = (request.nickname or "").strip() or None
        self.source_ip = source_ip
        self.user_agent = (user_agent or "")[:300] or None
        self.label: str | None = None
        self.environment: Environment = "other"
        self.location: str | None = None
        self.project_dir: str | None = None
        self.env_path: str | None = None
        self.compose_file: str | None = None
        self.project_name: str | None = None
        self.capabilities = Capabilities()
        self.projects: dict[str, Project] = {}
        self.terminals: dict[str, TerminalSession] = {}
        self.logs = LogStreams()
        self.holds = 0
        self.listed = False  # browsers only hear about connections in the list
        # For the access log.
        self.session_row = uuid.uuid4()
        self.record_lock = asyncio.Lock()
        self.opened_at = datetime.now(UTC)
        self.connected_at: datetime | None = None
        self.last_activity_at: datetime | None = None
        self.closed_at: datetime | None = None
        self.close_reason: CloseReason | None = None
        self.terminals_opened = 0
        self.state = ConnectionState.connecting
        self.prompt: HostKeyPrompt | ChallengePrompt | None = None
        self.error: ErrorInfo | None = None
        self._password: SecretStr | None = request.password if request.password.get_secret_value() else None
        self._key = key
        self._answer: asyncio.Future | None = None
        self._approved_by: str | None = None  # the admin who accepted a changed host key
        self._after_answer = ConnectionState.connecting
        self._ssh: asyncssh.SSHClientConnection | None = None
        self._runner: RootRunner | None = None
        self._terminal_titles: Counter[str] = Counter()
        self._task: asyncio.Task | None = None

    def __repr__(self) -> str:
        return f"<InstanceConnection {self.id} {self.username}@{self.host_key} {self.state}>"

    @property
    def host_key(self) -> str:
        return f"{self.ip}:{self.port}"

    @property
    def runner(self) -> RootRunner:
        if self.state is not ConnectionState.ready or self._runner is None:
            raise not_connected()
        return self._runner

    def to_schema(self) -> Connection:
        ready = self.state is ConnectionState.ready
        return Connection(
            id=self.id, host=self.host, port=self.port, username=self.username, nickname=self.nickname,
            label=self.label, environment=self.environment, state=self.state, prompt=self.prompt, error=self.error,
            capabilities=self.capabilities if ready else None,
            active_deployment=coordinator.active.get(self.host_key) if ready else None,
            connected_at=self.connected_at,
            idle_closes_at=sessions.idle_deadline(self.session_id) if ready and not self.holds else None,
            close_reason=self.close_reason if self.state is ConnectionState.closed else None, location=self.location,
            default_project_dir=self.project_dir, default_env_path=self.env_path,
            default_compose_file=self.compose_file, default_project_name=self.project_name,
        )

    def publish(self) -> None:
        if not self.listed:
            return
        hub.to_session(self.session_id, ConnectionEvent(connection=self.to_schema()))

    def use_instance(self, row: Instance) -> None:
        """Take over what the team or an admin recorded about this server."""
        self.label, self.environment = row.label, row.environment  # type: ignore[assignment]
        self.location, self.project_dir, self.env_path = row.location, row.project_dir, row.env_path
        self.compose_file, self.project_name = row.compose_file, row.project_name

    def record(self) -> None:
        spawn(access_log.save(self))

    @contextmanager
    def hold(self) -> Iterator[None]:
        """Not closed for inactivity while held."""
        self.holds += 1
        if self.holds == 1:
            self.publish()
        try:
            yield
        finally:
            self.holds -= 1
            if not self.holds:
                sessions.touch(self.session_id)  # leave time to see how the deployment ended
                self.publish()

    def _password_text(self) -> str | None:
        return self._password.get_secret_value() if self._password else None

    def _set(self, state: ConnectionState, *, prompt: HostKeyPrompt | ChallengePrompt | None = None,
             error: ErrorInfo | None = None) -> None:
        self.state, self.prompt, self.error = state, prompt, error
        self.publish()

    # --- connecting ---

    def start(self) -> None:
        self._task = spawn(self._connect())

    async def _connect(self) -> None:
        try:
            self._ssh = await self._login()
            own_password, self._key = self._key is None, None  # the key is not needed again
            self._set(ConnectionState.elevating)
            self._runner = await RootRunner.create(self._ssh, self._password_text, self._ask_sudo, own_password)
            if self._runner.session:
                self._password = None  # not needed again
            self._set(ConnectionState.checking_tools)
            self.capabilities = await self._probe()
            await self._remember()
            if self._ssh.is_closed():
                raise not_connected()
        except asyncio.CancelledError:
            raise  # close() has already set the final state
        except Exception as exc:
            if isinstance(exc, AppError):
                error = exc
            elif is_database_down(exc):
                error = database_down()
            else:
                log.exception("connecting to %s failed unexpectedly", self.host_key)
                error = AppError(ErrorCode.internal, "Connecting failed because of an unexpected error in this app.")
            self.fail(error)
            return
        self.connected_at = datetime.now(UTC)
        self._set(ConnectionState.ready)
        self.record()
        spawn(audit.record(self, "connect", self.host))
        for callback in sessions.on_ready:
            spawn(self._run_callback(callback))

    def fail(self, error: AppError) -> None:
        self.close_reason = CloseReason.login_failed
        self._shut(ConnectionState.failed, error.info)
        spawn(audit.record(self, "connect", self.host, "failed", reason=error.info.code))

    async def _run_callback(self, callback: Callable[["InstanceConnection"], Awaitable[None]]) -> None:
        try:
            await callback(self)
        except Exception:
            log.exception("on_ready callback failed for %s", self.host_key)

    async def _login(self) -> asyncssh.SSHClientConnection:
        known = await hostkeys.stored(self.ip, self.port)
        key = hostkeys.load(known) if known else await self._confirm_host_key(None)
        try:
            return await self._handshake(key)
        except _HostKeyMismatch:
            key = await self._confirm_host_key(key.get_fingerprint())
        try:
            return await self._handshake(key)
        except _HostKeyMismatch:
            raise AppError(ErrorCode.host_key_rejected, "The server's identity changed again while connecting.",
                           hint="Several machines may be answering on this address. Ask an administrator.") from None

    async def _open_socket(self) -> socket.socket:
        family = socket.AF_INET6 if ":" in self.ip else socket.AF_INET
        sock = socket.socket(family, socket.SOCK_STREAM)
        sock.setblocking(False)
        try:
            await asyncio.wait_for(asyncio.get_running_loop().sock_connect(sock, (self.ip, self.port)), TCP_TIMEOUT)
            return sock
        except BaseException as exc:
            sock.close()
            if isinstance(exc, OSError):  # includes TimeoutError
                raise AppError(
                    ErrorCode.host_unreachable, f"{self.host} does not answer on port {self.port}.",
                    hint="Check the address and port, and that this app's server can reach it.",
                    detail="timed out" if isinstance(exc, TimeoutError) else exc.strerror) from None
            raise

    async def _confirm_host_key(self, previous: str | None) -> asyncssh.SSHKey:
        async with coordinator.handshake(self.host_key, login=False):
            sock = await self._open_socket()
            try:
                key = await asyncio.wait_for(asyncssh.get_server_host_key(sock=sock, config=None), HANDSHAKE_TIMEOUT)
            except (asyncssh.Error, OSError) as exc:
                raise self._handshake_failed(exc) from None
        if key is None or key.get_fingerprint() == previous:
            raise self._handshake_failed(None)
        prompt = HostKeyPrompt(id=secrets.token_urlsafe(9), fingerprint=key.get_fingerprint(),
                               key_type=key.get_algorithm(), previous_fingerprint=previous)
        accepted = await self._ask(
            ConnectionState.awaiting_host_key, prompt, HOST_KEY_TIMEOUT,
            AppError(ErrorCode.host_key_rejected, "The server's fingerprint was not confirmed in time.",
                     hint="Connect again and confirm it."))
        action = "host_key.changed" if previous else "host_key.accepted"
        detail = {"fingerprint": prompt.fingerprint} | ({"previous": previous} if previous else {})
        if not accepted:
            await audit.record(self, action, self.host, "denied", **detail)
            raise AppError(ErrorCode.host_key_rejected, "You did not accept the server's fingerprint.",
                           hint="Nothing was sent to the server. Ask an administrator if you are unsure.")
        if not await hostkeys.store(self.ip, self.port, key, self._approved_by or self.nickname or self.username, previous):
            raise AppError(ErrorCode.host_key_rejected, "Someone else confirmed another fingerprint for this server meanwhile.",
                           hint="Nothing was sent to the server. Connect again to compare it.")
        await audit.record(self, action, self.host, **detail | ({"admin": self._approved_by} if self._approved_by else {}))
        return key

    def _handshake_failed(self, exc: Exception | None) -> AppError:
        reason = "timed out" if isinstance(exc, TimeoutError) else getattr(exc, "reason", None)
        return AppError(ErrorCode.host_unreachable, f"{self.host} answered, but an SSH connection could not be set up.",
                        hint="Check that this is an SSH port. If it is, the server may be overloaded or blocking us.",
                        detail=reason)

    async def _handshake(self, key: asyncssh.SSHKey) -> asyncssh.SSHClientConnection:
        async with coordinator.handshake(self.host_key):
            sock = await self._open_socket()
            # With a key, the password was given for sudo. The login must not use it: it may be another one, and then this
            # would be a failed login.
            client = AuthClient(None if self._key else self._password_text, self._ask_challenge, self._lost, self._key)
            login = asyncio.ensure_future(asyncssh.connect(
                sock=sock, client_factory=lambda: client, username=self.username, known_hosts=([key], [], []),
                config=None, client_keys=None, agent_path=None, gss_host=None,
                public_key_auth=self._key is not None, host_based_auth=False,
                preferred_auth="publickey,keyboard-interactive,password",
                login_timeout=LOGIN_TIMEOUT, keepalive_interval=KEEPALIVE_SECONDS, keepalive_count_max=3))
            try:
                await asyncio.wait({login}, timeout=HANDSHAKE_TIMEOUT)
                if not login.done() and not client.started:
                    raise self._handshake_failed(TimeoutError())
                return await login
            except (asyncssh.Error, OSError) as exc:
                raise self._login_error(client, exc) from None
            finally:
                if not login.done():
                    login.cancel()
                    await asyncio.gather(login, return_exceptions=True)
                elif asyncio.current_task().cancelling() and not login.cancelled() and not login.exception():
                    login.result().abort()  # cancelled in the instant it succeeded: nobody else has it

    def _login_error(self, client: AuthClient, exc: Exception) -> Exception:
        if client.error:
            return client.error
        if isinstance(exc, (asyncssh.HostKeyNotVerifiable, asyncssh.KeyExchangeFailed)):
            return _HostKeyMismatch()
        if client.waiting_for_user:
            return AppError(ErrorCode.challenge_timeout, "The server closed the login while waiting for your answer.",
                            hint="Connect again and answer a little faster.")
        if client.last_sent == "publickey" and not client.rejected and isinstance(exc, asyncssh.PermissionDenied):
            return AppError(ErrorCode.auth_failed, "The server took this SSH key, but wants something else as well.",
                            hint="It asks for a kind of login this app does not support. Ask an administrator.")
        if client.sent_credentials:
            coordinator.login_rejected(self.host_key)
            if client.last_sent == "publickey":
                assert self._key
                return AppError(
                    ErrorCode.auth_failed, "The server did not accept this SSH key.",
                    hint=f"Check the user name. The public half of the key must be in ~/.ssh/authorized_keys of "
                         f"{self.username} on the server. This key was tried: {self._key.get_fingerprint()}")
            return AppError(ErrorCode.auth_failed, "The server rejected this login.",
                            hint="Check the user name, password and verification code.")
        if isinstance(exc, asyncssh.PermissionDenied):
            if self._key:
                return AppError(ErrorCode.auth_failed, "This server does not accept SSH keys.",
                                hint="Connect again with your password instead.")
            return AppError(ErrorCode.auth_failed, "This server does not accept password logins.",
                            hint="It probably only allows SSH keys. Connect again and choose SSH key.")
        return self._handshake_failed(exc)

    # --- questions for the user ---

    async def _ask(self, state: ConnectionState, prompt: HostKeyPrompt | ChallengePrompt, timeout: float,
                   on_timeout: AppError, then: ConnectionState = ConnectionState.connecting):
        answer = self._answer = asyncio.get_running_loop().create_future()
        self._after_answer = then
        self._set(state, prompt=prompt)
        try:
            return await asyncio.wait_for(answer, timeout)
        except TimeoutError:
            raise on_timeout from None
        finally:
            self._answer = None
            if self.state is state:
                self._set(then)

    async def _ask_sudo(self, instructions: str | None, fields: list[ChallengeField]) -> list[str]:
        return await self._ask_challenge(instructions, fields, "sudo")

    async def _ask_challenge(self, instructions: str | None, fields: list[ChallengeField],
                             stage: Literal["login", "sudo"] = "login") -> list[str]:
        timeout = settings.challenge_timeout_seconds
        prompt = ChallengePrompt(id=secrets.token_urlsafe(9), stage=stage, instructions=instructions, fields=fields,
                                 expires_at=datetime.now(UTC) + timedelta(seconds=timeout))
        return await self._ask(
            ConnectionState.awaiting_challenge, prompt, timeout,
            AppError(ErrorCode.challenge_timeout, f"Nobody answered the server's question within {timeout} seconds.",
                     hint="Connect again and have your code ready."),
            ConnectionState.elevating if stage == "sudo" else ConnectionState.connecting)

    def answer_challenge(self, answer: ChallengeAnswer) -> None:
        prompt = self._expect(ChallengePrompt, answer.prompt_id)
        if len(answer.answers) != len(prompt.fields):
            raise AppError(ErrorCode.invalid_request, f"The server asked {len(prompt.fields)} question(s).")
        self._resolve([a.get_secret_value() for a in answer.answers])

    def answer_host_key(self, answer: HostKeyAnswer, admin: str | None = None) -> None:
        """The stored key counts for everyone who uses this app, so only an admin may replace it."""
        prompt = self._expect(HostKeyPrompt, answer.prompt_id)
        if answer.accept and prompt.previous_fingerprint and not admin:
            raise AppError(ErrorCode.admin_login_required, "Only an administrator can trust a changed fingerprint.",
                           hint="It would count for everyone who uses this app. Ask an administrator to look at it.")
        self._approved_by = admin
        self._resolve(answer.accept)

    def _expect(self, kind: type, prompt_id: str):
        if isinstance(self.prompt, kind) and self.prompt.id == prompt_id and self._answer and not self._answer.done():
            return self.prompt
        raise AppError(ErrorCode.not_found, "This question is no longer open.", hint="Connect again if needed.")

    def _resolve(self, value) -> None:
        assert self._answer
        self._answer.set_result(value)
        self._set(self._after_answer)

    # --- after login ---

    async def _probe(self) -> Capabilities:
        assert self._runner
        try:
            result = await self._runner.run(PROBE, timeout=50)
        except AppError as exc:
            if exc.info.code is not ErrorCode.command_timeout:
                raise
            return Capabilities()
        found = dict(line.split("=", 1) for line in result.stdout.splitlines() if "=" in line)
        arch = found.get("arch") or None
        crane, skopeo = found.get("crane") or None, "skopeo" in found
        return Capabilities(
            docker_version=found.get("docker") or None, compose_version=found.get("compose") or None,
            buildx=bool(found.get("buildx")), crane=crane, skopeo=skopeo, tag_listing=bool(crane or skopeo),
            systemd="systemd" in found, arch={"x86_64": "amd64", "aarch64": "arm64"}.get(arch or "", arch), os_name=found.get("os") or None)

    async def refresh_capabilities(self) -> Capabilities:
        """Probe again, for example after installing crane, and tell the browser."""
        if self.state is not ConnectionState.ready:
            raise not_connected()
        self.capabilities = await self._probe()
        self.publish()
        return self.capabilities

    async def _remember(self) -> None:
        values = {"ip": self.ip, "last_username": self.username, "last_connected_at": datetime.now(UTC)}
        try:
            async with Db() as db, db.begin():
                await db.execute(insert(Instance).values(host=self.host, port=self.port, environment="other", **values)
                                 .on_conflict_do_update(index_elements=["host", "port"], set_=values))
        except Exception as exc:  # noqa: BLE001 - only a convenience, never a reason to drop a connection
            log.warning("could not remember %s: %s", self.host_key, type(exc).__name__)

    async def open_terminal(self, request: TerminalRequest) -> TerminalSession:
        password = request.psql.password.get_secret_value() if request.psql and request.psql.password else ""
        if any(ord(character) < 32 or ord(character) == 127 for character in (request.cwd or "") + password):
            raise AppError(ErrorCode.invalid_request, "The folder or password contains control characters.",
                           hint="They cannot be typed into a terminal.")
        inside = None if request.kind == "server" else await container_shell.prepare(self.runner, request)
        name = inside.title if inside else f"{'root' if request.root else self.username}@{self.label or self.host}"
        terminal = TerminalSession(self.id, name, request, self.runner, self.username, inside)
        await terminal.open()
        self._terminal_titles[name] += 1
        if (number := self._terminal_titles[name]) > 1:
            terminal.title = f"{name} ({number})"
        self.terminals[terminal.id] = terminal
        terminal.on_finish(lambda: self.terminals.pop(terminal.id, None))
        self.terminals_opened += 1
        self.record()
        if inside and request.psql:
            login = request.psql
            spawn(audit.record(self, "terminal.psql", inside.container, user=login.username,
                               database=login.database, read_only=login.read_only))
        elif inside:
            spawn(audit.record(self, "terminal.container", inside.container))
        else:
            spawn(audit.record(self, "terminal.opened", terminal.title, root=request.root))
        return terminal

    # --- closing ---

    def _lost(self, exc: Exception | None) -> None:
        if self.state is not ConnectionState.ready:
            return  # failures while connecting are reported by _connect, close() by its caller
        self.close(CloseReason.connection_lost)

    def close(self, reason: CloseReason = CloseReason.user) -> None:
        if self.state in DEAD:
            return
        error = _explain(reason)
        if reason is CloseReason.user and self.connected_at is None:
            reason = CloseReason.login_cancelled
        self.close_reason = reason
        self._shut(ConnectionState.closed, error)
        result = "failed" if reason is CloseReason.connection_lost else "ok"
        spawn(audit.record(self, "disconnect", self.host, result, reason=reason))

    def _shut(self, state: ConnectionState, error: ErrorInfo | None) -> None:
        self._password = self._key = None
        self.closed_at = datetime.now(UTC)
        if self._answer and not self._answer.done():
            self._answer.cancel()
        self._set(state, error=error)
        if self._task and self._task is not asyncio.current_task():
            self._task.cancel()
        self.logs.close()
        for terminal in list(self.terminals.values()):
            terminal.close()
        from app.services.db_sessions import db_sessions

        db_sessions.close_for_connection(self.id)
        if self._ssh:
            self._ssh.close()
        self._runner = None
        self.record()


class _BrowserSession:
    def __init__(self) -> None:
        self.connections: dict[str, InstanceConnection] = {}
        self.sockets = 0
        self.unwatched_since = time.monotonic()  # last tab closed; only meaningful while sockets == 0
        self.active_at = datetime.now(UTC)
        self.announced: datetime | None = None  # the idle deadline browsers were last told
        self.recorded_at = self.active_at


class SessionManager:
    def __init__(self) -> None:
        self.on_ready: list[Callable[[InstanceConnection], Awaitable[None]]] = []
        self._sessions: dict[str, _BrowserSession] = {}
        self._sweeper: asyncio.Task | None = None

    def connections(self, session_id: str) -> list[InstanceConnection]:
        session = self._sessions.get(session_id)
        return [*session.connections.values()] if session else []

    def get(self, session_id: str, cid: str) -> InstanceConnection:
        session = self._sessions.get(session_id)
        if session and (conn := session.connections.get(cid)):
            return conn
        raise AppError(ErrorCode.not_found, "This connection no longer exists.", hint="Connect to the server again.")

    def everywhere(self) -> Iterator[InstanceConnection]:
        """Connections of all browsers, including failed and closed ones that are still listed."""
        for session in list(self._sessions.values()):
            yield from list(session.connections.values())

    def ready_on(self, host_key: str) -> list[InstanceConnection]:
        return [c for c in self.everywhere() if c.host_key == host_key and c.state is ConnectionState.ready]

    def close(self, cid: str, reason: CloseReason) -> None:
        """For the admin panel: any browser's connection. It stays listed there, with the reason."""
        for conn in self.everywhere():
            if conn.id == cid and conn.state not in DEAD:
                return conn.close(reason)
        raise AppError(ErrorCode.not_found, "This connection is already closed.")

    def instance_changed(self, row: Instance) -> None:
        """Show new labels, locations and folders on connections that are already open."""
        for conn in self.everywhere():
            if (conn.host, conn.port) == (row.host, row.port):
                conn.use_instance(row)
                conn.publish()

    def _live(self, session_id: str, host: str, request: ConnectRequest) -> InstanceConnection | None:
        for conn in self.connections(session_id):
            same = (conn.host, conn.port, conn.username) == (host, request.port, request.username)
            if same and conn.state not in DEAD:
                return conn
        return None

    async def connect(self, session_id: str, request: ConnectRequest, source_ip: str | None = None,
                      user_agent: str | None = None) -> InstanceConnection:
        host = hosts.canonical(request.host.strip().strip("[]").rstrip(".").lower())
        if live := self._live(session_id, host, request):
            return live
        key = None
        if request.private_key and (text := request.private_key.get_secret_value()).strip():
            passphrase = request.key_passphrase.get_secret_value() if request.key_passphrase else ""
            key = await private_key.load(text, passphrase)
        conn = InstanceConnection(session_id, host, request, source_ip, user_agent, key)
        if runtime.values.require_name and not conn.nickname:
            raise AppError(ErrorCode.invalid_request, "Enter your name before connecting.",
                           hint="Teammates see it next to your deployments.")
        try:
            await self._admit(conn)
        except AppError as error:
            conn.fail(error)  # an attempt that belongs in the history, although it is not listed
            raise
        if live := self._live(session_id, host, request):  # double click
            return live
        for old in self.connections(session_id):
            if (old.host, old.port, old.username) == (host, request.port, request.username):
                self.remove(old)
        session = self._sessions.setdefault(session_id, _BrowserSession())
        session.connections[conn.id] = conn
        conn.listed = True
        self.touch(session_id)
        conn.record()
        conn.publish()
        conn.start()
        if self._sweeper is None or self._sweeper.done():
            self._sweeper = asyncio.create_task(self._sweep_forever())
        return conn

    async def _admit(self, conn: InstanceConnection) -> None:
        """Resolve the host and check every rule about who may connect where."""
        addresses = await hosts.lookup(conn.host, conn.port)
        async with Db() as db:
            rows = list(await db.scalars(select(Instance).where(Instance.port == conn.port, or_(
                Instance.host.in_([conn.host, *addresses]), Instance.ip.in_(addresses)))))
        # Remembered addresses (row.ip) may be out of date: good enough to refuse, not to grant.
        registered = {row.host for row in rows if row.registered}
        by_name = conn.host in registered
        if runtime.values.only_registered_instances and not by_name:
            # Anyone can make a name that points to a registered server and to another one.
            addresses = [address for address in addresses if address in registered]
            if not addresses:
                raise AppError(ErrorCode.host_not_allowed, "Only servers added by an administrator can be used.",
                               hint="Ask them to add this server in the admin panel.")
        conn.ip = hosts.choose(conn.host, addresses, registered=by_name, registered_addresses=registered)
        rows = [row for row in rows if row.host in (conn.host, conn.ip) or row.ip == conn.ip]
        if not all(row.enabled for row in rows):
            raise AppError(ErrorCode.instance_disabled, "An administrator has turned off access to this server.",
                           hint="Ask them to enable it in the admin panel.")
        if rows:  # an admin's entry counts for every name of the same machine
            conn.use_instance(max(rows, key=lambda row: (row.registered, row.host == conn.host)))
        coordinator.check_login(conn.host_key)

    def remove(self, conn: InstanceConnection) -> None:
        conn.close(CloseReason.user)
        if session := self._sessions.get(conn.session_id):
            session.connections.pop(conn.id, None)
        conn.listed = False
        hub.to_session(conn.session_id, ConnectionRemovedEvent(connection_id=conn.id))

    # --- inactivity ---

    def socket_opened(self, session_id: str) -> None:
        self._sessions.setdefault(session_id, _BrowserSession()).sockets += 1

    def socket_closed(self, session_id: str) -> None:
        if session := self._sessions.get(session_id):
            session.sockets -= 1
            session.unwatched_since = time.monotonic()
            if not session.sockets and not session.connections:
                del self._sessions[session_id]

    def touch(self, session_id: str) -> None:
        """Somebody is using the app: a key, a click or a change, but not polling."""
        if session := self._sessions.get(session_id):
            session.active_at = datetime.now(UTC)
            for conn in session.connections.values():
                if conn.state not in DEAD:
                    conn.last_activity_at = session.active_at
            self._announce(session_id, session)

    def idle_deadline(self, session_id: str) -> datetime | None:
        session = self._sessions.get(session_id)
        return session.active_at + timedelta(minutes=runtime.values.idle_timeout_minutes) if session else None

    def _announce(self, session_id: str, session: _BrowserSession) -> None:
        deadline = self.idle_deadline(session_id)
        if deadline and (not session.announced or abs(deadline - session.announced) > timedelta(seconds=30)):
            session.announced = deadline
            for conn in session.connections.values():
                if conn.state is ConnectionState.ready:
                    conn.publish()

    async def _sweep_forever(self) -> None:
        while self._sessions:
            await asyncio.sleep(SWEEP_SECONDS)
            try:
                for session_id, session in list(self._sessions.items()):
                    self._sweep(session_id, session)
            except Exception:
                log.exception("checking for inactive connections failed")

    def _sweep(self, session_id: str, session: _BrowserSession) -> None:
        now = datetime.now(UTC)
        unwatched = 0 if session.sockets else time.monotonic() - session.unwatched_since
        reason = None
        if unwatched >= runtime.values.session_grace_minutes * 60:
            reason = CloseReason.tab_closed
        elif now >= session.active_at + timedelta(minutes=runtime.values.idle_timeout_minutes):
            reason = CloseReason.idle
        for conn in session.connections.values():
            if reason and not conn.holds:
                conn.close(reason)
        if unwatched > CLOSED_KEPT_SECONDS and all(conn.state in DEAD for conn in session.connections.values()):
            del self._sessions[session_id]
            return
        self._announce(session_id, session)  # an admin may have changed the timeout
        if session.active_at > session.recorded_at and now - session.recorded_at > timedelta(seconds=RECORD_SECONDS):
            session.recorded_at = now
            for conn in session.connections.values():
                if conn.state not in DEAD:
                    conn.record()

    def close_session(self, session_id: str, reason: CloseReason = CloseReason.user) -> None:
        """Close every SSH connection owned by one browser session (logout, revoke, disable)."""
        session = self._sessions.get(session_id)
        if not session:
            return
        for conn in list(session.connections.values()):
            conn.close(reason)
            conn.listed = False
        session.connections.clear()
        if not session.sockets:
            self._sessions.pop(session_id, None)

    async def close_all(self) -> None:
        for conn in self.everywhere():
            conn.close(CloseReason.app_stopped)
        self._sessions.clear()
        if self._sweeper:
            self._sweeper.cancel()
            self._sweeper = None
        if _background:
            await asyncio.wait(set(_background), timeout=5)


sessions = SessionManager()


def _deployment_changed(host_key: str) -> None:
    for conn in sessions.ready_on(host_key):
        conn.publish()


hub.recipients = lambda host_key: ((c.session_id, c.id) for c in sessions.ready_on(host_key))
coordinator.active.on_change = _deployment_changed
