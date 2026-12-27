"""Reads one repository, and finds all of them on a server."""

import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from shlex import quote

from app.errors import AppError
from app.schemas import ErrorCode, GitEarlier, GitProject, GitRepo, GitRepos, Project
from app.services import compose_service, git_parse, git_text
from app.services.git_parse import Changed, Left, shown
from app.services.git_shell import OPEN, ROOT, STATE, STATUS_LIMIT, TOO_LONG, WHERE, Answer, answer, run
from app.ssh.session_manager import InstanceConnection

PLACES = ("/opt", "/srv", "/home", "/var/www", "/root")
MOST_REPOS = 60
READ_SECONDS = 8  # for one repository in the list
ALL_SECONDS = 18  # no new one is started after this
UNREADABLE = "It could not be read: "
BUSY = {"rebase-merge": "a rebase", "rebase-apply": "a rebase", "MERGE_HEAD": "a merge",
        "CHERRY_PICK_HEAD": "a cherry-pick", "REVERT_HEAD": "a revert", "BISECT_LOG": "a search with git bisect"}
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


@dataclass
class Head:
    ref: str
    sha: str
    upstream: str
    at: str
    subject: str


@dataclass
class State:
    repo: GitRepo
    found: Answer
    say: Callable[[str], str] = git_text.clean  # cuts out the logins of this repository
    changes: list[Changed] = field(default_factory=list)
    changes_cut: bool = False
    heads: dict[str, Head] = field(default_factory=dict)  # by branch name
    earlier: list[tuple[Left, str | None]] = field(default_factory=list)  # with why not
    settings: dict[str, list[str]] = field(default_factory=dict)
    fetch_from: str = ""
    push_remote: str = ""
    push_branch: str = ""
    push_tip: str | None = None  # None: not at the remote yet
    bare: bool = False

    @property
    def head(self) -> str | None:
        return self.repo.head.sha if self.repo.head else None

    @property
    def target(self) -> str | None:
        return f"{self.push_remote}/{self.push_branch}" if self.push_remote and self.push_branch else None

    @property
    def address(self) -> str:
        """Of the remote to fetch from."""
        return self.say((self.settings.get(f"remote.{self.fetch_from}.url") or [""])[0])


def _problem(found: Answer) -> str | None:
    owner = shown(found.text("owner"))
    if "nobody" in found:
        return f"It belongs to user number {found.text('uid')}, who has no name on this server, so git cannot run as them."
    if "away" in found:
        return f"git runs as {owner} here, and {owner} may not open this folder."
    if "check" not in found:
        reason = git_text.last_words(git_text.clean(shown(found.noise)), 200)
        return f"git could not run as {owner}" + (f": {reason}" if reason else ".")
    said = shown(found.printed("check"))
    if found.code("check") in TOO_LONG:
        return "git did not answer in time."
    if re.search("dubious ownership|unsafe repository", said):
        return f"The folder and its .git belong to different users, and this version of git refuses that. git runs as {owner}."
    if found.code("check"):
        reason = git_text.last_words(git_text.clean(said), 200)
        return "The .git folder is damaged or empty." if "not a git repository" in said else UNREADABLE + reason
    if said.startswith("true"):
        return "It only stores commits and has no files of its own (a bare repository)."
    if "top" in found and found.printed("top").rstrip("\n") != found.printed("path"):
        return "The .git folder is damaged, or its files are kept in another folder."
    if "status" not in found:
        return "git did not answer in time."
    return None


def _author(settings: dict[str, list[str]]) -> str | None:
    name, email = ((settings.get(f"author.{key}") or settings.get(f"user.{key}") or [""])[-1].strip()
                   for key in ("name", "email"))
    return shown(f"{name} <{email}>") if name and email else None


