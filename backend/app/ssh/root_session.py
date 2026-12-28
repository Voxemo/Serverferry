"""One root session for the whole connection, for servers where `sudo su` asks for a verification code.

A code works once and only the user has it, so `sudo su` cannot run again for every command. Here it runs once and
that root shell stays open. It takes orders on its stdin and starts every command and terminal:

- A command gets an SSH channel of its own that runs as the login user and only passes bytes on, through named
  pipes that the root shell makes for it. So input, output, errors and exit code stay separate and exact.
- A terminal gets an SSH channel with a PTY, which a root shell then takes over as its controlling terminal.

Scripts reach the root shell only through its own stdin, so nobody who lacks the code can start one.
"""

import asyncio
import re
import secrets
import time
from collections.abc import Awaitable, Callable
from contextlib import suppress
from shlex import quote

import asyncssh

from app.errors import AppError
from app.schemas import ChallengeField, ErrorCode
from app.ssh.auth_client import is_password_prompt

Ask = Callable[[str | None, list[ChallengeField]], Awaitable[list[str]]]

QUIET = 0.7  # a line without an end that stays like this is a question
ANSWER_TIMEOUT = 60  # after the user answered: the server may wait for a confirmation on their phone
ORDER_TIMEOUT = 15
PLACE_WAIT = 8  # longer than a command that was given up lives on, see `guarded` in root_runner.py
MAX_ANSWERS = 6
REFUSED = re.compile(r"sorry, try again|incorrect|no password was provided|authentication fail(?:ure|ed)", re.IGNORECASE)
SUDO_RS = re.compile(r"^\[sudo[^]]*\] ?")  # ignores SUDO_PROMPT and asks "[sudo: authenticate] Password:"
# What sudo says the first time somebody uses it.
LECTURE = re.compile(r"We trust you have received the usual lecture.*?great responsibility\.\s*"
                     r"(For security reasons, the password you type will not be visible\.)?", re.DOTALL)
TTY = re.compile(rb"\x02tty (/dev/pts/\d+)\r?\n")

# Files in here have names nobody can guess, and are gone as soon as both sides have opened them.
AGENT = """exec 2>/dev/null; unset TMOUT
B=$(mktemp -d /run/serverferry-XXXXXX || mktemp -d) && chmod 711 "$B" || exit 1
trap 'for p in "$B"/*/pid; do [ -f "$p" ] && kill -KILL -$(cat "$p"); done; rm -rf "$B"' EXIT
trap 'exit 1' HUP INT TERM PIPE
"""

# As root, with the job's folder in $1. The order of opening is the same on both sides, or they would wait for ever.
COMMAND_JOB = """echo $$ >"$1/pid"; exec <"$1/in" >"$1/out" 2>"$1/err" 3>"$1/code"
s=$(cat "$1/run"); rm -rf "$1"
sh -c "$s" 3>&-; echo $? >&3
"""
# As the login user. Every process closes what it does not use: a pipe only ends when nobody holds it any more.
COMMAND_CHANNEL = """read -r d && exec 7<&0 3>"$d/in" 4<"$d/out" 5<"$d/err" 6<"$d/code" || exit 125
cat <&7 >&3 4<&- 5<&- 6<&- 2>/dev/null & i=$!
cat <&4 3>&- 5<&- 6<&- 7<&- & o=$!
cat <&5 >&2 3>&- 4<&- 6<&- 7<&- & e=$!
exec </dev/null 3>&- 4<&- 5<&- 7<&-
read -r code <&6; wait $o $e; kill $i 2>/dev/null; exit ${code:-137}
"""

# setsid -c makes the terminal in $2 the controlling one of a new session and takes it from the login user's, which
# only root can do. Resizing, Ctrl+C and hanging up then reach the root shell like in any other terminal.
TERMINAL_JOB = """echo $$ >"$1/pid"; exec 3>"$1/code"
s=$(cat "$1/run"); rm -rf "$1"; unset LC_ALL
TERM=xterm-256color setsid -c sh -c "$s" <"$2" >"$2" 2>&1 3>&-; echo $? >&3
"""
TERMINAL_CHANNEL = """stty -echo; printf '\\002tty %s\\n' "$(tty)"; read -r d || exit 125; stty echo
read -r code <"$d/code"; exit ${code:-137}
"""


