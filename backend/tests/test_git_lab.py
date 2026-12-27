"""The Git tab against real git on lab-password.

What happened is read with `docker exec` on the server itself, never from the app's own answer. Every repository is made
here, in /srv/git-tests, and only bare folders there are pushed to.
"""

import asyncio
import json
import subprocess
import time
from shlex import quote

import pytest
from sqlalchemy import select
from test_connections import browser, receive  # noqa: F401 - browser is a fixture
from test_connections_lab import ready
from test_ssh_lab import leftovers

from app.db import Db
from app.models import AuditEvent
from app.schemas import Project
from app.services.env_service import lock_file, server_lock
from app.ssh.root_runner import Sudo

pytestmark = [pytest.mark.lab, pytest.mark.usefixtures("lab")]
ROOT = "/srv/git-tests"
APP = f"{ROOT}/app"
TOKEN = "glpat-FAKEfake1234567890"
KEY = "-----BEGIN OPENSSH PRIVATE KEY-----\nZmFrZQ==\n-----END OPENSSH PRIVATE KEY-----\n"
ODD = "a [b]*\n\"é' $(x)\\.txt"


def server(script, user=None, check=True):
    who = [word for role in ("AUTHOR", "COMMITTER") for word in (
        "-e", f"GIT_{role}_NAME=Dev", "-e", f"GIT_{role}_EMAIL=dev@example.test")]
    command = ["docker", "exec", "-i", *who, *(["-u", user, "-e", f"HOME=/home/{user}"] if user else []),
               "serverferry-lab-lab-password-1", "sh", "-c", f"set -e\n{script}"]
    done = subprocess.run(command, capture_output=True, encoding="utf-8", timeout=60, check=False)
    assert not check or done.returncode == 0, (script, done.stdout, done.stderr)
    return done.stdout


ME = "-c init.defaultBranch=main"


def git(args, where="app", user="deploy", check=True):
    return server(f"cd {ROOT}/{where}; git {ME} {args}", user, check).rstrip("\n")


def head(where="app", user="deploy", ref="HEAD"):
    return git(f"rev-parse {ref}", where, user)


def away(script, message="work", push="origin main"):
    """Somebody else commits and pushes."""
    return server(f"""cd {ROOT}/away; git pull -q 2>/dev/null || true
{script}
git add -A; git {ME} commit -q -m {quote(message)}; git push -q {push}; git rev-parse HEAD""", "deploy").strip()


def build(owner="deploy"):
    server(f"rm -rf {ROOT}; mkdir -p {ROOT}; chown {owner}: {ROOT}")
    server(f"""cd {ROOT}
git {ME} init -q --bare origin.git
git {ME} init -q away; cd away; git remote add origin {ROOT}/origin.git
echo one >a.txt; echo two >b.txt; mkdir d; echo three >d/c.txt; printf 'local.txt\\n' >.gitignore
git add -A; git {ME} commit -q -m first; git push -q -u origin main 2>/dev/null
cd ..; git clone -q origin.git app""", owner)


@pytest.fixture
def repos():
    build()
    yield
    server(f"rm -rf {ROOT}")


class Api:
    def __init__(self, browser, conn):  # noqa: F811
        self.browser, self.http, self.conn, self.c = browser, browser.http, conn, f"/api/connections/{conn.id}/git"
        self.seen = ""

    async def get(self, what, status=200, path=APP, **params):
        response = await self.http.get(f"{self.c}/{what}", params={"path": path} | params, timeout=120)
        return self._result(response, status)

    async def post(self, what, status=200, path=APP, **body):
        response = await self.http.post(f"{self.c}/{what}", json={"path": path} | body, timeout=240)
        return self._result(response, status)

    def _result(self, response, status):
        self.seen += response.text
        assert response.status_code == status, response.text
        return response.json() if status == 200 else response.json()["error"]

    async def repo(self, path=APP):
        return await self.get("repo", path=path)

    async def pull(self, status=200, path=APP):
        await self.post("fetch", path=path)
        found = await self.get("incoming", path=path)
        return await self.post("pull", status, path, expected_head=found["repo"]["head"]["sha"], to=found["to"])

    async def commit(self, *files, status=200, expected="now", message="A change", **more):
        expected = head() if expected == "now" else expected
        return await self.post("commit", status, expected_head=expected, files=list(files), message=message, **more)

    async def push(self, status=200, fetch=True, **more):
        if fetch:
            await self.post("fetch")
        found = await self.get("outgoing")
        return await self.post("push", status, expected_head=head(), to=found["to"] or head(),
                               target=found["target"] or "origin/main", **more)


@pytest.fixture
async def api(browser, repos):  # noqa: F811
    return Api(browser, await ready(browser))


def folder(name, path):
    return Project(id=name, name=name, name_source="folder", working_dir=path, config_files=[], env_path=f"{path}/.env")


