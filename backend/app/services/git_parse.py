"""Reads what git prints in its formats for programs. No server needed.

Raw names are kept with surrogates, because a file name can hold any bytes. `shown` makes them printable."""

import re
from dataclasses import dataclass
from datetime import UTC, datetime

from app.schemas import GitChange, GitCommit
from app.services.git_text import clean

COMMIT_FORMAT = "%H%x00%h%x00%an%x00%ct%x00%s%x00%d"
HEAD_FORMAT = "%(refname)%00%(objectname)%00%(upstream)%00%(committerdate:raw)%00%(subject)"
ZERO = re.compile("0+")
FULL_SHA = re.compile(r"[0-9a-f]{40}([0-9a-f]{24})?")


def shown(text: str) -> str:
    return text.encode("utf-8", "surrogateescape").decode("utf-8", "replace")


def moment(seconds: str | int) -> datetime | None:
    try:
        return datetime.fromtimestamp(int(seconds), UTC)
    except (ValueError, OverflowError, OSError):
        return None


def short_ref(ref: str) -> str:
    """refs/heads/main -> main, refs/remotes/origin/main -> origin/main"""
    return re.sub(r"^refs/(heads|remotes|tags)/", "", ref)


def _names(decoration: str) -> list[str]:
    names = []
    for item in decoration.strip().removeprefix("(").removesuffix(")").split(", "):  # no ref contains a space
        item = item.removeprefix("HEAD -> ").removeprefix("tag: ")
        if re.match(r"refs/(heads|remotes|tags)/", item) and not item.endswith("/HEAD"):
            names.append(shown(short_ref(item)))
    return names


def commits(text: str) -> list[GitCommit]:
    found = []
    for line in text.split("\n"):
        parts = line.split("\0")
        if len(parts) == 6:
            sha, short, author, at, subject, names = parts
            found.append(GitCommit(sha=sha, short=short, author=shown(author), at=moment(at) or moment(0),
                                   subject=clean(shown(subject)), names=_names(names)))
    return found


@dataclass(frozen=True)
class Changed:
    path: str  # raw
    state: str
    old: str | None = None
    added: int | None = None
    removed: int | None = None

    def change(self, secret: str | None = None) -> GitChange:
        return GitChange(path=shown(self.path), old_path=shown(self.old) if self.old else None, state=self.state,
                         added=self.added, removed=self.removed, secret=secret)


def status(text: str) -> list[Changed]:
    """`git status --porcelain -z`. The first letter is what is staged, the second what is not."""
    found: dict[str, Changed] = {}
    parts = iter(text.split("\0"))
    for part in parts:
        if len(part) < 4:
            continue
        code, path, old = part[:2], part[3:], None
        if "R" in code or "C" in code:
            old = next(parts, None)
        if code == "??":
            # Taken out of the list with `git rm --cached`, but still there: it only differs.
            state = "changed" if path in found else "untracked"
        elif "U" in code or code in ("AA", "DD"):
            state = "conflict"
        elif "D" in code:
            state = "deleted"
        elif "R" in code:
            state = "renamed"
        else:
            state = "added" if "A" in code or "C" in code else "changed"
        found[path] = Changed(path, state, old if state == "renamed" else None)
    return list(found.values())


def _count(text: str) -> int | None:
    return int(text) if text.isdigit() else None  # "-" for binary files


def numstat(text: str) -> dict[str, tuple[int | None, int | None]]:
    found = {}
    parts = iter(text.split("\0"))
    for part in parts:
        fields = part.split("\t", 2)
        if len(fields) == 3:
            added, removed, path = fields
            if not path:  # renamed: the old and the new name follow
                next(parts, None)
                path = next(parts, "")
            found[path] = (_count(added), _count(removed))
    return found


