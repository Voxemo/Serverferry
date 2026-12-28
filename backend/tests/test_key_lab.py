"""Login with an SSH key against real OpenSSH and sudo in the lab."""

import asyncio
from asyncio.subprocess import PIPE, STDOUT

import asyncssh
import pytest
from conftest import ROOT, eventually
from test_ssh_lab import CODE_FIRST, LAB_PASSWORD, PASSWORD_ONLY, S, otp

from app.schemas import ChallengeAnswer, ConnectRequest, ErrorCode, HostKeyAnswer, TerminalRequest
from app.ssh.root_runner import Sudo
from app.ssh.session_manager import sessions

pytestmark = [pytest.mark.lab, pytest.mark.usefixtures("lab", "database", "fresh_state")]

KEY = asyncssh.generate_private_key("ssh-ed25519")
NAMES = {PASSWORD_ONLY: "lab-password", CODE_FIRST: "lab-otp-first"}


async def lab_ctl(port, *command, stdin=b""):
    proc = await asyncio.create_subprocess_exec(
        "docker", "compose", "-f", str(ROOT / "lab" / "docker-compose.yml"), "exec", "-T", NAMES[port],
        "lab-ctl", *command, stdin=PIPE, stdout=PIPE, stderr=STDOUT)
    out, _ = await proc.communicate(stdin)
    assert proc.returncode == 0, out.decode()


@pytest.fixture
async def key_login():
    changed = []

    async def use(port, mode, key=KEY):
        changed.append(port)
        await lab_ctl(port, "add-key", stdin=key.export_public_key())
        await lab_ctl(port, mode)

    yield use
    for port in set(changed):
        await lab_ctl(port, "login-reset")
        await lab_ctl(port, "sudo-reset")


async def connect(port, *, key=KEY, passphrase=None, password=""):
    """Returns the connection and what was asked. Passwords and codes are answered like a user would."""
    conn = await sessions.connect("lab", ConnectRequest(
        host="127.0.0.1", port=port, username="deploy", password=password, nickname="Lab",
        private_key=key.export_private_key(passphrase=passphrase).decode() if key else None, key_passphrase=passphrase))
    asked = []

    async def settle():
        await eventually(lambda: conn.state in (S.ready, S.failed, S.closed) or conn.prompt, 60)

    await settle()
    if conn.state is S.awaiting_host_key:
        conn.answer_host_key(HostKeyAnswer(prompt_id=conn.prompt.id, accept=True))
        await settle()
    while conn.state is S.awaiting_challenge:
        fields = [field.prompt for field in conn.prompt.fields]
        asked.append((conn.prompt.stage, *fields))
        conn.answer_challenge(ChallengeAnswer(prompt_id=conn.prompt.id, answers=[
            "root-" + LAB_PASSWORD if "of root" in field else LAB_PASSWORD if "assword" in field else otp.totp(otp.lab_secret()) for field in fields]))
        await settle()
    return conn, asked


@pytest.mark.parametrize("kind", ["ssh-ed25519", "ecdsa-sha2-nistp384", "ssh-rsa"])
async def test_every_kind_of_key(key_login, kind):
    key = asyncssh.generate_private_key(kind)
    await key_login(PASSWORD_ONLY, "login-key", key)
    conn, asked = await connect(PASSWORD_ONLY, key=key, passphrase="a phrase", password=LAB_PASSWORD)
    assert conn.state is S.ready, conn.error
    assert asked == []
    assert conn.runner.sudo is Sudo.password
    assert (await conn.runner.run("id -u")).stdout == "0\n"


async def test_no_password_anywhere(key_login):
    await key_login(PASSWORD_ONLY, "login-key")
    await lab_ctl(PASSWORD_ONLY, "sudo-nopasswd")
    conn, asked = await connect(PASSWORD_ONLY)
    assert conn.state is S.ready, conn.error
    assert (asked, conn.runner.sudo) == ([], Sudo.no_password)
    terminal = await conn.open_terminal(TerminalRequest(root=True, cwd="/srv/acme"))
    await eventually(lambda: b"root@" in terminal.replay()[0] and b"/srv/acme#" in terminal.replay()[0], 20)


@pytest.mark.parametrize("given", ["", "root-" + LAB_PASSWORD])
async def test_sudo_wants_the_password_of_root(key_login, given):
    await key_login(PASSWORD_ONLY, "login-key")
    await lab_ctl(PASSWORD_ONLY, "sudo-rootpw")
    conn, asked = await connect(PASSWORD_ONLY, password=given)
    assert conn.state is S.ready, conn.error
    assert asked == ([] if given else [("sudo", "Password of root")])
    assert (await conn.runner.run("id -u")).stdout == "0\n"
    if not given:  # with a password login the app knows that the one it has is not root's
        await lab_ctl(PASSWORD_ONLY, "login-reset")
        conn.close()  # or connecting returns this one
        conn, asked = await connect(PASSWORD_ONLY, key=None, password=LAB_PASSWORD)
        assert conn.state is S.ready, conn.error
        assert asked == [("sudo", "Password of root")]
        assert (await conn.runner.run("id -u")).stdout == "0\n"


async def test_sudo_password_is_asked_once_and_serves_everything(key_login):
    await key_login(PASSWORD_ONLY, "login-key")
    conn, asked = await connect(PASSWORD_ONLY)
    assert conn.state is S.ready, conn.error
    assert asked == [("sudo", "Password for sudo")]
    for _ in range(3):
        assert (await conn.runner.run("id -u")).stdout == "0\n"
    terminal = await conn.open_terminal(TerminalRequest(root=True, cwd="/srv/acme"))
    await eventually(lambda: b"/srv/acme#" in terminal.replay()[0], 20)


async def test_key_then_password(key_login):
    await key_login(PASSWORD_ONLY, "login-key-more")
    conn, asked = await connect(PASSWORD_ONLY, password=LAB_PASSWORD)
    assert (conn.state, asked) == (S.ready, [("login", "Password")]), conn.error


async def test_key_then_code_and_password(key_login):
    await key_login(CODE_FIRST, "login-key-more")
    conn, asked = await connect(CODE_FIRST, password=LAB_PASSWORD)
    assert (conn.state, asked) == (S.ready, [("login", "Verification code: "), ("login", "Password: ")]), conn.error


async def test_wrong_key_and_wrong_method(key_login):
    await key_login(PASSWORD_ONLY, "login-key")
    conn, _ = await connect(PASSWORD_ONLY, key=asyncssh.generate_private_key("ssh-ed25519"), password=LAB_PASSWORD)
    assert (conn.state, conn.error.code) == (S.failed, ErrorCode.auth_failed)
    assert "did not accept this SSH key" in conn.error.message
    conn, _ = await connect(PASSWORD_ONLY, key=None, password=LAB_PASSWORD)
    assert "choose SSH key" in conn.error.hint