async def audited():
    async with Db() as db:
        rows = await db.scalars(select(AuditEvent).where(AuditEvent.action.like("git.%")).order_by(AuditEvent.id))
        return [(row.action, row.target, row.result, row.detail) for row in rows]


def foreign(owner="deploy", where=ROOT):
    return server(f"find {where} ! -user {owner}")


# --- finding and reading ------------------------------------------------------------


async def test_list(api):
    server(f"""cd {ROOT}; git {ME} init -q app/node_modules/lib; git {ME} init -q .hidden/x; mkdir -p none
git {ME} init -q 'app/inner one'; git {ME} init -q empty; mkdir broken broken/.git""", "deploy")
    server(f"git {ME} init -q {ROOT}/roots; git {ME} init -q {ROOT}/owned; chown -R 4242:4242 {ROOT}/owned")
    server(f"""cd {ROOT}/app; git {ME} -c protocol.file.allow=always submodule --quiet add {ROOT}/origin.git sub
git worktree add -q ../tree 2>/dev/null""", "deploy")
    server(f"ln -s app {ROOT}/link")
    api.conn.projects.update(inside=folder("inside", f"{APP}/d"), linked=folder("linked", f"{ROOT}/link"),
                             around=folder("around", f"{ROOT}/none"))
    found = await api.get("repos", also=[f"{ROOT}/none", f"{ROOT}/link/", "/etc/nowhere", f"{ROOT}/app/d"])
    repos = {repo["path"].removeprefix(ROOT + "/"): repo for repo in found["repos"] if repo["path"].startswith(ROOT)}
    assert found["git"] == "2.43.0"
    assert repos.keys() == {"app", "app/inner one", "away", "empty", "broken", "roots", "owned", "tree"}
    assert found["missing"] == [f"{ROOT}/none", "/etc/nowhere"]
    assert found["repos"][0]["path"] == APP
    assert [project["id"] for project in repos["app"]["projects"]] == ["inside", "linked"]
    assert repos["app"]["submodules"]
    assert (repos["app"]["owner"], repos["roots"]["owner"], repos["owned"]["owner"]) == ("deploy", "root", "4242")
    assert "damaged" in repos["broken"]["problem"]
    assert repos["owned"]["problem"] is None
    assert repos["empty"]["head"] is None
    assert repos["empty"]["branch"] == "main"
    assert repos["app"]["refused"].keys() == {"go_back"}
    assert repos["tree"]["branch"] == "tree"
    assert (await api.get("repo", 404, path=f"{ROOT}/none"))["code"] == "not_found"


async def test_a_project_in_the_folder_above(api):
    """A repository inside a project's folder is found, but the project does not belong to it."""
    api.conn.projects["p"] = folder("p", ROOT)
    found = await api.get("repos")
    repos = [repo for repo in found["repos"] if repo["path"].startswith(ROOT)]
    assert {repo["path"] for repo in repos} == {APP, f"{ROOT}/away"}
    assert not any(repo["projects"] for repo in repos)


async def test_detail_and_diff(api):
    away("git mv b.txt moved.txt; echo more >>a.txt", "Second\n\nWith a body")
    git("pull -q; git tag v1; git branch other HEAD~1; git push -q origin HEAD~1:refs/heads/only-there; git fetch -q")
    git(f"mv d/c.txt d/renamed.txt; echo changed >>a.txt; rm moved.txt; printf 'x\\ny\\n' >{quote(ODD)}")
    server(f"cd {APP}; mkdir -p new/deep; printf %s {quote(KEY)} >new/deep/plain; echo A=1 >.env; echo A= >.env.example", "deploy")
    found = await api.repo()
    changes = {change["path"]: change for change in found["changes"]}
    assert {path: change["state"] for path, change in changes.items()} == {
        "a.txt": "changed", "moved.txt": "deleted", "d/renamed.txt": "renamed", ODD: "untracked",
        "new/deep/plain": "untracked", ".env": "untracked", ".env.example": "untracked"}
    assert changes["d/renamed.txt"]["old_path"] == "d/c.txt"
    assert (changes["a.txt"]["added"], changes["a.txt"]["removed"]) == (1, 0)
    assert {path for path, change in changes.items() if change["secret"]} == {".env", "new/deep/plain"}
    assert {change["path"] for change in found["changes"][:2]} == {".env", "new/deep/plain"}
    assert found["repo"]["changed"] == 7
    assert found["tags"] == ["v1"]
    assert [(item["name"], item["local"], item["current"], item["behind"]) for item in found["branches"]] == [
        ("main", True, True, 0), ("other", True, False, None), ("only-there", False, False, None)]
    assert "main" in found["repo"]["head"]["names"] and "v1" in found["repo"]["head"]["names"]

    history = await api.get("history")
    assert [commit["subject"] for commit in history] == ["Second", "first"]
    assert await api.get("history", skip=1) == history[1:]
    one = await api.get("commit", sha=history[0]["sha"])
    assert one["body"] == "With a body"
    assert [(file["path"], file["old_path"], file["state"]) for file in one["files"]] == [
        ("a.txt", None, "changed"), ("moved.txt", "b.txt", "renamed")]
    assert len((await api.get("commit", sha=history[1]["sha"]))["files"]) == 4
    await api.get("commit", 404, sha="1" * 40)

    assert (await api.get("diff", file="a.txt"))["text"].splitlines()[1:] == [" one", " more", "+changed"]
    assert (await api.get("diff", file=ODD))["text"] == "@@ -0,0 +1,2 @@\n+x\n+y\n"
    assert (await api.get("diff", file="moved.txt"))["text"].endswith("-two\n")
    assert (await api.get("diff", file="d/renamed.txt"))["text"] == ""  # only the name
    assert (await api.get("diff", file="a.txt", sha=history[0]["sha"]))["text"].endswith("+more\n")
    assert (await api.get("diff", file="a.txt", **{"from": history[1]["sha"]}, sha=history[0]["sha"]))["text"].endswith("+more\n")
    await api.get("diff", 404, file="a.txt", sha="1" * 40)
    await api.get("diff", 400, file="../../etc/passwd")
    server(f"echo hidden >{APP}/local.txt", "deploy")
    assert (await api.get("diff", file="local.txt"))["text"] == ""  # ignored by git
    response = await api.http.get(f"{api.c}/diff", params={"path": APP, "file": "a.txt"})
    assert response.headers["cache-control"] == "no-store"


