"""Runs git on a server as the user who owns the repository.

Two shells: the outer one is root. It finds out whose `.git` it is and starts the inner one as that user. The inner script
and the folder go there in environment variables, so nothing has to be quoted a second time. git never runs as root in
somebody else's repository, because its settings and hooks can start any program."""

import base64
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from shlex import quote

from app.errors import AppError
from app.schemas import ErrorCode, Project
from app.services.env_service import lock_file, write_error
from app.services.git_parse import COMMIT_FORMAT, HEAD_FORMAT
from app.services.shell import MAKE_JOBS_DIR, Section
from app.ssh.session_manager import InstanceConnection

TOO_LONG = (124, 137, 143)  # what `timeout` leaves behind
STATUS_LIMIT = 4_000_000

# `say NAME command...` prints one line that `sections` reads back, whatever the command prints. The exit code is part
# of the data, so no temporary file is needed: the owner may have nowhere to write one.
SAY = """say() { n=$1; shift; printf '@%s ' "$n"; { "$@" </dev/null 2>/dev/null; printf '\\nexit %s' "$?"; } |
  base64 | tr -d '\\n'; echo; }
"""

_KEPT = ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY", "http_proxy", "https_proxy", "all_proxy", "no_proxy")

ROOT = SAY + f"""
# The real folder, and no submodule: those belong to the repository around them.
submodule() {{ [ -f "$1/.git" ] && head -n 1 "$1/.git" | grep -q '^gitdir: .*/modules/'; }}
top() {{
  d=$(cd "$1" 2>/dev/null && pwd -P) || return 0; first=; i=0
  while [ $i -le 6 ]; do
    if [ -e "$d/.git" ]; then
      submodule "$d" || {{ printf %s "$d"; return 0; }}
      first=${{first:-$d}}
    fi
    [ "$d" = / ] && break
    d=${{d%/*}}; d=${{d:-/}}; i=$((i + 1))
  done
  printf %s "$first"
}}
# Everything counts that git takes settings or programs from: whoever may change one of them decides what git runs. So does
# the folder itself, where the others can be replaced. If any of it is not root's, git must not be root.
whose() {{
  if [ -f .git ]; then
    d=$(sed -n '1s/^gitdir: //p' .git); c=$d
    [ -f "$d/commondir" ] && {{ read -r c <"$d/commondir"; case $c in /*) ;; *) c=$d/$c ;; esac; }}
    set -- "$d" "$d/config.worktree"
  else c=.git; set --; fi
  {{ stat -c '%u %g %U' .git; stat -L -c '%u %g %U' .git "$@" "$c" "$c/config" "$c/hooks" "$c"/hooks/* .
    git config -f "$c/config" --get-regexp '^(core\\.hookspath|include\\.path|includeif\\..*\\.path)$' |
      sed 's/^includeif\\..*\\.path /include.path /' | while read -r k p; do
        case $p in /*) ;; '~/'*) p=$HOME/${{p#'~/'}} ;; *) [ "$k" = include.path ] && p=$c/$p ;; esac
        stat -L -c '%u %g %U' "$p" "${{p%/*}}/." "$p"/*
      done; }} 2>/dev/null |
    awk '$1 != 0 {{ print; done = 1; exit }} {{ last = $0 }} END {{ if (!done && last) print last }}'
}}
RUN='if command -v timeout >/dev/null; then exec timeout -k 2 "$SF_LIMIT" sh -c "$SF_BODY"; fi; exec sh -c "$SF_BODY"'
repo() {{
  R=$(cd "$1" 2>/dev/null && pwd -P) && [ -e "$R/.git" ] && cd "$R" || {{ say none true; return 0; }}
  say path printf %s "$R"
  o=$(whose); u=${{o%% *}}; o=${{o#* }}; g=${{o%% *}}; o=${{o#* }}
  [ -n "$u" ] || {{ say none true; return 0; }}
  say owner printf %s "$o"
  say uid printf %s "$u"
  set -- env -i HOME="$HOME" PATH="$PATH" LC_ALL=C SF_PATH="$PATH" SF_R="$R" SF_LIMIT="$LIMIT" SF_BODY="$BODY" \\
    {" ".join(f'${{{name}:+"{name}=${name}"}}' for name in _KEPT)}
  if [ "$u" = 0 ]; then "$@" sh -c "$RUN"
  elif [ "$o" != UNKNOWN ]; then "$@" su -s /bin/sh "$o" -c "$RUN"
  elif setpriv --reuid "$u" --regid "$g" --clear-groups true 2>/dev/null; then
    "$@" HOME=/nonexistent setpriv --reuid "$u" --regid "$g" --clear-groups sh -c "$RUN"
  else say nobody true; fi
}}
command -v git >/dev/null || {{ say nogit true; exit 0; }}
"""

