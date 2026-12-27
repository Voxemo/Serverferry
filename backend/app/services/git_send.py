"""Commit and push from a server.

Neither changes a file of the project, so a deployment may run at the same time. Both look for passwords and keys first,
because what is pushed once stays readable for everyone with access, also after it is deleted again."""

import re
from shlex import quote

from app.errors import AppError
from app.schemas import GitCommitRequest, GitOutgoing, GitPushRequest, GitRepo, GitResult
from app.services import audit, git_parse, git_text
from app.services.git_parse import Changed, shown
from app.services.git_service import (
    MOST_COMMITS,
    MOST_FILES,
    act,
    afterwards,
    check,
    failure,
    many,
    moved,
    pattern,
    record,
    refused,
    said,
    secret,
)
from app.services.git_shell import KEYS, NETWORK, TOO_LONG, encode
from app.services.git_state import State, read
from app.ssh.session_manager import InstanceConnection

NAMES_LIMIT = 1_000_000  # bytes on one command line
PUSH_SECONDS = 120


def _secret_error(files: list[str], verb: str) -> AppError:
    names = ", ".join(files[:5]) + (f" and {len(files) - 5} more" if len(files) > 5 else "")
    return refused(f"Nothing was {verb}, because these files probably hold a password or key: {names}",
                   "Whoever can read the repository could read them, also after they are deleted again.")


# --- commit -------------------------------------------------------------------------


def _author(body: GitCommitRequest, repo: GitRepo) -> tuple[str, str]:
    """(options for this commit, what to do after it)"""
    if not body.author_name or not body.author_email:
        if repo.author:
            return "", ":"
        raise refused(f"git does not know who makes this commit: no name and email are set up for {repo.owner}.",
                      "Fill in a name and an email address.")
    name, email = quote(body.author_name), quote(body.author_email)
    # author.* and committer.* would win over user.* if somebody set them
    options = " ".join(f"-c {who}.name={name} -c {who}.email={email}" for who in ("user", "author", "committer"))
    keep = f"g config --local user.name {name} && g config --local user.email {email}"
    return options, keep if body.remember_author else ":"


def commit_script(options: str, keep: str, look: bool) -> str:
    """Reads four lines: the message, the new files, all files (both with NUL between them), all files as words for the
    shell. `update-index` takes names as they are. If the commit fails, only the files that were new here leave the
    list again, so what someone else staged is never touched."""
    return f"""{KEYS}read -r message; read -r new; read -r all; read -r words
dec() {{ printf %s "$1" | base64 -d; }}
act() {{
  if [ {int(look)} = 1 ]; then k=$(dec "$all" | keys | tr '\\0' '\\n'); [ -z "$k" ] || {{ printf %s "$k"; return 3; }}; fi
  limit 60
  if [ -n "$new" ]; then dec "$new" | g update-index --add -z --stdin 2>&1 || return; fi
  eval "set -- $(dec "$words")"
  limit 120
  dec "$message" | g {options} commit --only --cleanup=whitespace -q -F - -- "$@" 2>&1
  code=$?
  if [ "$(g rev-parse -q --verify 'HEAD^{{commit}}')" = "$H" ]; then
    [ -z "$new" ] || dec "$new" | g update-index --force-remove -z --stdin
    [ $code != 0 ] || code=1
  else {keep}; fi
  return $code
}}"""