def raw(text: str) -> list[Changed]:
    """`git diff-tree -z --raw --numstat`: first all the raw lines, then the numbers."""
    found, rest = [], []
    parts = iter(text.split("\0"))
    for part in parts:
        if part.startswith(":") and len(fields := part.split(" ")) == 5:
            letter, path, old = fields[4][:1], next(parts, ""), None
            if letter in "RC":
                old, path = path, next(parts, "")
            state = {"A": "added", "C": "added", "D": "deleted", "R": "renamed"}.get(letter, "changed")
            found.append(Changed(path, state, old if letter == "R" else None))
        else:
            rest.append(part)
    counts = numstat("\0".join(rest))
    return [Changed(item.path, item.state, item.old, *counts.get(item.path, (None, None))) for item in found]


def settings(text: str) -> dict[str, list[str]]:
    """`git config -z --get-regexp`, the last value of each is the one that counts."""
    found: dict[str, list[str]] = {}
    for item in text.split("\0"):
        key, _, value = item.partition("\n")
        if key:
            found.setdefault(key, []).append(value)
    return found


def counts(text: str) -> tuple[int, int] | None:
    match = re.fullmatch(r"(\d+)\s+(\d+)\s*", text)
    return (int(match[1]), int(match[2])) if match else None


# --- where the server was before ----------------------------------------------------


@dataclass(frozen=True)
class Left:
    """A commit that was left, and the branch it was left on. None: it was not on a branch."""

    sha: str
    branch: str | None
    at: datetime
    how: str


_ENTRY = re.compile(r"([0-9a-f]{40,64}) ([0-9a-f]{40,64}) .*?> (\d+) [+-]\d+(?:\t(.*))?")
_CHECKOUT = re.compile(r"checkout: moving from (\S+) to (\S+)")
_REBASE_STEP = re.compile(r"(pull|rebase)\b.*\((pick|finish|continue|squash|fixup|reword|edit|abort|skip)\)"
                          r"|rebase (finished|aborted)|rebase: (?!checkout)")


def _name_or_short(name: str) -> str:
    return name[:7] if FULL_SHA.fullmatch(name) else re.sub(r"^refs/(heads|tags)/", "", name)


def _how(message: str) -> str:
    if match := _CHECKOUT.match(message):
        return f"Before switching to {shown(_name_or_short(match[2]))}"
    if match := re.match(r"merge (\S+): ", message):
        ours = FULL_SHA.fullmatch(match[1]) or "/" in match[1]
        return "Before a pull" if ours else f"Before merging {shown(match[1])}"
    if match := re.match(r"reset: moving to (\S+)", message):
        return f"Before going back to {shown(_name_or_short(match[1]))}" if FULL_SHA.fullmatch(match[1]) else "Before a reset"
    if re.match(r"(pull --rebase|rebase)", message):
        return "Before a rebase"
    kinds = {"pull": "Before a pull", "commit (amend)": "Before the last commit was changed", "commit": "Before a commit",
             "cherry-pick": "Before a commit was copied here", "revert": "Before a commit was undone",
             "am": "Before a patch"}
    return next((how for start, how in kinds.items() if message.startswith(start)), "Before another change")


def reflog(text: str, branch: str | None) -> list[Left]:
    """Newest first. Walks back from the branch of now, because only a checkout says from which one it came."""
    found = []
    for line in reversed(text.split("\n")):
        if not (match := _ENTRY.fullmatch(line)):
            continue
        old, new, at, message = match[1], match[2], match[3], match[4] or ""
        if _REBASE_STEP.match(message):
            continue
        if move := _CHECKOUT.match(message):
            branch = None if FULL_SHA.fullmatch(move[1]) else move[1]
        if old != new and not ZERO.fullmatch(old):
            found.append(Left(old, branch, moment(at) or moment(0), _how(message)))
    return found


# --- a diff -------------------------------------------------------------------------


def hunks(data: bytes, limit: int) -> tuple[str, bool, bool]:
    """(text from the first @@ on, binary, truncated)"""
    data = re.split(rb"(?<=\n)diff --git ", data, maxsplit=1)[0]
    match = re.search(rb"^@@ ", data, re.MULTILINE)
    if not match:
        return "", bool(re.search(rb"^Binary files .* differ$", data, re.MULTILINE)), False
    data = data[match.start():]
    cut = len(data) > limit
    if cut:
        data = data[:limit]
        data = data[:data.rfind(b"\n") + 1] or data
    return data.decode("utf-8", "replace"), False, cut
