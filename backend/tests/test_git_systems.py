"""The Git tab with real git in containers of its own: old and new versions, and remotes that need a login.

No lab and no database. The remotes are in the same container: over ssh with a key, over https with a password.
TEST_IMAGES="centos:7 ubuntu:20.04" tries other systems (git 1.8 and 2.25).
"""

import json
import subprocess
import uuid
from shlex import quote
from types import SimpleNamespace

import pytest
from services_fixtures import SHELLS, ShellRunner, fake_connection

from app.errors import AppError
from app.schemas import GitCommitRequest, GitGoBackRequest, GitPullRequest, GitPushRequest, GitSwitchRequest
from app.services import git_send, git_service, git_state

pytestmark = pytest.mark.lab
PASSWORD = "fake-git-password"
APP = "/srv/r/app"
# git http-backend behind a password, for python 2 and 3
HTTPS = r'''
import base64, os, ssl, subprocess
try:
    from http.server import BaseHTTPRequestHandler, HTTPServer
except ImportError:
    from BaseHTTPServer import BaseHTTPRequestHandler, HTTPServer
class Handler(BaseHTTPRequestHandler):
    def do(self):
        if self.headers.get("Authorization") != "Basic " + base64.b64encode(b"bot:PASSWORD").decode():
            self.send_response(401); self.send_header("WWW-Authenticate", "Basic realm=x"); self.end_headers(); return
        path, _, query = self.path.partition("?")
        env = dict(os.environ, GIT_PROJECT_ROOT="/home/git", GIT_HTTP_EXPORT_ALL="1", PATH_INFO=path, QUERY_STRING=query,
                   REQUEST_METHOD=self.command, REMOTE_USER="bot", CONTENT_TYPE=self.headers.get("Content-Type") or "",
                   HTTP_CONTENT_ENCODING=self.headers.get("Content-Encoding") or "")
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        p = subprocess.Popen(["git", "http-backend"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, env=env)
        head, _, data = p.communicate(body)[0].partition(b"\r\n\r\n")
        lines = [line.split(": ", 1) for line in head.decode().split("\r\n")]
        self.send_response(int(dict(lines).get("Status", "200")[:3]))
        for name, value in lines:
            if name != "Status": self.send_header(name, value)
        self.send_header("Content-Length", str(len(data))); self.end_headers(); self.wfile.write(data)
    do_GET = do_POST = do
server = HTTPServer(("127.0.0.1", 8443), Handler)
context = ssl.SSLContext(ssl.PROTOCOL_TLS if hasattr(ssl, "PROTOCOL_TLS") else ssl.PROTOCOL_SSLv23)
context.load_cert_chain("/opt/cert.pem", "/opt/key.pem")
server.socket = context.wrap_socket(server.socket, server_side=True)
server.serve_forever()
'''.replace("PASSWORD", PASSWORD)

INSTALL = """
if command -v apk >/dev/null; then apk add -q git git-daemon openssh python3 openssl >/dev/null
elif command -v yum >/dev/null; then
  sed -i 's/^mirrorlist/#mirrorlist/; s|^#baseurl=http://mirror.centos.org|baseurl=http://vault.centos.org|' /etc/yum.repos.d/CentOS-*
  yum install -y -q git openssh-server openssh-clients openssl
else apt-get update -qq; DEBIAN_FRONTEND=noninteractive apt-get install -y -qq git openssh-server python3 openssl; fi >/dev/null 2>&1
adduser -D deploy 2>/dev/null || useradd -m deploy; adduser -D git 2>/dev/null || useradd -m -s /bin/sh git
sed -i 's/^git:!:/git:*:/; s/^git:!!:/git:*:/' /etc/shadow
mkdir -p /run/sshd /home/git/.ssh /home/deploy/.ssh; ssh-keygen -A >/dev/null 2>&1
ssh-keygen -q -t rsa -b 2048 -N '' -f /home/deploy/.ssh/id_rsa; cat /home/deploy/.ssh/id_rsa.pub >/home/git/.ssh/authorized_keys
chown -R deploy: /home/deploy/.ssh; chown -R git: /home/git/.ssh; chmod 700 /home/*/.ssh; chmod 600 /home/git/.ssh/authorized_keys
$(command -v sshd) -p 2222
for f in /etc/ssh/ssh_host_*_key.pub; do printf '[127.0.0.1]:2222 '; cut -d' ' -f1,2 "$f"; done >/home/deploy/.ssh/known_hosts
cat >/opt/https.py
printf '%s\\n' '[req]' 'distinguished_name=n' 'x509_extensions=x' 'prompt=no' '[n]' 'CN=localhost' '[x]' \
  'basicConstraints=critical,CA:TRUE' 'subjectAltName=DNS:localhost' >/opt/cert.cnf
openssl req -x509 -newkey rsa:2048 -nodes -keyout /opt/key.pem -out /opt/cert.pem -days 9 -config /opt/cert.cnf 2>/dev/null
chmod 644 /opt/cert.pem /opt/key.pem
"""


