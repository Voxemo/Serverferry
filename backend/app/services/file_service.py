"""The Files tab: listing, searching, opening and saving. See docs/contract.md, "Files".

What is in a file travels on stdin and stdout only. It never goes into a script, an exception, the log or the audit.
"""

import hashlib
import re
import time
from collections.abc import AsyncIterator, Iterable
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from shlex import quote

from app.config import settings
from app.errors import AppError
from app.events import hub
from app.schemas import (
    FILE_TEXT_LIMIT,
    OWNER_PATTERN,
    CheckFileRequest,
    ErrorCode,
    FileCheck,
    FileContent,
    FileEntry,
    FileOwners,
    FilePermissionsRequest,
    FilesChangedEvent,
    FileSearch,
    FileVersion,
    Folder,
    SavedFile,
    SaveFileRequest,
    ServicesChangedEvent,
)
from app.services import audit, env_parser, file_checks, file_look
from app.services.compose_service import COMPOSE_FILES
from app.services.env_service import STAMP, flock, server_lock
from app.services.file_checks import Checked
from app.services.file_look import (
    CHANGE,
    FORMAT,
    LOOK,
    Fields,
    Spot,
    failure,
    gone,
    look,
    parse_records,
    parse_spot,
    reason,
)
from app.services.file_rules import (
    MAIN_TRASH,
    OWN,
    TRASH,
    Server,
    base,
    clean,
    inside,
    is_trash,
    locked,
    make_entry,
    parent,
    permissions_refused,
    read_only,
    refused,
    usable,
)
from app.ssh.root_runner import CommandResult
from app.ssh.session_manager import InstanceConnection

MAX_ENTRIES = 5000
MAX_MATCHES = 500
SEARCH_SECONDS = 20
READ_SECONDS = 15
KEEP_BYTES = 10 * 1024 * 1024  # the largest file that is kept as a version
TIMED_OUT = (124, 137, 143)  # what `timeout` says, in coreutils and busybox


# --- folders ----------------------------------------------------------------------------


def _order(entry: FileEntry) -> tuple:
    return "folder" not in (entry.kind, entry.target_kind), entry.name.lower(), entry.name


def free_bytes(text: str) -> int | None:
    return max(0, int(text)) * 1024 if re.fullmatch(r"-?\d+", text.strip()) else None


async def list_folder(conn: InstanceConnection, path: str) -> Folder:
    result, fields, server = await file_look.run(conn, f"""
real {quote(path)} && [ -e "$r" ] || exit 44
[ -d "$r" ] || exit 45
cd "$r" || exit 46
z "$r"; info .; z "$(free_kb .)"
set -- ./* ./.[!.]* ./..?*
i=0; for f do
  [ $i -lt {MAX_ENTRIES} ] || break
  if there "$f"; then z "$f"; i=$((i+1)); fi
done | xargs -0 stat -c '{FORMAT}' 2>/dev/null; z ''
i=0; more=; for f do
  there "$f" || continue
  if [ $i -ge {MAX_ENTRIES} ]; then more=1; break; fi
  i=$((i+1))
  if [ -L "$f" ]; then z "$f"; link "$f"; fi
done; z ''; z "$more"
""")
    if result.exit_code == 44:
        raise gone(path)
    if result.exit_code == 45:
        raise AppError(ErrorCode.invalid_request, f"{clean(path)} is not a folder.")
    if result.exit_code == 46:
        raise AppError(ErrorCode.command_failed, f"{clean(path)} cannot be opened. {reason(result.stderr)}".strip())
    real = fields.next()
    if not usable(real):
        raise refused("The name of this folder has characters that this app cannot work with.", "Use the terminal for it.")
    if is_trash(real):
        raise refused(read_only(real, server) or "")
    if not (folder := parse_records(fields.next(), real)):
        raise gone(path)
    free = free_bytes(fields.next())
    records, links = parse_records(fields.next(), real), {}
    while name := fields.next():
        links[f"{real.rstrip('/')}/{name[2:]}"] = (fields.next(), fields.next())
    entries = [make_entry(raw, server, *links.get(raw.path, ("", ""))) for raw in records if not is_trash(raw.path)]
    own = make_entry(folder[0], server)
    return Folder(path=real, entries=sorted(entries, key=_order), truncated=bool(fields.next()),
                  read_only=read_only(real, server), owner=own.owner, group=own.group, free_bytes=free)