def _earlier(entries: list[Left], repo: GitRepo, heads: dict[str, Head], lost: set[str]) -> list[tuple[Left, str | None]]:
    """The commits it is possible to go back to, each once. The branch of now counts first: going back on it is
    what people mean after a pull."""
    best: dict[str, tuple[tuple, Left, str | None]] = {}
    for age, entry in enumerate(entries):
        if repo.head and entry.sha == repo.head.sha:
            continue
        reason = None
        if entry.branch and entry.branch != repo.branch:
            name = shown(entry.branch)
            if entry.branch not in heads:
                reason = f"This server was on the branch {name} then, and that does not exist any more."
            elif heads[entry.branch].sha != entry.sha:
                reason = f"This server was on the branch {name} then. Switch to {name} first."
        if not reason and (entry.branch == repo.branch or not repo.branch) and entry.sha in lost:
            reason = ("This server has commits that are nowhere else, and they would be lost. "
                      "Push them first, or save them in a branch in a terminal.")
        rank = (reason is not None, entry.branch != repo.branch, age)
        if entry.sha not in best or rank < best[entry.sha][0]:
            best[entry.sha] = rank, entry, reason
    return sorted(((entry, reason) for _, entry, reason in best.values()), key=lambda item: item[0].at, reverse=True)


def _refusals(state: State) -> dict[str, str]:
    """Every action that is not possible now, with the reason. Not the ones that would only find nothing to do."""
    repo, no = state.repo, {}
    first = "It has no commit yet."
    unfinished = f"{repo.busy[0].upper()}{repo.busy[1:]}. Finish or stop it in a terminal first." if repo.busy else None
    loose = "It is not on a branch now, but on a tag or a single commit. Switch to a branch first."
    both = ("There are new commits here and at the remote. Someone has to merge them in a terminal, "
            "this app does not do that.")
    if not state.fetch_from:
        no["fetch"] = "It has no remote repository, so there is nothing to fetch from."
    if unfinished:
        no["pull"] = no["switch"] = no["go_back"] = no["commit"] = unfinished
    if not repo.head:
        no.setdefault("pull", first + " Clone it again, or make the first commit.")
        no.setdefault("switch", first)
    elif not repo.branch:
        no.setdefault("pull", loose)
    elif not repo.upstream:
        no.setdefault("pull", f"The branch {repo.branch} does not follow a branch at a remote, so there is nothing to pull.")
    elif repo.behind is None:
        no.setdefault("pull", f"{repo.upstream}, which this branch follows, does not exist any more. Switch to another branch.")
    elif repo.ahead and repo.behind:
        no.setdefault("pull", both)
    if not state.earlier:
        no.setdefault("go_back", "There is nothing to go back to: git remembers no other commit on this server.")
    elif all(reason for _, reason in state.earlier):
        no.setdefault("go_back", state.earlier[0][1])
    if not repo.branch:
        no.setdefault("commit", loose)
    counts = git_parse.counts(state.found.text("pushahead"))
    if not repo.head:
        no["push"] = first
    elif not repo.branch:
        no["push"] = loose
    elif not state.target:
        no["push"] = "It has no remote repository, so there is nowhere to push to."
    elif (state.settings.get(f"remote.{state.push_remote}.mirror") or ["false"])[-1].lower() in ("true", "yes", "on", "1", ""):
        no["push"] = "Its remote is set up as a mirror: a push would replace everything there. This app does not do that."
    elif state.push_tip and counts:
        ahead, behind = counts
        if ahead and behind:
            no["push"] = both
        elif behind:
            no["push"] = f"{shown(state.target)} has commits that are not here yet. Pull first."
    return no


