"""The Files tab: its rules, and its scripts in real dash and busybox."""

import asyncio
import hashlib
import json
from contextlib import asynccontextmanager, suppress
from shlex import quote
from types import SimpleNamespace

import pytest
from services_fixtures import PROJECT, fake_connection, shell
from starlette.requests import Request

from app.config import settings
from app.errors import AppError
from app.schemas import (
    FILE_TEXT_LIMIT,
    Capabilities,
    CheckFileRequest,
    FilePermissionsRequest,
    SaveFileRequest,
    TransferFilesRequest,
)
from app.services import file_checks, file_moves, file_rules, file_service, file_transfers
from app.services.file_rules import Mount, Raw, Server

__all__ = ["shell"]

D = "/data/my files"
SECRET = "s3cret-in-a-file"
ODD = ["with space", "it's \"quoted\"", "-rf", "$(id)`id`;*?[a]", "back\\slash", "smile 😀 é", ".hidden", "..two", "%s%n", "#x"]


def sha(data):
    return hashlib.sha256(data if isinstance(data, bytes) else data.encode()).hexdigest()


# --- rules --------------------------------------------------------------------------------

SERVER = Server(
    mounts=[Mount("/", "ext4", False), Mount("/srv", "ext4", False), Mount("/mnt/cd", "iso9660", True),
            Mount("/opt/app/data", "ext4", False), Mount("/etc/hosts", "ext4", False)],
    homes={"/opt/deploy"})
LOCKED = """/ /etc /srv /opt /usr /usr/bin/ls /usr/local /usr/local/bin /etc/ssh /etc/ssh/sshd_config
/etc/sudoers.d/x /etc/passwd /etc/systemd /etc/systemd/system /boot/vmlinuz /home/jane /root /opt/deploy /srv/x/.ssh
/home/jane/.ssh/authorized_keys /opt/app /opt/app/data /mnt/cd /mnt/cd/x /proc/1 /sys/x /dev/null /etc/hosts
/var/lib/docker /var/lib/docker/overlay2/x /var/lib/serverferry/versions /srv/.serverferry-trash /var/lib /var/log"""
FREE = """/srv/app /etc/nginx /etc/nginx/nginx.conf /etc/systemd/system/x.service /usr/local/bin/tool /home/jane/file
/root/file /opt/app/other /etc/docker/daemon.json /var/log/syslog /data /etcetera /etc/sshx /var/www /tmp/x
/var/lib/docker/volumes/x/_data/file /etc/cron.d/job"""


def test_locked():
    assert not [path for path in LOCKED.split() if not file_rules.locked(path, SERVER)]
    assert not [path for path in FREE.split() if file_rules.locked(path, SERVER)]


def test_read_only_and_trash():
    assert "read" in file_rules.read_only("/proc/1", SERVER)
    assert "read only" in file_rules.read_only("/mnt/cd/x", SERVER)
    assert file_rules.read_only("/etc/ssh", SERVER) is None
    assert file_rules.read_only("/devices", SERVER) is None
    assert SERVER.trash_of("/srv/x") == "/srv/.serverferry-trash"
    assert SERVER.trash_of("/etc") == "/var/lib/serverferry/trash"
    assert Server(mounts=[Mount("/", "", False), Mount("/var", "", False)]).trash_of("/etc") == "/.serverferry-trash"
    # Permissions: a disk may get another owner, what people log in with may not.
    assert file_rules.permissions_refused("/opt/app/data", SERVER) is None
    assert file_rules.permissions_refused("/etc/sudoers", SERVER)


def test_describe():
    def what(data, wanted="start", size=None):
        return file_service.describe(data, len(data) if size is None else size, wanted)
    assert what(b"a\r\nb\r\n") == {"part": "all", "sha256": sha(b"a\r\nb\r\n"), "text": "a\nb\n", "eol": "crlf",
                                  "editable": True, "reason": None}
    assert what(b"")["editable"]
    for data in (b"a\r\nb\n", b"a\rb", b"a\rb\r\n"):
        found = what(data)
        assert (found["editable"], "\r" in found["text"]) == (False, False)
        assert "line ends" in found["reason"]
    assert "UTF-8" in what("é".encode("latin-1"))["reason"]
    assert what(b"a\0b")["text"] is None
    lines = b"".join(b"line %d\n" % i for i in range(200000))
    start, end = what(lines[:FILE_TEXT_LIMIT + 1], size=len(lines)), what(lines[-FILE_TEXT_LIMIT:], "end", len(lines))
    assert (start["part"], end["part"], start["editable"]) == ("start", "end", False)
    assert start["text"].endswith("\n")
    assert lines.startswith(start["text"].encode())
    assert lines.endswith(end["text"].encode())
    assert end["text"].startswith("line ")
    letters = b"x" + "é".encode() * FILE_TEXT_LIMIT  # one line, cut within a letter
    assert "�" not in what(letters[:FILE_TEXT_LIMIT + 1], size=len(letters))["text"]
    assert "�" not in what(letters[-FILE_TEXT_LIMIT - 1:], "end", len(letters))["text"]


def test_download_name():
    assert file_transfers.disposition('a"b\\é%.txt') == (
        "attachment; filename=\"a_b___.txt\"; filename*=UTF-8''a%22b%5C%C3%A9%25.txt")


def test_names_that_nobody_can_send_back():
    raw = Raw("/x/a\nb\udcff", 0o100644, 1, 0, 0, 10**18, "UNKNOWN", "g\udcff")
    entry = file_rules.make_entry(raw, SERVER)
    assert (entry.usable, entry.name, entry.owner) == (False, "a�b�", "0")
    entry.model_dump_json()


