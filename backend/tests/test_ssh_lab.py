"""Against the real lab: docker compose -f lab/docker-compose.yml up -d"""

import asyncio
import hashlib
import importlib.util
import time
from asyncio.subprocess import PIPE, STDOUT
from shlex import quote

import pytest
from conftest import ROOT, eventually

from app.config import settings
from app.errors import AppError
from app.schemas import (
    ChallengeAnswer,
    ConnectionState,
    ConnectRequest,
    ErrorCode,
    HostKeyAnswer,
    TerminalRequest,
)
from app.ssh.root_runner import Sudo
from app.ssh.session_manager import sessions

pytestmark = [pytest.mark.lab, pytest.mark.usefixtures("lab", "database", "fresh_state")]

S = ConnectionState
PASSWORD_ONLY, CODE_FIRST, CODE_LAST = 2201, 2202, 2203
LAB_PASSWORD = "deploy-lab-pass"

_spec = importlib.util.spec_from_file_location("lab_otp", ROOT / "lab" / "otp.py")
otp = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(otp)


async def connect(port, *, password=LAB_PASSWORD, session="lab", code=None):
    conn = await sessions.connect(
        session, ConnectRequest(host="127.0.0.1", port=port, username="deploy", password=password, nickname="Lab"))
    prompts = []

    async def settle():
        await eventually(lambda: conn.state in (S.ready, S.failed, S.closed) or conn.prompt, 60)

    await settle()
    if conn.state is S.awaiting_host_key:
        conn.answer_host_key(HostKeyAnswer(prompt_id=conn.prompt.id, accept=True))
        await settle()
    while conn.state is S.awaiting_challenge:
        prompts.append([f.prompt for f in conn.prompt.fields])
        answers = [code or otp.totp(otp.lab_secret())]
        conn.answer_challenge(ChallengeAnswer(prompt_id=conn.prompt.id, answers=answers))
        await settle()
    return conn, prompts


async def leftovers(conn, needle):
    # The bracket keeps the pattern from matching the shell that runs it.
    result = await conn.runner.run(f"ps -eo pid,user,args | grep '[{needle[0]}]{needle[1:]}' || true")
    return [line for line in result.stdout.splitlines() if "ps -eo" not in line]


@pytest.mark.parametrize(("port", "asked"), [(PASSWORD_ONLY, 0), (CODE_FIRST, 1), (CODE_LAST, 1)])
async def test_login_root_and_commands(port, asked):
    conn, prompts = await connect(port)
    assert conn.state is S.ready, conn.error
    assert len(prompts) == asked, prompts
    assert conn.runner.sudo is Sudo.password
    caps = conn.capabilities
    assert caps.docker_version
    assert caps.compose_version
    assert caps.arch in ("amd64", "arm64")
    assert bool(caps.crane) == (port != CODE_LAST)
    run = conn.runner.run

    result = await run("id -u; pwd; echo \"$HOME\"; echo 'quoted \"$HOME\"' >&2; exit 7")
    assert result.exit_code == 7
    assert result.stdout.splitlines()[0::2] == ["0", "/root"]
    assert result.stderr == 'quoted "$HOME"\n'

    data = bytes(range(256)) * 8000  # 2 MB, every byte value, including the marker's newline rules
    result = await run("sha256sum; wc -c </dev/null", input=data)

    assert result.stdout.split()[0] == hashlib.sha256(data).hexdigest()
    result = await run("cat", input=data)
    assert result.stdout.encode("utf-8", "surrogateescape") == data

    started = time.monotonic()
    results = await asyncio.gather(*(run(f"sleep 0.3; echo {i}") for i in range(6)))
    assert [r.stdout for r in results] == [f"{i}\n" for i in range(6)]
    assert time.monotonic() - started > 0.6  # three at a time

    with pytest.raises(AppError) as error:
        await run("sleep 4711", timeout=1)
    assert error.value.info.code is ErrorCode.command_timeout
    await asyncio.sleep(3.5)
    assert not await leftovers(conn, "sleep 4711")