def read_state(found: Answer, projects: Sequence[Project] = ()) -> State:
    """What STATE printed. `projects`: the ones whose folder belongs to this repository."""
    repo = GitRepo(path=shown(found.text("path")), owner=shown(found.text("owner")),
                   projects=[GitProject(id=project.id, name=project.name) for project in projects])
    if repo.owner == "UNKNOWN":
        repo.owner = found.text("uid")
    state = State(repo, found, bare=found.printed("check").startswith("true"))
    if problem := _problem(found):
        repo.problem = problem
        repo.refused = dict.fromkeys(("fetch", "pull", "switch", "go_back", "commit", "push"), problem)
        return state
    state.settings = settings = git_parse.settings(found.text("config"))
    addresses = [value for key, values in settings.items() if key.startswith(("remote.", "branch.")) for value in values]
    addresses += [key[4:].rpartition(".")[0] for key in settings if key.startswith("url.")]
    state.say = git_text.cleaner(addresses, [value for key, values in settings.items() if key.endswith(".extraheader")
                                             for value in values])
    branch = found.text("branch").removeprefix("refs/heads/") or None
    for line in found.printed("heads").split("\n"):
        if len(parts := line.split("\0")) == 5:
            state.heads[parts[0].removeprefix("refs/heads/")] = Head(*parts)
    repo.branch = branch
    repo.head = next(iter(git_parse.commits(found.text("head"))), None)
    if upstream := found.text("upstream"):
        repo.upstream = shown(git_parse.short_ref(upstream))
        repo.ahead, repo.behind = git_parse.counts(found.text("ahead")) or (None, None)
    fetched = found.text("fetched").split()
    if len(fetched) == 2 and fetched[1] != "0":  # empty after one that failed
        repo.fetched_at = git_parse.moment(fetched[0])
    listed, _, code = found.printed("status").rpartition("exit ")
    if code == "0" or len(found.data("status")) >= STATUS_LIMIT:
        state.changes_cut = code != "0"
        state.changes = git_parse.status(listed if code == "0" else found.printed("status").rpartition("\0")[0])
        repo.changed = len(state.changes)
    repo.author = _author(settings)
    repo.submodules = found.code("modules") == 0
    if unfinished := next((BUSY[name] for name in found.printed("busy").split() if name in BUSY), None):
        repo.busy = f"{unfinished} was started and not finished"
    state.fetch_from = found.text("fetchfrom")
    if state.fetch_from:
        repo.remote = state.address or None
    if len(parts := found.text("pushto").split("\n")) == 3:
        state.push_remote, state.push_branch = parts[0], parts[1]
        state.push_tip = found.text("pushtip").strip() or None
    entries = git_parse.reflog(found.text("reflog"), branch)
    state.earlier = _earlier(entries, repo, state.heads, set(found.printed("lost").split()))
    repo.refused = _refusals(state)
    if branch:
        repo.branch = shown(branch)
    return state


def earlier(state: State) -> list[GitEarlier]:
    """With what the commits are, for the ones git still has."""
    known = {commit.sha: commit for commit in git_parse.commits(state.found.printed("before"))}
    return [GitEarlier(commit=known[entry.sha], left_at=entry.at, how=entry.how, refused=reason)
            for entry, reason in state.earlier if entry.sha in known]


# --- one repository -----------------------------------------------------------------


async def projects_of(conn: InstanceConnection) -> list[Project]:
    """The Docker projects of this server. None if Docker does not answer, because git works without it."""
    if not conn.projects:
        try:
            await compose_service.list_projects(conn)
        except AppError as exc:
            if exc.info.code == ErrorCode.not_connected:
                raise
    return list(conn.projects.values())


async def read(conn: InstanceConnection, path: str, more: str = "", *, before: str = "", seconds: int = 30,
               lines: Sequence[bytes] = (), locks: Sequence[Project] = ()) -> State:
    """The repository in this folder. `before` runs before its state is read, `more` after it."""
    projects = await projects_of(conn)
    if before:
        before = f"{before}\nwas=$H\n{WHERE}"
    found = await run(conn, path, OPEN + WHERE + before + STATE + more, seconds=seconds, lines=lines, locks=locks,
                      near=[project.working_dir for project in projects])
    if "none" in found:
        raise AppError(ErrorCode.not_found, "There is no git repository in this folder.", hint="Reload the list.")
    here = found.text("path")
    return read_state(found, [project for number, project in enumerate(projects) if found.text(f"near{number}") == here])


# --- all of them --------------------------------------------------------------------

# `find` prints every .git with a letter in front: s for a submodule. Hidden folders and libraries are left out.
FIND = ROOT + f"""
PRUNE='-type d ( -name node_modules -o -name vendor -o -name .?* ! -name .git ) -prune -o -name .git -print0 -prune'
list() {{ depth=$1; shift; set -f; $W find "$@" -xdev -maxdepth "$depth" $PRUNE 2>/dev/null; }}
mark() {{ xargs -0 sh -c 'for f; do
  d=${{f%/.git}}; s=-; [ -f "$f" ] && head -n 1 "$f" | grep -q "^gitdir: .*/modules/" && s=s
  printf "%s%s\\0" $s "${{d:-/}}"; done' sh; }}
limit() {{ W=; command -v timeout >/dev/null && W="timeout -k 2 $1"; return 0; }}
near() {{ d=$(cd "$1" 2>/dev/null && pwd -P) && cd "$d" && list . 3 | sed -z "s|^\\\\./||" 2>/dev/null; }}
below() {{ cd "$1" 2>/dev/null || return 0; limit 4; d=$(pwd -P); list 3 . | xargs -0 sh -c 'd=$1; shift
  for f; do printf "%s\\0" "${{d%/}}/${{f#./}}"; done' sh "$d" | mark; }}
say version git --version
read -r count
i=0; while [ $i -lt "$count" ]; do
  IFS= read -r p
  say top$i top "$p"
  say below$i below "$p"
  i=$((i + 1))
done
places() {{ set --; for p in {" ".join(PLACES)}; do p=$(cd "$p" 2>/dev/null && pwd -P) && set -- "$@" "$p"; done
  [ $# = 0 ] && return; limit 12; list 5 "$@"; [ $? -lt 124 ] || printf 'late\\0'; }}
found() {{ places | mark; }}
say found found
"""