# --- on a server --------------------------------------------------------------------------


@pytest.fixture
def box(shell, monkeypatch):
    def do(script, data=None):
        result = shell.run_now(script, data)
        assert result.exit_code == 0, (script, result)
        return result.stdout
    do(f"rm -rf /data /srv/* /var/lib/serverferry /var/tmp/serverferry; mkdir -p '{D}'")

    async def feed(script, chunks, *, timeout=300):
        return await shell.run(script, input=b"".join([chunk async for chunk in chunks]))

    @asynccontextmanager
    async def stream(script, *, download=False):
        async def chunks():
            data = shell.run_now(f"exec 2>&1\n{script}").stdout.encode("utf-8", "surrogateescape")
            for at in range(0, len(data), 1000):
                yield data[at: at + 1000]
        yield chunks()
    monkeypatch.setattr(shell, "feed", feed, raising=False)
    monkeypatch.setattr(shell, "stream", stream, raising=False)
    rows, events = [], []

    async def record(conn, action, target=None, result="ok", **detail):
        rows.append((action, target, result, detail))
    monkeypatch.setattr(file_service.audit, "record", record)
    monkeypatch.setattr(file_service.hub, "to_host", lambda host, make: events.append(make("c1")))
    return SimpleNamespace(do=do, conn=fake_connection(shell), rows=rows, events=events, shell=shell)


class refused:
    def __init__(self, code):
        self.code, self.raises = code, pytest.raises(AppError)

    def __enter__(self):
        self.error = self.raises.__enter__()
        return self

    def __exit__(self, *exc):
        done = self.raises.__exit__(*exc)
        self.info = self.error.value.info
        assert self.info.code == self.code, self.info
        return done


def put(box, path, data, mode="644"):
    box.do(f"cat >{quote(path)}; chmod {mode} {quote(path)}", data if isinstance(data, bytes) else data.encode())


def fake(box, name, script):
    """A program that comes first in PATH."""
    box.do(f"mkdir -p /usr/local/sbin; cat >/usr/local/sbin/{name}; chmod +x /usr/local/sbin/{name}", script.encode())


async def test_list(box):
    for name in ODD:
        box.do(f"cd '{D}'; echo x >./{quote(name)}")
    box.do(f"""cd '{D}'; mkdir folder .serverferry-trash; chown 1234:4321 folder; chmod 2750 folder
ln -s folder tofolder; ln -s "$(printf 'no//where\\n')" "$(printf 'new\\nline')"; mkfifo pipe; ln -s loop loop
ln -s /etc/passwd tofile; touch "$(printf 'bad\\377\\nname')"; touch -d '2020-01-02 03:04:05' folder; ln -s '{D}' /data/link""")
    box.conn.projects["p"] = PROJECT.model_copy(update={
        "working_dir": f"{D}/folder", "env_path": f"{D}/folder/.env", "config_files": []})
    found = await file_service.list_folder(box.conn, "/data/link")
    assert (found.path, found.read_only, found.owner, found.truncated) == (D, None, "root", False)
    assert found.free_bytes > 0
    by_name = {entry.name: entry for entry in found.entries}
    assert set(ODD) <= by_name.keys()
    assert ".serverferry-trash" not in by_name
    assert len(found.entries) == len(ODD) + 7
    assert [entry.name for entry in found.entries[:2]] == ["folder", "tofolder"]
    folder = by_name["folder"]
    assert (folder.kind, folder.permissions, folder.mode, folder.owner, folder.group, folder.size, folder.project) == (
        "folder", "drwxr-s---", "2750", "1234", "4321", None, "acme")
    assert folder.modified_at.isoformat() == "2020-01-02T03:04:05+00:00"
    link = by_name["tofile"]
    assert (link.kind, link.target, link.target_kind) == ("link", "/etc/passwd", "file")
    assert (by_name["loop"].target_kind, by_name["pipe"].kind, by_name["-rf"].size) == ("missing", "other", 2)
    assert (by_name["new�line"].usable, by_name["new�line"].target) == (False, "no//where")
    assert not by_name["bad��name"].usable
    assert all(by_name[name].usable and by_name[name].path == f"{D}/{name}" for name in ODD)
    found.model_dump_json()
    root = {entry.name: entry for entry in (await file_service.list_folder(box.conn, "/")).entries}
    assert (bool(root["etc"].locked), root["etc"].path, root["data"].locked) == (True, "/etc", None)
    assert (await file_service.list_folder(box.conn, "/proc")).read_only
    box.do("mkdir /data/none")
    assert (await file_service.list_folder(box.conn, "/data/none")).entries == []


async def test_list_problems(box, monkeypatch):
    with refused("not_found"):
        await file_service.list_folder(box.conn, "/data/none")
    with refused("invalid_request"):
        await file_service.list_folder(box.conn, "/etc/passwd")
    monkeypatch.setattr(file_service, "MAX_ENTRIES", 3)
    box.do("cd /data; touch 1 2 3 4")
    found = await file_service.list_folder(box.conn, "/data")
    assert (len(found.entries), found.truncated) == (3, True)
    box.do("mkdir /data/.serverferry-trash")
    with refused("file_refused"):
        await file_service.list_folder(box.conn, "/data/.serverferry-trash")


