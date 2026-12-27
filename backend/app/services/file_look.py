"""Looking at files on a server: the shell functions for it and what they print.

Every value ends with a NUL, which no path can contain. Paths go to the scripts as lines on stdin where there can be many,
because a script may not be longer than 128 KB. A path that the app works with never has a line break (file_rules.usable).
"""

import re
from collections.abc import Sequence
from contextlib import suppress
from dataclasses import dataclass
from shlex import quote
from weakref import WeakSet

from app.errors import AppError
from app.schemas import FILE_TEXT_LIMIT, ErrorCode, FileEntry
from app.services import compose_service, env_parser
from app.services.file_rules import (
    OWN,
    Mount,
    ProjectPaths,
    Raw,
    Server,
    clean,
    make_entry,
    usable,
)
from app.services.shell import HOLD, JOBS, WAYS, without_handles
from app.ssh.root_runner import CommandResult
from app.ssh.session_manager import InstanceConnection

PROGRAMS = "nginx sshd visudo sudo dockerd docker tar"

# "//" cannot occur in a path that starts with "/x" or "./x", so it separates records whatever the names contain, and
# files that vanish meanwhile cannot shift anything.
FORMAT = "//%f/%s/%u/%g/%Y/ %U/ %G/ %n"
RECORD = re.compile(r"([0-9a-f]+)/(\d+)/(\d+)/(\d+)/(-?\d+)[^/]*/ ([^/]*)/ ([^/]*)/ (.*)", re.DOTALL)

LOOK = WAYS + f"""
z() {{ printf '%s\\0' "$1"; }}
info() {{ stat -c '{FORMAT}' "$1" 2>/dev/null; z ''; }}
sha() {{ sha256sum <"$1" | cut -c1-64; }}
link() {{
  if [ -d "$1" ]; then z folder; elif [ -f "$1" ]; then z file; elif [ -e "$1" ]; then z other; else z missing; fi
  t=$(readlink "$1"; echo x); z "${{t%?x}}"
}}
entry() {{ info "$1"; if [ -L "$1" ]; then link "$1"; else z ''; z ''; fi; }}
spot() {{ z "$f"; info "${{f%/*}}/."; entry "$f"; }}
nothing() {{ f=; z ''; z ''; z ''; z ''; z ''; }}
# FOLDER NAME: the thing itself, also if it is a link
at() {{ if real "$1" && [ -d "$r" ]; then f=${{r%/}}/$2; spot; else nothing; fi; }}
# PATH: what it leads to
follow() {{ if real "$1" && [ -d "${{r%/*}}/" ]; then f=$r; spot; else nothing; fi; }}
limited() {{ if command -v timeout >/dev/null 2>&1; then timeout "$@"; else shift; "$@"; fi; }}
free_kb() {{ df -Pk "$1" 2>/dev/null | sed -n '2,$s/.*[[:space:]]\\(-*[0-9][0-9]*\\)[[:space:]][[:space:]]*[0-9-][0-9]*%*[[:space:]][[:space:]]*\\/.*/\\1/p'; }}
"""


class Fields:
    """The values that a script printed, in the order it printed them."""

    def __init__(self, result: CommandResult):
        self._result = result
        self._rest: str | None = result.stdout

    def next(self) -> str:
        value, end, rest = (self._rest or "").partition("\0")
        if not end:
            raise AppError(ErrorCode.command_failed, "The server did not answer completely. Nothing is known about the result.",
                           hint="Reload and look at the files before you try again.",
                           detail=clean_lines(self._result.stderr) or None)
        self._rest = rest
        return value

    def rest(self) -> str:
        return self._rest or ""


@dataclass
class Spot:
    """One place on the server."""

    path: str  # without links before the last part. Empty: its folder does not exist
    folder: Raw | None
    raw: Raw | None  # None: nothing is there
    target_kind: str = ""
    target: str = ""
    sha256: str = ""

    def entry(self, server: Server) -> FileEntry:
        assert self.raw
        return make_entry(self.raw, server, self.target_kind, self.target)


def clean_lines(text: str) -> str:
    return "\n".join(clean(line) for line in text.strip().splitlines())[-4000:]