LIST = ROOT + f"""LIMIT={READ_SECONDS}; BODY={quote(OPEN + WHERE + "SLOW=5" + STATE)}
T=$(mktemp -d) || exit 90
trap 'rm -rf "$T"' EXIT
start=$(date +%s); i=0; last=0
while IFS= read -r p; do
  if [ $(($(date +%s) - start)) -gt {ALL_SECONDS} ]; then echo "@late AA==" >"$T/$i"
  else repo "$p" >"$T/$i" 2>&1 </dev/null & fi
  i=$((i + 1)); [ $((i % 6)) != 0 ] || wait
done
wait
n=$i; i=0; while [ $i -lt $n ]; do echo "@@"; cat "$T/$i"; echo; i=$((i + 1)); done
"""


def _choose(found: Answer, asked: int) -> tuple[list[str], bool]:
    """Folders with a repository: first those of the projects, then the ones asked for, then the rest."""
    order: dict[str, bool] = {}
    for number in range(asked):
        if top := found.printed(f"top{number}"):
            order.setdefault(top, False)
    lists = [found.names(f"below{number}") for number in range(asked)] + [sorted(found.names("found"))]
    for item in (item for names in lists for item in names if item[1:2] == "/"):
        order[item[1:]] = order.get(item[1:], False) or item[0] == "s"
    folders = {folder for folder, submodule in order.items() if not submodule}
    chosen = [folder for folder, submodule in order.items() if not _CONTROL.search(folder) and not (
        submodule and any(folder.startswith(other.rstrip("/") + "/") for other in folders))]
    return chosen[:MOST_REPOS], len(chosen) > MOST_REPOS


async def list_repos(conn: InstanceConnection, also: dict[str, str]) -> GitRepos:
    """`also`: folders to look in too, as they were typed and as plain paths."""
    projects = [project for project in await projects_of(conn) if not _CONTROL.search(project.working_dir)]
    asked = [*(project.working_dir for project in projects), *also.values()]
    result = await conn.runner.run(FIND, timeout=60, input="".join(f"{line}\n" for line in [len(asked), *asked]).encode())
    found = answer(result.stdout)
    if "nogit" in found:
        return GitRepos(git=None, repos=[])
    if "version" not in found:
        raise AppError(ErrorCode.command_failed, "The server could not look for repositories.",
                       detail=result.stderr.strip()[-1000:] or None)
    chosen, cut = _choose(found, len(asked))
    result = await conn.runner.run(LIST, timeout=60, input="".join(f"{path}\n" for path in chosen)
                                   .encode("utf-8", "surrogateescape"))
    repos = []
    near = {project.id: found.printed(f"top{number}") for number, project in enumerate(projects)}
    for path, text in zip(chosen, re.split(r"^@@\n", result.stdout, flags=re.MULTILINE)[1:], strict=False):
        part = answer(text)
        if "none" in part:
            continue  # gone since
        if "late" in part:
            why = "There was no time left to read it. Open it to try again."
            repos.append(GitRepo(path=shown(path), owner="", problem=why))
            continue
        state = read_state(part, [project for project in projects if near[project.id] == path])
        if not state.bare:
            repos.append(state.repo)
    repos.sort(key=lambda repo: not repo.projects)
    version = re.search(r"\d[\w.]*", shown(found.text("version")))
    listed = {repo.path for repo in repos}
    missing = [folder for number, folder in enumerate(also, len(projects)) if not listed & {
        shown(item) for item in [found.printed(f"top{number}"), *(name[1:] for name in found.names(f"below{number}"))]}]
    return GitRepos(git=version[0] if version else "unknown", repos=repos, missing=missing,
                    truncated=cut or "-late" in found.names("found"))