async def test_search(box, monkeypatch):
    box.do(f"cd '{D}'; mkdir -p a/b .serverferry-trash; touch 'a/My*File' a/b/MYFILE.txt a/myXfile .serverferry-trash/myfile a/É; "
           "ln -s b a/myfile-link; touch \"$(printf 'a/myfile\\nx')\"")
    found = await file_service.search(box.conn, D, "myfile")
    assert {entry.name for entry in found.matches} == {"MYFILE.txt", "myfile-link", "myfile�x"}
    assert not found.truncated
    link = next(entry for entry in found.matches if entry.kind == "link")
    assert (link.path, link.target, link.target_kind) == (f"{D}/a/myfile-link", "b", "folder")
    assert [entry.name for entry in (await file_service.search(box.conn, D, "y*f")).matches] == ["My*File"]
    assert [entry.name for entry in (await file_service.search(box.conn, D, "é")).matches] == ["É"]
    assert (await file_service.search(box.conn, D, "'; touch /data/bad; '")).matches == []
    box.do("[ ! -e /data/bad ]")
    monkeypatch.setattr(file_service, "MAX_MATCHES", 2)
    found = await file_service.search(box.conn, D, "myfile")
    assert (len(found.matches), found.truncated) == (2, True)


async def test_search_that_takes_too_long(box, monkeypatch):
    monkeypatch.setattr(file_service, "SEARCH_SECONDS", 1)
    fake(box, "find", "#!/bin/sh\nprintf './passwd\\0'; exec sleep 9\n")
    try:
        found = await file_service.search(box.conn, "/etc", "passwd")
    finally:
        box.do("rm /usr/local/sbin/find")
    assert ([entry.name for entry in found.matches], found.truncated) == (["passwd"], True)


async def test_read(box):
    put(box, f"{D}/a.conf", "one\r\ntwo\r\n")
    box.do(f"ln -s '{D}/a.conf' /data/l; mkfifo /data/pipe")
    found = await file_service.read(box.conn, "/data/l")
    assert (found.entry.path, found.text, found.eol, found.editable) == (f"{D}/a.conf", "one\ntwo\n", "crlf", True)
    found = await file_service.read(box.conn, "/proc/version")
    assert "Linux" in found.text
    assert "read here" in found.reason
    assert "mount point" in (await file_service.read(box.conn, "/etc/hosts")).reason
    put(box, "/data/big", b"".join(b"line %d\n" % i for i in range(200000)))
    for part, edge in (("start", "line 0\n"), ("end", "line 199999\n")):
        found = await file_service.read(box.conn, "/data/big", part)
        assert (found.part, found.sha256, found.editable) == (part, None, False)
        assert edge in found.text
    put(box, "/data/bin", b"\x7fELF\0\0\xff")
    found = await file_service.read(box.conn, "/data/bin")
    assert (found.text, found.editable, found.sha256) == (None, False, sha(b"\x7fELF\0\0\xff"))
    for path, code in (("/data", "invalid_request"), ("/data/pipe", "file_refused"), ("/data/x", "not_found"),
                       ("/none/x", "not_found")):
        with refused(code):
            await file_service.read(box.conn, path)


async def save(box, path, text, old=None, **more):
    return await file_service.save(box.conn, SaveFileRequest(
        path=path, text=text, expected_sha256=None if old is None else sha(old), **more))


async def test_save_keeps_everything_but_the_text(box, monkeypatch):
    path = f"{D}/it's.conf"
    p = quote(path)
    box.do(f"cat >{p}; chown 1234:4321 {p}; chmod 4640 {p}; ln -s {p} /data/l", b"old\n")
    done = await save(box, "/data/l", f"new {SECRET}\nline\n", "old\n", eol="crlf")
    assert (done.backup, done.check.tool, done.next_step, done.content.eol) == (True, None, None, "crlf")
    new = f"new {SECRET}\r\nline\r\n"
    assert done.content.sha256 == sha(new)
    assert box.do(f"cat {p}; stat -c '%u:%g %a' {p}; [ -L /data/l ]") == f"{new}1234:4321 4640\n"
    assert box.do(f"ls -A '{D}'") == "it's.conf\n"
    assert box.do("stat -c '%u %a' /var/lib/serverferry /var/lib/serverferry/versions") == "0 700\n0 700\n"
    assert box.rows == [("file.save", path, "ok", {"size": len(new)})]
    assert [event.model_dump() for event in box.events] == [
        {"type": "files.changed", "connection_id": "c1", "folders": [D]}]
    [version] = await file_service.versions(box.conn, "/data/l")
    assert version.size == 4
    old = await file_service.read(box.conn, path, version=version.id)
    assert (old.text, old.editable, old.version) == ("old\n", False, version.id)
    # Changed by someone else
    box.do(f"echo other >{p}")
    with refused("file_changed"):
        await save(box, path, "x", new)
    assert box.do(f"cat {p}") == "other\n"
    monkeypatch.setattr(settings, "backups_to_keep", 1)
    await save(box, path, "x", "other\n")
    [version] = await file_service.versions(box.conn, path)
    assert (await file_service.read(box.conn, path, version=version.id)).text == "other\n"
    assert (await save(box, path, "x", "x")).backup is False
    with refused("not_found"):
        await file_service.read(box.conn, path, version="20200101_000000")


async def test_changed_at_the_last_moment(box, monkeypatch):
    put(box, "/data/a", "old")
    look = file_service.look

    async def meanwhile(*args, **more):
        found = await look(*args, **more)
        put(box, "/data/a", "theirs")
        return found
    monkeypatch.setattr(file_service, "look", meanwhile)
    with refused("file_changed"):
        await save(box, "/data/a", "mine", "old")
    assert box.do("cat /data/a; ls -A /data") == "theirsa\nmy files\n"
    assert box.rows == [("file.save", "/data/a", "failed", {"size": 4})]


