"""The Files tab against lab-systemd, which has nginx, ssh, sudo and Docker with a real project.

What happened is read with `docker exec` on the server itself, never from the app's own answer.
"""

import asyncio
import hashlib
import io
import logging
import os
import subprocess
import tarfile
from shlex import quote

import pytest
from conftest import _listening, eventually
from sqlalchemy import select
from test_connections import browser, receive  # noqa: F401 - browser is a fixture
from test_connections_lab import ready

from app.db import Db
from app.models import AuditEvent
from app.ssh.root_runner import Sudo

PORT = 2204
pytestmark = [pytest.mark.lab, pytest.mark.skipif(not _listening(PORT), reason="lab-systemd is not running")]
SECRET = "fake-file-secret"
D = "/srv/files test"
E = "/etc/files-test"


def server(script: str, data: bytes | None = None, *, raw: bool = False):
    done = subprocess.run(["docker", "exec", "-i", "serverferry-lab-lab-systemd-1", "bash", "-c", script],
                          input=data or b"", capture_output=True, timeout=120, check=False)
    assert done.returncode == 0, (script, done.stderr)
    return done.stdout if raw else done.stdout.decode("utf-8", "replace")


def sha(data):
    return hashlib.sha256(data if isinstance(data, bytes) else data.encode()).hexdigest()


class Files:
    def __init__(self, browser, conn):  # noqa: F811
        self.browser, self.http, self.conn = browser, browser.http, conn
        self.f = f"/api/connections/{conn.id}/files"

    async def get(self, call="", /, status=200, **params):
        response = await self.http.get(self.f + call, params=params, timeout=120)
        assert response.status_code == status, response.text
        assert response.headers.get("cache-control") == "no-store" or status != 200
        return response.json() if status == 200 else response.json()["error"]

    async def post(self, call, /, status=200, **body):
        response = await self.http.post(self.f + call, json=body, timeout=300)
        assert response.status_code == status, response.text
        return response.json() if status == 200 else response.json()["error"]

    async def edit(self, path, text, status=200, **more):
        """Open it, then save it with other text."""
        now = await self.get("/content", path=path)
        return await self.post("/content", status, path=path, text=text, expected_sha256=now["sha256"], eol=now["eol"], **more)


@pytest.fixture
async def files(browser, caplog):  # noqa: F811
    server(f"rm -rf {quote(D)} {E}; mkdir -p {quote(D)} {E}; rm -rf /tmp/keep; mkdir /tmp/keep; "
           "cp -a /etc/nginx /etc/ssh /etc/sudoers.d /srv/acme/.env /srv/acme/docker-compose.yml /tmp/keep/")
    caplog.set_level(logging.DEBUG)
    for name in ("httpcore", "httpx", "websockets"):
        caplog.set_level(logging.WARNING, logger=name)
    yield Files(browser, await ready(browser, PORT))
    left = server("ls -d /tmp/tmp.* /tmp/dash* 2>/dev/null || true")
    strays = server("find /srv /etc /root /home -xdev -name '.serverferry-??????' 2>/dev/null")
    server(f"""rm -rf {quote(D)} {E} /srv/.serverferry-trash /root/.serverferry-trash /var/lib/serverferry /srv/acme/.env.bak.*
rm -rf /etc/nginx && cp -a /tmp/keep/nginx /etc/nginx
cp -a /tmp/keep/ssh/sshd_config /etc/ssh/; rm -rf /etc/ssh/sshd_config.d; cp -a /tmp/keep/ssh/sshd_config.d /etc/ssh/
rm -rf /etc/sudoers.d; cp -a /tmp/keep/sudoers.d /etc/sudoers.d
cp -a /tmp/keep/.env /tmp/keep/docker-compose.yml /srv/acme/; rm -rf /tmp/keep""")
    assert (left, strays) == ("", "")
    async with Db() as db:
        rows = await db.scalars(select(AuditEvent))
        assert SECRET not in repr([(row.action, row.target, row.detail) for row in rows])
    assert SECRET not in caplog.text


async def audited():
    async with Db() as db:
        rows = await db.scalars(select(AuditEvent).where(AuditEvent.action.like("file.%")).order_by(AuditEvent.id))
        return [(row.action, row.target, row.result, row.detail) for row in rows]