def _name_test(name: str) -> str:
    """Literally, and without regard to upper and lower case. The C locale only knows that for ASCII."""
    escaped = {re.sub(r"([\\*?\[\]])", r"\\\1", variant) for variant in (name, name.lower(), name.upper())}
    return " -o ".join(f"-iname {quote(f'*{variant}*')}" for variant in sorted(escaped))


async def search(conn: InstanceConnection, path: str, name: str) -> FileSearch:
    began = time.monotonic()
    # fd 4 brings out how `find` ended, fd 3 what was found.
    result, fields, server = await file_look.run(conn, f"""
real {quote(path)} && cd "$r" || exit 44
z "$r"
exec 3>&1
code=$({{ {{ limited {SEARCH_SECONDS} find . -xdev \\( -name {TRASH} -prune \\) -o ! -name . \\( {_name_test(name)} \\) -print0 \
2>/dev/null; echo $? >&4; }} | xargs -0 -n 50 stat -c '{FORMAT}' 2>/dev/null |
  awk 'substr($0, 1, 2) == "//" {{ if (++n > {MAX_MATCHES + 1}) exit }} {{ print }}' >&3; }} 4>&1)
z ''; z "$code"
""", timeout=SEARCH_SECONDS + 25)
    if result.exit_code == 44:
        raise gone(path)
    real = fields.next()
    records = parse_records(fields.next(), real)
    code = fields.next().strip()
    truncated = len(records) > MAX_MATCHES or (code.isdigit() and int(code) in TIMED_OUT)
    records = [raw for raw in records[:MAX_MATCHES] if not is_trash(raw.path)]
    targets = {}
    if links := [raw.path for raw in records if raw.is_link]:
        script = quote(LOOK + 'for f do link "$f"; done')
        found = Fields(await conn.runner.run(f"xargs -0 -n 50 sh -c {script} sh",
                                             input=env_parser.encode("\0".join(links) + "\0"), timeout=30))
        targets = {link: (found.next(), found.next()) for link in links}
    return FileSearch(matches=[make_entry(raw, server, *targets.get(raw.path, ("", ""))) for raw in records],
                      truncated=truncated, seconds=round(time.monotonic() - began, 1))


# --- opening ----------------------------------------------------------------------------


def _whole_characters(data: bytes, *, start: bool) -> bytes:
    """A part of a file without the half character at the place where it was cut."""
    for cut in range(4):
        part = data[cut:] if start else data[: len(data) - cut]
        try:
            part.decode()
            return part
        except UnicodeDecodeError:
            continue
    return data


def describe(data: bytes, size: int, wanted: str) -> dict:
    """The fields of FileContent that follow from the bytes. `data`: the file, or if it is too large the wanted part."""
    large = max(size, len(data)) > FILE_TEXT_LIMIT
    if not large:
        result = {"part": "all", "sha256": hashlib.sha256(data).hexdigest()}
    elif wanted == "end" and size > FILE_TEXT_LIMIT:
        data = data[-FILE_TEXT_LIMIT:]
        data = data[at + 1:] if 0 <= (at := data.find(b"\n")) < len(data) - 1 else _whole_characters(data, start=True)
        result = {"part": "end"}
    else:  # also what the kernel makes: it says size 0
        data = data[:FILE_TEXT_LIMIT]
        data = data[: at + 1] if (at := data.rfind(b"\n")) >= 0 else _whole_characters(data, start=False)
        result = {"part": "start"}
    if b"\0" in data:
        return result | {"text": None, "reason": "This is not a text file. It can only be downloaded."}
    problems = []
    if large:
        problems.append(f"It is larger than 1 MB, so only the {result['part']} is shown. Download it to see everything.")
    try:
        text = data.decode()
    except UnicodeDecodeError:
        text = data.decode("utf-8", "replace")
        problems.append("It is not in UTF-8, so saving it here would damage some letters.")
    windows, all_ends, returns = (text.count(end) for end in ("\r\n", "\n", "\r"))
    if returns and not windows == all_ends == returns:
        problems.append("It has different kinds of line ends (Windows and Linux), which saving it here would change.")
    return result | {"text": re.sub(r"\r\n?", "\n", text), "eol": "crlf" if windows and windows == all_ends else "lf",
                     "editable": not problems, "reason": problems[0] if problems else None}