def parse_records(text: str, folder: str = "") -> list[Raw]:
    """`folder`: what a name that starts with ./ is in."""
    records = []
    for part in text.split("//")[1:]:
        if not (match := RECORD.fullmatch(part.removesuffix("\n"))):
            continue
        path = match[8]
        if path == ".":
            path = folder or "/"
        elif path.startswith("./"):
            path = f"{folder.rstrip('/')}/{path[2:]}"
        records.append(Raw(path, int(match[1], 16), *(int(match[i]) for i in range(2, 6)), match[6], match[7]))
    return records


def parse_spot(fields: Fields) -> Spot:
    path = fields.next()
    folder, own = parse_records(fields.next()), parse_records(fields.next())
    spot = Spot(path, folder[0] if folder else None, own[0] if own else None, fields.next(), fields.next())
    if not usable(path):  # only possible through a link
        return Spot("", None, None)
    return spot


# --- the server -------------------------------------------------------------------------


def context_script(conn: InstanceConnection) -> str:
    paths = [path for item in conn.projects.values() for path in (item.working_dir, item.env_path, *item.config_files)]
    return LOOK + f"""
cat /proc/self/mounts; z ''
awk -F: '$7 !~ /(nologin|false|sync|halt|shutdown)$/ {{print $6}}' /etc/passwd; z ''
for p in {PROGRAMS}; do command -v $p >/dev/null 2>&1 && echo $p; done; z ''
for p in {' '.join(map(quote, paths))}; do real "$p" || r=$p; z "$r"; done
"""


def _unescape(path: str) -> str:
    return re.sub(r"\\([0-7]{3})", lambda match: chr(int(match[1], 8)), path)


def parse_context(fields: Fields, conn: InstanceConnection, projects: list | None = None) -> Server:
    server = Server()
    for line in fields.next().splitlines():
        words = line.split(" ")
        if len(words) >= 4:
            server.mounts.append(Mount(_unescape(words[1]), words[2], "ro" in words[3].split(",")))
    server.homes = {home.rstrip("/") for home in fields.next().splitlines()} - {""}
    server.programs = set(fields.next().split())
    for project in projects if projects is not None else list(conn.projects.values()):
        folder, env = fields.next(), fields.next()
        server.projects.append(ProjectPaths(project, folder, env, tuple(fields.next() for _ in project.config_files)))
    return server


_listed: WeakSet = WeakSet()


async def know_projects(conn: InstanceConnection, *, again: bool = False) -> None:
    """Which files belong to a Docker project decides how they are saved, so ask Docker once if nobody has yet."""
    if not conn.capabilities.docker_version or (not again and (conn.projects or conn in _listed)):
        return
    with suppress(AppError):  # Docker may be down; the files are still there
        await compose_service.list_projects(conn)
        _listed.add(conn)


async def run(conn: InstanceConnection, script: str, *, timeout: float = 60) -> tuple[CommandResult, Fields, Server]:
    """`script` after the context, with what it printed."""
    await know_projects(conn)
    projects = list(conn.projects.values())  # they can change while the server answers
    result = await conn.runner.run(context_script(conn) + script, timeout=timeout)
    fields = Fields(result)
    return result, fields, parse_context(fields, conn, projects)


async def look(conn: InstanceConnection, *, at: Sequence[str] = (), follow: Sequence[str] = ()) -> tuple[Server, list[Spot]]:
    """Every path of `at` itself, then where every path of `follow` leads to."""
    await know_projects(conn)
    projects = list(conn.projects.values())
    lines = [f"at\n{path.rpartition('/')[0] or '/'}\n{path.rpartition('/')[2]}\n" for path in at]
    lines += [f"follow\n{path}\n\n" for path in follow]
    result = await conn.runner.run(context_script(conn) + f"""
while IFS= read -r how && IFS= read -r a && IFS= read -r b; do
  if [ $how = follow ]; then
    follow "$a" </dev/null
    # Never read what could wait for ever: the kernel's files say size 0
    case $f in ''|/proc/*|/sys/*|/dev/*) z '' ;; *)
      if [ -f "$f" ] && [ "$(stat -c %s "$f")" -le {FILE_TEXT_LIMIT} ]; then z "$(sha "$f")"; else z ''; fi ;;
    esac
  else at "$a" "$b" </dev/null; z ''; fi
done
""", input=env_parser.encode("".join(lines)), timeout=60)
    fields = Fields(result)
    server = parse_context(fields, conn, projects)
    spots = []
    for _ in lines:
        spot = parse_spot(fields)
        spot.sha256 = fields.next()
        spots.append(spot)
    return server, spots


