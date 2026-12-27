"""Small helpers shared by the scripts we run on servers (POSIX sh: bash, dash and busybox)."""

import base64
import posixpath
import re
from dataclasses import dataclass
from shlex import quote

from app.schemas import Project
from app.ssh.root_runner import CommandResult

JOBS = "/var/tmp/serverferry"

# `emit name code <data` prints one line that parse_sections reads back, whatever the data contains.
EMIT = """emit() { printf '@%s %s ' "$1" "$2"; base64 | tr -d '\\n'; echo; }
T=$(mktemp -d) || exit 90
trap 'rm -rf "$T"' EXIT; trap 'exit 1' HUP INT TERM PIPE
"""

# In Compose the shell's variables win over .env, even empty ones. Root's shell must not decide the tags.
_KEPT = ("DOCKER_HOST", "DOCKER_CONFIG", "DOCKER_CONTEXT", "DOCKER_CERT_PATH", "DOCKER_TLS_VERIFY", "DOCKER_BUILDKIT",
         "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "http_proxy", "https_proxy", "no_proxy", "SSL_CERT_FILE", "SSL_CERT_DIR")
CLEAN = f"""clean() {{ env -i HOME="$HOME" PATH="$PATH" LC_ALL=C COMPOSE_PROGRESS=plain COMPOSE_ANSI=never \
  BUILDKIT_PROGRESS=plain COMPOSE_MENU=false DOCKER_CLI_HINTS=false \
  {" ".join(f'${{{name}:+"{name}=${name}"}}' for name in _KEPT)} "$@"; }}
"""

# Anyone may create folders in /var/tmp, so refuse one that root does not own.
MAKE_JOBS_DIR = f"""umask 077
mkdir -m 700 {JOBS} 2>/dev/null
[ ! -L {JOBS} ] && [ "$(stat -c %u {JOBS})" = 0 ] && chmod 700 {JOBS} || {{
  echo "{JOBS} is not a folder owned by root" >&2; exit 91; }}
"""


WAYS = """
there() { [ -e "$1" ] || [ -L "$1" ]; }
plain() { [ ! -L "$1" ] && [ -f "$1" ]; }
# The path without links, in $r. The x keeps line breaks at the end of a name.
real() { r=$(readlink -f "$1" && echo x) || return 1; r=${r%?x}; [ -n "$r" ]; }
"""

# Whoever may write to a folder can swap what is in it for a link at any moment, also between our check and our change, and
# root would follow it. So a folder is opened once, `hold` looks whether that is really the one that was checked, and
# from then on everything goes through the open folder. New things are made in a folder that only root can enter (`box`).
# Handles: 5 where something is, 6 where it goes, 7 the box. 9 is the deploy lock.
# hold 5|6 PATH: opens the folder that PATH is in and gives the way to PATH through it in $P
# box FOLDER: makes $H, the private folder in FOLDER, and removes it at the end
# put OLD NEW: a rename that never replaces anything and never goes into a folder
# Some disks give everything the same owner or replace root by nobody, so there the owner of the box says nothing: NFS, SMB,
# FAT, NTFS, FUSE, 9p.
HOLD = WAYS + """
hold() {
  up=${2%/*}; up=${up:-/}; [ -d "$up" ] || exit 44
  if [ "$1" = 5 ]; then exec 5<"$up/."; else exec 6<"$up/."; fi
  [ "$(readlink "/proc/self/fd/$1")" = "$up" ] || exit 45
  P=/proc/self/fd/$1/${2##*/}
}
box() {
  half=$(mktemp -d "${1%/}/.serverferry-XXXXXX") || exit 12
  H=/proc/self/fd/7
  trap 'rm -rf "$H/item" "$H/old"; rmdir "$half" 2>/dev/null' EXIT; trap 'exit 1' HUP INT TERM PIPE
  exec 7<"$half/."
  real "$1" && [ "$(readlink $H)" = "${r%/}/${half##*/}" ] || exit 45
  case $(stat -L -c %u:%a $H) in 0:700|0:*[!0-7]700|0:[0-7]700) return ;; esac
  case $(stat -f -c %t "$H/.") in
    6969|517b|ff534d42|fe534d42|4d44|2011bab0|5346544e|7366746e|65735546|1021997) ;;
    *) exit 45 ;;
  esac
}
flat=; case $(mv --help 2>&1) in *-T*) flat=-T ;; esac
put() {
  ! there "$2" || exit 17
  mv -n $flat "$1" "$2" && ! there "$1" && return 0
  if there "$1" && there "$2"; then exit 17; fi
  exit 12
}
"""


def without_handles(stderr: str) -> str:
    """Names of files as people know them."""
    return re.sub(r"/proc/self/fd/\d+/(\.serverferry-\w+/)?", "", stderr)


@dataclass(frozen=True)
class Section:
    code: int
    data: bytes

    @property
    def text(self) -> str:
        return self.data.decode("utf-8", "replace")


def parse_sections(result: CommandResult) -> dict[str, Section]:
    sections = {}
    for match in re.finditer(r"^@(\S+) (\d+) (\S*)$", result.stdout, re.MULTILINE):
        sections[match[1]] = Section(int(match[2]), base64.b64decode(match[3]))
    return sections


def default_env_path(working_dir: str) -> str:
    return posixpath.join(working_dir, ".env")


def compose(project: Project, *, env_file: str | None = None, prefix: str = "") -> str:
    """The start of a compose command. Needs CLEAN in the script. `prefix` is shell text for `env`: VAR=x, a wrapper."""
    words = ["docker", "compose", "-p", project.name, "--project-directory", project.working_dir]
    env_file = env_file or project.env_path
    if env_file != default_env_path(project.working_dir):
        words += ["--env-file", env_file]
    for file in project.config_files:
        words += ["-f", file]
    return " ".join(filter(None, ["clean", prefix, *map(quote, words)]))
