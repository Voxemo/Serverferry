"""The Git tab: what is in a repository on a server, and changing it without losing anything.

Every action reads the repository first, checks it against what the person saw, does one thing and reads it again. The
answer says what is true then, and not what git's exit code promised. Commit and push are in git_send.py."""

import re
from collections.abc import Sequence
from dataclasses import replace
from shlex import quote

from app.errors import AppError
from app.events import hub
from app.schemas import (
    ErrorCode,
    GitBranch,
    GitChangedEvent,
    GitCommit,
    GitCommitDetail,
    GitDetail,
    GitDiff,
    GitGoBackRequest,
    GitIncoming,
    GitPullRequest,
    GitRepo,
    GitResult,
    GitSwitchRequest,
    Project,
    ServicesChangedEvent,
)
from app.services import audit, git_parse, git_state, git_text
from app.services.env_service import server_lock
from app.services.git_parse import Changed, shown
from app.services.git_shell import KEYS, NETWORK, OPEN, SAME, TOO_LONG, TOUCHED, Answer, run
from app.services.git_state import State, read
from app.ssh.session_manager import InstanceConnection

MOST_FILES = 500
MOST_COMMITS = 100
PAGE = 50
DIFF_LIMIT = 1024 * 1024
FETCH_SECONDS, ACT_SECONDS = 120, 150


def refused(reason: str, hint: str | None = None) -> AppError:
    return AppError(ErrorCode.git_refused, reason, hint=hint)


def someone_else() -> AppError:
    return refused("Someone else changed this repository in the meantime.",
                   "Nothing was done. Reload to see how it is now, then try again.")


def many(number: int, thing: str) -> str:
    return f"{number} {thing}" if number == 1 else f"{number} {thing}s"


# --- reading ------------------------------------------------------------------------

DETAIL = KEYS + """
say numbers g diff --no-ext-diff --no-textconv --no-color -M --numstat -z --ignore-submodules=dirty HEAD --
here() { g diff --no-ext-diff --name-only -z --ignore-submodules=dirty HEAD -- || g ls-files -z
  g ls-files --others --exclude-standard -z; }
hidden() { here | keys; }
say keys hidden
say main printf %s "$main"
say track g for-each-ref --format='%(refname)%00%(upstream:track)' refs/heads
say remotes g for-each-ref --sort=-committerdate --count=500 \
  --format='%(refname)%00%(objectname)%00%(upstream)%00%(committerdate:raw)%00%(subject)' "refs/remotes/$main"
tags() { g for-each-ref --count=500 --sort=-creatordate --format='%(refname)' refs/tags ||
  g for-each-ref --count=500 --sort=-taggerdate --format='%(refname)' refs/tags; }
say tags tags
before() { tail -n 60 "$D/logs/HEAD" | cut -d ' ' -f 1 | sort -u | grep -v '^0*$' |
  commits --no-walk --ignore-missing --stdin; }
say before before
"""


def secret(change: Changed, keys: set[str]) -> str | None:
    if change.state == "deleted":
        return None
    return git_text.secret_name(shown(change.path)) or (git_text.PRIVATE_KEY if change.path in keys else None)


def _branches(state: State) -> list[GitBranch]:
    def branch(name: str, head: git_state.Head, **more) -> GitBranch:
        return GitBranch(name=shown(name), at=git_parse.moment(head.at.partition(" ")[0]),
                         subject=state.say(shown(head.subject)) or None, **more)
    tracks = dict(line.split("\0") for line in state.found.printed("track").split("\n") if line.count("\0") == 1)
    found = []
    for name, head in state.heads.items():
        ahead = behind = None
        if head.upstream and head.ref in tracks and "gone" not in tracks[head.ref]:
            ahead, behind = (int(match[1]) if (match := re.search(rf"{word} (\d+)", tracks[head.ref])) else 0
                             for word in ("ahead", "behind"))
        found.append(branch(name, head, current=shown(name) == state.repo.branch, local=True, ahead=ahead, behind=behind,
                            upstream=shown(git_parse.short_ref(head.upstream)) or None))
    found.sort(key=lambda item: (item.current, item.at.timestamp() if item.at else 0), reverse=True)
    prefix = f"refs/remotes/{state.found.text('main')}/"
    for line in state.found.printed("remotes").split("\n"):
        parts = line.split("\0")
        if len(parts) == 5 and (name := parts[0].removeprefix(prefix)) != "HEAD" and name not in state.heads:
            found.append(branch(name, git_state.Head(*parts), local=False))
    return found


