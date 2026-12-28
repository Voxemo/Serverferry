"""The single path for every non-terminal command: `sudo su`, then the script on stdin. If sudo asks for more than
the password, `sudo su` runs once and everything goes through that root shell instead (root_session.py).

Only `sudo su` is used because that is what people here are allowed to run: sudoers may permit `su`,
or even only `su` without arguments, so `su -c ...` or `sudo <command>` cannot be relied on.
There is no PTY, so output stays byte exact and stdout/stderr stay separate.
"""

import asyncio
import math
import re
import secrets
import time
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager, contextmanager, suppress
from dataclasses import dataclass
from enum import Enum
from shlex import quote

import asyncssh

from app.config import settings
from app.errors import AppError
from app.schemas import ErrorCode
from app.ssh.root_session import Ask, RootSession, SudoDialog, answers_refused, open_process

SUDO_TIMEOUT = 25  # a wrong password alone can take a few seconds because of PAM's delay
SEND_TIMEOUT = 60  # a server that takes nothing for this long is stuck
DOWNLOAD_WAIT = 6  # stopping a cancelled one takes a few seconds
PRELUDE = "export LC_ALL=C PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin:/snap/bin:$PATH\n"

# The login user may not signal root processes, so a script that runs until told otherwise gets its own
# process group and a watcher that kills the group when stdin closes. sshd closes stdin when the
# connection drops, so this also cleans up after a lost connection.
# (No `--` before the negative pid: dash does not accept it there.)
STREAM_WRAPPER = """exec 3<&0 </dev/null 2>&1
setsid sh -c %s 3<&- &
p=$!
setsid sh -c 'cat >/dev/null; kill -TERM -'$p' || kill -TERM '$p'; sleep 2; kill -KILL -'$p \
<&3 3<&- >/dev/null 2>&1 &
w=$!
exec 3<&-
wait $p; code=$?
kill -TERM -$w 2>/dev/null || kill -TERM $w 2>/dev/null
exit $code
"""


@dataclass
class CommandResult:
    exit_code: int
    stdout: str
    stderr: str


class Sudo(Enum):
    not_needed = "not_needed"  # logged in as root
    no_password = "no_password"
    password = "password"
    session = "session"  # it also asks for a code, so one root shell stays open


def not_connected() -> AppError:
    return AppError(ErrorCode.not_connected, "The connection to this server is closed.",
                    hint="Connect again. Deployments that were running continue on the server.")


def wrong_sudo_password() -> AppError:
    return AppError(ErrorCode.sudo_wrong_password, "sudo did not accept your password.",
                    hint="It was tried only once. sudo may have another password than SSH: connect again and leave the "
                         "password empty, and you are asked for each one.")


def sudo_password_changed() -> AppError:
    return AppError(ErrorCode.sudo_wrong_password, "sudo no longer accepts your password.",
                    hint="It may have changed since you connected. Disconnect, then connect with the new one.")


def explain_sudo(text: str) -> AppError:
    """Turn what sudo or su printed (LC_ALL=C, so English) into an error people can act on. sudo-rs, which Ubuntu
    has since 25.10, says it differently."""
    detail = text.strip()[-2000:] or None
    if re.search(r"not in the sudoers|not allowed to (execute|run)|may not run sudo|I'm afraid I can't do that", text, re.IGNORECASE):
        return AppError(ErrorCode.sudo_not_permitted, "Your user is not allowed to run sudo su on this server.",
                        hint="Ask an administrator to allow it in sudoers.", detail=detail)
    if re.search(r"incorrect password|sorry, try again|no password was provided|authentication failed, try again"
                 r"|authentication required but not attempted", text, re.IGNORECASE):
        return wrong_sudo_password()
    if re.search(r"must have a tty|terminal is required|no tty present|run from a terminal", text, re.IGNORECASE):
        return AppError(ErrorCode.sudo_unsupported, "sudo on this server only works from a terminal.",
                        hint="Ask an administrator to turn off requiretty for your user.", detail=detail)
    if re.search(r"sudo.*(not found|no such file)", text, re.IGNORECASE):
        return AppError(ErrorCode.sudo_unsupported, "sudo is not installed on this server.",
                        hint="Log in as a user that is already root.", detail=detail)
    return AppError(ErrorCode.sudo_unsupported, "Becoming root with sudo su did not work as expected.",
                    hint="See what the server printed below.", detail=detail or "(nothing was printed)")


