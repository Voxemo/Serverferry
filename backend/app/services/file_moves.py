"""The Files tab: copying, moving, and the trash. Several things at once are independent of each other.

The trash is a folder on the same disk, so deleting is a rename. Every deleted thing has a folder of its own in it, with
the thing as `item` and where it came from in `info`.
"""

import hashlib
import re
from collections.abc import Callable
from dataclasses import dataclass
from shlex import quote

from app.errors import AppError
from app.schemas import ErrorCode, FileResult, TransferFilesRequest, TrashItem
from app.services import audit, env_parser
from app.services.env_service import flock, server_lock
from app.services.file_look import CHANGE, Fields, Spot, failure, look, parse_spot
from app.services.file_rules import (
    KERNEL,
    MAIN_TRASH,
    TRASH,
    Server,
    base,
    clean,
    drop_refused,
    inside,
    is_trash,
    locked,
    parent,
    read_only,
    refused,
    when,
)
from app.services.file_service import announce
from app.ssh.session_manager import InstanceConnection

LONG = 3600  # copying to another disk can take a while. The server goes on by itself if the browser is gone.
MAX_TRASH = 2000  # shown per disk, the newest

# Each runs in a subshell of its own, so `exit` only ends this one. The codes are those of file_look.failure.
MOVE = CHANGE + f"""
D=$(mktemp -d) || exit 12
trap 'rm -rf "$D"' EXIT; trap 'exit 1' HUP INT TERM PIPE
fits() {{
  need=$(du -sk "$1" 2>/dev/null | tail -n1 | cut -f1); free=$(free_kb "$2")
  [ -z "$need" ] || [ -z "$free" ] || [ "$need" -lt "$free" ] || exit 28
}}
# Everything in it, to compare. The names too, and what is not a file.
sums() {{
  if [ -L "$1" ]; then readlink "$1"
  elif [ -d "$1" ]; then (cd "$1" && {{ find . -type f -exec sha256sum {{}} +; find . ! -type f; }} | sort | sha256sum)
  elif [ -f "$1" ]; then sha256sum <"$1"; else echo special; fi
}}
# The next ones get what `hold` gave them.
# copy SOURCE NEW [verify]: next to NEW first, so that nobody ever sees half of it there
copy() {{
  ! there "$2" || exit 17
  fits "$1" "${{2%/*}}/"; box "${{2%/*}}"
  cp -a "$1" "$H/item" || exit 12
  if [ "$3" ]; then [ "$(sums "$1")" = "$(sums "$H/item")" ] || exit 19
  elif [ -d "$H/item/{TRASH}" ] && [ ! -L "$H/item" ]; then rm -rf "$H/item/{TRASH}"; fi
  put "$H/item" "$2"
}}
disk() {{ stat -c %d "$2"; grep mnt_id "/proc/self/fdinfo/$1"; }}
# move SOURCE NEW: a rename on the same disk, else copy, compare and delete
move() {{
  ! there "$2" || exit 17
  if [ "$(disk 5 "$1" 2>/dev/null)" = "$(disk 6 "${{2%/*}}/." 2>/dev/null)" ]; then
    if mv -n $flat "$1" "$2" && ! there "$1"; then return 0; fi
    there "$2" || exit 12
    # Someone was faster, or mv copied because it could not rename, and that failed. Nobody can tell whose it is, so it
    # stays. Say whether the original still has all of it.
    (cd "$2" 2>/dev/null || exit 0; find . -exec sh -c 'for f do
      [ -e "$0/$f" ] || [ -L "$0/$f" ] || exit 1; done' "$1" {{}} +) && there "$1" || exit 18
    exit 20
  fi
  (copy "$1" "$2" verify) || exit $?
  rm -rf "$1" || exit 18
}}
# trash SOURCE FOLDER DISK WHO PATH: prints the id. PATH is where SOURCE is without the open folder
trash() {{
  case $2 in {MAIN_TRASH}) own || exit 14 ;; esac
  safe "$2" || exit 14
  exec 6<&4
  box=$(mktemp -d "/proc/self/fd/6/$3-$(date -u +%Y%m%d_%H%M%S)-XXXXXX") || exit 12
  if [ -d "$1" ] && [ ! -L "$1" ]; then
    kind=folder; size=$(limited 30 du -sk "$1" 2>/dev/null) && size=$((${{size%%[!0-9]*}} * 1024)) || size=
  elif [ -L "$1" ]; then kind=link; size=; elif [ -f "$1" ]; then kind=file; size=$(stat -c %s "$1")
  else kind=other; size=; fi
  printf '%s\\n' "$5" "$kind" "$size" "$(date +%s)" "$4" >"$box/info" || {{ rm -f "$box/info"; rmdir "$box"; exit 12; }}
  (move "$1" "$box/item"); code=$?
  if ! there "$box/item"; then rm -f "$box/info"; rmdir "$box"; fi
  [ $code = 0 ] || exit $code
  printf %s "${{box##*/}}"
}}
"""