async def test_new_files_and_folders(box):
    box.do(f"chown 1234:4321 '{D}'")
    done = await save(box, f"{D}/-new 😀", "é\n")
    assert (done.content.entry.owner, done.content.entry.mode, done.backup) == ("1234", "0644", False)
    assert (await save(box, f"{D}/.env.local", "A=1\n")).content.entry.mode == "0600"
    with refused("file_exists"):
        await save(box, f"{D}/-new 😀", "x")
    with refused("not_found"):
        await save(box, "/none/x", "x")
    with refused("file_refused"):
        await save(box, "/proc/sys/x", "x")
    with refused("file_changed"):  # deleted meanwhile
        await save(box, f"{D}/gone", "x", "old")
    entry = await file_service.new_folder(box.conn, f"{D}/sub")
    assert (entry.kind, entry.owner, entry.mode) == ("folder", "1234", "0755")
    with refused("file_exists"):
        await file_service.new_folder(box.conn, f"{D}/sub")
    with refused("file_refused"):
        await file_service.new_folder(box.conn, "/data/.serverferry-trash")
    assert [row[0] for row in box.rows] == ["file.create", "file.create", "file.folder"]
    with refused("file_refused"):
        await save(box, "/data/big", "é" * (FILE_TEXT_LIMIT - 1))


async def test_no_space(box):
    fake(box, "mktemp", "#!/bin/sh\necho 'mktemp: No space left on device' >&2; exit 1\n")
    put(box, "/data/a", "old\n")
    try:
        with refused("command_failed") as error:
            await save(box, "/data/a", SECRET, "old\n")
    finally:
        box.do("rm /usr/local/sbin/mktemp")
    assert "disk is full" in error.info.message
    assert SECRET not in error.info.model_dump_json()
    assert box.do("cat /data/a") == "old\n"


async def test_rename_and_permissions(box):
    put(box, f"{D}/a", "1")
    put(box, f"{D}/b", "2")
    with refused("file_exists"):
        await file_service.rename(box.conn, f"{D}/a", "b")
    entry = await file_service.rename(box.conn, f"{D}/a", "-c 'x'")
    assert (entry.path, box.do(f"cat '{D}'/-c*; cat '{D}/b'")) == (f"{D}/-c 'x'", "12")
    assert box.rows[-1] == ("file.rename", f"{D}/a", "ok", {"to": f"{D}/-c 'x'"})
    for path in ("/etc/passwd", "/etc", "/etc/hosts", "/proc/version"):
        with refused("file_refused"):
            await file_service.rename(box.conn, path, "x")
    box.do(f"ln -s b '{D}/l'")
    assert (await file_service.rename(box.conn, f"{D}/l", "l2")).kind == "link"

    async def permissions(path, **more):
        return await file_service.set_permissions(box.conn, FilePermissionsRequest(
            path=path, **{"mode": "2750", "owner": "1234", "group": "daemon"} | more))
    entry = await permissions(f"{D}/b")
    assert (entry.mode, entry.owner, entry.group) == ("2750", "1234", "daemon")
    with refused("command_failed") as error:
        await permissions(f"{D}/b", owner="nobody-here")
    assert "no user" in error.info.message
    for path in (f"{D}/l2", "/etc/passwd"):
        with refused("file_refused"):
            await permissions(path)
    owners = await file_service.owners(box.conn)
    assert "root" in owners.users
    assert "daemon" in owners.groups


# --- several at once ----------------------------------------------------------------------


async def transfer(box, action, paths, folder):
    return await file_moves.transfer(box.conn, TransferFilesRequest(action=action, paths=paths, folder=folder))


async def test_copy_and_move(box):
    box.do(f"""cd '{D}'; mkdir -p 'from/-deep' to; echo 1 >from/-deep/x; ln -s x from/-deep/l; chown -R 1234:4321 from
chmod 600 from/-deep/x; echo 2 >'a b'; echo 3 >to/taken; echo 4 >taken""")
    [folder, file] = await transfer(box, "copy", [f"{D}/from", f"{D}/a b"], f"{D}/to")
    assert folder.ok, folder
    assert (folder.entry.path, file.entry.path) == (f"{D}/to/from", f"{D}/to/a b")
    assert box.do(f"cd '{D}/to/from/-deep'; cat ./x; readlink ./l; stat -c '%u:%g %a' ./x") == "1\nx\n1234:4321 600\n"
    [again] = await transfer(box, "copy", [f"{D}/a b"], D)
    [third] = await transfer(box, "copy", [f"{D}/a b"], D)
    assert (again.entry.name, third.entry.name) == ("a b copy", "a b copy 2")
    results = await transfer(box, "copy", [f"{D}/taken", f"{D}/from", f"{D}/none", f"{D}/a b"], f"{D}/from/-deep")
    assert [(item.ok, item.path) for item in results] == [
        (True, f"{D}/taken"), (False, f"{D}/from"), (False, f"{D}/none"), (True, f"{D}/a b")]
    assert "into itself" in results[1].message
    results = await transfer(box, "move", [f"{D}/taken", f"{D}/from", "/etc/passwd", f"{D}/to"], f"{D}/to")
    assert [item.ok for item in results] == [False, False, False, False]
    assert "already something" in results[0].message
    box.do(f"rm -r '{D}/to/from'")
    [moved] = await transfer(box, "move", [f"{D}/from"], f"{D}/to")
    assert moved.ok, moved
    assert box.do(f"cd '{D}'; [ ! -e from ]; ls to; cat to/taken") == "a b\nfrom\ntaken\n3\n"
    assert box.rows[-1] == ("file.move", f"{D}/from", "ok", {"to": f"{D}/to/from"})
    assert box.events[-1].folders == [D, f"{D}/to"]
    assert not box.do("find /data -name '.serverferry-*'")
    with refused("file_refused"):
        await transfer(box, "copy", [f"{D}/taken"], "/proc")
    with refused("not_found"):
        await transfer(box, "copy", [f"{D}/taken"], "/none")
    assert not (await transfer(box, "copy", ["/proc"], D))[0].ok