@pytest.fixture(scope="module", params=SHELLS)
def machine(request):
    image, command = SHELLS[request.param]
    name = f"serverferry-test-{uuid.uuid4().hex[:8]}"
    subprocess.run(["docker", "run", "-d", "--rm", "--init", "--name", name, image, "sleep", "3600"], check=True,
                   capture_output=True)
    try:
        subprocess.run(["docker", "exec", "-i", name, "sh", "-c", INSTALL], input=HTTPS.encode(), check=True, timeout=500)
        subprocess.run(["docker", "exec", "-d", name, "sh", "-c",
                        "exec su -s /bin/sh git -c 'exec $(command -v python3 || command -v python) /opt/https.py'"], check=True)
        yield ShellRunner(name, command)
    finally:
        subprocess.run(["docker", "kill", name], capture_output=True, check=False)


@pytest.fixture
def box(machine, monkeypatch):
    def do(script, user="deploy"):
        done = subprocess.run(["docker", "exec", "-i", machine.name, "su", "-s", "/bin/sh", user, "-c",
                               f"set -e\nexport GIT_SSL_CAINFO=/opt/cert.pem\n{script}"],
                              capture_output=True, encoding="utf-8", timeout=120, check=False)
        assert done.returncode == 0, (script, done.stdout, done.stderr)
        return done.stdout.rstrip("\n")

    rows = []

    async def record(conn, action, target=None, result="ok", **detail):
        rows.append((action, target, result, detail))
    for module in (git_service, git_send):
        monkeypatch.setattr(module.audit, "record", record)
    do("rm -rf /srv/r /home/git/*.git; mkdir -p /srv/r; chown deploy: /srv/r; chmod 755 /srv/r", "root")
    do("git init -q --bare /home/git/origin.git; git --git-dir=/home/git/origin.git symbolic-ref HEAD refs/heads/main; "
       "git --git-dir=/home/git/origin.git config http.receivepack true; chmod 755 /home/git", "git")
    remote = "ssh://git@127.0.0.1:2222/home/git/origin.git"
    do(f"""cd; git config --global user.name Dev; git config --global user.email dev@example.test
rm -f .git-credentials; git config --global --unset credential.helper || true
cd /srv/r; git clone -q {remote} away 2>/dev/null; cd away; git symbolic-ref HEAD refs/heads/main
echo one >a.txt; echo two >b.txt; mkdir d; echo three >d/c.txt; git add -A; git commit -q -m first
git tag -a v1 -m 'Version 1'; git push -q -u origin main; git push -q origin v1; git branch other; git push -q origin other
cd ..; git clone -q {remote} app; cd app; git config http.sslCAInfo /opt/cert.pem""")

    def away(script, message="work"):
        do(f"cd /srv/r/away; git pull -q; {script}; git add -A; git commit -q -m {quote(message)}; git push -q origin HEAD")
    return SimpleNamespace(do=do, git=lambda args, where=APP: do(f"cd {where}; git {args}"), away=away, rows=rows,
                           conn=fake_connection(machine), head=lambda where=APP: do(f"cd {where}; git rev-parse HEAD"))


async def pull(box, path=APP):
    await git_service.fetch(box.conn, path)
    found = await git_service.incoming(box.conn, path)
    return await git_service.pull(box.conn, GitPullRequest(path=path, expected_head=box.head(path), to=found.to))


