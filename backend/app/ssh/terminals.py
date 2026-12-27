"""Interactive shells. They live on the server connection, not on the browser socket."""

import asyncio
import re
import secrets
from collections.abc import Callable
from contextlib import suppress
from shlex import quote

import asyncssh

from app.errors import AppError
from app.schemas import Terminal, TerminalRequest
from app.ssh.container_shell import ContainerCommand
from app.ssh.output import Broadcast
from app.ssh.root_runner import RootRunner, Sudo, is_wrong_password, not_connected, ssh_errors
from app.ssh.root_session import open_process

ESCAPES = re.compile(rb"\x1b(?:\][^\x07\x1b]*(?:\x07|\x1b\\)|\[[0-9;?>=]*[ -/]*[@-~]|[@-Z\\-_])")
PROMPT_END = re.compile(rb"[#$%>\xaf\x9c]\s*$")  # the last two end the UTF-8 for ❯ and ➜
# Programs ask the terminal questions (cursor position, colours...). Replaying them would make the
# browser answer again, which types garbage into the shell.
QUERIES = re.compile(rb"\x1b\[[>=?]?[0-9;]*[cn]|\x1b\[[>?]?[0-9;]*\$p|\x1b\]1[0-9];\?(?:\x07|\x1b\\)|\x1b\[>[0-9]*q")
START_TIMEOUT = 15
SUDO_ANSWER_TIMEOUT = 25

# When a window with `sudo su` disappears, sudo with `use_pty` (default since 1.9.14) and su do not pass the
# hangup on, and a root shell stays behind for ever. Likewise `docker exec` leaves its process running in the
# container. This runs detached as root for as long as the terminal lives, notices that it lost its terminal
# (tty_nr 0) or ended, and cleans up. It also works when the connection drops or this app dies. The terminal
# is recognised by its token, read from stdin so that this script does not match itself.
HANGUP_GUARD = r"""read -r T; export T
setsid sh -c '
  tries=0
  until pid=$(pgrep -o -f -- "$T"); do tries=$((tries + 1)); [ $tries -lt 20 ] || exit; sleep 0.5; done
  while [ -r /proc/$pid/stat ]; do
    read -r _ _ _ _ _ _ tty _ </proc/$pid/stat
    if [ "$tty" = 0 ]; then
      for p in $(pgrep -f -- "$T"); do
        read -r _ _ _ _ _ sid _ </proc/$p/stat && pkill -HUP -s "$sid"
      done
      break
    fi
    sleep 3
  done
  for signal in HUP KILL; do
    for p in $(grep -lsF -- "SERVERFERRY_TERMINAL=$T" /proc/[0-9]*/environ); do
      p=${p#/proc/}; kill -$signal ${p%/environ}
    done
    sleep 2
  done' </dev/null >/dev/null 2>&1 &
"""