async def test_a_copy_in_the_same_folder_keeps_the_ending(box):
    names = {"b.txt": "b copy.txt", "x.tar.gz": "x copy.tar.gz", ".env": ".env copy", ".env.local": ".env.local copy",
             "plain": "plain copy", "v1.2": "v1.2 copy", "-a b.c.conf": "-a b.c copy.conf"}
    box.do(f"cd '{D}'; mkdir v1.2; for f in b.txt x.tar.gz .env .env.local plain '-a b.c.conf'; do echo \"$f\" >./\"$f\"; done")
    results = await transfer(box, "copy", [f"{D}/{name}" for name in names], D)
    assert [(item.ok, item.entry.name) for item in results] == [(True, name) for name in names.values()]
    assert box.do(f"cat '{D}/-a b.c copy.conf'") == "-a b.c.conf\n"
    for number in (2, 3):
        [again] = await transfer(box, "copy", [f"{D}/b.txt"], D)
        assert (again.entry.name, again.entry.path) == (f"b copy {number}.txt", f"{D}/b copy {number}.txt")
    assert box.rows[-1] == ("file.copy", f"{D}/b.txt", "ok", {"to": f"{D}/b copy 3.txt"})


async def test_no_answer_is_audited_as_unknown(box, monkeypatch):
    put(box, f"{D}/a", "1")
    run = box.shell.run

    async def silent(script, **more):
        if "stage" in script or "trash()" in script:
            raise AppError("command_timeout", "The server did not finish.")
        return await run(script, **more)
    monkeypatch.setattr(box.shell, "run", silent)
    with refused("command_timeout"):
        await save(box, f"{D}/a", SECRET, "1")
    with refused("command_timeout"):
        await file_moves.delete(box.conn, [f"{D}/a"])
    assert [row[:3] for row in box.rows] == [("file.save", f"{D}/a", "unknown"), ("file.delete", f"{D}/a", "unknown")]


def test_move_to_another_disk(box):
    """/dev/shm is one here, but the app does not write there. So the script itself."""
    move = file_moves.MOVE + "(hold 5 /data/from; A=$P; hold 6 /dev/shm/to; move $A $P); echo $?"
    box.do("rm -rf /dev/shm/*; mkdir -p /data/from/sub; echo 1 >/data/from/sub/x; ln -s nowhere /data/from/l; "
           "chown 1234 /data/from/sub/x")
    assert box.shell.run_now(move).stdout == "0\n"
    assert box.do("cd /dev/shm; ls -A; cat to/sub/x; readlink to/l; stat -c %u to/sub/x; ls /data") == (
        "to\n1\nnowhere\n1234\nmy files\n")
    # The copy is not the same: nothing is lost and nothing stays behind
    box.do("rm -rf /dev/shm/*; mkdir /data/from; echo 1 >/data/from/x")
    old = 'cp -a "$1" "$H/item" || exit 12'
    assert old in move
    assert box.shell.run_now(move.replace(old, f'{old}; echo 2 >"$H/item/x"')).stdout == "19\n"
    assert box.do("cat /data/from/x; ls -A /dev/shm") == "1\n"
    assert box.shell.run_now(move.replace('free=$(free_kb "$2")', "free=1")).stdout == "28\n"
    assert box.do("cat /data/from/x; ls -A /dev/shm") == "1\n"


def test_a_rename_that_turns_into_a_copy_and_fails(box):
    """What mv does on its own when the kernel cannot rename: it copies, and can run out of space."""
    box.do("mkdir /data/from; echo 1 >/data/from/x; echo 2 >/data/from/y")
    fake(box, "mv", """#!/bin/sh
[ "$1" != --help ] || { echo -T; exit; }
mkdir "$4"; cp "$3/x" "$4/x"; [ ! -e /data/gone ] || rm "$3/x"; exit 1
""")
    try:
        script = file_moves.MOVE + "(hold 5 /data/from; A=$P; hold 6 /data/to; move $A $P); echo $?"
        assert box.shell.run_now(script).stdout == "20\n"  # it could also be somebody else's, so it stays
        assert box.do("cd /data; ls; cat from/x from/y; rm -r to") == "from\nmy files\nto\n1\n2\n"
        box.do("touch /data/gone")  # it had begun to delete the original: keep both
        assert box.shell.run_now(script).stdout == "18\n"
        assert box.do("cd /data; cat to/x from/y") == "1\n2\n"
    finally:
        box.do("rm /usr/local/sbin/mv")