# Submodules are left alone, the pager and colours are off, and nothing starts in the background.
GIT = ("git -c safe.directory=\"$R\" -c gc.auto=0 -c maintenance.auto=false -c core.fsmonitor= -c core.quotePath=false "
       "-c color.ui=false -c core.pager=cat -c log.showSignature=false -c i18n.logOutputEncoding=UTF-8 "
       "-c i18n.commitEncoding=UTF-8 -c advice.detachedHead=false -c submodule.recurse=false -c merge.autoStash=false")

# The start of every inner script. $D: git's folder, $B: the branch as refs/heads/..., $H: the current commit
OPEN = SAY + f"""PATH=$SF_PATH; LC_ALL=C; export PATH LC_ALL; R=$SF_R; LIMIT=$SF_LIMIT
unset SF_PATH SF_R SF_LIMIT SF_BODY DISPLAY
GIT_TERMINAL_PROMPT=0 GIT_ASKPASS=false SSH_ASKPASS=false SSH_ASKPASS_REQUIRE=never GIT_OPTIONAL_LOCKS=0
GIT_EDITOR=: GIT_PAGER=cat
export GIT_TERMINAL_PROMPT GIT_ASKPASS SSH_ASKPASS SSH_ASKPASS_REQUIRE GIT_OPTIONAL_LOCKS GIT_EDITOR GIT_PAGER
limit() {{ W=; command -v timeout >/dev/null && W="timeout -k 2 $1"; return 0; }}
limit "$LIMIT"
g() {{ $W {GIT} "$@"; }}
commits() {{ g log --no-color --decorate=full --format={quote(COMMIT_FORMAT)} "$@" --; }}
files() {{ g diff-tree -r -M --raw --numstat -z "$1" "$2" --; }}
nothing() {{ g hash-object -t tree /dev/null; }}
cd "$R" 2>/dev/null || {{ say away true; exit 0; }}
check() {{ g rev-parse --is-bare-repository --git-dir 2>&1; }}
say check check
D=$(g rev-parse --git-dir 2>/dev/null) || exit 0
case $D in /*) ;; *) D=$R/$D ;; esac
"""

# $U: what a pull takes from, $FR: the remote to fetch from, $PR and $X: remote and branch a push goes to, $T: that branch
# as of the last fetch. git may have a different remote and another name for each direction.
WHERE = """B=$(g symbolic-ref -q HEAD); b=${B#refs/heads/}
H=$(g rev-parse -q --verify 'HEAD^{commit}')
U=; [ -n "$B" ] && [ -n "$H" ] && U=$(g for-each-ref --format='%(upstream)' "$B")
last() { g config --get-all "$1" | tail -n 1; }
known() { [ -n "$1" ] && [ "$1" != . ] && g config --get-all "remote.$1.url" >/dev/null; }
main=origin; known "$main" || main=$(g remote | head -n 1)
FR=$(last "branch.$b.remote"); up=$FR; known "$FR" || FR=$main
PR=$(last "branch.$b.pushRemote"); [ -n "$PR" ] || PR=$(last remote.pushDefault); [ -n "$PR" ] || PR=$FR
known "$PR" || PR=$main
X=$b; T=refs/remotes/$PR/$b; merge=$(last "branch.$b.merge")
if [ "$PR" = "$up" ]; then case $merge in refs/heads/*) X=${merge#refs/heads/}; T=${U:-refs/remotes/$PR/$X} ;; esac; fi
"""