# A shell of the login user must not keep the input of the root shell: whatever else runs as that user could write commands
# into it through /proc, without knowing the code. So other sudo commands start with `exec`. Not this one: without a
# terminal sudo remembers its answers for the parent process, which has to stay the same. It stays, but lets go of the input.
# `&` makes everything below ignore Ctrl+C, unless env can undo that or bash has job control. A shell with neither
# (busybox) keeps the input.
BECOME_ROOT = """if env --default-signal=INT true 2>/dev/null; then reset="env --default-signal=INT,QUIT"
elif [ -n "$BASH_VERSION" ]; then reset=; set -m
else sudo -n su; exit
fi
exec 3<&0
$reset sudo -n su <&3 3<&- &
exec </dev/null >/dev/null 2>&1 3<&-
wait $!
"""


def answers_refused() -> AppError:
    return AppError(ErrorCode.sudo_wrong_password, "sudo did not accept your password or code.",
                    hint="Nothing was tried twice. A code works once, so if you used it to log in, wait for the next one. "
                         "Then connect again.")


def _token() -> bytes:
    return b"serverferry-" + secrets.token_hex(12).encode()


async def open_process(conn: asyncssh.SSHClientConnection, command: str, **options) -> asyncssh.SSHClientProcess:
    """`create_process`, for a server where all places (MaxSessions) are taken. sshd frees the place of a closed channel
    only when its processes have ended, which is later than we count it as free. A refused channel has run nothing and
    seen no password, so asking again is safe."""
    until, pause = time.monotonic() + PLACE_WAIT, 0.05
    while True:
        try:
            return await conn.create_process(command, **options)
        except asyncssh.ChannelOpenError:
            if conn.is_closed() or time.monotonic() + pause > until:
                raise
        await asyncio.sleep(pause)
        pause = min(pause * 2, 0.5)