# --- pull ---------------------------------------------------------------------------


async def test_pull(api):
    api.conn.projects["p"] = folder("p", APP)
    old, first = head(), away("echo x >>a.txt; mkdir n; echo n >n/new.txt", "One")
    await api.post("fetch")
    found = await api.get("incoming")
    assert [commit["subject"] for commit in found["commits"]] == ["One"]
    assert (found["to"], found["blocked_by"], found["repo"]["behind"]) == (first, [], 1)
    second = away("echo y >>a.txt", "Two")
    git("fetch -q")  # somebody else fetched since it was shown
    async with api.browser.ws("/ws/events") as events:
        result = await api.post("pull", expected_head=old, to=first)
        assert (await receive(events, "git.changed"))["path"] == APP
        assert (await receive(events, "services.changed"))["project_id"] == "p"
    assert result["ok"], result
    assert head() == first != second
    assert git("status --porcelain") == ""
    assert (result["before"]["sha"], result["after"]["sha"], result["repo"]["behind"]) == (old, first, 1)
    assert {file["path"] for file in result["files"]} == {"a.txt", "n/new.txt"}
    assert foreign() == ""
    assert (await api.post("pull", 409, expected_head=old, to=second))["code"] == "git_refused"
    assert "already" in (await api.post("pull", 409, expected_head=first, to=first))["message"]
    assert "not in" in (await api.post("pull", 409, expected_head=first, to="1" * 40))["message"]
    assert head() == first
    rows = await audited()
    assert [row[:3] for row in rows] == [("git.fetch", APP, "ok"), ("git.pull", APP, "ok")]
    assert rows[1][3] == {"before": old[:7], "after": first[:7], "to": first[:7]}


async def test_pull_is_blocked(api):
    away("echo x >>a.txt; echo theirs >new.txt; echo theirs >local.txt; git add -f local.txt; echo d >>d/c.txt")
    server(f"cd {APP}; echo mine >>a.txt; echo mine >new.txt; echo mine >local.txt; echo mine >>b.txt", "deploy")
    old = head()
    await api.post("fetch")
    assert (await api.get("incoming"))["blocked_by"] == ["a.txt", "local.txt", "new.txt"]
    result = await api.pull()
    assert (result["ok"], result["blocked_by"]) == (False, ["a.txt", "local.txt", "new.txt"])
    assert head() == old
    assert server(f"cd {APP}; cat new.txt local.txt; tail -n1 a.txt; cat d/c.txt") == "mine\nmine\nmine\nthree\n"
    server(f"cd {APP}; rm new.txt local.txt; git checkout -q a.txt", "deploy")
    assert (await api.pull())["ok"]  # b.txt is changed too, but nobody else changed it
    assert git("status --porcelain") == "M b.txt" or "b.txt" in git("status --porcelain")
    assert [row[2] for row in await audited() if row[0] == "git.pull"] == ["failed", "ok"]