STATE = f"""
say top g rev-parse --show-toplevel
say branch printf %s "$B"
say head commits -1 HEAD
say config g config -z --get-regexp '^(remote|branch|url|http|user|author)\\.'
busy() {{ for f in rebase-merge rebase-apply MERGE_HEAD CHERRY_PICK_HEAD REVERT_HEAD BISECT_LOG; do
  [ -e "$D/$f" ] && echo $f; done; }}
say busy busy
say modules test -e .gitmodules
say fetched stat -c '%Y %s' "$D/FETCH_HEAD"
say heads g for-each-ref --format={quote(HEAD_FORMAT)} refs/heads
say reflog tail -n 60 "$D/logs/HEAD"
status() {{ limit "${{SLOW:-5}}"; {{ g status --porcelain -z --untracked-files=all --ignore-submodules=dirty
  printf 'exit %s' "$?"; }} | head -c {STATUS_LIMIT}; }}
say status status
say upstream printf %s "$U"
say ahead g rev-list --left-right --count "HEAD...$U" --
say fetchfrom printf %s "$FR"
say pushto printf '%s\\n%s\\n%s' "$PR" "$X" "$T"
say pushtip g rev-parse -q --verify "$T^{{commit}}"
say pushahead g rev-list --left-right --count "HEAD...$T" --
# Which commits of the reflog cannot be gone back to, because commits that only this branch has would be lost.
others=$(g for-each-ref --format='%(refname)' refs/heads refs/remotes refs/tags | awk -v b="$B" '$0 != b {{ print "^" $0 }}')
only() {{ {{ echo HEAD; [ -z "$1" ] || echo "^$1"; [ -z "$others" ] || printf '%s\\n' "$others"; }} |
  g rev-list --max-count=1 --stdin; }}
lost() {{
  [ -n "$(only)" ] || return 0
  tail -n 60 "$D/logs/HEAD" | cut -d ' ' -f 1 | sort -u | while read -r s; do
    x=$(only "$s") && [ -z "$x" ] || echo "$s"; done; }}
say lost lost
"""

_PRIVATE_KEY = "-----BEGIN ([A-Z0-9]+ )*PRIVATE KEY|^PuTTY-User-Key-File-"

# Reads names with NUL between them, prints the ones that hold a private key.
KEYS = f"""keys() {{ limit 15; $W xargs -0 sh -c 'for f; do
  [ -f "./$f" ] && [ ! -L "./$f" ] || continue
  head -c 1048576 "./$f" | grep -qE -e "{_PRIVATE_KEY}" && printf "%s\\0" "$f"
done; :' sh; }}
"""

# For `POST` actions. $1: the commit it was on, $2: the branch
SAME = """same() { [ "$H" = "$1" ] && [ "$B" = "$2" ]; }
"""

# ssh and https can wait for ever otherwise. A connection that ssh keeps open would hold our pipe.
NETWORK = """ssh=$(g config --get core.sshCommand)
GIT_SSH_COMMAND="${ssh:-ssh} -o BatchMode=yes -o ConnectTimeout=15 -o ControlMaster=no"; export GIT_SSH_COMMAND
# ssh has its own limit for connecting, http has none
reach() { case $(last "remote.$1.url") in http*|git:*) limit 25; g ls-remote -h "$1" 2>&1 >/dev/null ;; esac; }
"""