def not_editable(path: str, server: Server) -> str | None:
    if why := read_only(path, server):
        return why
    if any(mount.path == path for mount in server.mounts):
        return "Another program has connected this file here (a mount point), so it cannot be replaced."
    return None


_VERSIONS = f'{OWN}/versions/$(printf %s "$f" | sha256sum | cut -c1-16)'


async def read(conn: InstanceConnection, path: str, part: str = "start", version: str | None = None) -> FileContent:
    find_version = f"""
src=
for c in "{_VERSIONS}/{version}" "$f.bak.{version}"; do
  if [ -f "$c" ] && [ ! -L "$c" ]; then src=$c; break; fi
done""" if version else ""
    result, fields, server = await file_look.run(conn, f"""{file_checks.LINKED}
follow {quote(path)}
[ -n "$f" ] || exit 0
src=$f{find_version}
[ -n "$src" ] && [ -f "$src" ] || exit 0
size=$(stat -c %s "$src"); z "$size"
linked
if [ "$size" -gt {FILE_TEXT_LIMIT} ] && [ {quote(part)} = end ]; then limited {READ_SECONDS} tail -c {FILE_TEXT_LIMIT} <"$src"
else limited {READ_SECONDS} head -c {FILE_TEXT_LIMIT + 1} <"$src"; fi
""")
    spot = parse_spot(fields)
    if not spot.raw:
        raise gone(path)
    if spot.raw.is_folder:
        raise AppError(ErrorCode.invalid_request, f"{clean(path)} is a folder.")
    if not spot.raw.is_file:
        raise refused("This is a device, pipe or socket. It has no content to show.")
    if is_trash(spot.path) or inside(spot.path, OWN):
        raise refused(read_only(spot.path, server) or "")
    if not fields.rest():
        raise AppError(ErrorCode.not_found, "This older version is not on the server any more.", hint="Reload the list.")
    size, link = fields.next(), fields.next()
    data = env_parser.encode(fields.rest())
    if result.exit_code and not data:
        why = "It gave nothing within 15 seconds." if result.exit_code in TIMED_OUT else reason(result.stderr)
        raise AppError(ErrorCode.command_failed, f"{clean(path)} could not be read. {why}".strip())
    values = describe(data, int(size), part)
    problem = "This is an older version." if version else not_editable(spot.path, server)
    if problem and values["text"] is not None:
        values |= {"editable": False, "reason": problem}
    used_by = server.project_with(spot.path)
    return FileContent(
        entry=spot.entry(server), version=version, project=used_by.project.id if used_by else None,
        check=file_checks.tool_for(conn, server, spot.path, path, link), **values)


async def versions(conn: InstanceConnection, path: str) -> list[FileVersion]:
    _, fields, _ = await file_look.run(conn, f"""
follow {quote(path)}
[ -n "$f" ] || exit 0
for c in "{_VERSIONS}"/{STAMP} "$f".bak.{STAMP}; do
  if [ -f "$c" ] && [ ! -L "$c" ]; then printf '%s %s\\n' "$(printf %s "$c" | tail -c 15)" "$(stat -c %s "$c")"; fi
done; z ''
""")
    if not parse_spot(fields).path:
        raise gone(path)
    found = {}
    for line in fields.next().splitlines():
        stamp, _, size = line.partition(" ")
        try:
            saved_at = datetime.strptime(stamp, "%Y%m%d_%H%M%S").replace(tzinfo=UTC)
        except ValueError:
            continue
        found.setdefault(stamp, FileVersion(id=stamp, saved_at=saved_at, size=int(size)))
    return [found[stamp] for stamp in sorted(found, reverse=True)]


# --- changing ---------------------------------------------------------------------------


def announce(conn: InstanceConnection, server: Server, paths: Iterable[str]) -> None:
    """`paths`: everything that is new, different or gone."""
    paths = list(paths)
    folders = sorted({parent(path) for path in paths})
    if not folders:
        return
    hub.to_host(conn.host_key, lambda cid: FilesChangedEvent(connection_id=cid, folders=folders))
    for project in {item.project.id for path in paths for item in server.projects_in(path)}:
        hub.to_host(conn.host_key,
                    lambda cid, project=project: ServicesChangedEvent(connection_id=cid, project_id=project))