async def test_pull_refused(api):
    away("echo x >>a.txt")
    git("commit -q --allow-empty -m mine")
    await api.post("fetch")
    repo = (await api.repo())["repo"]
    assert (repo["ahead"], repo["behind"]) == (1, 1)
    assert "merge them in a terminal" in repo["refused"]["pull"]
    assert "merge them in a terminal" in repo["refused"]["push"]
    assert (await api.pull(409))["message"] == repo["refused"]["pull"]
    assert set(repo["refused"]) == {"pull", "push", "go_back"}  # that would lose the commit
    git("checkout -q --detach")
    refused = (await api.repo())["repo"]["refused"]
    assert all("not on a branch" in refused[action] for action in ("pull", "push", "commit"))
    git("checkout -q -b lonely")
    assert "does not follow" in (await api.repo())["repo"]["refused"]["pull"]
    git("checkout -q main; git merge -q origin/main -m m; echo 1 >c; git add c; git commit -q -m c; git checkout -q -b z HEAD~1")
    server(f"cd {APP}; echo 2 >c; git add c; git {ME} commit -q -m z; git {ME} merge -q main || true", "deploy")
    repo = (await api.repo())["repo"]
    assert repo["busy"] == "a merge was started and not finished"
    assert {"pull", "switch", "go_back", "commit"} <= repo["refused"].keys()


async def test_folders_of_another_user(api):
    away("echo x >>d/c.txt; echo x >>a.txt")
    server(f"chown root: {APP}/d")
    old = head()
    error = await api.pull(502)
    assert "deploy may not write in some folders: d" in error["message"]
    assert (head(), git("status --porcelain")) == (old, "")


async def test_deployments_keep_git_out(api):
    away("echo x >>a.txt")
    async with server_lock(api.conn, "deploying"):
        assert (await api.pull(409))["code"] == "deploy_locked"
        assert (await api.repo())["repo"]["behind"] == 1  # looking and fetching still work
        server(f"echo z >>{APP}/b.txt", "deploy")
        assert (await api.commit("b.txt", author_name="A", author_email="a@b"))["ok"]
    git("reset -q --hard HEAD~1")
    # A deployment that another copy of this app started
    project = folder("p", APP)
    api.conn.projects["p"] = project
    server(f"mkdir -p -m 700 /var/tmp/serverferry; flock {lock_file(project)} sleep 6 >/dev/null 2>&1 &")
    assert (await api.pull(409))["code"] == "deploy_locked"
    await asyncio.sleep(6)
    assert (await api.pull())["ok"]
    assert server(f"stat -c %a {APP}/a.txt").strip() in ("644", "664")


async def test_a_hook_that_fails(api):
    away("echo x >>a.txt")
    server(f"cd {APP}/.git/hooks; printf '#!/bin/sh\\nid -un >.git/ran-as\\necho hook broke >&2\\nexit 1\\n' >post-checkout; "
           "chmod +x post-checkout; cp post-checkout post-merge; ", "deploy")
    assert (await api.pull())["ok"]
    git("branch other")
    result = await api.post("switch", expected_head=head(), kind="branch", name="other")
    assert result["ok"]
    assert "hook broke" in result["message"]
    assert result["repo"]["branch"] == git("symbolic-ref --short HEAD") == "other"
    assert server(f"cat {APP}/.git/ran-as").strip() == "deploy"


async def test_roots_own_repository(browser):  # noqa: F811
    build("root")
    try:
        api = Api(browser, await ready(browser))
        server(f"cd {ROOT}/away; echo x >>a.txt; git {ME} commit -qam x; git push -q")
        result = await api.pull()
        assert result["ok"]
        assert result["repo"]["owner"] == "root"
        # git must not run as root when somebody else can write its settings
        server(f"chown -R deploy: {ROOT}/app; chown root: {ROOT}/app {ROOT}/app/.git; "
               f"cd {ROOT}/app; git config -f .git/config core.sshCommand x; chown deploy: .git/config")
        assert (await api.repo())["repo"]["owner"] == "deploy"
        # ... or its programs: a folder for hooks that is theirs, settings from a file of theirs, or the whole folder
        for theirs in ("git config core.hooksPath .hooks; mkdir .hooks; chown deploy: .hooks",
                       "git config core.hooksPath .hooks; mkdir .hooks; echo >.hooks/pre-commit; chown deploy: .hooks/*",
                       "echo >more; git config include.path ../more; chown deploy: more", "chown deploy: ."):
            server(f"cd {ROOT}/app; chown -R root: .; rm -rf .hooks more; git config --unset core.hooksPath || true")
            assert (await api.repo())["repo"]["owner"] == "root", theirs
            server(f"cd {ROOT}/app; {theirs}")
            assert (await api.repo())["repo"]["owner"] == "deploy", theirs
    finally:
        server(f"rm -rf {ROOT}")


async def test_through_one_root_session(browser, repos):  # noqa: F811
    """sudo asks for a code, so everything goes through one root shell that stays open."""
    server("lab-ctl sudo-code")
    try:
        api = Api(browser, await ready(browser))
        assert api.conn.runner.sudo is Sudo.session
        away("echo x >>a.txt")
        assert (await api.pull())["ok"]
        server(f"echo y >>{APP}/b.txt", "deploy")
        assert "+y" in (await api.get("diff", file="b.txt"))["text"]
        assert (await api.commit("b.txt", **AUTHOR))["ok"]
        assert (await api.push())["ok"]
        assert head("origin.git", ref="main") == head()
        assert foreign() == ""
        assert APP in [repo["path"] for repo in (await api.get("repos"))["repos"]]
    finally:
        server("lab-ctl sudo-reset")