# Paths that $1..$2 touches. In the way: files that are here and git does not know, also ignored ones, which it would
# overwrite without a word. Closed: folders where the owner may not write, so git would stop halfway.
TOUCHED = """touched() { g diff-tree -r --no-renames --name-only -z "$1" "$2" --; }
inway() { g diff-tree -r --no-renames --diff-filter=A --name-only -z "$1" "$2" -- | xargs -0 sh -c 'for f; do
  f=./$f
  if [ -d "$f" ] && [ ! -L "$f" ]; then [ -n "$(ls -A "$f")" ] || continue
  elif [ ! -e "$f" ] && [ ! -L "$f" ]; then continue; fi
  printf "%s\\0" "${f#./}"
done' sh; }
closed() { touched "$1" "$2" | xargs -0 sh -c 'for f; do
  d=./$f; while d=${d%/*}; [ ! -e "$d" ] && [ "$d" != . ]; do :; done
  [ ! -d "$d" ] || [ -w "$d" ] || printf "%s\\0" "${d#./}"
done' sh; }
"""


@dataclass
class Answer:
    sections: dict[str, Section] = field(default_factory=dict)
    noise: str = ""  # what else was printed, for example by su

    def __contains__(self, name: str) -> bool:
        return name in self.sections

    def code(self, name: str) -> int:
        return self.sections[name].code if name in self.sections else -1

    def data(self, name: str) -> bytes:
        return self.sections[name].data if name in self.sections else b""

    def text(self, name: str) -> str:
        """What a command printed, "" if it failed. With surrogates for bytes that are not UTF-8."""
        return "" if self.code(name) else self.printed(name)

    def printed(self, name: str) -> str:
        return self.data(name).decode("utf-8", "surrogateescape")

    def names(self, name: str) -> list[str]:
        return list(dict.fromkeys(item for item in self.printed(name).split("\0") if item))


def answer(text: str) -> Answer:
    result, noise = Answer(), []
    for line in text.split("\n"):
        if match := re.fullmatch(r"@(\w+) ([A-Za-z0-9+/=]+)", line):
            data, found, code = base64.b64decode(match[2]).rpartition(b"\nexit ")
            result.sections[match[1]] = Section(int(code) if found and code.isdigit() else TOO_LONG[0], data)
        elif line.strip():
            noise.append(line)
    result.noise = "\n".join(noise)[-2000:]
    return result


def encode(data: bytes) -> bytes:
    return base64.b64encode(data) + b"\n"


def _locks(projects: Sequence[Project]) -> str:
    """The locks that running deployments hold on the server, also those of another copy of this app."""
    lines = [f"( {MAKE_JOBS_DIR} ) || exit 91"] if projects else []
    for number, project in zip(range(5, 10), projects, strict=False):
        lines.append(f"exec {number}>{lock_file(project)}\n"
                     f"if command -v flock >/dev/null 2>&1; then flock -n {number} || exit 75; fi")
    return "\n".join(lines) + "\n"


async def run(conn: InstanceConnection, path: str, body: str, *, seconds: int = 30, near: Iterable[str] = (),
              lines: Sequence[bytes] = (), locks: Sequence[Project] = ()) -> Answer:
    """`body` as the owner of the repository. `near`: folders to find the repository of. `lines` are for `read` in
    the body, already encoded."""
    near = [folder for folder in near if "\n" not in folder]
    script = ROOT + _locks(locks) + f"""LIMIT={seconds}; BODY={quote(body)}
i=0; while [ $i -lt {len(near)} ]; do IFS= read -r p; say near$i top "$p"; i=$((i + 1)); done
repo {quote(path)} 2>&1 {" ".join(f"{number}>&-" for number in range(5, 10)) if locks else ""}
"""
    data = "".join(f"{folder}\n" for folder in near).encode("utf-8", "replace") + b"".join(lines)
    result = await conn.runner.run(script, input=data, timeout=seconds + 15)
    if result.exit_code == 75:
        raise write_error(75, "")
    found = answer(result.stdout)
    if "nogit" in found:
        raise AppError(ErrorCode.invalid_request, "git is not installed on this server.",
                       hint="Install it, for example with: apt install git")
    if not found.sections:
        raise AppError(ErrorCode.command_failed, "The server did not run git.",
                       detail=result.stderr.strip()[-1000:] or None)
    return found