async def detail(conn: InstanceConnection, path: str) -> GitDetail:
    state = await read(conn, path, DETAIL, seconds=60)
    numbers, keys = git_parse.numstat(state.found.text("numbers")), set(state.found.names("keys"))
    # Secrets first, so that none is left out when the list is cut.
    items = sorted(((item, secret(item, keys)) for item in state.changes), key=lambda pair: pair[1] is None)
    changes = []
    for item, why in items[:MOST_FILES]:
        added, removed = numbers.get(item.path, (None, None))
        changes.append(replace(item, added=added, removed=removed).change(why))
    return GitDetail(repo=state.repo, changes=changes, changes_truncated=state.changes_cut or len(items) > MOST_FILES,
                     branches=_branches(state), earlier=git_state.earlier(state),
                     tags=[shown(git_parse.short_ref(line)) for line in state.found.printed("tags").split("\n") if line])


async def _look(conn: InstanceConnection, path: str, body: str) -> Answer:
    """For questions that do not need the state of the repository."""
    found = await run(conn, path, OPEN + body)
    if "none" in found:
        raise AppError(ErrorCode.not_found, "There is no git repository in this folder.", hint="Reload the list.")
    if found.code("check"):
        raise refused(git_state.read_state(found).repo.problem or "git could not read this repository.")
    return found


async def history(conn: InstanceConnection, path: str, skip: int) -> list[GitCommit]:
    found = await _look(conn, path, f"say log commits --max-count={PAGE} --skip={skip} HEAD\n")
    return git_parse.commits(found.text("log"))


# What a commit changed is measured from the first commit before it, also for a merge.
BASE = """base=$(g rev-parse -q --verify "$sha^1^{commit}") || base=$(nothing)
"""


def _no_commit() -> AppError:
    return AppError(ErrorCode.not_found, "This commit is not in the repository.", hint="Reload the history.")


async def commit_detail(conn: InstanceConnection, path: str, sha: str) -> GitCommitDetail:
    found = await _look(conn, path, f"""sha={quote(sha)}
say one commits -1 "$sha"
body() {{ g log --no-color -1 --format=%b "$sha" -- | head -c 20000; }}
say body body
{BASE}say files files "$base" "$sha"
""")
    if not (one := git_parse.commits(found.text("one"))):
        raise _no_commit()
    files = git_parse.raw(found.text("files"))
    return GitCommitDetail(commit=one[0], body=git_text.clean(shown(found.text("body")).strip()),
                           files=[file.change() for file in files[:MOST_FILES]], files_truncated=len(files) > MOST_FILES)


def pattern(path: str) -> str:
    """A path that means only itself where git takes patterns. `:(literal)` is too new for some servers, and the
    setting for it would also reach the hooks."""
    return "./" + re.sub(r"([*?\[\\])", r"\\\1", path)


async def diff(conn: InstanceConnection, path: str, file: str, sha: str | None, start: str | None) -> GitDiff:
    if start and not sha:
        raise AppError(ErrorCode.invalid_request, "Say up to which commit.")
    if file.startswith("/") or "\0" in file or {".", "..", ""} & set(file.split("/")):
        raise AppError(ErrorCode.invalid_request, "This is not a file of the repository.")
    sides = '"$base" "$sha"' if sha else '"$base"'
    head = "base=$(g rev-parse -q --verify 'HEAD^{commit}') || base=$(nothing); sha=$base\n"
    if sha:
        head = f"sha={quote(sha)}\n" + (f"base={quote(start)}\n" if start else BASE)
    options = "--no-ext-diff --no-textconv --no-color --submodule=short -U3 -M"
    show = f"{head}show() {{ g diff {options} {sides} -- \"$@\" | head -c {DIFF_LIMIT + 65536}; }}\n"
    names = quote(pattern(file))
    found = await _look(conn, path, f"""{show}
known() {{ g rev-parse -q --verify "$base^{{tree}}" && g rev-parse -q --verify "$sha^{{tree}}"; }}
say known known
say renamed g diff --no-ext-diff -M --diff-filter=R --raw -z {sides} --
say show show {names}
other() {{ g ls-files --others --exclude-standard -z -- {names}; }}
new() {{ g diff {options} --no-index -- /dev/null {quote("./" + file)} | head -c {DIFF_LIMIT + 65536}; }}
{"" if sha else "say other other; say new new"}
""")
    if found.code("known"):
        raise _no_commit()
    data = found.data("show")
    old = next((item.old for item in git_parse.raw(found.text("renamed")) if shown(item.path) == file), None)
    if old:
        data = (await _look(conn, path, f"{show}say show show {quote(pattern(old))} {names}\n")).data("show")
    elif not data and found.names("other"):
        data = found.data("new")
    text, binary, truncated = git_parse.hunks(data, DIFF_LIMIT)
    return GitDiff(path=file, text=text, binary=binary, truncated=truncated)