# --- changing ---------------------------------------------------------------------------

# Files are only changed through HOLD, see there. Handle 4 is for `safe`, 8 for one file.
# safe FOLDER: makes it for root alone, or fails if it is somebody else's
CHANGE = LOOK + HOLD + f"""
umask 077
safe() {{
  mkdir -m 700 "$1" 2>/dev/null; real "${{1%/*}}/" && [ ! -L "$1" ] && [ -d "$1" ] || return 1
  exec 4<"$1/."
  [ "$(readlink /proc/self/fd/4)" = "${{r%/}}/${{1##*/}}" ] && [ "$(stat -L -c %u /proc/self/fd/4)" = 0 ] &&
    chmod 700 /proc/self/fd/4
}}
own() {{ mkdir -p {OWN.rpartition('/')[0]}; safe {OWN}; }}
"""


def reason(stderr: str) -> str:
    """The usual causes in plain words."""
    for text, meaning in (
            ("No space left", "The disk is full."), ("Disk quota", "The disk quota is used up."),
            ("Read-only file system", "The server has this disk set to read only."),
            ("Operation not permitted", "The server does not allow it, not even for root. The file may be protected with chattr +i."),
            ("Permission denied", "The server does not allow it, not even for root. It may be a network disk, or SELinux."),
            ("resource busy", "It is in use as a mount point."), ("File name too long", "The name is too long."),
            ("Input/output error", "The disk has an error."), ("Stale file handle", "The network disk does not answer properly."),
            ("invalid user", "There is no user with this name on the server."),
            ("invalid group", "There is no group with this name on the server."),
            ("unknown user", "There is no user or group with this name on the server.")):
        if text.lower() in stderr.lower():
            return meaning
    return ""


def failure(code: int, stderr: str, what: str) -> AppError:
    """`what`: what did not happen, as a sentence. stderr has names of files, never what is in them."""
    detail = without_handles(clean_lines(stderr))[-1000:] or None
    known = {
        10: (ErrorCode.file_changed, "Someone else changed this file since you opened it. Nothing was saved.",
             "Open it again to see what it says now, then make your change again."),
        11: (ErrorCode.command_failed, f"{what} What arrived on the server was not complete.", "Try again."),
        13: (ErrorCode.command_failed, f"{what} The version before could not be kept. {reason(stderr)}".strip(),
             f"The app keeps old versions in {OWN} on the server. Check the free space there."),
        14: (ErrorCode.command_failed, f"{what} The app cannot keep a safe trash folder on this disk. {reason(stderr)}".strip(),
             "If it is really not needed, delete it in the terminal."),
        17: (ErrorCode.file_exists, "There is already something with this name.", "Choose another name."),
        18: (ErrorCode.command_failed, "It is in the new place now, but not everything could be removed from the old one. "
             + reason(stderr), "Look at the old place and delete what is left."),
        19: (ErrorCode.command_failed, f"{what} It was changed while it was being copied.", "Try again when nothing writes to it."),
        20: (ErrorCode.command_failed, f"{what} The original is still there, but something is in the new place too: a part of "
             f"it, or what someone else put there at this moment. {reason(stderr)}".strip(),
             "Look at the new place, and delete what is there if it is not needed."),
        28: (ErrorCode.command_failed, f"{what} There is not enough free space on the disk.", "Free some space, then try again."),
        44: (ErrorCode.not_found, "The folder is not on this server any more.", "Reload the list."),
        45: (ErrorCode.command_failed, f"{what} Something moved or replaced its folder at this moment.",
             "Reload the list and look at it before you try again."),
        75: (ErrorCode.deploy_locked, "A deployment is running for this project on the server.", "Wait until it is finished."),
        91: (ErrorCode.command_failed, f"{what} {JOBS} on the server does not belong to root.", None),
    }.get(code)
    if known:
        return AppError(known[0], known[1], hint=known[2], detail=detail)
    return AppError(ErrorCode.command_failed, f"{what} {reason(stderr)}".strip(), detail=detail)


def gone(path: str) -> AppError:
    return AppError(ErrorCode.not_found, f"{clean(path)} is not on this server any more.", hint="Reload the list.")