@pytest.mark.parametrize("port", [PASSWORD_ONLY, CODE_LAST])
async def test_stream_leaves_nothing_behind(port):
    conn, _ = await connect(port)
    assert conn.state is S.ready, conn.error
    async with conn.runner.stream("echo out; echo err >&2; exit 0") as chunks:
        assert b"".join([c async for c in chunks]) == b"out\nerr\n"

    name = f"/tmp/stream-test-{port}"
    async with conn.runner.stream(f"echo ready; touch {name}; tail -f {name} & wait") as chunks:
        async for chunk in chunks:
            assert b"ready" in chunk
            break
        assert await leftovers(conn, f"tail -f {name}")
    assert not await leftovers(conn, f"tail -f {name}")

    # A silent child of the script would not notice a closed pipe: only the signal ends it.
    async with conn.runner.stream("(tail -f /dev/null --pid=1); true"):
        await asyncio.sleep(0.5)
        started = time.monotonic()
    assert time.monotonic() - started < 2
    assert not await leftovers(conn, "tail -f /dev/null --pid=1")

    # nobody reads, output keeps coming
    async with conn.runner.stream("yes flood-test"):
        await asyncio.sleep(0.5)
    assert not await leftovers(conn, "yes flood-test")

    # connection cut without any goodbye
    async with conn.runner.stream(f"echo ready; tail -f {name}") as chunks:
        await anext(chunks)
        conn._ssh.abort()
        with pytest.raises(AppError) as error:
            async for _ in chunks:
                pass
        assert error.value.info.code is ErrorCode.not_connected
    await eventually(lambda: conn.state is S.closed)
    if port == PASSWORD_ONLY:
        again, _ = await connect(port, session="other")
        await asyncio.sleep(3)
        assert not await leftovers(again, f"tail -f {name}")
        await again.runner.run(f"rm -f {name}")


async def test_channel_limits_do_not_block_commands():
    conn, _ = await connect(PASSWORD_ONLY)
    streams = [conn.runner.stream("sleep 60") for _ in range(settings.interactive_channels)]
    for stream in streams:
        await stream.__aenter__()
    with pytest.raises(AppError) as error:
        async with conn.runner.stream("sleep 60"):
            pass
    assert error.value.info.code is ErrorCode.channel_limit
    results = await asyncio.gather(*(conn.runner.run("echo ok") for _ in range(5)))
    assert {r.stdout for r in results} == {"ok\n"}
    for stream in streams:
        await stream.__aexit__(None, None, None)
    async with conn.runner.stream("echo free") as chunks:
        assert await anext(chunks) == b"free\n"


@pytest.mark.parametrize("switch", [None, "sudo-code"])
async def test_every_place_taken_again_and_again(lab_ctl, switch):
    """sshd still counts a command or window that has just ended. Nobody should be refused because of that."""
    if switch:
        await lab_ctl(switch)
    conn, _ = await connect(CODE_LAST if switch else PASSWORD_ONLY)
    assert conn.state is S.ready, conn.error

    async def busy(times):
        for _ in range(times):
            assert (await conn.runner.run("echo ok")).stdout == "ok\n"

    windows = [await conn.open_terminal(TerminalRequest(root=True)) for _ in range(settings.interactive_channels)]
    await asyncio.gather(*(busy(10) for _ in range(6)))
    for _ in range(4):
        commands = asyncio.gather(*(busy(2) for _ in range(6)))
        window = windows.pop()
        window.close()
        await eventually(lambda: not conn.runner._interactive.locked(), 5)
        windows.append(await conn.open_terminal(TerminalRequest(root=True)))
        await commands
    given_up = await asyncio.gather(*(conn.runner.run("sleep 30", timeout=1) for _ in range(3)), return_exceptions=True)
    assert [error.info.code for error in given_up] == [ErrorCode.command_timeout] * 3
    await asyncio.gather(*(busy(1) for _ in range(6)))
    conn.close()