INCOMING = """N=; [ -z "$U" ] || N=$(g rev-parse -q --verify "$U^{commit}")
say to printf %s "$N"
if [ -n "$H" ] && [ -n "$N" ]; then
  M=$(g merge-base "$H" "$N") || M=$H
  say commits commits --max-count=101 "$H..$N"
  say files files "$M" "$N"
  say touched touched "$H" "$N"
  say inway inway "$H" "$N"
fi
"""


def _blocked(state: State) -> list[str]:
    """Files that differ here or that git does not know, and that the new commit has too."""
    touched = set(state.found.names("touched"))
    dirty = {name for item in state.changes if item.state != "untracked" for name in (item.path, item.old) if name}
    return sorted(shown(name) for name in (dirty & touched) | set(state.found.names("inway")))


async def incoming(conn: InstanceConnection, path: str) -> GitIncoming:
    state = await read(conn, path, TOUCHED + INCOMING, seconds=60)
    if state.repo.problem or not state.repo.behind:
        return GitIncoming(repo=state.repo, to=None, commits=[], files=[])
    commits, files = git_parse.commits(state.found.text("commits")), git_parse.raw(state.found.text("files"))
    return GitIncoming(repo=state.repo, to=state.found.text("to") or None, commits=commits[:MOST_COMMITS],
                       commits_truncated=len(commits) > MOST_COMMITS, files=[file.change() for file in files[:MOST_FILES]],
                       files_truncated=len(files) > MOST_FILES, blocked_by=_blocked(state))


# --- doing something ----------------------------------------------------------------


def check(state: State, action: str, expected: str | None) -> None:
    if state.repo.problem:
        raise refused(state.repo.problem)
    if state.head != expected:
        raise someone_else()
    if reason := state.repo.refused.get(action):
        raise refused(reason)


def _short(state: State) -> str | None:
    return state.repo.head.short if state.repo.head else None


def _tell(conn: InstanceConnection, state: State, *, files: bool) -> None:
    path = state.repo.path
    hub.to_host(conn.host_key, lambda cid: GitChangedEvent(connection_id=cid, path=path))
    for project in state.repo.projects if files else []:
        hub.to_host(conn.host_key, lambda cid, pid=project.id: ServicesChangedEvent(connection_id=cid, project_id=pid))


def _contained(conn: InstanceConnection, state: State) -> list[Project]:
    return [conn.projects[item.id] for item in state.repo.projects if item.id in conn.projects]


async def act(conn: InstanceConnection, state: State, action: str, to: str, script: str, *, seconds: int,
              lines: Sequence[bytes] = (), files: bool = True, **about) -> State:
    """Runs `script`, which defines a shell function `act`, if the repository is still as in `state`, and reads it
    again. `files`: it changes files of the project, so no deployment may run."""
    guard = (f"{SAME}{script}\nif same {quote(state.head or '')} {quote(state.found.text('branch'))}; "
             "then say act act; else say other true; fi")
    try:
        with conn.hold():
            after = await read(conn, state.found.text("path"), 'say moved files "${was:-$(nothing)}" "$H"\n', before=guard,
                               seconds=seconds + 40, lines=lines, locks=_contained(conn, state) if files else ())
        if "act" not in after.found:
            raise refused(after.repo.problem) if after.repo.problem else someone_else()
    except AppError as exc:
        # With these two nothing was started. With any other nobody knows.
        result = "failed" if exc.info.code in (ErrorCode.git_refused, ErrorCode.deploy_locked) else "unknown"
        await audit.record(conn, f"git.{action}", state.repo.path, result, before=_short(state), to=to,
                           error=exc.info.code, **about)
        raise
    finally:
        _tell(conn, state, files=files)
    return after


async def record(conn: InstanceConnection, action: str, before: State, after: State, to: str, ok: bool, **about) -> None:
    await audit.record(conn, f"git.{action}", before.repo.path, "ok" if ok else "failed",
                       **({"before": _short(before), "after": _short(after), "to": to} | about))


def said(after: State) -> str:
    return after.say(shown(after.found.printed("act")))