async def commit(box, *files, path=APP, **more):
    return await git_send.commit(box.conn, GitCommitRequest(
        path=path, expected_head=box.head(path), files=list(files), message="From the app\n\nBody", **more))


async def push(box, path=APP):
    await git_service.fetch(box.conn, path)
    found = await git_send.outgoing(box.conn, path)
    assert found.to, found
    return await git_send.push(box.conn, GitPushRequest(path=path, expected_head=box.head(path), to=found.to, target=found.target))


async def test_everything_once(box):
    """Over ssh with the key of the owner."""
    print(box.do("git --version"))
    first = box.head()
    found = await git_state.list_repos(box.conn, {})
    assert [repo.path for repo in found.repos] == [APP, "/srv/r/away"], found
    assert not any(repo.problem for repo in found.repos)
    box.away("echo more >>a.txt; rm b.txt; mkdir -p new; echo n >'new/ü x.txt'")
    result = await pull(box)
    assert result.ok, result
    assert {(file.path, file.state) for file in result.files} == {("a.txt", "changed"), ("b.txt", "deleted"), ("new/ü x.txt", "added")}
    assert box.head() == box.head("/srv/r/away")
    box.do(f"cd {APP}; echo x >>a.txt; git mv d/c.txt d/moved.txt; echo n >'-n [x]*.txt'; ln -s a.txt link; echo '#' >run; "
           "chmod +x run; echo left >later.txt")
    state = await git_service.detail(box.conn, APP)
    assert {change.path for change in state.changes} == {"a.txt", "d/moved.txt", "-n [x]*.txt", "link", "run", "later.txt"}
    diff = await git_service.diff(box.conn, APP, "a.txt", None, None)
    assert "+x" in diff.text
    result = await commit(box, "a.txt", "d/moved.txt", "-n [x]*.txt", "link", "run")
    assert result.ok, result
    assert box.git("status --porcelain") == "?? later.txt"
    assert box.git("log -1 --format='%an|%B'").strip() == "Dev|From the app\n\nBody"
    assert "120000" in box.git("ls-tree HEAD link")
    assert "100755" in box.git("ls-tree HEAD run")
    result = await push(box)
    assert result.ok, result
    assert box.git("--git-dir=/home/git/origin.git rev-parse main", "/") == box.head()
    # A tag, back to the branch, a branch that is only at the remote, and back to an earlier commit
    for kind, name in (("tag", "v1"), ("branch", "main"), ("branch", "other"), ("branch", "main")):
        result = await git_service.switch(box.conn, GitSwitchRequest(path=APP, expected_head=box.head(), kind=kind, name=name))
        assert result.ok, (name, result)
        assert result.repo.branch == (name if kind == "branch" else None)
    now = box.head()
    result = await git_service.go_back(box.conn, GitGoBackRequest(path=APP, expected_head=now, to=first))
    assert result.ok, result
    assert (box.head(), box.do(f"cat {APP}/a.txt {APP}/later.txt")) == (first, "one\nleft")
    assert (await pull(box)).ok
    assert box.head() == now
    commits = await git_service.history(box.conn, APP, 0)
    assert [item.subject for item in commits] == ["From the app", "work", "first"]
    assert (await git_service.commit_detail(box.conn, APP, now)).body.strip() == "Body"
    assert box.do("find /srv/r/app ! -user deploy") == ""
    assert {row[2] for row in box.rows} == {"ok"}


async def test_https_with_a_password(box):
    box.git("remote set-url origin https://localhost:8443/origin.git")
    with pytest.raises(AppError) as error:
        await git_service.fetch(box.conn, APP)
    assert error.value.info.code == "git_no_access"
    assert error.value.info.hint
    box.do(f"cd; git config --global credential.helper store; echo https://bot:{PASSWORD}@localhost%3a8443 >.git-credentials")
    box.away("echo more >>a.txt")
    assert (await pull(box)).ok
    box.do(f"cd {APP}; echo x >>a.txt")
    assert (await commit(box, "a.txt")).ok
    result = await push(box)
    assert result.ok, result
    assert box.git("--git-dir=/home/git/origin.git rev-parse main", "/") == box.head()
    box.do("cd; echo https://bot:wrong@localhost%3a8443 >.git-credentials")
    with pytest.raises(AppError) as error:
        await git_service.fetch(box.conn, APP)
    assert error.value.info.code == "git_no_access"
    assert "wrong" not in json.dumps([error.value.info.model_dump(mode="json"), box.rows])