# --- switch and go back -------------------------------------------------------------


async def test_switch(api):
    git("tag v1; git tag same")
    away("git checkout -q -b feature/ä,b; echo f >f.txt", "On a branch", "origin HEAD")
    server(f"cd {ROOT}/away; git checkout -q main; git push -q origin main:a.txt", "deploy")
    git("fetch -q; git branch same")
    start = head()
    result = await api.post("switch", expected_head=start, kind="branch", name="feature/ä,b")
    assert result["ok"], result
    assert git("symbolic-ref --short HEAD") == "feature/ä,b"
    assert result["repo"]["upstream"] == "origin/feature/ä,b"
    assert git("rev-parse --abbrev-ref '@{u}'") == "origin/feature/ä,b"
    assert (await api.repo())["repo"]["head"]["names"][0] == "feature/ä,b"
    tip = head()
    # The branch has the name of a file
    assert (await api.post("switch", expected_head=tip, kind="branch", name="a.txt"))["ok"]
    assert git("symbolic-ref --short HEAD") == "a.txt"
    result = await api.post("switch", expected_head=start, kind="tag", name="v1")
    assert result["ok"]
    assert (result["repo"]["branch"], head()) == (None, start)
    assert git("symbolic-ref -q HEAD || echo loose") == "loose"
    assert (await api.post("switch", expected_head=start, kind="branch", name="same"))["repo"]["branch"] == "same"
    assert (await api.post("switch", expected_head=start, kind="tag", name="same"))["repo"]["branch"] is None
    await api.post("switch", 404, expected_head=start, kind="branch", name="nope")
    await api.post("switch", 409, expected_head=tip, kind="branch", name="main")
    await api.post("switch", 422, expected_head=start, kind="branch", name="--force")
    server(f"echo mine >{APP}/f.txt", "deploy")
    result = await api.post("switch", expected_head=start, kind="branch", name="feature/ä,b")
    assert (result["ok"], result["blocked_by"]) == (False, ["f.txt"])
    assert server(f"cat {APP}/f.txt") == "mine\n"
    assert foreign() == ""


async def test_go_back(api):
    old, new = head(), away("echo x >>a.txt; echo n >n.txt; git rm -q b.txt")
    assert (await api.repo())["repo"]["refused"]["go_back"].startswith("There is nothing to go back to")
    await api.pull()
    [entry] = (await api.repo())["earlier"]
    assert (entry["commit"]["sha"], entry["how"], entry["refused"]) == (old, "Before a pull", None)
    server(f"echo mine >{APP}/b.txt", "deploy")
    result = await api.post("go-back", expected_head=new, to=old)
    assert result["blocked_by"] == ["b.txt"]
    server(f"rm {APP}/b.txt; echo mine >>{APP}/d/c.txt", "deploy")
    result = await api.post("go-back", expected_head=new, to=old)
    assert result["ok"], result
    assert (head(), git("symbolic-ref --short HEAD")) == (old, "main")
    assert server(f"tail -n 1 {APP}/d/c.txt") == "mine\n"  # kept
    assert (await api.pull())["ok"]
    assert head() == new
    assert "was not on this commit" in (await api.post("go-back", 409, expected_head=new, to="1" * 40))["message"]
    # A commit that is nowhere else
    git("commit -q --allow-empty -m mine")
    entries = {entry["commit"]["sha"]: entry for entry in (await api.repo())["earlier"]}
    assert "would be lost" in entries[new]["refused"]
    assert "would be lost" in (await api.post("go-back", 409, expected_head=head(), to=new))["message"]
    git("branch saved")
    assert (await api.post("go-back", expected_head=head(), to=new))["ok"]
    assert foreign() == ""


async def test_go_back_over_a_switch(api):
    start = head()
    away("git checkout -q -b dev; echo f >f.txt", "dev", "-u origin dev")
    git("fetch -q; git checkout -q dev")
    tip = head()
    result = await api.post("go-back", expected_head=tip, to=start)
    assert result["ok"], result
    assert (git("symbolic-ref --short HEAD"), head(ref="dev")) == ("main", tip)
    git("checkout -q dev; git branch -f main dev")
    [entry] = (await api.repo())["earlier"]
    assert "Switch to main first" in entry["refused"]


# --- fetch --------------------------------------------------------------------------