async def read_until(queue, wanted, seen=b"", timeout=15):
    async with asyncio.timeout(timeout):
        while wanted not in seen:
            data = await queue.get()
            assert data is not None, seen
            seen += data
    return seen


@pytest.mark.parametrize("port", [PASSWORD_ONLY, CODE_FIRST, CODE_LAST])
async def test_root_terminal(port):
    conn, _ = await connect(port)
    assert conn.state is S.ready, conn.error
    terminal = await conn.open_terminal(TerminalRequest(root=True, cols=100, rows=30, prefill="echo pre-filled"))
    recent, queue = terminal.replay()
    seen = await read_until(queue, b"echo pre-filled", recent)
    assert terminal._token.encode() not in seen
    assert LAB_PASSWORD.encode() not in seen
    assert b"pre-filled\r\n" not in seen  # typed, not run
    await terminal.write(b"\r")
    await read_until(queue, b"pre-filled\r\n")
    terminal.resize(90, 20)
    await terminal.write(b"id -un; stty size; echo $TERM\r")
    await read_until(queue, b"xterm-256color\r\n", b"")
    recent, second = terminal.replay()  # another tab
    assert b"root\r\n20 90\r\n" in recent
    await terminal.write(b"exit\r")
    async with asyncio.timeout(10):
        while await second.get() is not None:
            pass
    await eventually(lambda: not conn.terminals)


@pytest.mark.parametrize("root", [True, False])
async def test_terminal_starts_in_a_folder(root):
    conn, _ = await connect(PASSWORD_ONLY)
    folder = "/tmp/it's a \"folder\" $HOME"
    await conn.runner.run(f"mkdir -p {quote(folder)}")
    terminal = await conn.open_terminal(TerminalRequest(root=root, cwd=folder, prefill="pwd"))
    recent, queue = terminal.replay()
    await read_until(queue, b"pwd", recent)
    await terminal.write(b"\r")
    await read_until(queue, folder.encode() + b"\r\n")
    await conn.runner.run(f"rmdir {quote(folder)}")

    terminal = await conn.open_terminal(TerminalRequest(root=root, cwd="/no/such/folder", prefill="pwd"))
    recent, queue = terminal.replay()
    seen = await read_until(queue, b"No such file or directory", recent)
    if not seen.endswith(b"pwd"):
        await read_until(queue, b"pwd")
    await terminal.write(b"\r")
    await read_until(queue, b"/home/deploy\r\n")
    with pytest.raises(AppError):
        await conn.open_terminal(TerminalRequest(cwd="/tmp/\x03rm"))


async def test_user_terminal_and_hang_up():
    conn, _ = await connect(PASSWORD_ONLY)
    terminal = await conn.open_terminal(TerminalRequest(root=False))
    recent, queue = terminal.replay()
    await terminal.write(b"id -un\r")
    await read_until(queue, b"deploy\r\n", recent)
    root = await conn.open_terminal(TerminalRequest(root=True, prefill="sleep 4712"))
    recent, queue = root.replay()
    await read_until(queue, b"sleep 4712", recent)
    await root.write(b"\r")
    await asyncio.sleep(0.5)
    assert await leftovers(conn, "sleep 4712")
    marker = root._token
    assert await leftovers(conn, marker)
    root.close()
    terminal.close()
    await eventually(lambda: not conn.terminals)
    await asyncio.sleep(5)
    assert not await leftovers(conn, "sleep 4712")
    assert not await leftovers(conn, marker)