async def test_trash(box):
    file_path = f"{D}/-a \"b\" 😀"
    box.do(f"cd '{D}'; mkdir -p folder/sub; echo 1 >folder/sub/x; ln -s folder link")
    put(box, file_path, "x")
    names = [file_path, f"{D}/folder", f"{D}/link", "/etc/passwd", f"{D}/none"]
    results = await file_moves.delete(box.conn, names)
    assert [item.ok for item in results] == [True, True, True, False, False], results
    assert box.do(f"ls -A '{D}'; stat -c '%u %a' /var/lib/serverferry/trash") == "0 700\n"
    items = {item.id: item for item in await file_moves.list_trash(box.conn)}
    assert [items[item.trash_id].path for item in results[:3]] == names[:3]
    file, folder, link = (items[item.trash_id] for item in results[:3])
    assert (file.kind, file.size, file.deleted_by, link.kind, folder.kind) == ("file", 1, "Asha", "link", "folder")
    assert folder.size > 0
    # Something else is there now
    put(box, file_path, "new")
    ids = [item.trash_id for item in results[:3]]
    asked = ["00000000-20200101_000000-abcdef", ids[2], ids[0], ids[1], ids[2]]
    back = await file_moves.restore(box.conn, asked)
    assert [(item.path, item.ok) for item in back] == list(zip(asked, [False, True, False, True, True], strict=True))
    assert box.do(f"cat '{D}/folder/sub/x'; readlink '{D}/link'") == "1\nfolder\n"
    assert [item.id for item in await file_moves.list_trash(box.conn)] == ids[:1]
    # Its folder is gone
    box.do(f"rm -r '{D}'")
    assert "does not exist" in (await file_moves.restore(box.conn, ids[:1]))[0].message
    [purged] = await file_moves.empty(box.conn, ids[:1])
    assert (purged.ok, purged.path) == (True, ids[0])
    assert box.rows[-1][1] == file_path
    assert box.do("ls -A /var/lib/serverferry/trash") == ""
    assert [(row[0], row[2]) for row in box.rows] == (
        [("file.delete", "ok")] * 3 + [("file.restore", "ok")] * 2 + [("file.purge", "ok")])


async def test_trash_of_someone_else_is_refused(box):
    put(box, f"{D}/a", "1")
    box.do("mkdir -p /var/lib/serverferry /data/evil; chown 1000 /data/evil; ln -s /data/evil /var/lib/serverferry/trash")
    [result] = await file_moves.delete(box.conn, [f"{D}/a"])
    assert not result.ok
    assert "safe trash" in result.message
    assert box.do(f"cat '{D}/a'; ls -A /data/evil") == "1"
    box.do("rm /var/lib/serverferry/trash; mkdir /var/lib/serverferry/trash; chown 1000 /var/lib/serverferry/trash")
    assert not (await file_moves.delete(box.conn, [f"{D}/a"]))[0].ok


# --- a user of the server who wants more than they may ------------------------------------

OWNED = "/data/theirs"  # a folder where a normal user may do everything, also between two of our commands
PROGRAMS = ("cp", "mv", "chown", "chmod", "cat", "mkdir")
# Right before the first call of one program, the file becomes a link to one of root, or our private folder one of theirs
# with such links in it
SWAP = f"""#!/bin/sh
PATH=/usr/bin:/bin
swap() {{
  for f do
    if [ -e "$f" ] && [ ! -L "$f" ]; then
      mv "$f" "/data/taken-${{f##*/}}"; echo x >>/data/swapped
      if [ "$what" = box ]; then
        mkdir "$f"; chmod 755 "$f"; ln -s /data/roots/file "$f/item"; ln -s /data/roots/file "$f/old"
      else ln -s /data/roots/file "$f"; fi
    fi
  done
}}
if [ "$1" != --help ] && [ -e /data/on ] && read -r program what </data/on && [ "$program" = NAME ]; then
  rm /data/on
  if [ "$what" = box ]; then swap {OWNED}/.serverferry-??????; else swap {OWNED}/a {OWNED}/new {OWNED}/sub; fi
fi
exec NAME "$@"
"""


ACTIONS = {
    "save": lambda box: save(box, f"{OWNED}/a", "mine", "old"),
    "create": lambda box: save(box, f"{OWNED}/new", "mine"),
    "upload": lambda box: file_transfers.upload(box.conn, request(b"mine"), f"{OWNED}/a", True),
    "new folder": lambda box: file_service.new_folder(box.conn, f"{OWNED}/sub"),
    "rename": lambda box: file_service.rename(box.conn, f"{OWNED}/a", "new"),
    "permissions": lambda box: file_service.set_permissions(box.conn, FilePermissionsRequest(
        path=f"{OWNED}/a", mode="0666", owner="1234", group="daemon")),
    "copy": lambda box: file_moves.transfer(box.conn, TransferFilesRequest(action="copy", paths=[f"{D}/a"], folder=OWNED)),
    "move": lambda box: file_moves.transfer(box.conn, TransferFilesRequest(action="move", paths=[f"{D}/a"], folder=OWNED)),
    "delete": lambda box: file_moves.delete(box.conn, [f"{OWNED}/a"]),
}


@pytest.mark.parametrize("action", ACTIONS)
async def test_links_that_appear_meanwhile(box, monkeypatch, action):
    """Whatever comes of it, nothing outside their folder may change."""
    for name in PROGRAMS:
        fake(box, name, SWAP.replace("NAME", name))
    look, state = file_service.look, "cd /data/roots; find . -exec stat -c '%n %u:%g %a %s' {} +; cat file"
    try:
        for when in [f"{program} {what}" for program in PROGRAMS for what in ("box", "file")]:
            box.do(f"rm -rf /data/roots /data/taken* {OWNED} /data/on '{D}'/*; mkdir {OWNED} /data/roots; "
                   f"echo secret >/data/roots/file; chmod 600 /data/roots/file; chown 1234 {OWNED}; echo 1 >'{D}/a'")
            if action not in ("copy", "move", "create", "new folder"):
                box.do(f"printf old >{OWNED}/a; chown 1234 {OWNED}/a")
            before = box.do(state)

            async def then(*args, now=when, **more):  # they begin when we have looked
                found = await look(*args, **more)
                box.do("cat >/data/on", f"{now}\n".encode())
                return found
            for module in (file_service, file_moves):
                monkeypatch.setattr(module, "look", then)
            with suppress(AppError):
                await ACTIONS[action](box)
            assert box.do(state) == before, when
        if action != "permissions":  # that one has no command between the last check and the change
            assert box.do("cat /data/swapped")
    finally:
        box.do("cd /usr/local/sbin; rm -f " + " ".join(PROGRAMS))