async def test_look_around(files):
    server(f"""cd {quote(D)}; touch ./-rf "it's \\"x\\"" 'smile 😀'; touch $'bad\\xff' $'new\\nline'; ln -s /etc l; chown 777:778 ./-rf""")
    folder = await files.get(path=D)
    names = {entry["name"]: entry for entry in folder["entries"]}
    assert names.keys() == {"-rf", "it's \"x\"", "smile 😀", "bad�", "new�line", "l"}
    assert (names["-rf"]["owner"], names["bad�"]["usable"], names["new�line"]["usable"]) == ("777", False, False)
    assert (names["l"]["target"], names["l"]["target_kind"]) == ("/etc", "folder")
    etc = {entry["name"]: entry for entry in (await files.get(path="/etc"))["entries"]}
    assert len(etc) == int(server("ls -A /etc | wc -l"))
    assert "mount point" in etc["hosts"]["locked"] or "needs it" in etc["hosts"]["locked"]
    assert etc["passwd"]["locked"]
    assert etc["nginx"]["locked"] is None
    srv = {entry["name"]: entry for entry in (await files.get(path="/srv"))["entries"]}
    assert (srv["acme"]["project"], srv["shop"]["project"]) == ("acme", None)
    for path in ("/proc", "/sys", "/dev"):
        assert (await files.get(path=path))["read_only"]
    for path in ("/usr/bin", "/proc/1", "/run", "/var/lib/docker/overlay2"):
        await files.get(path=path)
    found = await files.get("/search", path="/etc", name="SSHD_config")
    assert "/etc/ssh/sshd_config" in [entry["path"] for entry in found["matches"]]
    await files.get(status=422, path="/etc/../root")
    await files.get(status=422, path="etc")
    owners = await files.get("/owners")
    assert "deploy" in owners["users"]


async def test_nginx(files):
    site, link = "/etc/nginx/sites-available/default", "/etc/nginx/sites-enabled/default"
    opened = await files.get("/content", path=link)
    assert (opened["entry"]["path"], opened["check"], opened["editable"]) == (site, "nginx", True)
    good = "server { listen 80; location / { return 204; } }\n"
    error = await files.edit(link, good.replace("return", "retrn"), 400)
    assert error["code"] == "file_check_failed"
    assert 'unknown directive "retrn"' in error["detail"]
    assert "/etc/nginx/sites-" in error["detail"]
    assert "/tmp/" not in error["detail"]
    assert server(f"cat {site}").rstrip("\n") == opened["text"].rstrip("\n")
    done = await files.edit(link, good)
    assert (done["check"]["ok"], done["next_step"], done["backup"]) == (True, "nginx uses it after a reload.", True)
    assert server(f"cat {site}; [ -L {link} ]; nginx -t 2>&1") .startswith(good)
    # Not enabled
    done = await files.post("/content", path="/etc/nginx/sites-available/new", text="this is wrong\n")
    assert done["check"]["ok"]
    assert "does not read this file" in done["check"]["output"]
    assert "not use this file yet" in done["next_step"]
    # conf.d is loaded, and an included file with an absolute path too
    error = await files.post("/content", 400, path="/etc/nginx/conf.d/x.conf", text="nonsense;\n")
    assert "/etc/nginx/conf.d/x.conf:1" in error["detail"]
    server("echo 'include /etc/nginx/snippets/one;' >/etc/nginx/conf.d/y.conf; echo '# ok' >/etc/nginx/snippets/one")
    assert not (await files.post("/check", path="/etc/nginx/snippets/one", text="bad\n"))["ok"]
    # A file somewhere else that nginx loads through a link
    server(f"echo '# ok' >{quote(D)}/site.conf; ln -s {quote(D + '/site.conf')} /etc/nginx/conf.d/z.conf")
    assert (await files.get("/content", path=f"{D}/site.conf"))["check"] == "nginx"
    assert not (await files.post("/check", path=f"{D}/site.conf", text="bad\n"))["ok"]
    done = await files.edit(f"{D}/site.conf", "bad\n", ignore_check=True)
    assert (done["check"]["ok"], server(f"cat {quote(D)}/site.conf")) == (False, "bad\n")
    assert (await audited())[-1] == ("file.save", f"{D}/site.conf", "ok", {"size": 4, "ignored_check": "nginx"})


