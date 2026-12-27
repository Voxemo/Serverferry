"""Asks the program that uses a file whether the new text is right, before it is saved.

The program gets a copy of its settings in a private folder with the new text in it. In what it prints, the names of the
copies are replaced by the real ones.
"""

import json
import re
from dataclasses import dataclass
from shlex import quote

from app.errors import AppError
from app.schemas import ErrorCode, FileCheck
from app.services.compose_service import COMPOSE_FILES
from app.services.file_look import LOOK, Fields
from app.services.file_rules import Server, base, clean, inside, parent
from app.services.shell import CLEAN, EMIT, compose, parse_sections
from app.ssh.session_manager import InstanceConnection

NGINX, SSH, SUDOERS, DAEMON = "/etc/nginx", "/etc/ssh", "/etc/sudoers", "/etc/docker/daemon.json"
CHECK_SECONDS = 25
SKIP = 98  # the program cannot check this here
MAX_OUTPUT = 20000

# The settings of sudo, ssh, Docker or nginx that are a link to $f: one of them, or nothing
LINKED = f"""
linked() {{
  z "$(export f; find {SUDOERS} {SUDOERS}.d {SSH}/sshd_config {SSH}/sshd_config.d {DAEMON} \
    $(command -v nginx >/dev/null 2>&1 && echo {NGINX}) -type l -exec sh -c \
    'for l do if [ "$l" -ef "$f" ]; then printf "%s\\n" "$l"; fi; done' sh {{}} + 2>/dev/null | head -n 1)"
}}
"""


@dataclass(frozen=True)
class Checked:
    result: FileCheck
    used: bool = True  # False: the program does not load this file at the moment


def _place(tool: str, paths: tuple[str, ...]) -> str | None:
    """The one of `paths` that this program reads its settings from."""
    def right(path: str) -> bool:
        if tool == "nginx":
            return inside(path, NGINX)
        if tool == "docker":
            return path == DAEMON
        main = SUDOERS if tool == "sudoers" else f"{SSH}/sshd_config"
        return path == main or parent(path) == f"{main}.d"
    return next(filter(right, paths), None)


def tool_for(conn: InstanceConnection, server: Server, path: str, *links: str) -> str | None:
    """What can check this file on this server. `links`: other names it has, like the one that was asked for."""
    for tool, programs in (("sudoers", {"visudo", "sudo"}), ("sshd", {"sshd"}), ("docker", {"dockerd"}), ("nginx", {"nginx"})):
        if server.programs & programs and _place(tool, (path, *links)):
            return tool
    if conn.capabilities.compose_version and "docker" in server.programs and (
            server.project_with(path) or _main_compose_file(path)):
        return "compose"
    return "json" if path.endswith(".json") else None


def _main_compose_file(path: str) -> str | None:
    """For a file that is named like a compose file: itself, or the one that it adds to."""
    name = base(path).replace(".override.", ".")
    return f"{parent(path).rstrip('/')}/{name}" if name in COMPOSE_FILES else None


def check_json(data: bytes, tool: str = "json") -> FileCheck:
    try:
        json.loads(data.decode("utf-8-sig"))
    except json.JSONDecodeError as exc:
        return FileCheck(tool=tool, ok=False, output=f"Line {exc.lineno}, column {exc.colno}: {exc.msg}")
    except RecursionError:
        return FileCheck(tool=tool, ok=False, output="It has too many levels inside each other.")
    return FileCheck(tool=tool, ok=True)


# Every script gets the new text on stdin and ends with `emit out CODE`. $real is where the text will be, $rel the same
# without the folder of the settings.