@pytest.mark.parametrize("action", ACTIONS)
async def test_a_folder_that_becomes_a_link_meanwhile(box, monkeypatch, action):
    box.do(f"mkdir -p {OWNED} /data/roots; echo old >/data/roots/a; echo 1 >'{D}/a'")
    if action not in ("copy", "move", "create"):
        put(box, f"{OWNED}/a", "old")
        put(box, "/data/roots/a", "old")
    if action in ("copy", "move"):
        box.do("rm /data/roots/a")
    look = file_service.look

    async def then(*args, **more):
        found = await look(*args, **more)
        box.do(f"[ -L {OWNED} ] || {{ mv {OWNED} /data/taken; ln -s /data/roots {OWNED}; }}")
        return found
    for module in (file_service, file_moves):
        monkeypatch.setattr(module, "look", then)
    state = "cd /data/roots; find . -exec stat -c '%n %u:%g %a %s' {} +"
    before = box.do(state)
    try:
        [result] = await ACTIONS[action](box)
        assert not result.ok
        message = result.message
    except AppError as error:
        message = error.info.message
    assert "replaced its folder at this moment" in message
    assert box.do(state) == before


async def test_an_upload_without_an_answer(box, monkeypatch):
    async def silent(*args, **more):
        raise AppError("not_connected", "The connection was lost.")
    monkeypatch.setattr(box.shell, "feed", silent)
    with refused("not_connected"):
        await file_transfers.upload(box.conn, request(b"x"), f"{D}/up", False)
    assert box.rows == [("file.upload", f"{D}/up", "unknown", {"size": 0})]


def test_authselect_is_needed_to_log_in():
    assert file_rules.locked("/etc/authselect/system-auth", SERVER)


# --- uploads and downloads ----------------------------------------------------------------


def request(*chunks, cut=False):
    messages = [{"type": "http.request", "body": chunk, "more_body": True} for chunk in chunks]
    messages.append({"type": "http.disconnect"} if cut else {"type": "http.request", "body": b"", "more_body": False})

    async def receive():
        return messages.pop(0)
    return Request({"type": "http", "method": "POST", "headers": []}, receive)


async def test_upload(box):
    data, path = bytes(range(256)) * 500, f"{D}/up 😀"
    box.do(f"chown 1234:4321 '{D}'")
    entry = await file_transfers.upload(box.conn, request(data[:7], data[7:]), path, False)
    assert (entry.path, entry.name, entry.locked) == (path, "up 😀", None)
    assert (entry.size, entry.owner, entry.mode) == (len(data), "1234", "0644")
    assert box.do(f"sha256sum <'{path}'")[:64] == sha(data)
    with refused("file_exists"):
        await file_transfers.upload(box.conn, request(b"x"), path, False)
    box.do(f"chmod 600 '{path}'")
    entry = await file_transfers.upload(box.conn, request(), path, True)
    assert (entry.size, entry.mode) == (0, "0600")
    assert (await file_service.versions(box.conn, path))[0].size == len(data)
    assert box.rows[0] == ("file.upload", path, "ok", {"size": len(data)})
    for other in ("/etc/sudoers.d/x", "/proc/x", "/etc/passwd", D):
        with refused("not_found" if "sudoers" in other else "file_refused"):  # there is no sudo in these containers
            await file_transfers.upload(box.conn, request(b"x"), other, True)


async def test_an_upload_that_does_not_arrive(box, monkeypatch):
    with refused("invalid_request"):
        await file_transfers.upload(box.conn, request(b"half", cut=True), f"{D}/up", False)

    async def cut_off(script, chunks, *, timeout=300):
        return await box.shell.run(script, input=b"".join([chunk async for chunk in chunks])[:-3])
    monkeypatch.setattr(box.shell, "feed", cut_off)
    for size in (0, 30, 5000):
        with refused("command_failed"):
            await file_transfers.upload(box.conn, request(b"x" * size), f"{D}/up", False)
    assert box.do(f"ls -A '{D}'") == ""
    assert {row[2] for row in box.rows} == {"failed"}
    monkeypatch.setattr(file_transfers, "MAX_UPLOAD", 10)
    with refused("file_refused"):
        await file_transfers.upload(box.conn, request(b"x" * 6, b"y" * 6), f"{D}/up", False)


async def fetch(response):
    sent = []

    async def send(message):
        sent.append(message)

    async def receive():
        await asyncio.sleep(60)
    await response({"type": "http"}, receive, send)
    headers = {key.decode(): value.decode() for key, value in sent[0]["headers"]}
    return headers, b"".join(item.get("body", b"") for item in sent[1:]), sent[-1].get("more_body") is False


async def test_download(box):
    data, path = bytes(range(256)) * 40, f"{D}/é.bin"
    put(box, path, data)
    headers, got, complete = await fetch(await file_transfers.download(box.conn, path))
    assert (got, complete, headers["content-length"]) == (data, True, str(len(data)))
    assert (headers["cache-control"], headers["x-content-type-options"]) == ("no-store", "nosniff")
    put(box, "/data/empty", b"")
    assert (await fetch(await file_transfers.download(box.conn, "/data/empty")))[1:] == (b"", True)
    # Shorter than announced
    response = await file_transfers.download(box.conn, path)
    put(box, path, b"short")
    assert (await fetch(response))[2] is False
    # Longer: exactly as many bytes as announced
    response = await file_transfers.download(box.conn, path)
    put(box, path, b"shorter no more")
    assert (await fetch(response))[1:] == (b"short", True)
    response = await file_transfers.download(box.conn, path)
    box.do(f"rm '{path}'")
    assert (await fetch(response))[1:] == (b"", False)
    assert [row[2] for row in box.rows] == ["ok", "ok", "failed", "ok", "failed"]
    headers, got, complete = await fetch(await file_transfers.download(box.conn, "/proc/version"))
    assert (b"Linux" in got, complete, "content-length" in headers) == (True, True, False)