@contextmanager
def ssh_errors(conn: asyncssh.SSHClientConnection):
    try:
        yield
    except asyncssh.ChannelOpenError as exc:
        if conn.is_closed():
            raise not_connected() from None
        raise AppError(ErrorCode.channel_limit, "The server refused to open another session.",
                       hint="Close a terminal or log view and try again.", detail=exc.reason) from None
    except (asyncssh.Error, OSError) as exc:
        if isinstance(exc, TimeoutError):
            raise
        raise not_connected() from None


async def _read_until(reader: asyncssh.SSHReader, buffer: bytearray, *tokens: bytes) -> bytes | None:
    """Read until one of the tokens shows up and cut everything up to it. None = end of output."""
    while True:
        for token in tokens:
            if (at := buffer.find(token)) >= 0:
                del buffer[: at + len(token)]
                return token
        data = await reader.read(65536)
        if not data:
            return None
        buffer += data


class RootRunner:
    def __init__(self, conn: asyncssh.SSHClientConnection, sudo: Sudo, password: Callable[[], str | None],
                 session: RootSession | None = None):
        self.connection = conn
        self.session = session
        self.sudo = sudo
        self._password = password
        self._refused: AppError | None = None
        self._commands = asyncio.Semaphore(settings.command_channels)
        self._interactive = asyncio.Semaphore(settings.interactive_channels)
        # Apart from the commands, because a browser may take its time. With the defaults this makes 9 channels.
        self._download = asyncio.Semaphore(1)
        self._sudo_lock = asyncio.Lock()

    @classmethod
    async def create(cls, conn: asyncssh.SSHClientConnection, password: Callable[[], str | None],
                     ask: Ask, own_password: bool = False) -> "RootRunner":
        """Find out once how this user becomes root, checking the password at most once. `ask` gets the answers that
        only the user has. `own_password`: the password is the one of the login, not one given for sudo."""
        try:
            with ssh_errors(conn):
                uid = await conn.run("id -u", stdin=asyncssh.DEVNULL, timeout=SUDO_TIMEOUT)
                if str(uid.stdout).strip() == "0":
                    return cls(conn, Sudo.not_needed, password)
                probe = await conn.run("env LC_ALL=C sudo -k -n su </dev/null", stdin=asyncssh.DEVNULL,
                                       timeout=SUDO_TIMEOUT)
        except asyncssh.TimeoutError as exc:  # sudo is waiting for something it did not say
            raise explain_sudo(str(exc.stderr or "")) from None
        if probe.exit_status == 0:
            return cls(conn, Sudo.no_password, password)
        with ssh_errors(conn):
            dialog = SudoDialog(conn, password, ask, explain_sudo, SUDO_TIMEOUT, own_password)
            proc = await dialog.check()
            if not dialog.asked_user:
                proc.close()  # its shell reads the end of its input and stops
                return cls(conn, Sudo.password, password)
            session = await cls._open_session(conn, dialog, proc, int(str(uid.stdout).strip()))
        return cls(conn, Sudo.session, password, session)

    @staticmethod
    async def _open_session(conn: asyncssh.SSHClientConnection, dialog: SudoDialog, proc: asyncssh.SSHClientProcess,
                            user_id: int) -> RootSession:
        try:
            proc.stdin.write(b"go\n")
            session = await RootSession.open(conn, proc, user_id, SUDO_TIMEOUT)
            if isinstance(session, str) and re.search(r"(password|authentication) is required", session):
                proc.close()  # timestamp_timeout=0: sudo asks everything again
                proc = await dialog.become_root()
                session = await RootSession.open(conn, proc, user_id, SUDO_TIMEOUT)
            if isinstance(session, str):
                error = explain_sudo(session)
                raise answers_refused() if error.info.code is ErrorCode.sudo_wrong_password else error
            return session
        except BaseException:
            proc.close()
            raise

    # --- running scripts ---

    def _check(self) -> None:
        if self.connection.is_closed():
            raise not_connected()
        if self._refused:
            raise self._refused

    async def begin_sudo(self) -> str:
        """The password for one sudo prompt. Every begin_sudo needs an end_sudo. One at a time: if the password
        has changed, only the first prompt gets the wrong one. More could lock the account (pam_faillock)."""
        await self._sudo_lock.acquire()
        try:
            self._check()
            if (password := self._password()) is None:
                raise not_connected()
            return password
        except BaseException:
            self._sudo_lock.release()
            raise

    def end_sudo(self) -> None:
        self._sudo_lock.release()

    def sudo_refused(self) -> None:
        """Nothing on this connection will use the password again."""
        self._refused = sudo_password_changed()

    async def _start(self, script: str) -> tuple[asyncssh.SSHClientProcess, bytearray, bytearray]:
        """Start `script` as root. Also returns output that arrived together with the ready marker."""
        if self.session:
            return await self.session.start(PRELUDE + script), bytearray(), bytearray()
        marker, ready = _marker(), _marker()
        out, err, said = bytearray(), bytearray(), bytearray()
        command = {  # `exec`: see BECOME_ROOT
            Sudo.not_needed: "exec sh",
            # -n: if a password is suddenly required, fail instead of reading the script as a password.
            Sudo.no_password: "exec env LC_ALL=C sudo -k -n su",
            Sudo.password: f"exec env LC_ALL=C sudo -k -S -p {marker.decode()} su",
        }[self.sudo]
        announce = f"printf '\\n%s\\n' {ready.decode()}"
        line = f"{announce}; {announce} >&2; exec sh -c {quote(PRELUDE + script)}\n".encode()
        proc = await open_process(self.connection, command, encoding=None)
        asked = False
        try:
            if self.sudo is Sudo.password:
                async with asyncio.timeout(SUDO_TIMEOUT):
                    while marker not in said:
                        data = await proc.stderr.read(65536)
                        said += data
                        if not data:
                            raise explain_sudo(said.decode(errors="replace"))
                del said[: said.index(marker) + len(marker)]
                err, said = said, bytearray()
                line = f"{await self.begin_sudo()}\n".encode() + line
                asked = True
            async with asyncio.timeout(SUDO_TIMEOUT):
                proc.stdin.write(line)
                seen = err  # kept for the error text, _read_until cuts it on success
                found = await _read_until(proc.stderr, seen, ready + b"\n", marker)
                if found == marker or (found is None and asked and is_wrong_password(seen)):
                    self.sudo_refused()
                    self._check()
                if found is None or await _read_until(proc.stdout, out, ready + b"\n") is None:
                    if self.connection.is_closed():
                        raise not_connected()
                    raise explain_sudo(seen.decode(errors="replace"))
            return proc, out, err
        except TimeoutError:
            proc.close()
            raise explain_sudo((said + err).decode(errors="replace")) from None
        except BaseException:
            proc.close()
            raise
        finally:
            if asked:
                self.end_sudo()

    async def run(self, script: str, *, input: bytes | None = None, timeout: float = 60) -> CommandResult:
        """POSIX sh script as root. Non-zero exit codes are returned, not raised. `timeout` includes the wait
        for a free slot, of which it may take half: a command that starts needs time to finish."""
        self._check()
        began = time.monotonic()
        try:
            async with asyncio.timeout(timeout / 2):
                await self._commands.acquire()
        except TimeoutError:
            raise AppError(ErrorCode.command_timeout, "Other commands on this server are taking too long.",
                           hint="Try again in a moment.") from None
        try:
            return await self._run(script, input, timeout - (time.monotonic() - began))
        finally:
            self._commands.release()

    async def _run(self, script: str, input: bytes | None, timeout: float) -> CommandResult:
        # `timeout` on the server as well: closing the channel cannot stop a root process.
        guarded = (f"s={quote(script)}\ncommand -v timeout >/dev/null && "
                   f'exec timeout -k 5 {math.ceil(timeout) + 2} sh -c "$s"\nexec sh -c "$s"')
        self._check()
        with ssh_errors(self.connection):
            proc, out, err = await self._start(guarded)

            async def feed() -> None:
                with suppress(BrokenPipeError, ConnectionError):  # the script may ignore its input
                    if input:
                        proc.stdin.write(input)
                        await proc.stdin.drain()
                    proc.stdin.write_eof()

            try:
                async with asyncio.timeout(timeout):
                    rest_out, rest_err, _ = await asyncio.gather(proc.stdout.read(), proc.stderr.read(), feed())
                    await proc.wait_closed()
            except TimeoutError:
                raise AppError(ErrorCode.command_timeout, f"The server did not finish within {timeout:.0f} seconds.",
                               hint="It may be busy. Try again in a moment.") from None
            finally:
                proc.close()
        if proc.returncode is None:
            raise not_connected()
        return CommandResult(proc.returncode, _text(out + rest_out), _text(err + rest_err))

    async def feed(self, script: str, chunks: AsyncIterator[bytes], *, timeout: float = 300) -> CommandResult:
        """Like `run`, with input of any size that arrives while it is sent. The script only sees that its input ends,
        never why, so the last chunk must show it that everything has come. `timeout`: how long it may take after that."""
        self._check()
        async with self.download_slot():
            with ssh_errors(self.connection):
                proc, out, err = await self._start(script)
                output = asyncio.gather(proc.stdout.read(), proc.stderr.read(), proc.wait_closed())
                sender = asyncio.create_task(self._send(proc, chunks))
                try:
                    await asyncio.wait({sender, output}, return_when=asyncio.FIRST_COMPLETED)
                    if sender.done():
                        sender.result()
                    async with asyncio.timeout(timeout):
                        rest_out, rest_err, _ = await output
                except TimeoutError:
                    raise AppError(ErrorCode.command_timeout, "The server took too long to store what was sent.",
                                   hint="Its disk or the connection may be busy. Try again in a moment.") from None
                finally:
                    sender.cancel()
                    await asyncio.gather(sender, return_exceptions=True)
                    if not output.done():  # let it clean up
                        with suppress(asyncssh.Error, OSError, RuntimeError):
                            proc.stdin.write_eof()
                            async with asyncio.timeout(4):
                                await output
                    proc.close()
                    await asyncio.gather(output, return_exceptions=True)
        if proc.returncode is None:
            raise not_connected()
        return CommandResult(proc.returncode, _text(out + rest_out), _text(err + rest_err))

    @staticmethod
    async def _send(proc: asyncssh.SSHClientProcess, chunks: AsyncIterator[bytes]) -> None:
        async for chunk in chunks:
            try:
                proc.stdin.write(chunk)
                async with asyncio.timeout(SEND_TIMEOUT):
                    await proc.stdin.drain()
            except (BrokenPipeError, ConnectionError):  # the script has ended, and says why
                return
        with suppress(BrokenPipeError, ConnectionError):
            proc.stdin.write_eof()

    @asynccontextmanager
    async def stream(self, script: str, *, download: bool = False) -> AsyncIterator[AsyncIterator[bytes]]:
        """Merged stdout+stderr as it arrives. Leaving the context kills the remote process."""
        self._check()
        async with self.download_slot() if download else self.interactive_slot():
            with ssh_errors(self.connection):
                proc, out, _ = await self._start(STREAM_WRAPPER % quote(script))

            async def chunks() -> AsyncIterator[bytes]:
                if out:
                    yield bytes(out)
                with ssh_errors(self.connection):
                    while data := await proc.stdout.read(32768):
                        yield data
                    await proc.wait_closed()
                if proc.returncode is None:
                    raise not_connected()

            output = chunks()
            try:
                yield output
            finally:
                try:
                    with suppress(asyncssh.Error, OSError, RuntimeError):
                        await output.aclose()
                        proc.stdin.write_eof()
                        async with asyncio.timeout(4):
                            while await proc.stdout.read(65536):
                                pass
                finally:
                    proc.close()

    @asynccontextmanager
    async def download_slot(self) -> AsyncIterator[None]:
        self._check()
        try:
            async with asyncio.timeout(DOWNLOAD_WAIT):
                await self._download.acquire()
        except TimeoutError:
            raise AppError(ErrorCode.channel_limit, "A download from or upload to this server is already running.",
                           hint="Wait until it has finished, or cancel it.") from None
        try:
            yield
        finally:
            self._download.release()

    @asynccontextmanager
    async def interactive_slot(self) -> AsyncIterator[None]:
        self._check()
        if self._interactive.locked():
            raise AppError(ErrorCode.channel_limit,
                           f"{settings.interactive_channels} terminals and log views are already open on this server.",
                           hint="Close one and try again.")
        async with self._interactive:
            yield


def is_wrong_password(text: bytes | bytearray) -> bool:
    return explain_sudo(text.decode(errors="replace")).info.code is ErrorCode.sudo_wrong_password


def _marker() -> bytes:
    return b"serverferry-" + secrets.token_hex(12).encode()


def _text(data: bytes | bytearray) -> str:
    return data.decode("utf-8", "surrogateescape")