class TerminalSession(Broadcast):
    def __init__(self, connection_id: str, title: str, request: TerminalRequest, runner: RootRunner,
                 username: str, inside: ContainerCommand | None = None):
        super().__init__()
        self.id = secrets.token_urlsafe(9)
        self.connection_id = connection_id
        self.title = title
        self.root = request.root or inside is not None
        self.opened: asyncio.Future[None] = asyncio.get_running_loop().create_future()
        self._request = request
        self._runner = runner
        self._username = username
        self._inside = inside
        self._process: asyncssh.SSHClientProcess | None = None
        self._task: asyncio.Task[None] | None = None
        self._guard: asyncio.Task[None] | None = None
        self._user_typed = False
        self._received = 0
        self._tail = b""  # end of the server's output, also while it is hidden from the browser

        # Unique text to look for in the output, so nothing else can trigger an answer. It starts with a
        # control character, so ordinary output never looks like its start and is not held back.
        self._token = secrets.token_hex(12)
        self._sudo_prompt = b"\x02" + self._token.encode() if (
            self.root and runner.sudo in (Sudo.no_password, Sudo.password)) else None
        self._sudo_answered = False
        self._sudo_echo = False  # hide what shows while the password goes in, up to the new line after it
        self._sudo_waiting = False  # for our turn to use the password
        self._sudo_checking = False  # it was sent and we hold the turn until it is clear whether it was right
        self._sudo_refused = False
        self._sudo_said = b""
        self._sudo_timer: asyncio.TimerHandle | None = None
        self._held = b""

        # Container shells: everything before the program starts is hidden, and what the user types is kept back.
        # Without the mark we are still in the server's own root shell.
        # The same for a terminal that the open root session takes over.
        self._session = runner.session if self.root else None
        self._start_mark = b"\x02start-" + self._token.encode() + b"\r\n" if inside or self._session else None
        self._hidden = b""
        self._early_input = b""
        self._started = asyncio.Event()

        # psql: its first output is the password prompt, or it does not ask.
        self._psql_password = request.psql.password if request.psql else None
        self._psql_prompt = f"Password for user {request.psql.username}: ".encode() if request.psql else b""
        self._psql_output = b""

    def to_schema(self) -> Terminal:
        return Terminal(id=self.id, connection_id=self.connection_id, title=self.title, root=self.root,
                        kind=self._request.kind, container_id=self._request.container_id if self._inside else None)

    def on_finish(self, callback: Callable[[], object]) -> None:
        assert self._task
        self._task.add_done_callback(lambda _: callback())

    async def open(self) -> None:
        self._task = asyncio.create_task(self._run())
        await asyncio.shield(self.opened)

    def replay(self) -> tuple[bytes, asyncio.Queue[bytes | None]]:
        recent, queue = self.subscribe()
        return QUERIES.sub(b"", recent), queue

    async def write(self, data: bytes) -> None:
        """What the user types."""
        if self._start_mark or self._sudo_waiting or self._sudo_checking:
            # a key now would end up in our own command line, or in the password
            self._early_input = (self._early_input + data)[:4096]
            return
        self._user_typed = True
        await self._type(data)

    async def _type(self, data: bytes) -> None:
        if self._process:
            with suppress(BrokenPipeError, ConnectionError, asyncssh.Error):
                self._process.stdin.write(data)
                await self._process.stdin.drain()

    def resize(self, cols: int, rows: int) -> None:
        if self._process:
            with suppress(asyncssh.Error, OSError):
                self._process.change_terminal_size(cols, rows)

    def close(self) -> None:
        if self._task:
            self._task.cancel()  # closes the channel, which hangs up the PTY

    async def _run(self) -> None:
        conn = self._runner.connection
        command = None
        if self._sudo_prompt:
            command = f"exec sudo -k -p {self._sudo_prompt.decode()} su"
        elif self._inside:
            command = self._start_command()
        try:
            async with self._runner.interactive_slot():
                size = self._request.cols, self._request.rows
                with ssh_errors(conn):
                    if self._session:
                        script = command or f"printf '\\002%s\\n' start-{self._token}; su; exit $?"
                        self._process = await self._session.start_terminal(script, *size)
                    else:
                        self._process = await open_process(
                            conn, command, term_type="xterm-256color", term_size=size, encoding=None,
                            stderr=asyncssh.STDOUT)
                self.opened.set_result(None)
                if self._sudo_prompt or self._inside or self._session:
                    self._guard = asyncio.create_task(self._start_guard())
                typing = asyncio.create_task(self._type_first_lines())
                try:
                    with suppress(asyncssh.Error, OSError):
                        while data := await self._process.stdout.read(32768):
                            await self._receive(data)
                    if self._sudo_checking and is_wrong_password(self._tail):
                        self._runner.sudo_refused()
                    await self._show_hidden()
                finally:
                    self._sudo_done()
                    self._forget_psql_password()
                    self._process.close()
                    typing.cancel()
        except Exception as exc:  # noqa: BLE001 - handed to whoever awaits `opened`
            if not self.opened.done():
                self.opened.set_exception(exc)
        finally:
            if not self.opened.done():  # cancelled because the connection is closing
                self.opened.set_exception(not_connected())
            await self.finish()

    async def _start_guard(self) -> None:
        with suppress(AppError):  # without it only the clean-up after closing is missing
            await self._runner.run(HANGUP_GUARD, input=self._token.encode() + b"\n")

    # --- output, before the browser sees it ---

    async def _receive(self, data: bytes) -> None:
        self._received += len(data)
        checking = self._sudo_checking
        data = await self._answer_sudo(data)
        self._tail = (self._tail + data)[-2000:]
        if checking and self._sudo_checking:
            self._watch_sudo(data)
        if data := self._answer_psql(self._skip_to_start(data)):
            await self.publish(data)

    async def _answer_sudo(self, data: bytes) -> bytes:
        """Answer sudo's password prompt once and keep our unique text away from the browser."""
        if not self._sudo_prompt:
            return data
        if self._sudo_echo:
            _, end, data = data.partition(b"\n")
            if not end:
                return b""
            self._sudo_echo = False
        data = self._held + data
        self._held = b""
        if self._sudo_prompt in data:
            before, after = data.split(self._sudo_prompt, 1)
            # sudo-rs writes `[sudo: <our text>] Password: `
            before, after = before.removesuffix(b"[sudo: "), after.removeprefix(b"] Password: ")
            password = await self._sudo_password()
            if password is None:  # wrong or gone: from here on it is a normal prompt for the user
                return before + f"[sudo] password for {self._username}: ".encode() + await self._answer_sudo(after)
            assert self._process
            self._process.stdin.write(password.encode() + b"\n")
            self._sudo_echo = True
            return before
        for size in range(min(len(self._sudo_prompt) - 1, len(data)), 0, -1):
            if data.endswith(self._sudo_prompt[:size]):
                self._held = data[-size:]
                return data[:-size]
        return data

    async def _sudo_password(self) -> str | None:
        if self._sudo_answered:  # it asks again, so ours was wrong
            self._runner.sudo_refused()
            self._sudo_refused = True
            self._early_input = b""
            self._sudo_done()
            return None
        self._sudo_answered = self._sudo_waiting = True
        try:
            password = await self._runner.begin_sudo()
        except AppError:  # another command has just found out that it is wrong
            self._sudo_refused = True
            self._early_input = b""
            return None
        finally:
            self._sudo_waiting = False
        self._sudo_checking = True
        self._sudo_done_in(SUDO_ANSWER_TIMEOUT)
        return password

    def _watch_sudo(self, data: bytes) -> None:
        """A shell prompt means that the password was right. So does other text, unless sudo asks again."""
        self._sudo_said += data
        lines = ESCAPES.sub(b"", self._sudo_said).strip().rsplit(b"\n", 1)
        if PROMPT_END.search(lines[-1]):
            self._sudo_done()
        elif lines[-1]:
            self._sudo_done_in(1)

    def _sudo_done_in(self, seconds: float) -> None:
        if self._sudo_timer:
            self._sudo_timer.cancel()
        self._sudo_timer = asyncio.get_running_loop().call_later(seconds, self._sudo_done)

    def _sudo_done(self) -> None:
        """Let the next command use the password, and pass on what the user typed meanwhile."""
        if self._sudo_timer:
            self._sudo_timer.cancel()
        if not self._sudo_checking:
            return
        self._sudo_checking = False
        self._runner.end_sudo()
        if self._early_input and not self._start_mark and self._process:
            self._user_typed = True
            with suppress(OSError, asyncssh.Error):
                self._process.stdin.write(self._early_input)
            self._early_input = b""

    def _skip_to_start(self, data: bytes) -> bytes:
        if not self._start_mark:
            return data
        self._hidden += data
        _, mark, after = self._hidden.partition(self._start_mark)
        if not mark:
            return b""
        self._hidden, self._start_mark = b"", None
        self._started.set()
        return after

    async def _show_hidden(self) -> None:
        """The program never started: show what happened instead."""
        if self._hidden:
            hidden, self._hidden = self._hidden, b""
            await self.publish(hidden)

    async def _give_up(self, why: str) -> None:
        """The mark stays set, so nothing the user typed or types can reach the server's root shell."""
        await self._show_hidden()
        await self.publish(f"\r\n[{why}]\r\n".encode())
        self.close()

    def _answer_psql(self, data: bytes) -> bytes:
        """Type the database password if, and only if, psql's first words are its password prompt.
        psql turns the echo off before it prints the prompt, so the password never comes back."""
        if not self._psql_password or not data:
            return data
        data = self._psql_output = self._psql_output + data
        if data.startswith(self._psql_prompt):
            assert self._process
            self._process.stdin.write(self._psql_password.get_secret_value().encode() + b"\n")
        elif self._psql_prompt.startswith(data):
            return b""  # the rest is still on its way
        self._forget_psql_password()
        return data

    def _forget_psql_password(self) -> None:
        self._psql_password, self._psql_output = None, b""
        if self._request.psql:
            self._request.psql.password = None

    # --- typing on the user's behalf ---

    def _start_command(self) -> str:
        assert self._inside
        path = "PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin:/snap/bin:$PATH"
        # In two pieces, so the echo of this line is not mistaken for the real thing.
        mark = f'start-"{self._token[:12]}""{self._token[12:]}"'
        script = f'export {path}; printf "\\002%s\\n" {mark}; {self._inside.script(self._token)}'
        return f"exec sh -c {quote(script)}"

    async def _type_first_lines(self) -> None:
        """Start the container shell or go to the project folder, then type the suggested command without
        Enter. Typed like a person would, because sudoers may allow nothing but a plain `sudo su`. If the
        folder is gone, the shell's own message says so and it stays where it is."""
        if self._inside and self._sudo_prompt:
            if not await self._prompt_is_ready():
                return await self._give_up(
                    "sudo no longer accepts your password. Disconnect, then connect with the new one."
                    if self._sudo_refused else "The server's root shell did not get ready in time. Try again.")
            await self._type(f" {self._start_command()}\r".encode())
        if self._inside or self._session:
            try:
                await asyncio.wait_for(self._started.wait(), START_TIMEOUT)
            except TimeoutError:
                return await self._give_up(f"This did not start {'in the container ' if self._inside else ''}in time. "
                                           "Try again.")
            if self._early_input:
                early, self._early_input = self._early_input, b""
                return await self.write(early)
        if self._request.cwd and not self._inside and await self._prompt_is_ready():
            await self._type(f"cd -- {quote(self._request.cwd)}\r".encode())
        if self._request.prefill and await self._prompt_is_ready():
            await self._type(self._request.prefill.encode())

    async def _prompt_is_ready(self) -> bool:
        """Wait until output is quiet and ends in a shell prompt. False = the user is typing already, sudo said
        no, or no prompt was recognised in time."""
        seen, quiet, waited = -1, 0, 0.0
        while waited < START_TIMEOUT:
            await asyncio.sleep(0.1)
            if self._user_typed or self._sudo_refused:
                return False
            if self._sudo_waiting or self._sudo_checking:
                continue
            waited += 0.1
            quiet = quiet + 1 if self._received == seen else 0
            seen = self._received
            last_line = ESCAPES.sub(b"", self._tail).rsplit(b"\n", 1)[-1].strip()
            unusual_prompt = quiet >= 30 and last_line and not last_line.endswith(b":")
            if (quiet >= 3 and PROMPT_END.search(last_line)) or unusual_prompt:
                return True
        return False