@dataclass
class Job:
    """One of several things to do."""

    asked: str
    source: str
    new: str = ""  # where it will be
    problem: str | None = None  # why it is not even tried
    code: int = 0
    stderr: str = ""
    said: str = ""
    spot: Spot | None = None  # what is at `new` afterwards
    only_reads: bool = False  # the source stays as it is
    about: str = ""  # the path for the audit, if it is not the source

    @property
    def changes(self) -> list[str]:
        paths = [self.new] if self.only_reads else [self.source, self.new]
        return [path for path in paths if path and not is_trash(path)]


async def _run(conn: InstanceConnection, server: Server, jobs: list[Job], action: str, command: str,
               extra: Callable[[Job], list[str]] = lambda job: []) -> None:
    """`command` works on "$A" (source) and "$B" (new) through open folders, and on "$c", "$d" (extra). $a and $b are the
    plain paths. Fills in what happened to every job."""
    todo = [job for job in jobs if not job.problem]
    touching = [job for job in todo if any(server.projects_in(path) for path in job.changes)]
    if touching:
        try:
            async with server_lock(conn, "changing files of a project"):
                return await _run_now(conn, server, todo, action, command, extra)
        except AppError as error:
            if error.info.code is not ErrorCode.deploy_locked:
                raise
            for job in touching:
                job.problem = f"{error.info.message} {error.info.hint or ''}".strip()
            todo = [job for job in todo if not job.problem]
    await _run_now(conn, server, todo, action, command, extra)


async def _run_now(conn: InstanceConnection, server: Server, jobs: list[Job], action: str, command: str,
                   extra: Callable[[Job], list[str]]) -> None:
    if not jobs:
        return
    projects = [item for job in jobs for path in job.changes for item in server.projects_in(path)]
    lock = flock(projects[0].project) if projects else ""
    lines = [line for job in jobs for line in [job.source, job.new, *(extra(job) + ["", ""])[:2]]]
    try:
        await _run_script(conn, jobs, command, lock, "\n".join(lines) + "\n")
    except AppError as error:  # some of it may have happened
        for job in jobs:
            await audit.record(conn, f"file.{action}", job.about or job.source, "unknown", error=error.info.code)
        announce(conn, server, {path for job in jobs for path in job.changes})
        raise


async def _run_script(conn: InstanceConnection, jobs: list[Job], command: str, lock: str, lines: str) -> None:
    with conn.hold():
        result = await conn.runner.run(f"""{lock}{MOVE}
while IFS= read -r a && IFS= read -r b && IFS= read -r c && IFS= read -r d; do
  said=$( (hold 5 "$a"; A=$P; B=; if [ "$b" ]; then hold 6 "$b"; B=$P; fi; {command}) </dev/null 2>"$D/err"); z $?
  cat "$D/err"; z ''; z "$said"
  if [ "$b" ]; then f=$b; spot; else nothing; fi
done""", input=env_parser.encode(lines), timeout=LONG)
    if result.exit_code in (75, 91):
        error = failure(result.exit_code, result.stderr, "Nothing was changed.").info
        for job in jobs:
            job.problem = f"{error.message} {error.hint or ''}".strip()
        return
    fields = Fields(result)
    for job in jobs:
        job.code, job.stderr, job.said, job.spot = int(fields.next()), fields.next(), fields.next(), parse_spot(fields)


async def _results(conn: InstanceConnection, server: Server, jobs: list[Job], action: str, done: str, not_done: str,
                   *, to: bool = False) -> list[FileResult]:
    results, changed = [], set()
    for job in jobs:
        if job.problem:
            results.append(FileResult(path=job.asked, ok=False, message=job.problem))
            continue
        detail = {"to": job.new} if to else {}
        await audit.record(conn, f"file.{action}", job.about or job.source, "failed" if job.code else "ok", **detail)
        if job.code in (0, 18, 20):
            changed.update(job.changes)
        if job.code:
            error = failure(job.code, job.stderr, not_done).info
            results.append(FileResult(path=job.asked, ok=False, message=" ".join(filter(None, (error.message, error.hint)))))
            continue
        entry = job.spot.entry(server) if job.spot and job.spot.raw else None
        results.append(FileResult(path=job.asked, ok=True, message=done, entry=entry,
                                  trash_id=job.said if action == "delete" else None))
    announce(conn, server, changed)
    return results