async def test_unusual_repositories(box):
    # Only the newest commits
    box.do("cd /srv/r; git clone -q --depth 1 ssh://git@127.0.0.1:2222/home/git/origin.git shallow")
    box.away("echo more >>a.txt")
    assert (await pull(box, "/srv/r/shallow")).ok
    # A repository in it, and one that belongs to it
    box.do("""cd /srv/r/app; git init -q inner; cd inner; echo 1 >y; git add y; git commit -q -m y; cd /srv/r/away
git -c protocol.file.allow=always submodule --quiet add ssh://git@127.0.0.1:2222/home/git/origin.git sub; git commit -q -m sub
git push -q origin HEAD""")
    assert (await pull(box)).ok
    repo = (await git_service.detail(box.conn, APP)).repo
    assert repo.submodules
    with pytest.raises(AppError) as error:
        await commit(box, "inner/")
    assert "repository of its own" in error.value.info.message
    box.do("rm -rf /srv/r/app/inner")
    # Not on a branch: nothing is offered that would lose commits
    box.git("checkout -q --detach")
    refused = (await git_service.detail(box.conn, APP)).repo.refused
    assert {"pull", "commit", "push"} <= refused.keys()
    box.git("checkout -q main")
    # Binary, and a file that only changed its permissions
    box.do(f"cd {APP}; head -c 3000 /dev/zero >zero.bin; chmod +x a.txt")
    assert (await commit(box, "zero.bin", "a.txt")).ok
    box.do(f"cd {APP}; printf 'x\\000y' >>zero.bin")
    assert (await git_service.diff(box.conn, APP, "zero.bin", None, None)).binary


async def test_a_second_folder_of_the_same_repository(box):
    if " 1." in box.git("--version"):
        pytest.skip("this git has no worktrees")
    box.git("worktree add -q ../tree other")
    box.do("cd /srv/r/tree; echo t >t.txt")
    result = await commit(box, "t.txt", path="/srv/r/tree")
    assert result.ok, result
    assert (result.repo.branch, box.git("status --porcelain")) == ("other", "")
    # The branch is in use there
    result = await git_service.switch(box.conn, GitSwitchRequest(path=APP, expected_head=box.head(), kind="branch", name="other"))
    assert not result.ok
    assert result.message


async def test_unfinished_and_locked(box):
    box.do(f"""cd {APP}; echo mine >>a.txt; git commit -q -am mine; git checkout -q -b side HEAD~1
echo theirs >>a.txt; git commit -q -am theirs; git merge main >/dev/null 2>&1 || true""")
    found = await git_service.detail(box.conn, APP)
    assert "merge" in found.repo.busy
    assert {"pull", "switch", "go_back", "commit"} <= found.repo.refused.keys()
    assert [change.state for change in found.changes] == ["conflict"]
    with pytest.raises(AppError):
        await commit(box, "a.txt")
    box.git("merge --abort")
    # Somebody else's git is running, or crashed
    box.do(f"cd {APP}; echo z >>b.txt; touch .git/index.lock")
    before = box.head()
    result = await commit(box, "b.txt")
    assert not result.ok
    assert "Another git command is running" in result.message
    assert box.head() == before
    box.do(f"rm {APP}/.git/index.lock")
    assert (await commit(box, "b.txt")).ok


async def test_commits_that_have_to_be_signed(box):
    if " 1." in box.do("git --version"):
        pytest.skip("this git does not know the setting")
    box.do(f"cd {APP}; git config commit.gpgsign true; echo z >>b.txt")
    before = box.head()
    result = await commit(box, "b.txt")  # there is no key
    assert not result.ok
    assert "sign" in result.message
    assert (box.head(), box.git("status --porcelain")) == (before, " M b.txt")