async def test_sshd(files):
    old = server("cat /etc/ssh/sshd_config")
    for path, text in (("/etc/ssh/sshd_config", old + "Nonsense yes\n"), ("/etc/ssh/sshd_config.d/00-lab.conf", "Nonsense yes\n")):
        error = await files.edit(path, text, 400)
        assert "Nonsense" in error["detail"]
        assert f"{path}: line" in error["detail"]
    assert server("cat /etc/ssh/sshd_config") == old
    done = await files.edit("/etc/ssh/sshd_config", old + "# a note\n")
    assert done["check"] == {"tool": "sshd", "ok": True, "output": ""}
    assert "restart" in done["next_step"]
    server("sshd -t")
    for call, body in (("/rename", {"path": "/etc/ssh/sshd_config", "name": "x"}),
                       ("/permissions", {"path": "/etc/ssh/sshd_config", "mode": "0777", "owner": "root", "group": "root"})):
        assert (await files.post(call, 400, **body))["code"] == "file_refused"


async def test_sudoers_can_never_be_broken(files):
    path = "/etc/sudoers.d/files-test"
    for more in ({}, {"ignore_check": True}):
        error = await files.post("/content", 400, path=path, text="deploy ALL=(ALL NOPASSWD\n", **more)
        assert "nobody could use sudo" in error["hint"]
        assert f"{path}:1" in error["detail"]
        assert "/tmp/" not in error["detail"]
    server(f"! [ -e {path} ]")
    done = await files.post("/content", path=path, text="User_Alias FILESTEST = deploy\n")
    assert (done["check"]["ok"], server(f"stat -c '%a %U' {path}")) == (True, "440 root\n")
    # Right by itself, but not together with the others
    error = await files.post("/content", 400, path=f"{path}2", text="User_Alias FILESTEST = root\n", ignore_check=True)
    assert "FILESTEST" in error["detail"]
    broken = f"{D}/broken"
    server(f"echo nonsense >{quote(broken)}")
    assert (await files.post("/transfer", 400, action="copy", paths=[broken], folder="/etc/sudoers.d"))["code"] == "file_refused"
    response = await files.http.post(f"{files.f}/upload", params={"path": "/etc/sudoers.d/up"}, content=b"nonsense")
    assert response.json()["error"]["code"] == "file_refused"
    [result] = await files.post("/delete", paths=["/etc/sudoers.d/lab"])
    assert not result["ok"]
    # Kept somewhere else, with a link here: under both names it is checked as well, and only when it is checked
    real = f"{D}/shared"
    server(f"echo '# fine' >{quote(real)}; ln -s {quote(real)} /etc/sudoers.d/linked")
    for name in ("/etc/sudoers.d/linked", real):
        error = await files.post("/content", 400, path=name, text="deploy ALL=(ALL NOPASSWD\n", ignore_check=True,
                                 expected_sha256=hashlib.sha256(b"# fine\n").hexdigest())
        assert "nobody could use sudo" in error["hint"], name
        response = await files.http.post(f"{files.f}/upload", params={"path": name, "overwrite": "true"}, content=b"nonsense")
        assert response.json()["error"]["code"] == "file_refused", name
    assert server(f"cat {quote(real)}; rm /etc/sudoers.d/linked") == "# fine\n"
    server("visudo -c")


async def test_docker_settings(files):
    path = "/etc/docker/daemon.json"
    before = server(f"cat {path} 2>/dev/null || true")
    for text, said in (('{"debug": tru}', "Line 1"), ('{"no-such-setting": 1}', "no-such-setting"),
                       ('{"hosts": ["unix:///var/run/docker.sock"]}', "hosts")):  # it is an option of the service already
        found = await files.post("/check", path=path, text=text)
        assert (found["tool"], found["ok"]) == ("docker", False)
        assert said in found["output"]
        assert "/tmp/" not in found["output"]
    found = await files.post("/check", path=path, text='{"debug": false}')
    assert found["ok"], found
    assert server(f"cat {path} 2>/dev/null || true") == before