class SudoDialog:
    """Answers what sudo asks: the password by itself, once, and anything else through the user."""

    def __init__(self, conn: asyncssh.SSHClientConnection, password: Callable[[], str | None], ask: Ask,
                 explain: Callable[[str], AppError], timeout: float, own_password: bool = False):
        self._conn = conn
        self._password = password
        self._ask = ask
        self._explain = explain
        self._timeout = timeout
        self._own_password = own_password  # it is the user's own, so not what sudo wants if it asks for root's
        self.asked_user = 0

    async def check(self) -> asyncssh.SSHClientProcess:
        """`sudo -v`, which says clearly when all questions are answered. The process returned waits for `go` and
        then becomes root in the same place, where sudo normally still knows the answers."""
        prompt, ready = _token(), _token()
        script = f"sudo -k; sudo -S -v && echo {ready.decode()} >&2 && read -r go || exit\n{BECOME_ROOT}"
        proc = await self._start(prompt, f"sh -c {quote(script)}")
        try:
            await self._talk(proc, prompt, ready=ready + b"\n")
            return proc
        except BaseException:
            proc.close()
            raise

    async def become_root(self) -> asyncssh.SSHClientProcess:
        """`sudo su` itself, for servers that never remember the answers. There is no sign that it has all it wants, so
        the number of answers must be known: whatever is written too early would count as a wrong code."""
        prompt = _token()
        proc = await self._start(prompt, "sudo -k -S su")
        try:
            await self._talk(proc, prompt, answers=self.answers,
                             note="This server asks a second time. Wait for a new code if yours was already used.")
            return proc
        except BaseException:
            proc.close()
            raise

    async def _start(self, prompt: bytes, command: str) -> asyncssh.SSHClientProcess:
        # Unlike -p, SUDO_PROMPT only replaces questions for the password, so others keep their own text. sudo writes
        # whose password it wants for %p: root's with `Defaults targetpw` (normal on SUSE) or `rootpw`.
        return await open_process(self._conn, f"exec env LC_ALL=C SUDO_PROMPT={prompt.decode()}-%p: {command}", encoding=None)

    async def _talk(self, proc: asyncssh.SSHClientProcess, prompt: bytes, *, ready: bytes | None = None,
                    answers: int = 0, note: str | None = None) -> None:
        said = bytearray()  # since the last answer
        self.answers, asked_user, password_used = 0, 0, False
        clock = asyncio.get_running_loop()
        deadline = clock.time() + self._timeout
        question_for = re.compile(prompt + rb"-([^:\n]*):")
        while ready or self.answers < answers:
            text = said.decode(errors="replace")
            open_line = text.rsplit("\n", 1)[-1].strip()
            try:
                async with asyncio.timeout_at(min(deadline, clock.time() + QUIET) if open_line else deadline):
                    data = await proc.stderr.read(65536)
            except TimeoutError:
                if not open_line:
                    raise self._explain(text) from None
                question, of_root = SUDO_RS.sub("", open_line), False
            else:
                said += data
                if ready and ready in said:
                    self.asked_user = asked_user
                    return
                if not data:
                    error = self._explain(text)
                    refused = error.info.code is ErrorCode.sudo_wrong_password
                    raise answers_refused() if refused and asked_user else error
                if not (asked := question_for.search(said)):
                    continue
                text, question = said[:asked.start()].decode(errors="replace"), None
                of_root = asked[1] == b"root"
            if self.answers and REFUSED.search(text):
                raise answers_refused() if asked_user else self._explain(text)
            if self.answers >= MAX_ANSWERS:
                raise answers_refused()
            wants_password = is_password_prompt(question) if question else not password_used
            usable = wants_password and not password_used and not (of_root and self._own_password)
            password = self._password() if usable else None
            if password is None:
                asked_user += 1
                context = (text.strip().removesuffix(open_line) if question else text)
                context = LECTURE.sub("", context).strip()[-600:]
                context = "\n".join(filter(None, (
                    context, note, "This server wants the password of root here, not yours." if of_root else None)))
                answer = (await self._ask(context or None, [ChallengeField(
                    prompt="Password of root" if wants_password and of_root
                    else "Password for sudo" if wants_password and question in (None, "Password:")
                    else question or "Verification code for sudo",
                    echo=False)]))[0]
                deadline = clock.time() + ANSWER_TIMEOUT
            else:
                answer = password
                deadline = clock.time() + self._timeout
            password_used = password_used or wants_password
            said.clear()
            self.answers += 1
            proc.stdin.write(f"{answer}\n".encode())
        self.asked_user = asked_user