def failure(before: State, after: State) -> str:
    """Why git did not do it, for a person."""
    words = said(after)
    if after.found.code("act") in TOO_LONG:
        text = "It took too long and was stopped."
    elif known := git_text.explain_local(words, after.repo.path, after.repo.owner):
        text = f"{known.info.message} {known.info.hint}"
    else:
        text = f"git did not do it. It said: {git_text.last_words(words) or 'nothing'}"
    if after.head == before.head and (after.repo.changed or 0) > (before.repo.changed or 0):
        text += (f"\nIt stopped halfway: {many(after.repo.changed or 0, 'file')} here "
                 f"{'differs' if after.repo.changed == 1 else 'differ'} from the last commit now.")
    return text


def moved(after: State) -> list[Changed]:
    return git_parse.raw(after.found.text("moved"))


def afterwards(after: State) -> str:
    """For something that happened, and then a hook failed."""
    if not after.found.code("act"):
        return ""
    return f" But something failed afterwards: {git_text.last_words(said(after)) or 'git did not say what'}"


async def _finish(conn: InstanceConnection, action: str, before: State, after: State, to: str, ok: bool,
                  message: str) -> GitResult:
    files = moved(after) if after.head != before.head else []
    blocked = [] if ok else [shown(name) for name in git_text.files_in_the_way(after.found.printed("act"))]
    if blocked:
        message = _in_the_way(blocked)
    elif ok:
        message += afterwards(after)
    else:
        message = failure(before, after)
    await record(conn, action, before, after, to, ok)
    return GitResult(ok=ok, message=message, before=before.repo.head, after=after.repo.head,
                     files=[file.change() for file in files[:MOST_FILES]], blocked_by=blocked, repo=after.repo)


def _in_the_way(files: list[str]) -> str:
    return (f"Nothing was done, because {many(len(files), 'file')} on this server would be overwritten. "
            "Save or remove those changes first.")


async def _stopped(conn: InstanceConnection, action: str, state: State, to: str) -> GitResult | None:
    """Looks before git starts, so that it cannot stop halfway."""
    if blocked := _blocked(state):
        await record(conn, action, state, state, to, False, blocked=len(blocked))
        return GitResult(ok=False, message=_in_the_way(blocked), before=state.repo.head, after=state.repo.head,
                         blocked_by=blocked, repo=state.repo)
    if closed := [shown(name) for name in state.found.names("closed")]:
        folders = ", ".join(closed[:3]) + (f" and {len(closed) - 3} more" if len(closed) > 3 else "")
        await record(conn, action, state, state, to, False, error=ErrorCode.command_failed)
        raise AppError(ErrorCode.command_failed,
                       f"Nothing was done, because {state.repo.owner} may not write in some folders: {folders}",
                       hint="They belong to another user. See in the Files tab who owns them.")
    return None


# $N is where it goes. Prints what would change on the way.
PLAN = """say to printf %s "$N"
if [ -n "$H" ] && [ -n "$N" ]; then
  say touched touched "$H" "$N"
  say inway inway "$H" "$N"
  say closed closed "$H" "$N"
fi
"""


async def pull(conn: InstanceConnection, body: GitPullRequest) -> GitResult:
    async with server_lock(conn, "pulling changes with git"):
        state = await read(conn, body.path, f"""{TOUCHED}N=$(g rev-parse -q --verify {body.to}^{{commit}})
say upto g merge-base --is-ancestor {body.to} "$U"
say forward g merge-base --is-ancestor HEAD {body.to}
{PLAN}""", seconds=60)
        check(state, "pull", body.expected_head)
        if not state.found.text("to") or state.found.code("upto"):
            raise refused(f"This commit is not in {state.repo.upstream} any more.", "Fetch again and look at what is new.")
        if body.to == state.head:
            raise refused("There is nothing to pull: this commit is here already.")
        if state.found.code("forward"):
            raise refused("This commit does not come after the one that is here.", "Fetch again and look at what is new.")
        if stopped := await _stopped(conn, "pull", state, body.to[:7]):
            return stopped
        after = await act(conn, state, "pull", body.to[:7], f"""act() {{ limit {ACT_SECONDS}
  GIT_REFLOG_ACTION=pull; export GIT_REFLOG_ACTION
  g merge --ff-only --no-overwrite-ignore {body.to} 2>&1; }}""", seconds=ACT_SECONDS)
        return await _finish(conn, "pull", state, after, body.to[:7], after.head == body.to,
                             f"Pulled. {many(len(moved(after)), 'file')} changed on this server.")