async def test_dropped_connection_leaves_no_root_shell():
    conn, _ = await connect(PASSWORD_ONLY)
    root = await conn.open_terminal(TerminalRequest(root=True, prefill="sleep 4713"))
    recent, queue = root.replay()
    await read_until(queue, b"sleep 4713", recent)
    await root.write(b"\r")
    await asyncio.sleep(0.5)
    assert await leftovers(conn, "sleep 4713")
    conn._ssh.abort()
    await eventually(lambda: conn.state is S.closed and not conn.terminals)
    again, _ = await connect(PASSWORD_ONLY)
    await asyncio.sleep(5)
    assert not await leftovers(again, "sleep 4713")


async def docker(*args):
    process = await asyncio.create_subprocess_exec("docker", *args, stdout=PIPE, stderr=STDOUT)
    return (await process.communicate())[0].decode(errors="replace")


@pytest.mark.parametrize(("port", "server", "wrong"), [
    (PASSWORD_ONLY, "lab-password", {"password": "nope"}),
    (CODE_FIRST, "lab-otp-first", {"password": "nope"}),
    (CODE_FIRST, "lab-otp-first", {"code": "000000"}),
    (CODE_LAST, "lab-otp-last", {"password": "nope"}),
    (CODE_LAST, "lab-otp-last", {"code": "000000"}),
])
async def test_a_wrong_answer_is_one_failed_login(port, server, wrong):
    since = f"{time.time():.3f}"  # a whole second would also count the case before
    conn, prompts = await connect(port, **wrong)
    assert (conn.state, conn.error.code) == (S.failed, ErrorCode.auth_failed)
    assert len(prompts) == (port != PASSWORD_ONLY)
    await asyncio.sleep(0.5)
    failed = [line for line in (await docker("logs", "--since", since, f"serverferry-lab-{server}-1")).splitlines()
              if "Failed password" in line or "PAM: Authentication failure" in line]
    assert len(failed) == 1, failed


@pytest.fixture
async def lab_ctl():
    """Failure switches of one server, put back afterwards."""
    async def ctl(command, *args):
        return await docker("exec", "serverferry-lab-lab-otp-last-1", "lab-ctl", command, *args)

    yield ctl
    await ctl("sudo-reset")
    await ctl("restore-ssh")


@pytest.mark.parametrize(("switch", "code"), [
    ("sudo-deny", ErrorCode.sudo_not_permitted),
    ("sudo-no-su", ErrorCode.sudo_not_permitted),
    ("sudo-tty", ErrorCode.sudo_unsupported),
])
async def test_sudo_refusals(lab_ctl, switch, code):
    await lab_ctl(switch)
    conn, _ = await connect(CODE_LAST)
    assert (conn.state, conn.error.code) == (S.failed, code), conn.error


async def shown(terminal, wanted, seconds=10):
    await eventually(lambda: wanted in terminal.replay()[0], seconds)