async def test_a_projects_env(files):
    path = "/srv/acme/.env"
    opened = await files.get("/content", path=path)
    assert (opened["check"], bool(opened["project"])) == ("compose", True)
    base = f"/api/connections/{files.conn.id}/projects/{opened['project']}/env"
    assert (await files.http.get(f"{base}/backups", timeout=60)).json() == []
    owner = server(f"stat -c '%a %u:%g' {path}")
    async with files.browser.ws("/ws/events") as events:
        done = await files.edit(path, opened["text"] + f"FILES_TEST={SECRET}\n")
        assert (await receive(events, "files.changed"))["folders"] == ["/srv/acme"]
        assert (await receive(events, "services.changed"))["project_id"] == opened["project"]
    assert (done["check"]["ok"], done["next_step"]) == (True, "The containers use it after the next deploy.")
    assert server(f"tail -n1 {path}; stat -c '%a %u:%g' {path}") == f"FILES_TEST={SECRET}\n{owner}"
    [backup] = (await files.http.get(f"{base}/backups", timeout=60)).json()
    [version] = await files.get("/versions", path=path)
    assert backup["name"] == f".env.bak.{version['id']}"
    assert (await files.get("/content", path=path, version=version["id"]))["text"] == opened["text"]
    response = await files.http.post(f"{base}/restore", timeout=60, json={
        "name": backup["name"], "expected_sha256": done["content"]["sha256"]})
    assert response.status_code == 200, response.text
    assert server(f"cat {path}") == opened["text"]
    error = await files.edit("/srv/acme/docker-compose.yml", "services:\n  web: [\n", 400)
    assert "docker-compose.yml" in error["detail"] or "yaml" in error["detail"]
    assert "/tmp/" not in error["detail"]
    error = await files.post("/content", 409, path=path, text="A=1\n", expected_sha256="0" * 64)
    assert error["code"] == "file_changed"
    assert server(f"cat {path}") == opened["text"]


async def test_trash_and_other_disks(files):
    server(f"cd {quote(D)}; mkdir -p 'a b/c'; echo 1 >'a b/c/x'; chown -R deploy: 'a b'; ln -s nowhere 'a b/l'; echo 2 >{E}/x")
    first, second, third = await files.post("/delete", paths=[f"{D}/a b", f"{E}/x", "/srv/acme/none"])
    assert (first["ok"], second["ok"], third["ok"]) == (True, True, False)
    assert server(f"ls -A {quote(D)} {E}").split() == ["/etc/files-test:", "/srv/files", "test:"]
    assert server(f"ls /srv/.serverferry-trash/{first['trash_id']}/item/c") == "x\n"
    assert server(f"cat /var/lib/serverferry/trash/{second['trash_id']}/item") == "2\n"
    assert ".serverferry-trash" not in [entry["name"] for entry in (await files.get(path="/srv"))["entries"]]
    assert (await files.get(status=400, path="/srv/.serverferry-trash"))["code"] == "file_refused"
    trash = await files.get("/trash")
    assert {item["id"]: item["path"] for item in trash} == {first["trash_id"]: f"{D}/a b", second["trash_id"]: f"{E}/x"}
    assert trash[0]["deleted_by"] == "Jane"
    results = await files.post("/trash/restore", ids=[first["trash_id"]])
    assert [(item["path"], item["ok"]) for item in results] == [(first["trash_id"], True)]
    assert server(f"cd {quote(D)}/'a b'; cat c/x; stat -c %U c/x; readlink l") == "1\ndeploy\nnowhere\n"
    # To another disk
    [moved] = await files.post("/transfer", action="move", paths=[f"{D}/a b"], folder=E)
    assert moved["ok"], moved
    assert server(f"cd {E}/'a b'; cat c/x; stat -c %U c/x; readlink l; ls -A {quote(D)}") == "1\ndeploy\nnowhere\n"
    [purged] = await files.post("/trash/empty", ids=[second["trash_id"]])
    assert purged["ok"]
    assert server("ls -A /var/lib/serverferry/trash /srv/.serverferry-trash").split() == [
        "/srv/.serverferry-trash:", "/var/lib/serverferry/trash:"]


async def transfers(files, size):
    data, path = os.urandom(size), f"{D}/big 😀.bin"

    async def pieces():
        for at in range(0, len(data), 1 << 20):
            yield data[at: at + (1 << 20)]
    response = await files.http.post(f"{files.f}/upload", params={"path": path}, content=pieces(), timeout=300)
    assert response.status_code == 200, response.text
    assert response.json()["size"] == size
    assert server(f"sha256sum <{quote(path)}")[:64] == sha(data)
    response = await files.http.get(f"{files.f}/download", params={"path": path}, timeout=300)
    assert (response.headers["content-length"], sha(response.content)) == (str(size), sha(data))
    response = await files.http.get(f"{files.f}/download", params={"path": D}, timeout=300)
    with tarfile.open(fileobj=io.BytesIO(response.content)) as archive:
        assert sha(archive.extractfile("./files test/big 😀.bin").read()) == sha(data)