GONE = "It is not on this server any more."


# --- copy and move ----------------------------------------------------------------------


async def transfer(conn: InstanceConnection, request: TransferFilesRequest) -> list[FileResult]:
    paths, moving = list(dict.fromkeys(request.paths)), request.action == "move"
    server, [*spots, folder] = await look(conn, at=paths, follow=[request.folder])
    if not folder.raw:
        raise AppError(ErrorCode.not_found, f"The folder {request.folder} is not on this server any more.",
                       hint="Reload the list.")
    if not folder.raw.is_folder:
        raise AppError(ErrorCode.invalid_request, f"{request.folder} is not a folder.")
    if why := read_only(folder.path, server) or drop_refused(folder.path):
        raise refused(why)
    jobs, taken = [], set()
    for path, spot in zip(paths, spots, strict=True):
        job = Job(path, spot.path, f"{folder.path.rstrip('/')}/{base(spot.path)}", only_reads=not moving)
        same = parent(spot.path) == folder.path
        if not spot.raw:
            job.problem = GONE
        elif moving and (why := locked(spot.path, server)):
            job.problem = why
        elif spot.path == "/" or is_trash(spot.path) or any(inside(spot.path, item) for item in KERNEL):
            job.problem = "This cannot be copied."
        elif spot.raw.is_folder and inside(folder.path, spot.path):
            job.problem = "A folder cannot be put into itself."
        elif moving and same:
            job.problem = "It is already in this folder."
        elif job.new in taken:
            job.problem = "Another one with the same name was put there just now."
        elif base(spot.path) == TRASH or job.new == MAIN_TRASH:
            job.problem = "This name is used by the app."
        else:
            taken.add(job.new)
        jobs.append(job)
    if moving:
        await _run(conn, server, jobs, "move", 'move "$A" "$B"')
        results = await _results(conn, server, jobs, "move", "Moved", "It was not moved.", to=True)
        return _in_order(request.paths, results)
    # Into the same folder: the first name that is free
    copies = [job for job in jobs if not job.problem and job.new == job.source]
    if copies:
        script = """
while IFS= read -r a && IFS= read -r end; do
  n="$a copy$end"; i=1; while there "$n"; do i=$((i+1)); n="$a copy $i$end"; done; z "$n"
done"""
        folders = {spot.path for spot in spots if spot.raw and "folder" in (spot.raw.kind, spot.target_kind)}
        fields = Fields(await conn.runner.run(CHANGE + script, timeout=30, input=env_parser.encode(
            "".join("{}\n{}\n".format(*_split(job.source, job.source in folders)) for job in copies))))
        for job in copies:
            job.new = fields.next()
    await _run(conn, server, jobs, "copy", 'copy "$A" "$B"')
    return _in_order(request.paths, await _results(conn, server, jobs, "copy", "Copied", "It was not copied.", to=True))


def _split(path: str, folder: bool) -> tuple[str, str]:
    """Where " copy" goes: before the ending of a file, so that it still opens as what it is."""
    name = base(path)
    ending = None if folder or name.startswith(".") else re.search(r"(?<=.)(\.tar)?\.[^.]+$", name)
    return (path[: -len(ending[0])], ending[0]) if ending else (path, "")


def _in_order(asked: list[str], results: list[FileResult]) -> list[FileResult]:
    """One for every path that was asked for, also if one was there twice."""
    by_path = {result.path: result for result in results}
    return [by_path[path] for path in asked]


# --- the trash --------------------------------------------------------------------------


def disk_id(mount: str) -> str:
    return hashlib.sha256(env_parser.encode(mount)).hexdigest()[:8]


async def delete(conn: InstanceConnection, asked: list[str]) -> list[FileResult]:
    paths = list(dict.fromkeys(asked))
    server, spots = await look(conn, at=paths)
    jobs = [Job(path, spot.path, problem=locked(spot.path, server) if spot.raw else GONE)
            for path, spot in zip(paths, spots, strict=True)]
    who = re.sub(r"[\x00-\x1f\x7f]", " ", conn.nickname or conn.username)
    await _run(conn, server, jobs, "delete", f'trash "$A" "$c" "$d" {quote(who)} "$a"',
               lambda job: [server.trash_of(parent(job.source)), disk_id(server.mount_of(parent(job.source)).path)])
    return _in_order(asked, await _results(conn, server, jobs, "delete", "In the trash", "It was not deleted."))