@pytest.mark.parametrize(("switch", "asked"), [("sudo-code", 1), ("sudo-code-first", 1), ("sudo-code-always", 2)])
async def test_sudo_that_also_wants_a_code(lab_ctl, switch, asked):
    """One `sudo su` for the whole connection. This server's login takes a code too."""
    await lab_ctl(switch)
    conn, prompts = await connect(CODE_LAST)
    assert conn.state is S.ready, conn.error
    assert prompts == [["Verification code: "]] + [["Verification code:"]] * asked
    assert conn.runner.sudo is Sudo.session
    assert conn._password is None
    run = conn.runner.run

    result = await run("id -u; echo 'quoted \"$HOME\"' >&2; exit 7")
    assert (result.exit_code, result.stdout, result.stderr) == (7, "0\n", 'quoted "$HOME"\n')
    data = bytes(range(256)) * 8000
    assert (await run("cat", input=data)).stdout.encode("utf-8", "surrogateescape") == data
    assert (await run("echo ignores its input", input=data)).stdout == "ignores its input\n"
    assert (await run("kill -KILL $$")).exit_code == 137
    results = await asyncio.gather(*(run(f"sleep 0.3; echo {i}") for i in range(6)))
    assert [r.stdout for r in results] == [f"{i}\n" for i in range(6)]
    with pytest.raises(AppError) as error:
        await run("sleep 4711", timeout=1)
    assert error.value.info.code is ErrorCode.command_timeout

    async with conn.runner.stream("echo one; sleep 4712") as chunks:
        assert await anext(chunks) == b"one\n"

    terminal = await conn.open_terminal(TerminalRequest(root=True, cwd="/srv/acme", prefill="echo suggested",
                                                       cols=80, rows=24))
    await shown(terminal, b"echo suggested")
    await terminal.write(b"\x15id -u; pwd; stty size; sleep 4713\r")
    await shown(terminal, b"0\r\n/srv/acme\r\n24 80\r\n")
    terminal.resize(101, 31)
    await terminal.write(b"\x03")
    await asyncio.sleep(0.5)
    await terminal.write(b"stty size; sleep 4714\r")
    await shown(terminal, b"31 101")

    db = (await run("docker ps -q --no-trunc --filter label=com.docker.compose.service=db")).stdout.strip()
    inside = await conn.open_terminal(TerminalRequest(kind="container", container_id=db))
    await inside.write(b"cat /etc/hostname; sleep 4715\r")  # early, so it must wait for the container
    await shown(inside, db[:12].encode())
    psql = await conn.open_terminal(TerminalRequest(
        kind="psql", container_id=db, psql={"username": "acme", "database": "acme_db"}))
    await shown(psql, b"acme_db=")

    # As many as sshd allows at once: the open root session takes the tenth place.
    more = [await conn.open_terminal(TerminalRequest(root=True)) for _ in range(settings.interactive_channels - 3)]
    results = await asyncio.gather(*(run("echo ok") for _ in range(5)))
    assert [r.stdout for r in results] == ["ok\n"] * 5
    for each in (terminal, inside, psql, *more):
        each.close()
    await asyncio.sleep(8)
    assert not await leftovers(conn, "sleep 471")
    assert not await leftovers(conn, "start-")
    assert (await run("ls -A /run/serverferry-*")).stdout == ""
    everything = await docker("exec", "serverferry-lab-lab-otp-last-1", "ps", "-eo", "args", "e")
    assert LAB_PASSWORD not in everything.replace("LAB_SSH_PASSWORD=" + LAB_PASSWORD, "")

    conn.close()
    await asyncio.sleep(2)
    left = await docker("exec", "serverferry-lab-lab-otp-last-1", "sh", "-c",
                        "ls -d /run/serverferry-* 2>/dev/null; ps -eo args | grep '^sudo' || true")
    assert not left.strip()


# Which pipes of the processes of one user somebody else with the same account could open
REACHABLE = r"""for p in /proc/[0-9]*; do
  for f in $p/fd/*; do case $(readlink "$f") in pipe:*) [ -w "$f" ] && echo "$(tr '\\0' ' ' <$p/cmdline)"; esac; done
done 2>/dev/null | sort -u"""


@pytest.mark.parametrize("switch", [None, "sudo-code", "sudo-code-first", "sudo-code-always"])
async def test_nobody_else_with_this_account_reaches_the_root_shell(lab_ctl, switch):
    """They would be root without knowing the code."""
    if switch:
        await lab_ctl(switch)
    port, name = (CODE_LAST, "lab-otp-last") if switch else (PASSWORD_ONLY, "lab-password")
    conn, _ = await connect(port)
    assert conn.state is S.ready, conn.error
    assert (await conn.runner.run("id -u")).stdout == "0\n"
    command = None if switch else asyncio.create_task(conn.runner.run("sleep 5"))  # else its own channel is in between
    await asyncio.sleep(1)
    left = await docker("exec", "-u", "deploy", f"serverferry-lab-{name}-1", "sh", "-c", REACHABLE)
    assert [line for line in left.splitlines() if "serverferry" in line or "sudo" in line] == []
    if command:
        assert (await command).exit_code == 0
    conn.close()