class RootSession:
    def __init__(self, conn: asyncssh.SSHClientConnection, proc: asyncssh.SSHClientProcess, user_id: int):
        self._conn = conn
        self._proc = proc
        self._user_id = user_id
        self._lock = asyncio.Lock()
        self._watcher: asyncio.Task[None] | None = None

    @classmethod
    async def open(cls, conn: asyncssh.SSHClientConnection, proc: asyncssh.SSHClientProcess, user_id: int,
                   timeout: float) -> "RootSession | str":
        """Take over a `sudo su` that has all its answers. Returns what it printed if there is no root shell."""
        ready = _token()
        # The first line is for the shell that `su` starts, whatever that is. From then on it is a plain sh.
        announce = f"printf '\\n%s\\n' {ready.decode()}; exec sh"
        proc.stdin.write(f"exec sh -c {quote(announce)}\n".encode())
        out = bytearray()
        try:
            async with asyncio.timeout(timeout):
                while ready + b"\n" not in out:
                    if not (data := await proc.stdout.read(65536)):
                        return (await proc.stderr.read()).decode(errors="replace") or " "
                    out += data
        except TimeoutError:
            return " "
        session = cls(conn, proc, user_id)
        proc.stdin.write(AGENT.encode())
        session._watcher = asyncio.create_task(session._watch())
        return session

    async def _watch(self) -> None:
        """Without the root shell the connection is of no use, and only the user can open another."""
        with suppress(asyncssh.Error, OSError):
            await self._proc.wait_closed()
        self._conn.close()

    async def _order(self, pipes: str, job: str, script: str, tty: str = "") -> str:
        """Let the root shell start a job that waits for its channel. Returns the folder with its pipes."""
        name = secrets.token_hex(16)
        # Not started with `&`: a shell makes such jobs ignore Ctrl+C for good. The first setsid makes the second the
        # leader of a process group, and as such it goes to the background by itself.
        order = f"""d="$B/{name}"; mkdir -m 711 "$d" && (cd "$d" && mkfifo -m 600 {pipes} && chown {self._user_id} {pipes} &&
umask 077 && printf %s {quote(script)} >run) &&
setsid setsid sh -c {quote(job)} sh "$d" {quote(tty)} </dev/null >/dev/null; printf '%s %s %s\\n' {name} $? "$d"
"""
        async with self._lock:
            try:
                async with asyncio.timeout(ORDER_TIMEOUT):
                    self._proc.stdin.write(order.encode())
                    while True:
                        line = await self._proc.stdout.readline()
                        if not line:
                            raise AppError(ErrorCode.not_connected, "The root session on this server has ended.",
                                           hint="Connect again. Deployments that were running continue on the server.")
                        got, _, rest = line.decode(errors="replace").rstrip("\n").partition(" ")
                        if got == name:  # an older one belongs to an order that was given up
                            break
            except BaseException as exc:
                with suppress(OSError, asyncssh.Error):  # nobody will come for it
                    self._proc.stdin.write(f'kill -KILL -$(cat "$B/{name}/pid"); rm -rf "$B/{name}"\n'.encode())
                if isinstance(exc, TimeoutError):
                    raise AppError(ErrorCode.command_timeout, "The root session on this server does not answer.",
                                   hint="Try again in a moment, or disconnect and connect again.") from None
                raise
        code, _, folder = rest.partition(" ")
        if code != "0" or not folder.startswith("/"):
            raise AppError(ErrorCode.command_failed, "The server could not start this command.",
                           hint="Its disk may be full: a small temporary folder in /run is needed.")
        return folder

    async def start(self, script: str) -> asyncssh.SSHClientProcess:
        """`script` as root. The process behaves as if it ran the script itself."""
        proc = await open_process(self._conn, f"sh -c {quote(COMMAND_CHANNEL)}", encoding=None)
        try:
            folder = await self._order("in out err code", COMMAND_JOB, script)
            proc.stdin.write(f"{folder}\n".encode())
            return proc
        except BaseException:
            proc.close()
            raise

    async def start_terminal(self, script: str, cols: int, rows: int) -> asyncssh.SSHClientProcess:
        """`script` as root in a terminal."""
        proc = await open_process(
            self._conn, f"sh -c {quote(TERMINAL_CHANNEL)}", term_type="xterm-256color", term_size=(cols, rows),
            encoding=None, stderr=asyncssh.STDOUT)
        try:
            out = bytearray()
            async with asyncio.timeout(ORDER_TIMEOUT):
                while not (found := TTY.search(out)):
                    if not (data := await proc.stdout.read(4096)):
                        raise AppError(ErrorCode.command_failed, "The server could not open a terminal.",
                                       detail=out.decode(errors="replace").strip()[-500:] or None)
                    out += data
            folder = await self._order("code", TERMINAL_JOB, script, found[1].decode())
            proc.stdin.write(f"{folder}\n".encode())
            return proc
        except TimeoutError:
            proc.close()
            raise AppError(ErrorCode.command_timeout, "The server did not open a terminal in time.",
                           hint="Try again in a moment.") from None
        except BaseException:
            proc.close()
            raise