@pytest.mark.parametrize("address, seconds, words", [
    ("ssh://git@192.0.2.1/x.git", 25, "could not reach"),
    ("https://192.0.2.1/x.git", 32, "could not reach"),
    ("ssh://git@127.0.0.1/x.git", 15, "never connected"),
    ("https://127.0.0.1:1/x.git", 15, "could not reach"),
    ("git@no-such-host.invalid:x.git", 25, "could not reach"),
    (f"{ROOT}/gone.git", 15, "not found"),
])
async def test_remotes_that_do_not_answer(api, address, seconds, words):
    git(f"remote set-url origin {address}")
    began = time.monotonic()
    error = await api.post("fetch", 502)
    assert time.monotonic() - began < seconds
    assert (error["code"], words in error["message"]) == ("git_no_access", True), error
    assert error["hint"]
    assert await leftovers(api.conn, address.partition("//")[2] or address) == []
    assert [row[2] for row in await audited()] == ["failed"]


async def test_a_failed_fetch_keeps_the_time_of_the_last_one(api):
    assert (await api.repo())["repo"]["fetched_at"] is None  # only cloned
    when = (await api.post("fetch"))["fetched_at"]
    git("remote set-url origin ssh://git@127.0.0.1:1/x.git")
    assert "refused" in (await api.post("fetch", 502))["detail"]
    assert when
    assert (await api.repo())["repo"]["fetched_at"] == when
    assert "before" not in server(f"ls {APP}/.git")


async def test_many_files(api):
    server(f"cd {APP}; mkdir zz; i=0; while [ $i -lt 600 ]; do echo $i >zz/file-$i; i=$((i+1)); done; echo A=1 >zz/z.env",
           "deploy")
    found = await api.repo()
    assert (found["repo"]["changed"], len(found["changes"]), found["changes_truncated"]) == (601, 500, True)
    assert (found["changes"][0]["path"], bool(found["changes"][0]["secret"])) == ("zz/z.env", True)
    assert (await api.commit(*(change["path"] for change in found["changes"][1:]), **AUTHOR))["ok"]
    assert len(git("ls-files zz").splitlines()) == 499


async def test_ssh_key_is_not_accepted(api):
    server("mkdir -p -m 700 /home/deploy/.ssh; ssh-keyscan 127.0.0.1 2>/dev/null >/home/deploy/.ssh/known_hosts", "deploy")
    try:
        git("remote set-url origin deploy@127.0.0.1:x.git")
        error = await api.post("fetch", 502)
        assert "did not accept the SSH key of deploy" in error["message"], error
    finally:
        server("rm -f /home/deploy/.ssh/known_hosts")


async def test_no_login_anywhere(api, caplog):
    caplog.set_level("DEBUG")
    git(f"remote set-url origin 'https://oauth2:{TOKEN}@127.0.0.1:1/x.git?private_token={TOKEN}'")
    git(f"config url.https://bot:{TOKEN}@127.0.0.1:1/.insteadOf https://short/")
    server(f"printf '#!/bin/sh\\necho {TOKEN} https://u:{TOKEN}@h/ >&2; exit 1' >{APP}/.git/hooks/pre-commit; "
           f"chmod +x {APP}/.git/hooks/pre-commit; echo x >>{APP}/a.txt", "deploy")
    await api.post("fetch", 502)
    git("remote set-url --push origin https://short/x.git")
    assert (await api.repo())["repo"]["remote"] == "https://127.0.0.1:1/x.git"
    await api.get("repos")
    result = await api.commit("a.txt", author_name="A", author_email="a@b")
    assert not result["ok"]
    assert "***" in result["message"]
    git("commit -q --no-verify -am x")
    assert (await api.get("outgoing"))["remote"] == "https://127.0.0.1:1/x.git"
    await api.push(502, fetch=False)
    assert TOKEN not in api.seen + caplog.text + json.dumps(await audited())


async def test_someone_used_git_as_root(api):
    away("echo x >>a.txt")
    server(f"chown -R root: {APP}/.git/objects; touch {APP}/.git/FETCH_HEAD; chown root: {APP}/.git/FETCH_HEAD")
    error = await api.post("fetch", 502)
    assert f"chown -R deploy: {APP}/.git" in error["hint"], error


async def test_empty_repository(api):
    server(f"cd {ROOT}; git {ME} init -q empty", "deploy")
    path = f"{ROOT}/empty"
    found = await api.repo(path)
    assert (found["repo"]["head"], found["changes"], found["repo"]["changed"]) == (None, [], 0)
    assert {"fetch", "pull", "switch", "go_back", "push"} == found["repo"]["refused"].keys()
    assert await api.get("history", path=path) == []
    assert (await api.get("incoming", path=path))["to"] is None
    assert (await api.get("outgoing", path=path))["to"] is None
    server(f"cd {path}; echo 1 >a; echo 2 >b", "deploy")
    result = await api.post("commit", path=path, expected_head=None, files=["a"], message="# First\n\nBody",
                            author_name="Mira M", author_email="mira@example.test", remember_author=True)
    assert result["ok"], result
    assert git("log --format='%an <%ae> %B'", "empty") == "Mira M <mira@example.test> # First\n\nBody"
    assert git("status --porcelain", "empty") == "?? b"
    assert result["repo"]["author"] == "Mira M <mira@example.test>"
    assert (result["before"], [file["path"] for file in result["files"]]) == (None, ["a"])
    assert foreign() == ""