async def test_the_root_session_ends(lab_ctl):
    await lab_ctl("sudo-code")
    conn, _ = await connect(CODE_LAST)
    assert conn.state is S.ready, conn.error
    await docker("exec", "serverferry-lab-lab-otp-last-1", "pkill", "-KILL", "-x", "su")
    await eventually(lambda: conn.state is S.closed, 5)


async def test_a_wrong_sudo_code(lab_ctl):
    await lab_ctl("sudo-code")
    conn, _ = await connect(PASSWORD_ONLY)
    assert conn.runner.sudo is Sudo.password  # other servers are not affected
    conn = await sessions.connect("lab", ConnectRequest(
        host="127.0.0.1", port=CODE_LAST, username="deploy", password=LAB_PASSWORD, nickname="Lab"))
    codes = [otp.totp(otp.lab_secret()), "000000"]
    for code in codes:
        await eventually(lambda: conn.prompt or conn.state is S.failed, 30)
        if conn.state is S.awaiting_host_key:
            conn.answer_host_key(HostKeyAnswer(prompt_id=conn.prompt.id, accept=True))
            await eventually(lambda: conn.state is S.awaiting_challenge, 30)
        conn.answer_challenge(ChallengeAnswer(prompt_id=conn.prompt.id, answers=[code]))
        await eventually(lambda: conn.prompt is None, 5)
    await eventually(lambda: conn.state is S.failed, 15)
    assert (conn.error.code, conn.error.message) == (
        ErrorCode.sudo_wrong_password, "sudo did not accept your password or code.")


async def test_sudo_without_password(lab_ctl):
    await lab_ctl("sudo-nopasswd")
    conn, _ = await connect(CODE_LAST)
    assert conn.state is S.ready, conn.error
    assert conn.runner.sudo is Sudo.no_password
    assert (await conn.runner.run("cat; id -u", input=b"in\n")).stdout == "in\n0\n"
    async with conn.runner.stream("id -u") as chunks:
        assert await anext(chunks) == b"0\n"
    terminal = await conn.open_terminal(TerminalRequest(root=True, prefill="echo hi"))
    recent, queue = terminal.replay()
    assert LAB_PASSWORD.encode() not in await read_until(queue, b"echo hi", recent)
    # The rule changes while connected: fail, never offer the script as a password.
    await lab_ctl("sudo-reset")
    with pytest.raises(AppError) as error:
        await conn.runner.run("true")
    assert error.value.info.code is ErrorCode.sudo_unsupported


async def test_cut_and_silent_connections(lab_ctl, monkeypatch):
    monkeypatch.setattr("app.ssh.session_manager.KEEPALIVE_SECONDS", 2)
    conn, _ = await connect(CODE_LAST)
    assert conn.state is S.ready, conn.error
    await lab_ctl("kill-ssh")
    await eventually(lambda: conn.state is S.closed, 5)
    conn, _ = await connect(CODE_LAST)
    assert conn.state is S.ready, conn.error
    await lab_ctl("drop-ssh", "20")
    with pytest.raises(AppError) as error:
        await conn.runner.run("true")
    assert error.value.info.code is ErrorCode.not_connected
    await eventually(lambda: conn.state is S.closed, 5)
    assert conn.error.hint


async def test_changed_host_key(lab_ctl):
    conn, _ = await connect(CODE_LAST)
    assert conn.state is S.ready, conn.error
    sessions.remove(conn)
    await lab_ctl("new-host-keys")
    await asyncio.sleep(1)
    conn = await sessions.connect("lab", ConnectRequest(
        host="127.0.0.1", port=CODE_LAST, username="deploy", password=LAB_PASSWORD, nickname="Lab"))
    await eventually(lambda: conn.prompt)
    assert conn.state is S.awaiting_host_key
    assert conn.prompt.previous_fingerprint