@dataclass(frozen=True)
class Trashed:
    folder: str  # with the item and info
    item: TrashItem


async def _trash(conn: InstanceConnection) -> tuple[Server, dict[str, Trashed]]:
    """What is in the trash of every disk that is connected now."""
    server, _ = await look(conn)
    places = {}  # a disk that is connected in two places has one trash, and the id says to which of them it belongs
    for mount in server.mounts:
        if not any(inside(mount.path, item) for item in KERNEL):
            places[mount.path] = server.trash_of(mount.path)
    lines = "".join(f"{folder}\n{disk_id(mount)}\n" for mount, folder in places.items() if "\n" not in folder)
    result = await conn.runner.run(CHANGE + f"""
while IFS= read -r t && IFS= read -r disk; do
  [ -d "$t" ] && [ ! -L "$t" ] && [ "$(stat -c %u "$t")" = 0 ] || continue
  set -- "$t/$disk"-*-*
  while [ $# -gt {MAX_TRASH} ]; do shift; done
  for box do
    [ -f "$box/info" ] && there "$box/item" || continue
    {{ IFS= read -r path; IFS= read -r kind; IFS= read -r size; IFS= read -r at; IFS= read -r who; }} <"$box/info"
    z "$box"; z "$path"; z "$kind"; z "$size"; z "$at"; z "$who"
  done
done; z ''""", input=env_parser.encode(lines), timeout=60)
    fields, found = Fields(result), {}
    while box := fields.next():
        path, kind, size, at, who = (fields.next() for _ in range(5))
        if not re.fullmatch(r"[0-9a-f]{8}-\d{8}_\d{6}-[0-9a-zA-Z]{6}", base(box)) or kind not in (
                "file", "folder", "link", "other"):
            continue
        found[base(box)] = Trashed(box, TrashItem(
            id=base(box), path=clean(path), kind=kind, size=int(size) if size.isdigit() else None,
            deleted_at=when(int(at) if at.isdigit() else 0), deleted_by=clean(who)))
    return server, found


async def list_trash(conn: InstanceConnection) -> list[TrashItem]:
    _, found = await _trash(conn)
    return sorted((trashed.item for trashed in found.values()), key=lambda item: (item.deleted_at, item.id[9:]), reverse=True)


NOT_THERE = "It is not in the trash any more."


async def restore(conn: InstanceConnection, asked: list[str]) -> list[FileResult]:
    ids = list(dict.fromkeys(asked))
    _, found = await _trash(conn)
    known = [trash_id for trash_id in ids if trash_id in found]
    server, spots = await look(conn, at=[found[trash_id].item.path for trash_id in known])
    places = dict(zip(known, spots, strict=True))
    jobs, taken = [], set()
    for trash_id in ids:
        if trash_id not in found:
            jobs.append(Job(trash_id, "", problem=NOT_THERE))
            continue
        path, spot = found[trash_id].item.path, places[trash_id]
        job = Job(trash_id, f"{found[trash_id].folder}/item", spot.path, about=spot.path)
        if not spot.path:
            job.problem = f"The folder {parent(path)} does not exist any more. Restore or create it first."
        elif spot.raw or spot.path in taken:
            job.problem = "There is something else with this name now. Rename that first."
        elif why := read_only(spot.path, server) or drop_refused(parent(spot.path)):
            job.problem = why
        taken.add(spot.path)
        jobs.append(job)
    await _run(conn, server, jobs, "restore", '''[ "$(stat -L -c %u "${A%/*}/.")" = 0 ] || exit 14
move "$A" "$B"; rm -f "${A%/*}/info"; rmdir "${a%/*}"''')
    return _in_order(asked, await _results(conn, server, jobs, "restore", "Restored", "It was not restored."))


async def empty(conn: InstanceConnection, asked: list[str]) -> list[FileResult]:
    server, found = await _trash(conn)
    jobs = [Job(trash_id, found[trash_id].folder, about=found[trash_id].item.path) if trash_id in found
            else Job(trash_id, "", problem=NOT_THERE) for trash_id in dict.fromkeys(asked)]
    # info last, so that it stays in the list if something cannot be deleted
    await _run(conn, server, jobs, "purge", '''[ "$(stat -L -c %u "${A%/*}/.")" = 0 ] || exit 14
rm -rf "$A/item" && rm -rf "$A" || exit 12''')
    return _in_order(asked, await _results(
        conn, server, jobs, "purge", "Deleted for good", "It could not be deleted completely."))