# --- commit -------------------------------------------------------------------------

AUTHOR = {"author_name": "Mira", "author_email": "mira@example.test"}


async def test_commit(api):
    server(f"""cd {APP}; echo x >>a.txt; rm b.txt; git mv d/c.txt d/moved.txt; echo staged >s.txt; git add s.txt
echo n >{quote(ODD)}; echo n >'ab.txt'; echo n >'-x'; echo n >':(top)y'; echo other >>.gitignore""", "deploy")
    old = head()
    error = await api.commit("a.txt", status=409)
    assert "does not know who makes this commit" in error["message"]
    result = await api.commit("a.txt", "b.txt", "d/moved.txt", ODD, "-x", ":(top)y", message="Subject\n\n# kept", **AUTHOR)
    assert result["ok"], result
    assert head(ref="HEAD~1") == old
    assert git("log -1 --format='%an <%ae> %cn|%B'") == "Mira <mira@example.test> Mira|Subject\n\n# kept"
    names = git("-c core.quotePath=false diff-tree -r -M --name-status -z HEAD~1 HEAD").split("\0")
    assert sorted(names) == sorted(["", "M", "a.txt", "D", "b.txt", "R100", "d/c.txt", "d/moved.txt", "A", ODD, "A", "-x",
                                    "A", ":(top)y"])
    assert git("diff --cached --name-status") == "A\ts.txt"  # what somebody else staged
    assert sorted(git("status --porcelain").splitlines()) == [" M .gitignore", "?? ab.txt", "A  s.txt"]
    assert git("config --get user.name || echo none") == "none"
    assert foreign() == ""
    assert "no changes any more" in (await api.commit("a.txt", status=409, **AUTHOR))["message"]
    assert (await api.commit("ab.txt", status=409, expected=old, **AUTHOR))["code"] == "git_refused"
    [row] = await audited()
    assert row == ("git.commit", APP, "ok",
                   {"before": old[:7], "after": head()[:7], "to": "main", "count": 6})
    assert "Subject" not in json.dumps(await audited())


async def test_a_commit_that_fails_leaves_the_index_alone(api):
    server(f"""cd {APP}; echo x >>a.txt; echo n >new.txt; echo s >s.txt; git add s.txt
printf '#!/bin/sh\\necho the style is wrong >&2; exit 1' >.git/hooks/pre-commit; chmod +x .git/hooks/pre-commit""", "deploy")
    old, before = head(), git("status --porcelain; git ls-files -s")
    result = await api.commit("a.txt", "new.txt", "s.txt", **AUTHOR)
    assert not result["ok"]
    assert "the style is wrong" in result["message"]
    assert (head(), git("status --porcelain; git ls-files -s")) == (old, before)
    server(f"rm {APP}/.git/hooks/pre-commit")
    git("config commit.gpgSign true; git config gpg.format ssh; git config user.signingKey /home/deploy/.ssh/sign")
    server("mkdir -p -m 700 /home/deploy/.ssh; ssh-keygen -q -t ed25519 -N secret-words -f /home/deploy/.ssh/sign", "deploy")
    try:
        began = time.monotonic()
        result = await api.commit("new.txt", **AUTHOR)
        assert time.monotonic() - began < 30
        assert "signs its commits" in result["message"], result
        assert (head(), git("status --porcelain; git ls-files -s")) == (old, before)
    finally:
        server("rm -f /home/deploy/.ssh/sign*")
    assert [row[2] for row in await audited()] == ["failed", "failed"]


async def test_commit_keeps_secrets_out(api):
    server(f"cd {APP}; echo A=1 >.env; printf %s {quote(KEY)} >notes.txt; echo ok >ok.txt; echo A= >.env.example", "deploy")
    error = await api.commit(".env", "ok.txt", status=409, **AUTHOR)
    assert ".env" in error["message"]
    error = await api.commit("notes.txt", "ok.txt", status=409, **AUTHOR)
    assert "notes.txt" in error["message"]
    assert "ok.txt" not in git("ls-files")
    assert (await api.commit("ok.txt", ".env.example", **AUTHOR))["ok"]
    assert (await api.commit(".env", "notes.txt", allow_secrets=True, **AUTHOR))["ok"]
    found = await api.get("outgoing")
    assert [file["path"] for file in found["files"] if file["secret"]] == [".env", "notes.txt"]


# --- push ---------------------------------------------------------------------------