async def commit(conn: InstanceConnection, body: GitCommitRequest) -> GitResult:
    state = await read(conn, body.path, seconds=60, before="SLOW=20")
    check(state, "commit", body.expected_head)
    options, keep = _author(body, state.repo)
    changes = {shown(item.path): item for item in state.changes}
    names = list(dict.fromkeys(body.files))
    if gone := [name for name in names if name not in changes]:
        raise refused(f"{gone[0]} has no changes any more." if len(gone) == 1
                      else f"{len(gone)} of these files have no changes any more, for example {gone[0]}.",
                      "Nothing was committed. Reload the list.")
    files = [changes[name] for name in names]
    if inner := next((item for item in files if item.path.endswith("/")), None):
        raise refused(f"{shown(inner.path)} is a git repository of its own, so it cannot be committed here.")
    if not body.allow_secrets and (found := [shown(item.path) for item in files if secret(item, set())]):
        raise _secret_error(found, "committed")
    new, everything = ("".join(f"{item.path}\0" for item in group).encode("utf-8", "surrogateescape")
                       for group in ([item for item in files if item.state == "untracked"], files))
    words = " ".join(quote(pattern(name)) for item in files for name in (item.path, item.old) if name)
    if len(words.encode("utf-8", "surrogateescape")) > NAMES_LIMIT:
        raise refused("The names of these files are too long for one commit.", "Commit them in smaller parts.")
    branch, count = state.repo.branch or "", len(files)
    after = await act(conn, state, "commit", branch, commit_script(options, keep, not body.allow_secrets), seconds=200,
                      files=False, count=count, lines=[encode(item) for item in (
                          body.message.encode("utf-8", "replace"), new, everything,
                          words.encode("utf-8", "surrogateescape"))])
    code, printed, ok = after.found.code("act"), said(after), after.head != state.head
    await record(conn, "commit", state, after, branch, ok, count=count)
    if not ok and code == 3:  # git itself never ends with 3
        raise _secret_error([name for name in printed.split("\n") if name], "committed")
    result = [file.change() for file in moved(after)] if ok else []
    if ok:
        message = f"Committed {many(len(result), 'file')} on {branch}. It is only on this server until it is pushed."
        message += afterwards(after)
    elif code in TOO_LONG:
        message = ("Nothing was committed: it took too long and was stopped. A hook may be slow, or the key that signs "
                   "commits asks for a passphrase, which nobody can type here.")
    elif re.search(r"failed to sign|signing failed|incorrect passphrase|Couldn't (load|sign)", printed):
        message = ("Nothing was committed: this repository signs its commits, and that did not work here. If the key asks "
                   f"for a passphrase, commit in a terminal as {after.repo.owner}. "
                   f"git said: {git_text.last_words(printed, 300)}")
    elif not printed.strip() or re.search(r"nothing (added )?to commit|no changes added", printed):
        message = "Nothing was committed, because these files are the same as in the last commit."
    else:
        message = failure(state, after).replace("git did not do it. It said:", "Nothing was committed. git or a hook said:")
    return GitResult(ok=ok, message=message, before=state.repo.head, after=after.repo.head, files=result[:MOST_FILES],
                     repo=after.repo)


# --- push ---------------------------------------------------------------------------

# Compared with the branch at the remote ($T). If that is new there, with everything the remote has.
# $new is every version of every file that would be sent, also the ones that a later commit deletes again.
OUTGOING = """
if [ -n "$H" ] && [ -n "$PR" ] && [ -n "$X" ]; then
  tip=$(g rev-parse -q --verify "$T^{commit}")
  since="--not --remotes=$PR"; [ -z "$tip" ] || since="--not $tip"
  count=$(g rev-list --count HEAD $since --)
  if [ "$count" = 0 ]; then base=$H
  elif [ -n "$tip" ]; then base=$(g merge-base HEAD "$tip")
  else base=$(g rev-list --boundary HEAD $since -- | sed -n 's/^-//p')
    case $base in *[!0-9a-f]*) base= ;; esac  # more than one
  fi
  say goes g remote get-url --push --all "$PR"
  say count printf %s "$count"
  say base printf %s "$base"
  say commits commits --max-count=101 HEAD $since
  say files files "${base:-$(nothing)}" HEAD
  limit 40
  new=$(g rev-list --objects HEAD --not $tip --remotes="$PR" --) || late=1
  blobs() { printf '%s\\n' "$new" | g cat-file --batch-check='%(objecttype) %(objectsize) %(objectname) %(rest)' |
    sed -n 's/^blob //p'; }
  say blobs blobs
  private() { blobs | awk '$1 <= 1048576 { print $2 }' | { g cat-file --batch || echo '@@late'; } |
    awk '/^[0-9a-f]+ blob [0-9]+$/ { s = $1; next } /^@@late$/ { print "late" }
      /-----BEGIN ([A-Z0-9]+ )*PRIVATE KEY/ || /^PuTTY-User-Key-File-/ { print s }' | sort -u; }
  say private private
  [ -z "$late" ] || say late true
fi
"""