async def test_download_a_folder(box):
    box.do(f"mkdir -p '{D}/-x y'; echo 1 >'{D}/-x y/f'; echo 2 >'{D}/-x y/--g'")
    headers, got, complete = await fetch(await file_transfers.download(box.conn, f"{D}/-x y"))
    assert complete
    assert "-x y.tar.gz" in headers["content-disposition"]
    assert box.do("mkdir /data/out; cd /data/out; tar -xzf -; cat './-x y/f' './-x y/--g'", got) == "1\n2\n"
    response = await file_transfers.download(box.conn, f"{D}/-x y")
    box.do(f"rm -r '{D}/-x y'")
    assert (await fetch(response))[2] is False
    with refused("file_refused"):
        await file_transfers.download(box.conn, "/")


# --- projects and checks ------------------------------------------------------------------


@pytest.fixture
def project(box):
    """A project folder reached through a link, and a docker that complains about the word WRONG."""
    box.do("mkdir -p /srv/real; ln -s real '/srv/my acme'; echo 'services: {}' >/srv/real/compose.yml; "
           "echo A=1 >/srv/real/.env; chmod 600 /srv/real/.env")
    fake(box, "docker", """#!/bin/sh
echo "$*" >/data/calls
last=; for word; do
  case $last in -f|--env-file) if grep -q WRONG "$word"; then echo "parsing $word: line 1" >&2; exit 1; fi ;; esac
  last=$word
done
""")
    box.conn.projects["p1"] = PROJECT
    box.conn.capabilities = Capabilities(compose_version="2")
    yield box
    box.do("rm /usr/local/sbin/docker")


async def test_a_projects_files(project):
    box = project
    found = await file_service.read(box.conn, "/srv/my acme/.env")
    assert (found.project, found.check, found.entry.path) == ("p1", "compose", "/srv/real/.env")
    done = await save(box, "/srv/real/.env", "A=2\n", "A=1\n")
    assert (done.backup, done.check.ok, done.next_step) == (True, True, "The containers use it after the next deploy.")
    call = box.do("cat /data/calls")
    assert call.startswith("compose -p acme --project-directory /srv/my acme --env-file /tmp/")
    assert call.endswith("/new -f /srv/my acme/compose.yml config -q\n")
    names = box.do("ls -A /srv/real").split()
    assert len(names) == 3
    assert names[1].startswith(".env.bak.")
    assert [version.size for version in await file_service.versions(box.conn, "/srv/real/.env")] == [4]
    assert {event.type for event in box.events} == {"files.changed", "services.changed"}
    with refused("file_check_failed") as error:
        await save(box, "/srv/real/compose.yml", "WRONG\n", "services: {}\n")
    assert error.info.detail == "parsing /srv/real/compose.yml: line 1"
    done = await save(box, "/srv/real/compose.yml", "WRONG\n", "services: {}\n", ignore_check=True)
    assert not done.check.ok
    assert box.rows[-1][3] == {"size": 6, "ignored_check": "compose"}
    put(box, "/srv/real/compose.yml", "services: {}\n")
    put(box, "/srv/real/app.ini", "x")
    assert "after a restart" in (await save(box, "/srv/real/app.ini", "y", "x")).next_step
    # Somebody deploys
    async with file_service.server_lock(box.conn, "deploying"):
        with refused("deploy_locked"):
            await save(box, "/srv/real/.env", "A=3\n", "A=2\n")
        results = await file_moves.delete(box.conn, ["/srv/real/.env", "/srv/real/app.ini"])
        assert [item.ok for item in results] == [False, True]
    assert box.do("cat /srv/real/.env") == "A=2\n"


async def test_files_named_like_a_compose_file(project):
    box = project
    box.do("mkdir /srv/new")
    with refused("file_check_failed"):
        await save(box, "/srv/new/compose.yaml", "WRONG")
    await save(box, "/srv/new/compose.yaml", "services: {}")
    assert (await save(box, "/srv/new/compose.override.yaml", "services: {}")).check.tool == "compose"
    assert "-f /srv/new/compose.yaml -f /tmp/" in box.do("cat /data/calls")
    done = await file_service.check(box.conn, CheckFileRequest(path="/srv/compose.override.yaml", text="x"))
    assert (done.tool, done.ok) == (None, True)


async def test_json(box):
    result = await file_service.check(box.conn, CheckFileRequest(path=f"{D}/a.json", text=f'{{"{SECRET}": 1,}}'))
    assert (result.tool, result.ok, result.output.startswith("Line 1, column")) == ("json", False, True)
    assert SECRET not in result.output
    assert (await file_service.check(box.conn, CheckFileRequest(path=f"{D}/a.json", text=json.dumps([1])))).ok
    assert not file_checks.check_json(b"[" * 200000).ok
    for path in ("/none/at/all", "/data/new.txt", "/proc/x"):
        done = await file_service.check(box.conn, CheckFileRequest(path=path, text="x"))
        assert (done.tool, done.ok) == (None, True)