async def test_push(api):
    git("config user.name Dev; git config user.email d@e; git config push.followTags true")
    old = head()
    assert (await api.get("outgoing"))["to"] is None
    assert "push" not in (await api.repo())["repo"]["refused"]
    assert "nothing to push" in (await api.push(409))["message"]
    git("commit -q --allow-empty -m one; echo x >>a.txt; git commit -qam two; git tag -a v1 -m v1")
    found = await api.get("outgoing")
    assert (found["target"], found["new_branch"], found["to"], found["base"]) == ("origin/main", False, head(), old)
    assert [commit["subject"] for commit in found["commits"]] == ["two", "one"]
    assert [file["path"] for file in found["files"]] == ["a.txt"]
    assert (await api.post("push", 409, expected_head=head(), to=old, target="origin/main"))["code"] == "git_refused"
    assert (await api.post("push", 409, expected_head=head(), to=head(), target="origin/x"))["code"] == "git_refused"
    result = await api.push()
    assert result["ok"], result
    assert "2 commits" in result["message"]
    assert head("origin.git", ref="main") == head()
    assert git("tag", "origin.git") == ""
    assert result["repo"]["ahead"] == 0
    assert foreign() == ""
    rows = [row for row in await audited() if row[0] == "git.push"]
    assert rows == [("git.push", APP, "ok", {"before": old[:7], "after": head()[:7], "to": "origin/main", "count": 2})]


async def test_push_a_new_branch(api):
    old = head()
    git("checkout -q -b new/ü; echo x >>a.txt; git commit -qam x")
    found = await api.get("outgoing")
    assert (found["target"], found["new_branch"], found["base"], len(found["commits"])) == ("origin/new/ü", True, old, 1)
    result = await api.push()
    assert result["ok"], result
    assert head("origin.git", ref="new/ü") == head()
    assert result["repo"]["upstream"] == "origin/new/ü"
    # It follows a branch with another name
    git("branch -m short; echo y >>a.txt; git commit -qam y")
    assert (await api.get("outgoing"))["target"] == "origin/new/ü"
    assert (await api.push())["ok"]
    assert head("origin.git", ref="new/ü") == head()
    assert "short" not in git("branch", "origin.git")
    # No new commit, but a branch that is not there yet
    git("checkout -q --no-track -b copy")
    found = await api.get("outgoing")
    assert (found["to"], found["commits"], found["files"], found["base"]) == (head(), [], [], head())
    assert (await api.push())["ok"]
    assert head("origin.git", ref="copy") == head()


async def test_push_goes_where_git_says(api):
    server(f"cd {ROOT}; git {ME} init -q --bare mine.git", "deploy")
    git(f"remote add mine {ROOT}/mine.git; git config branch.main.pushRemote mine; git config user.name D")
    found = await api.get("outgoing")
    assert (found["target"], found["remote"], found["new_branch"]) == ("mine/main", f"{ROOT}/mine.git", True)
    assert found["base"] is None
    assert (await api.push())["ok"]
    assert head("mine.git", ref="main") == head()
    assert git("rev-parse --abbrev-ref '@{u}'") == "origin/main"
    git("config remote.mine.mirror true")
    assert "mirror" in (await api.repo())["repo"]["refused"]["push"]


async def test_remote_is_ahead(api):
    git("commit -q --allow-empty -m mine")
    there = away("echo x >>a.txt")
    error = await api.push(409, fetch=False)  # not fetched, so only the remote knows
    assert "Fetch, then pull" in error["hint"], error
    assert head("origin.git", ref="main") == there
    git("reset -q --hard HEAD~1; git fetch -q")
    assert "Pull first" in (await api.repo())["repo"]["refused"]["push"]
    assert "Pull first" in (await api.push(409))["message"]


async def test_the_remote_refuses(api):
    git("commit -q --allow-empty -m mine")
    old = head("origin.git", ref="main")
    server(f"""cd {ROOT}/origin.git/hooks; printf '#!/bin/sh\\necho main is protected here >&2; exit 1' >pre-receive
chmod +x pre-receive""", "deploy")
    result = await api.push()
    assert not result["ok"]
    assert "main is protected here" in result["message"]
    server(f"rm {ROOT}/origin.git/hooks/pre-receive; chown -R root: {ROOT}/origin.git")
    server(f"git config --system --add safe.directory {ROOT}/origin.git")
    try:
        error = await api.push(502)
        assert (error["code"], "not write to it" in error["message"]) == ("git_no_access", True), error
    finally:
        server("git config --system --unset-all safe.directory")
    assert server(f"cat {ROOT}/origin.git/refs/heads/main").strip() == old
    assert [row[2] for row in await audited() if row[0] == "git.push"] == ["failed", "failed"]


async def test_push_finds_secrets_in_every_commit(api):
    git("config user.name D; git config user.email d@e")
    git(f"config x.y z; printf %s {quote(KEY)} >plain; echo 1 >.env; git add -A; git commit -qm a; git rm -q plain .env; "
        "echo x >>a.txt; git commit -qam b")
    found = await api.get("outgoing")
    assert {file["path"]: bool(file["secret"]) for file in found["files"]} == {"plain": True, ".env": True, "a.txt": False}
    assert not found["files"][-1]["secret"]
    error = await api.push(409)
    assert "plain" in error["message"]
    assert (await api.push(allow_secrets=True))["ok"]