async def switch(conn: InstanceConnection, body: GitSwitchRequest) -> GitResult:
    name, tag = body.name, body.kind == "tag"
    places = quote(f"refs/tags/{name}") if tag else f'{quote(f"refs/heads/{name}")} "refs/remotes/$main/"{quote(name)}'
    async with server_lock(conn, "switching a git repository to something else"):
        state = await read(conn, body.path, f"""{TOUCHED}for r in {places}; do
  N=$(g rev-parse -q --verify "$r^{{commit}}") && break; done
say ref printf %s "$r"
{PLAN}""", seconds=60)
        check(state, "switch", body.expected_head)
        goal, ref = state.found.text("to"), state.found.text("ref")
        if not goal:
            raise AppError(ErrorCode.not_found, f"There is no {body.kind} {name} here.",
                           hint="It may have been deleted. Fetch and look again.")
        if (state.repo.branch is None and state.head == goal) if tag else state.repo.branch == name:
            return GitResult(ok=True, message=f"It is already on {name}.", before=state.repo.head, after=state.repo.head,
                             repo=state.repo)
        if stopped := await _stopped(conn, "switch", state, name):
            return stopped
        if tag:
            words = f"--detach {quote(ref)}"
        elif ref.startswith("refs/heads/"):
            words = quote(name)
        else:
            words = f"-b {quote(name)} --track {quote(ref)}"
        after = await act(conn, state, "switch", name, f"""act() {{ limit {ACT_SECONDS}
  g checkout --no-overwrite-ignore {words} -- 2>&1; }}""", seconds=ACT_SECONDS)
        ok = after.head == goal and after.repo.branch == (None if tag else name)
        return await _finish(conn, "switch", state, after, name, ok, f"Now at the tag {name}, not on a branch."
                             if tag else f"Now on the branch {name}.")


async def go_back(conn: InstanceConnection, body: GitGoBackRequest) -> GitResult:
    async with server_lock(conn, "going back to an earlier commit with git"):
        state = await read(conn, body.path, f"""{TOUCHED}N=$(g rev-parse -q --verify {body.to}^{{commit}})
{PLAN}""", seconds=60)
        if state.repo.problem or state.head != body.expected_head or state.repo.busy or not state.earlier:
            check(state, "go_back", body.expected_head)
        entry, reason = next(((entry, reason) for entry, reason in state.earlier if entry.sha == body.to), (None, None))
        if not entry or not state.found.text("to"):
            raise refused("This server was not on this commit before, as far as git remembers.", "Reload the list.")
        if reason:
            raise refused(reason)
        if stopped := await _stopped(conn, "go_back", state, body.to[:7]):
            return stopped
        now = state.found.text("branch").removeprefix("refs/heads/") or None
        if entry.branch is None:
            words, branch = f"checkout --no-overwrite-ignore --detach {body.to} --", None
        elif entry.branch == now:
            words, branch = f"reset --keep {body.to} --", now
        else:
            words, branch = f"checkout --no-overwrite-ignore {quote(entry.branch)} --", entry.branch
        after = await act(conn, state, "go_back", body.to[:7], f"""act() {{ limit {ACT_SECONDS}
  g {words} 2>&1; }}""", seconds=ACT_SECONDS)
        ok = after.head == body.to and after.found.text("branch").removeprefix("refs/heads/") == (branch or "")
        where = f" on the branch {shown(branch)}" if branch else ", not on a branch"
        return await _finish(conn, "go_back", state, after, body.to[:7], ok, f"Now at {body.to[:7]}{where}.")


async def fetch(conn: InstanceConnection, path: str) -> GitRepo:
    with conn.hold():
        state = await read(conn, path, before=NETWORK + f"""
act() {{ reach "$FR" || return; limit {FETCH_SECONDS}; last=$D/FETCH_HEAD
  [ ! -s "$last" ] || cp -p "$last" "$last.before"
  g fetch --prune --no-recurse-submodules "$FR" 2>&1; code=$?
  # git empties it first, and its time is how anybody sees when the last fetch was
  if [ $code != 0 ] && [ ! -s "$last" ] && [ -f "$last.before" ]; then mv -f "$last.before" "$last"; fi
  rm -f "$last.before"; return $code; }}
[ -z "$FR" ] || say act act""", seconds=FETCH_SECONDS + 60)
    if reason := state.repo.refused.get("fetch"):
        raise refused(reason)
    code, remote = state.found.code("act"), shown(state.fetch_from)
    _tell(conn, state, files=False)
    if code:
        error = git_text.explain_remote(said(state), code, state.address, state.repo.path, state.repo.owner)
        await record(conn, "fetch", state, state, remote, False, error=error.info.code)
        raise error
    await record(conn, "fetch", state, state, remote, True)
    return state.repo