# -T also lists the files that nginx loaded. What is in them stays in the private folder.
NGINX_CHECK = f"""
[ -f {NGINX}/nginx.conf ] && cd {NGINX} || exit {SKIP}
cat >"$T/new"; c=$T/nginx; mkdir "$c"; : >"$T/at"
set --; for f in ./* ./.[!.]*; do if [ -e "$f" ] && [ "$f" != ./modules ]; then set -- "$@" "$f"; fi; done
[ "$(du -skLc "$@" 2>/dev/null | tail -n1 | cut -f1)" -le 8192 ] || exit {SKIP}
cp -RL "$@" "$c/" 2>/dev/null
if [ -e modules ]; then ln -s "$(readlink -f modules)" "$c/modules"; fi
if [ "$rel" ] && [ -d "$(dirname "$c/$rel")" ]; then cat "$T/new" >"$c/$rel"; printf '%s\\n' "$c/$rel" >"$T/at"; fi
export real c T
if [ -e "$real" ]; then
  find -L . -path ./modules -prune -o -type f -exec sh -c 'for f do
    if [ "$f" -ef "$real" ]; then cat "$T/new" >"$c/$f"; printf "%s\\n" "$c/${{f#./}}" >>"$T/at"; fi
  done' sh {{}} + 2>/dev/null
fi
find "$c" -type f -exec sed -i "s#{NGINX}/#$c/#g" {{}} +
limited {CHECK_SECONDS} nginx -T -c "$c/nginx.conf" >"$T/all" 2>"$T/out" </dev/null; code=$?
if grep -q 'invalid option' "$T/out"; then
  limited {CHECK_SECONDS} nginx -t -c "$c/nginx.conf" >"$T/out" 2>&1 </dev/null; code=$?; echo yes >"$T/used"
else
  while IFS= read -r at; do grep -qxF "# configuration file $at:" "$T/all" && echo yes; done <"$T/at" >"$T/used"
fi
emit used 0 <"$T/used"; emit out $code <"$T/out"
"""

# Host keys are not copied: the settings go on pointing to the real ones.
_INCLUDE = "/^[[:space:]]*[Ii][Nn][Cc][Ll][Uu][Dd][Ee]/"
SSHD_CHECK = f"""
cat >"$T/new"; c=$T/ssh; mkdir "$c" "$c/sshd_config.d"
cp {SSH}/sshd_config "$c/" 2>/dev/null
for f in {SSH}/sshd_config.d/*; do if [ -f "$f" ]; then cp "$f" "$c/sshd_config.d/"; fi; done
cat "$T/new" >"$c/$rel"
for f in "$c/sshd_config" "$c"/sshd_config.d/*; do
  if [ -f "$f" ]; then
    sed -i -e "{_INCLUDE}s#{SSH}/sshd_config\\.d#sshd_config.d#g" -e "{_INCLUDE}s#sshd_config\\.d#$c/sshd_config.d#g" "$f"
  fi
done
mkdir -p -m 0755 /run/sshd
limited {CHECK_SECONDS} "$(command -v sshd)" -t -f "$c/sshd_config" >"$T/out" 2>&1 </dev/null; code=$?
emit out $code <"$T/out"
"""

# The file by itself, and then with the others: the same alias in two files is a mistake too. If they were already
# wrong together, only the file itself counts, or nobody could repair them one by one.
SUDOERS_CHECK = f"""
command -v visudo >/dev/null 2>&1 || {{ echo 'visudo is missing on this server, so nothing can check this file.' | emit out 1; exit 0; }}
cat >"$T/new"; c=$T/all; mkdir "$c" "$c/sudoers.d"
visudo -c -f "$T/new" >"$T/out" 2>&1 </dev/null; code=$?
together() {{
  sed -i "s#{SUDOERS}\\.d#$c/sudoers.d#g" "$c/sudoers"
  visudo -c -f "$c/sudoers" >"$1" 2>&1 </dev/null
}}
if [ $code = 0 ] && cp {SUDOERS} "$c/sudoers" 2>/dev/null; then
  for f in {SUDOERS}.d/*; do if [ -f "$f" ]; then cp "$f" "$c/sudoers.d/"; fi; done
  if together "$T/before"; then
    cat "$T/new" >"$c/$rel"; chmod 440 "$c/$rel"
    together "$T/after" || {{ code=1; cat "$T/after" >"$T/out"; }}
  fi
fi
emit out $code <"$T/out"
"""

# With the options Docker was started with: the same setting in both places keeps it from starting.
DOCKER_CHECK = f"""
dockerd --help 2>/dev/null | grep -q -- --validate || exit {SKIP}
cat >"$T/new"
pid=$(cat /run/docker.pid 2>/dev/null || cat /var/run/docker.pid 2>/dev/null)
if [ "$pid" ] && [ "$(cat "/proc/$pid/comm" 2>/dev/null)" = dockerd ]; then cat "/proc/$pid/cmdline" >"$T/args"
else printf 'dockerd\\0' >"$T/args"; fi
xargs -0 sh -c 'new=$1; shift 2; exec dockerd "$@" --validate --config-file "$new"' sh "$T/new" <"$T/args" >"$T/out" 2>&1; code=$?
emit out $code <"$T/out"
"""