async def cancel_an_upload(files):
    """The browser goes away in the middle."""
    _, writer = await asyncio.open_connection("127.0.0.1", files.browser.port)
    cookies = "; ".join(f"{name}={value}" for name, value in files.http.cookies.items())
    writer.write((f"POST {files.f}/upload?path=/srv/files%20test/cut HTTP/1.1\r\nHost: 127.0.0.1:{files.browser.port}\r\n"
                  f"Origin: http://127.0.0.1:{files.browser.port}\r\nCookie: {cookies}\r\nContent-Length: 50000000\r\n\r\n").encode())
    for _ in range(80):
        writer.write(b"x" * 65536)
        await writer.drain()
    await eventually(lambda: ".serverferry-" in server(f"ls -A {quote(D)}"))
    writer.close()
    await eventually(lambda: ".serverferry-" not in server(f"ls -A {quote(D)}"))
    server(f"! [ -e {quote(D)}/cut ]")


async def test_upload_and_download(files):
    await transfers(files, 50 * 1024 * 1024)
    await cancel_an_upload(files)
    response = await files.http.post(f"{files.f}/upload", params={"path": f"{D}/big 😀.bin"}, content=b"small")
    assert response.json()["error"]["code"] == "file_exists"
    response = await files.http.post(f"{files.f}/upload", params={"path": f"{D}/after"}, content=b"small")
    assert response.status_code == 200  # the slot is free again
    assert response.json()["path"] == f"{D}/after"
    assert [(row[0], row[2]) for row in await audited()] == [
        ("file.upload", "ok"), ("file.download", "ok"), ("file.download", "ok"), ("file.upload", "failed"), ("file.upload", "ok")]


async def test_a_download_that_breaks(files):
    server(f"head -c 200000000 /dev/zero >{quote(D)}/zeros")
    received = 0
    with pytest.raises(Exception) as error:  # which one depends on where it was cut
        async with files.http.stream("GET", f"{files.f}/download", params={"path": f"{D}/zeros"}, timeout=60) as response:
            async for chunk in response.aiter_raw():
                if not received:
                    server(f": >{quote(D)}/zeros")
                received += len(chunk)
    assert "incomplete" in str(error.value) or "closed" in str(error.value), error.value
    assert received < 200000000


async def test_a_full_disk(files):
    small = f"{D}/small"
    server(f"mkdir {quote(small)}; mount -t tmpfs -o size=4m tmpfs {quote(small)}; echo old >{quote(small)}/a; "
           f"head -c 9000000 /dev/zero >{quote(D)}/zeros")
    try:
        async def pieces():  # without a length, so that the app cannot know it before
            for _ in range(50):
                yield b"x" * 1000000
        for content in (pieces(), b"x" * 9000000):
            response = await files.http.post(f"{files.f}/upload", params={"path": f"{small}/up"}, content=content, timeout=60)
            message = response.json()["error"]["message"]
            assert "disk is full" in message or "not enough free space" in message
        for action in ("copy", "move"):
            [result] = await files.post("/transfer", action=action, paths=[f"{D}/zeros"], folder=small)
            assert "not enough free space" in result["message"]
        assert server(f"ls -A {quote(small)}; stat -c %s {quote(D)}/zeros") == "a\n9000000\n"
        assert small in (await files.get(path=D))["entries"][0]["path"]
        [deleted] = await files.post("/delete", paths=[f"{small}/a"])
        assert server(f"cat {quote(small)}/.serverferry-trash/{deleted['trash_id']}/item") == "old\n"
        [refused] = await files.post("/delete", paths=[small])
        assert "mount point" in refused["message"]
    finally:
        server(f"umount {quote(small)}")