@asynccontextmanager
async def project_lock(conn: InstanceConnection, server: Server, *paths: str) -> AsyncIterator[str]:
    """Nobody deploys while the compose file or .env of a project changes. Gives the start of the script."""
    if not (used_by := [item for path in paths for item in server.projects_in(path)]):
        yield ""
        return
    async with server_lock(conn, "changing files of a project"):
        yield flock(used_by[0].project)


# These work on $f, through the open folder as $F. Upload uses them too.
# stage MODE: makes $tmp in a box next to it, with the owner and permissions it has, or for a new file gets
# finish: call it when $tmp is written
# keep env|own: the old one as a version, for `env` where the History page looks for it
# replace: $tmp becomes $f
_REPLACE = CHANGE + f"""
kept=
stage() {{
  hold 5 "$f"; F=$P; box "${{P%/*}}"; tmp=$H/item
  if there "$F"; then
    plain "$F" || exit 17
    old=1; mode=$(stat -c %a "$F"); owner=$(stat -c %u:%g "$F")
    if [ "$(stat -c %s "$F")" -le {KEEP_BYTES} ]; then
      cp -a "$F" "$tmp" || exit 12
      [ ! -L "$tmp" ] && [ -f "$tmp" ] || exit 45
    else : >"$tmp" || exit 12; fi
  else old=; mode=$1; : >"$tmp" || exit 12; owner=$(stat -L -c %u:%g "${{F%/*}}/."); fi
  chown "$owner" "$tmp" || exit 12
}}
finish() {{
  chmod "$mode" "$tmp" || exit 12
  if [ "$old" ] && plain "$F" && command -v chcon >/dev/null 2>&1; then chcon --reference="$F" "$tmp" 2>/dev/null; fi
}}
keep() {{
  if [ "$1" = env ]; then v=$F.bak.
  else
    v="{_VERSIONS}/"
    own && safe {OWN}/versions && safe "${{v%/}}" && printf '%s\\n' "$f" >"${{v}}path" || exit 13
  fi
  while kept=$v$(date -u +%Y%m%d_%H%M%S); there "$kept"; do sleep 1; done
  if [ "$1" = own ]; then cp -pP "$F" "$kept" || {{ forget; exit 13; }}
  else cp -pP "$F" "$H/old" && (put "$H/old" "$kept") || {{ kept=; exit 13; }}; fi
  [ ! -L "$kept" ] && [ -f "$kept" ] || {{ forget; exit 13; }}
}}
forget() {{ [ -z "$kept" ] || rm -f "$kept"; }}
replace() {{
  if [ "$old" ]; then
    [ ! -d "$F" ] || {{ forget; exit 17; }}
    mv -f $flat "$tmp" "$F" || {{ forget; exit 12; }}
  else put "$tmp" "$F"; fi
  [ "$kept" ] || return 0
  set -- "$v"{STAMP}
  while [ $# -gt {{keep}} ]; do rm -f "$1"; shift; done
}}
"""


def replace_functions() -> str:
    return _REPLACE.replace("{keep}", str(settings.backups_to_keep))


def keep_as(path: str, server: Server) -> str:
    return "env" if any(item.env == path for item in server.projects) else "own"


def new_mode(path: str) -> str:
    if inside(path, "/etc/sudoers.d"):
        return "440"
    return "600" if base(path).startswith(".env") else "644"


def encode(request: CheckFileRequest) -> bytes:
    text = request.text.replace("\r\n", "\n")
    if "\0" in text:
        raise AppError(ErrorCode.invalid_request, "The text has a character that text files cannot have.")
    data = (text.replace("\n", "\r\n") if request.eol == "crlf" else text).encode()
    if len(data) > FILE_TEXT_LIMIT:
        raise refused("The text is larger than 1 MB, which is too much to save here.", "Upload it as a file.")
    return data


async def look_for_project(conn: InstanceConnection, path: str) -> tuple[Server, Spot]:
    """`path` with links followed. Asks Docker again if it may belong to a project that is new."""
    server, [spot] = await look(conn, follow=[path])
    name = base(path)
    if (name in COMPOSE_FILES or name.startswith(".env")) and not server.projects_in(spot.path or path):
        await file_look.know_projects(conn, again=True)
        server, [spot] = await look(conn, follow=[path])
    if not spot.path:
        raise gone(parent(path))
    return server, spot