_NEW = "@NEW@"  # stands for the copy; shlex.quote leaves it as it is


def compose_check(server: Server, path: str) -> str:
    if used_by := server.project_with(path):
        project = used_by.project
        folder = project.working_dir
        if used_by.env == path:
            command = f'{compose(project, env_file=_NEW)} "$@"'
        else:
            project = project.model_copy(update={"config_files": [
                _NEW if real == path else file for file, real in zip(project.config_files, used_by.compose, strict=True)]})
            command = (f'if [ -f {quote(project.env_path)} ]; then {compose(project)} "$@"; '
                       f'else {compose(project, env_file="/dev/null")} "$@"; fi')
    else:
        folder, main = parent(path), _main_compose_file(path) or path
        files = [_NEW] if main == path else [main, _NEW]
        command = f"[ -f {quote(main)} ] || exit {SKIP}\n" if main != path else ""
        command += (f"clean docker compose --project-directory {quote(folder)} "
                    + " ".join(f"-f {quote(file)}" for file in files) + ' "$@"')
    return CLEAN + f"""
cat >"$T/new"; cd {quote(folder)} || exit {SKIP}
ask() {{ {command.replace(_NEW, '"$T/new"')}; }}
ask config -q >"$T/out" 2>&1 </dev/null; code=$?
emit out $code <"$T/out"
"""


async def check(conn: InstanceConnection, server: Server, path: str, asked: str, data: bytes) -> Checked:
    """`path`: where the text will be, without links."""
    found = await conn.runner.run(f"{LOOK}{LINKED}\nf={quote(path)}; linked", timeout=30)
    names = (path, asked, Fields(found).next())
    tool = tool_for(conn, server, *names)
    if tool is None:
        return Checked(FileCheck(tool=None, ok=True))
    if tool in ("json", "docker"):
        result = check_json(data, tool)
        if tool == "json" or not result.ok:
            return Checked(result)
    rel = ""
    if tool == "nginx":
        script = NGINX_CHECK
        rel = next((place[len(NGINX) + 1:] for place in names[:2] if inside(place, NGINX)), "")
    elif tool == "compose":
        script = compose_check(server, path)
    else:
        script = {"sshd": SSHD_CHECK, "sudoers": SUDOERS_CHECK, "docker": DOCKER_CHECK}[tool]
        rel = (_place(tool, names) or path).removeprefix(f"{SSH}/" if tool == "sshd" else "/etc/")
    done = await conn.runner.run(
        f'umask 077\n{LOOK}{EMIT}printf %s "$T" | emit temp 0\nreal={quote(path)}; rel={quote(rel)}\n{script}',
        input=data, timeout=CHECK_SECONDS + 35)
    if done.exit_code == SKIP:
        return Checked(check_json(data) if path.endswith(".json") else FileCheck(tool=None, ok=True))
    sections = parse_sections(done)
    if "out" not in sections:
        raise AppError(ErrorCode.command_failed, "The new text could not be checked, so nothing was saved.",
                       hint="The disk of the server may be full.", detail=done.stderr.strip()[-1000:] or None)
    out, temp = sections["out"], sections["temp"].text
    output = _readable(out.text, {f"{temp}/new": path, f"{temp}/nginx/": f"{NGINX}/", f"{temp}/ssh/": f"{SSH}/",
                                  f"{temp}/all/": "/etc/"})
    if out.code in (124, 137, 143) and tool in ("nginx", "sshd"):
        output = f"{output}\nThe check did not finish within {CHECK_SECONDS} seconds.".strip()
    used = tool != "nginx" or bool(sections["used"].data)
    if out.code == 0 and not used:
        output = ("nginx does not read this file as part of its settings at the moment, so this only says that its other "
                  "files are right.")
    return Checked(FileCheck(tool=tool, ok=out.code == 0, output=output), used)


def _readable(text: str, names: dict[str, str]) -> str:
    text = re.sub(r"\x1b\[[0-9;]*m", "", text)
    for copy, real in names.items():
        text = text.replace(copy, real)
    return "\n".join(clean(line.replace("\t", "    ")) for line in text.strip().splitlines())[:MAX_OUTPUT]