async def test_what_else_a_file_has(files):
    """Extra permissions (ACL) and labels stay. What is protected says so."""
    path = f"{D}/a"
    server(f"cd {quote(D)}; echo old >a; chown deploy:www-data a; chmod 640 a; setfacl -m u:www-data:rw a; "
           "setfattr -n user.note -v kept a")
    before = server(f"cd {quote(D)}; getfacl -n a; getfattr -d a")
    assert (await files.edit(path, "new\n"))["backup"]
    response = await files.http.post(f"{files.f}/upload", params={"path": path, "overwrite": "true"}, content=b"newer\n")
    assert response.status_code == 200, response.text
    assert server(f"cd {quote(D)}; getfacl -n a; getfattr -d a; cat a") == before + "newer\n"
    [copied] = await files.post("/transfer", action="copy", paths=[path], folder=D)
    assert "user:33:rw-" in server(f"getfacl -n {quote(copied['entry']['path'])}")
    server(f"chattr +i {quote(path)}")
    try:
        error = await files.edit(path, "x\n", 502)
        assert "protected with chattr +i" in error["message"], error
        assert "/proc/self" not in (error["detail"] or "")
        [result] = await files.post("/delete", paths=[path])
        assert (result["ok"], "chattr +i" in result["message"]) == (False, True)
        assert (await files.post("/rename", 502, path=path, name="b"))["code"] == "command_failed"
        assert server(f"cat {quote(path)}; ls -A {quote(D)}; ls -A /var/lib/serverferry/trash /srv/.serverferry-trash "
                      "2>/dev/null | grep -v : || true").split() == ["newer", "a", "a", "copy"]
    finally:
        server(f"chattr -i {quote(path)}")


async def test_two_people_save_at_once(files):
    path = f"{D}/a"
    for number in range(8):
        now = f"{number}\n"
        server(f"echo {number} >{quote(path)}")
        texts = [f"{number} from {who}\n" for who in "ab"]
        answers = await asyncio.gather(*(files.http.post(f"{files.f}/content", json={
            "path": path, "text": text, "expected_sha256": sha(now), "eol": "lf"}, timeout=60) for text in texts))
        assert sorted(answer.status_code for answer in answers) == [200, 409], [answer.text for answer in answers]
        winner = texts[[answer.status_code for answer in answers].index(200)]
        assert server(f"cat {quote(path)}") == winner


async def test_the_connection_dies_during_an_upload(files):
    path = f"{D}/a"
    server(f"echo old >{quote(path)}")

    async def pieces():
        for number in range(400):
            if number == 20:
                await asyncio.to_thread(server, "pkill -KILL -u deploy sshd || pkill -KILL -f 'sshd.*deploy'")
            yield b"x" * 100000
            await asyncio.sleep(0.01)
    response = await files.http.post(f"{files.f}/upload", params={"path": path, "overwrite": "true"}, content=pieces(), timeout=60)
    assert response.status_code >= 400, response.text
    await eventually(lambda: ".serverferry-" not in server(f"ls -A {quote(D)}"))
    assert server(f"cat {quote(path)}; ls -A {quote(D)}") == "old\na\n"
    assert [row[2] for row in await audited()] == ["unknown"]


async def test_through_one_root_session(browser):  # noqa: F811
    """sudo asks for a code, so everything goes through named pipes."""
    server(f"lab-ctl sudo-code; rm -rf {quote(D)}; mkdir {quote(D)}")
    try:
        files = Files(browser, await ready(browser, PORT))
        assert files.conn.runner.sudo is Sudo.session
        await transfers(files, 5 * 1024 * 1024)
        await cancel_an_upload(files)
        await files.post("/content", path=f"{D}/a", text="é\n")
        assert server(f"cat {quote(D)}/a") == "é\n"
        assert (await files.edit(f"{D}/a", "2\n"))["backup"]
        await files.post("/rename", path=f"{D}/a", name="b")
        await files.post("/folder", path=f"{D}/f")
        [moved] = await files.post("/transfer", action="move", paths=[f"{D}/b"], folder=f"{D}/f")
        [copied] = await files.post("/transfer", action="copy", paths=[f"{D}/f/b"], folder=D)
        await files.post("/permissions", path=f"{D}/b", mode="0600", owner="deploy", group="deploy")
        [gone] = await files.post("/delete", paths=[f"{D}/f"])
        assert moved["ok"]
        assert copied["ok"]
        assert server(f"cat {quote(D)}/b; stat -c '%a %U' {quote(D)}/b; [ ! -e {quote(D)}/f ]") == "2\n600 deploy\n"
        assert (await files.post("/trash/restore", ids=[gone["trash_id"]]))[0]["ok"]
        assert server(f"cat {quote(D)}/f/b") == "2\n"
    finally:
        server(f"lab-ctl sudo-reset; rm -rf {quote(D)} /srv/.serverferry-trash /var/lib/serverferry")