async def _to_write(conn: InstanceConnection, path: str) -> tuple[Server, Spot]:
    server, spot = await look_for_project(conn, path)
    if spot.raw and not spot.raw.is_file:
        raise refused("There is a folder with this name." if spot.raw.is_folder else "Only files can be saved as text.")
    if why := not_editable(spot.path, server):
        raise refused(why)
    return server, spot


async def check(conn: InstanceConnection, request: CheckFileRequest) -> FileCheck:
    """Only what the program says. Whether it can be saved at all is for `save` to say."""
    data = encode(request)
    server, [spot] = await look(conn, follow=[request.path])
    return (await file_checks.check(conn, server, spot.path or request.path, request.path, data)).result


async def save(conn: InstanceConnection, request: SaveFileRequest) -> SavedFile:
    data = encode(request)
    server, spot = await _to_write(conn, request.path)
    expected, path, action = request.expected_sha256, spot.path, "file.save" if spot.raw else "file.create"
    if expected is None and spot.raw:
        raise AppError(ErrorCode.file_exists, f"{base(path)} is already there. Nothing was saved.",
                       hint="Open it to change it, or choose another name.")
    if expected is not None and spot.sha256 != expected:
        raise failure(10, "", "")
    checked = await file_checks.check(conn, server, path, request.path, data)
    if not checked.result.ok and (not request.ignore_check or checked.result.tool == "sudoers"):
        await audit.record(conn, action, path, "failed")
        raise AppError(ErrorCode.file_check_failed, "The check found a mistake, so nothing was saved.",
                       hint="With this mistake nobody could use sudo any more, so it cannot be saved."
                       if checked.result.tool == "sudoers" else None, detail=checked.result.output or None)
    detail = {} if checked.result.ok else {"ignored_check": checked.result.tool}
    sha256 = hashlib.sha256(data).hexdigest()
    if changes := sha256 != expected:
        still = f'plain "$F" && [ "$(sha "$F")" = {expected} ]' if spot.raw else '! there "$F"'
        late = 10 if spot.raw else 17
        async with project_lock(conn, server, path) as lock:
            result = await run_change(conn, action, path, lock + replace_functions() + f"""
f={quote(path)}
still() {{ {still}; }}
hold 5 "$f"; F=$P; still || exit {late}
stage {new_mode(path)}
cat >"$tmp" || exit 12
finish
[ "$(sha "$tmp")" = {sha256} ] || exit 11
{f"keep {keep_as(path, server)}" if spot.raw else ""}
still || {{ forget; exit {late}; }}
replace
""", data, size=len(data), **detail)
        if result.exit_code:
            raise failure(result.exit_code, result.stderr, "The file was not saved.")
        announce(conn, server, [path])
    return SavedFile(content=await read(conn, request.path), backup=changes and spot.raw is not None, check=checked.result,
                     next_step=next_step(path, server, checked))


async def run_change(conn: InstanceConnection, action: str, path: str, script: str, data: bytes | None = None,
                     **detail) -> CommandResult:
    """Runs what changes one thing. If no answer comes, nobody knows whether it happened."""
    try:
        result = await conn.runner.run(script, input=data, timeout=60)
    except AppError as error:
        await audit.record(conn, action, path, "unknown", error=error.info.code, **detail)
        raise
    await audit.record(conn, action, path, "failed" if result.exit_code else "ok", **detail)
    return result


def next_step(path: str, server: Server, checked: Checked) -> str | None:
    if checked.result.tool == "nginx":
        return ("nginx uses it after a reload." if checked.used else
                "nginx does not use this file yet. It has to be linked or included somewhere, and then nginx needs a reload.")
    if inside(path, "/etc/ssh/sshd_config.d") and not path.endswith(".conf"):
        return "ssh normally ignores this file, because its name does not end with .conf."
    if inside(path, "/etc/ssh/sshd_config.d") or path == "/etc/ssh/sshd_config":
        return "ssh uses it after a restart. Keep this connection open until you have seen that a new login works."
    if path == file_checks.DAEMON:
        return "Docker uses it after a restart, which can also restart the containers."
    if inside(path, "/etc/sudoers.d") and ("." in base(path) or path.endswith("~")):
        return "sudo ignores this file, because its name has a dot in it or ends with ~."
    if re.match(r"(/etc|/usr/local/lib|/usr/lib|/lib)/systemd/system/.+", path):
        return "systemd uses it after systemctl daemon-reload. Then restart the service."
    if server.project_with(path):
        return "The containers use it after the next deploy."
    if any(inside(path, item.folder) for item in server.projects):
        return "If a container uses this file directly, it sees the new content only after a restart."
    return None