async def _outgoing(conn: InstanceConnection, path: str) -> tuple[State, GitOutgoing, int, bool]:
    """With how many commits it is, and whether there was too little time to look for keys in all of them."""
    state = await read(conn, path, OUTGOING, seconds=120)
    repo, found = state.repo, state.found
    if repo.problem or not state.target or "count" not in found or not repo.branch:
        return state, GitOutgoing(repo=repo, remote=None, target=None, to=None, commits=[], files=[]), 0, True
    settings, name = state.settings, f"remote.{state.push_remote}"
    addresses = ([line for line in found.text("goes").split("\n") if line]
                 or settings.get(f"{name}.pushurl") or settings.get(f"{name}.url", []))
    commits, files = git_parse.commits(found.text("commits")), git_parse.raw(found.text("files"))
    private = set(found.printed("private").split())
    late = "late" in found or "late" in private or found.code("private") in TOO_LONG
    sent: dict[str, str] = {}  # path -> why, for every version of every file
    for line in found.printed("blobs").split("\n"):
        if len(parts := line.split(" ", 2)) == 3 and (
                why := git_text.secret_name(shown(parts[2])) or (git_text.PRIVATE_KEY if parts[1] in private else None)):
            sent[parts[2]] = why
    listed = []
    for file in files:
        why = sent.pop(file.path, None)
        if file.state == "deleted" and why:
            why += ", and an earlier one of these commits still has it"
        elif file.state != "deleted":  # by name also if the remote has the same content under another name
            why = why or git_text.secret_name(shown(file.path))
        listed.append(file.change(why))
    # Added and deleted again on the way, so the end result does not have them.
    listed += [Changed(path, "added").change(f"{why}. It was deleted again, but an earlier one of these commits still has it")
               for path, why in sent.items()]
    listed.sort(key=lambda file: file.secret is None)
    count = int(found.text("count") or 0)
    nothing = "push" in repo.refused or (not count and state.push_tip is not None)
    return state, GitOutgoing(
        repo=repo, remote=state.say(shown(" and ".join(addresses))) or None, target=shown(state.target),
        new_branch=not state.push_tip, to=None if nothing else state.head, base=found.text("base") or None,
        commits=commits[:MOST_COMMITS], commits_truncated=len(commits) > MOST_COMMITS, files=listed[:MOST_FILES],
        files_truncated=len(listed) > MOST_FILES), count, late


async def outgoing(conn: InstanceConnection, path: str) -> GitOutgoing:
    return (await _outgoing(conn, path))[1]


def rejection(text: str) -> tuple[str, str] | None:
    """What git says about the branch, and the remote's own words."""
    match = re.search(r"^!\t\S+\t(.*)$", text, re.MULTILINE)
    words = [line.removeprefix("remote:").strip() for line in text.split("\n") if line.startswith("remote:")]
    return (match[1], "\n".join(filter(None, words))[-800:]) if match else None


def push_error(text: str, code: int, target: str, address: str, repo: GitRepo) -> AppError | None:
    """None: the remote refused it for a reason of its own."""
    answer = rejection(text)
    if answer and re.search(r"fetch first|non-fast-forward|stale info|needs force|already exists", answer[0]):
        return refused(f"{target} has commits that are not here yet. Nothing was pushed.",
                       "Fetch, then pull, then push again.")
    if answer and not re.search(r"unpacker error|permission denied|read.only", " ".join(answer), re.IGNORECASE):
        return None
    return git_text.explain_remote(text, code, address, repo.path, repo.owner, push=True)


async def push(conn: InstanceConnection, body: GitPushRequest) -> GitResult:
    state, plan, count, late = await _outgoing(conn, body.path)
    check(state, "push", body.expected_head)
    if body.target != plan.target or body.to != state.head:
        raise refused("What would be pushed is not what was shown any more.", "Nothing was pushed. Look at it again.")
    if not plan.to:
        raise refused(f"There is nothing to push: {plan.target} has every commit.")
    if not body.allow_secrets:
        if found := [file.path for file in plan.files if file.secret]:
            raise _secret_error(found, "pushed")
        if late:
            raise refused("Nothing was pushed, because there was not enough time to look for passwords and keys in "
                          "everything that is new.", "Push it in a terminal, or allow it here if you know what is in it.")
    remote, branch = state.push_remote, f"refs/heads/{state.push_branch}"
    local = "branch." + state.found.text("branch").removeprefix("refs/heads/")
    follow = ":" if f"{local}.merge" in state.settings else (
        f"g config {quote(f'{local}.remote')} {quote(remote)}; g config {quote(f'{local}.merge')} {quote(branch)}")
    after = await act(conn, state, "push", plan.target or "", NETWORK + f"""act() {{ limit {PUSH_SECONDS}
  g -c push.followTags=false -c push.recurseSubmodules=no push --porcelain {quote(remote)} {body.to}:{quote(branch)} 2>&1 ||
    return
  {follow}; }}""", seconds=PUSH_SECONDS, files=False, count=count)
    code, printed = after.found.code("act"), said(after)
    error = push_error(printed, code, plan.target or "", plan.remote or "", state.repo) if code else None
    tip = state.push_tip[:7] if state.push_tip else None
    await audit.record(conn, "git.push", state.repo.path, "failed" if code else "ok", before=tip,
                       after=tip if code else body.to[:7], to=plan.target, count=count,
                       **({"error": error.info.code} if error else {}))
    if error:
        raise error
    if code:
        reason, words = rejection(printed) or ("", "")
        message = f"Nothing was pushed. The remote refused it: {words or reason}"
    else:
        message = f"Pushed {many(count, 'commit')} to {plan.target}." if count else f"Created {plan.target} at the remote."
    return GitResult(ok=not code, message=message, before=state.repo.head, after=after.repo.head, repo=after.repo)