async def _one(conn: InstanceConnection, path: str) -> tuple[Server, Spot]:
    server, [spot] = await look(conn, at=[path])
    if not spot.raw:
        raise gone(path)
    return server, spot


def exists(name: str) -> AppError:
    return AppError(ErrorCode.file_exists, f"There is already something with the name {name} here.",
                    hint="Choose another name.")


async def _change(conn: InstanceConnection, action: str, spot: Spot, server: Server, script: str, what: str, *,
                  now: str | None = None, **detail) -> FileEntry:
    """Runs `script`, which works on $F and $N, and describes what is at `now` (or still at the same place) afterwards.
    Both are in the same folder."""
    now = now or spot.path
    result = await run_change(conn, f"file.{action}", spot.path, f"""{CHANGE}
f={quote(spot.path)}; n={quote(now)}
hold 5 "$f"; F=$P; N=${{P%/*}}/${{n##*/}}
{script}
f=$n; spot""", **detail)
    if result.exit_code:
        raise failure(result.exit_code, result.stderr, what)
    done = parse_spot(Fields(result))
    announce(conn, server, {spot.path, now})
    if not done.raw:
        raise gone(now)
    return done.entry(server)


async def new_folder(conn: InstanceConnection, path: str) -> FileEntry:
    server, [spot] = await look(conn, at=[path])
    if not spot.path:
        raise gone(parent(path))
    if spot.raw:
        raise exists(base(path))
    if why := read_only(spot.path, server):
        raise refused("This name is used by the app." if base(path) == TRASH else why)
    return await _change(conn, "folder", spot, server, """
box "${F%/*}"; umask 022; mkdir "$H/item" || exit 12
chown "$(stat -L -c %u:%g "${F%/*}/.")" "$H/item" || exit 12
put "$H/item" "$F"
""", "The folder was not made.")


async def rename(conn: InstanceConnection, path: str, name: str) -> FileEntry:
    server, spot = await _one(conn, path)
    if why := locked(spot.path, server):
        raise refused(why)
    new = f"{parent(spot.path).rstrip('/')}/{name}"
    if name == TRASH or new == MAIN_TRASH:
        raise refused("This name is used by the app.")
    if new == spot.path:
        return spot.entry(server)
    async with project_lock(conn, server, spot.path) as lock:
        return await _change(conn, "rename", spot, server, lock + """
put "$F" "$N"
""", "It was not renamed.", now=new, to=new)


async def set_permissions(conn: InstanceConnection, request: FilePermissionsRequest) -> FileEntry:
    server, spot = await _one(conn, request.path)
    if why := permissions_refused(spot.path, server):
        raise refused(why)
    if spot.raw and spot.raw.is_link:
        raise refused("A link has no permissions of its own.", "Change them on the file it leads to.")
    # Through an open file, which stays the same one. A pipe or socket cannot be opened, but it is no way to other files.
    # The owner first, because that takes away the special bits.
    return await _change(conn, "permissions", spot, server, f"""
[ ! -L "$F" ] || exit 45
if [ -f "$F" ] || [ -d "$F" ]; then
  exec 8<"$F"; [ "$(readlink /proc/self/fd/8)" = "$f" ] || exit 45
  F=/proc/self/fd/8; set --
else set -- -h; fi
chown "$@" {quote(f"{request.owner}:{request.group}")} "$F" && chmod {request.mode} "$F" || exit 12
""", "The permissions were not changed.", mode=request.mode, owner=request.owner, group=request.group)


async def owners(conn: InstanceConnection) -> FileOwners:
    result = await conn.runner.run(LOOK + """
for what in passwd group; do
  { limited 10 getent $what || cat /etc/$what; } 2>/dev/null | cut -d: -f1; z ''
done""", timeout=30)
    fields = Fields(result)

    def names() -> list[str]:
        return sorted({name for name in fields.next().splitlines() if re.fullmatch(OWNER_PATTERN, name)})[:5000]
    return FileOwners(users=names(), groups=names())
