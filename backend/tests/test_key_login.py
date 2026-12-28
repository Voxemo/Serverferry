"""Login with an SSH key against an in-process SSH server."""

import logging

import asyncssh
import pytest
from fake_server import CODE, PASSWORD, Behaviour, fake_server
from test_ssh_login import S, answer, settle

from app.errors import AppError
from app.schemas import ConnectRequest, ErrorCode, HostKeyAnswer
from app.ssh import private_key
from app.ssh.session_manager import sessions

pytestmark = pytest.mark.usefixtures("database", "fresh_state")

PASSPHRASE = "open-sesame-phrase"
KEYS = {kind: asyncssh.generate_private_key(kind) for kind in ("ssh-ed25519", "ecdsa-sha2-nistp256", "ssh-rsa")}
KEY = KEYS["ssh-ed25519"]


def text(key=KEY, passphrase=None, form="openssh"):
    return key.export_private_key(form, passphrase=passphrase).decode()


async def connect(port, *, key=None, password="", passphrase=None):
    conn = await sessions.connect("browser-1", ConnectRequest(
        host="127.0.0.1", port=port, username="jane", password=password, nickname="Jane",
        private_key=text() if key is None else key, key_passphrase=passphrase), "10.9.9.9")
    await settle(conn)
    if conn.state is S.awaiting_host_key:
        conn.answer_host_key(HostKeyAnswer(prompt_id=conn.prompt.id, accept=True))
        await settle(conn)
    return conn


def key_server(key=KEY, **values):
    b = Behaviour()
    b.key, b.key_only, b.sudo = key.convert_to_public(), True, "nopasswd"
    for name, value in values.items():
        setattr(b, name, value)
    return b


@pytest.mark.parametrize("kind", KEYS)
async def test_key_alone_is_enough_when_sudo_asks_nothing(kind):
    b = key_server(KEYS[kind])
    async with fake_server(b) as port:
        conn = await connect(port, key=text(KEYS[kind]))
        assert conn.state is S.ready, conn.error
        assert (b.logins, b.sudo_passwords) == ([], [])


async def test_password_goes_only_to_sudo():
    b = key_server(sudo="password")
    async with fake_server(b) as port:
        conn = await connect(port, password=PASSWORD)
        assert conn.state is S.ready, conn.error
        assert b.logins == []
        assert set(b.sudo_passwords) == {PASSWORD}


async def test_sudo_password_is_asked_for_when_it_was_left_empty():
    b = key_server(sudo="password")
    async with fake_server(b) as port:
        conn = await connect(port)
        assert conn.state is S.awaiting_challenge, conn.error
        assert (conn.prompt.stage, conn.prompt.fields[0].prompt) == ("sudo", "Password for sudo")


async def test_wrong_sudo_password_is_sent_once():
    b = key_server(sudo="password")
    async with fake_server(b) as port:
        conn = await connect(port, password="wrong")
        assert conn.error.code is ErrorCode.sudo_wrong_password
        assert b.sudo_passwords == ["wrong"]
        assert "right for SSH" not in conn.error.hint


@pytest.mark.parametrize("method", ["password", "keyboard-interactive"])
async def test_key_and_then_a_password(method):
    """What was typed as the password for sudo is never sent to log in, where it could be a wrong one."""
    b = key_server(after_key=method, key_only=False, password_method=method == "password", sudo="password")
    async with fake_server(b) as port:
        conn = await connect(port, password="only for sudo")
        assert conn.state is S.awaiting_challenge, conn.error
        assert (conn.prompt.stage, [f.prompt.strip(" :") for f in conn.prompt.fields]) == ("login", ["Password"])
        assert "SSH password" in conn.prompt.instructions
        assert b.logins == []
        await answer(conn, PASSWORD)
        assert (b.logins, b.failures) == ([[PASSWORD]], 0)
        assert b.sudo_passwords == ["only for sudo"]
        assert conn.error.code is ErrorCode.sudo_wrong_password  # this server has one password for both


async def test_key_and_then_a_code():
    b = key_server(after_key="keyboard-interactive", key_only=False)
    b.rounds, b.expected = [("", [("Verification code: ", False)])], [[CODE]]
    async with fake_server(b) as port:
        conn = await connect(port)
        assert conn.state is S.awaiting_challenge, conn.error
        await answer(conn, CODE)
        assert conn.state is S.ready, conn.error


async def test_refused_key_is_tried_once_and_the_password_is_not():
    b = key_server(asyncssh.generate_private_key("ssh-ed25519"), key_only=False, password_method=True)
    async with fake_server(b) as port:
        for attempt in range(1, 4):
            conn = await connect(port, password=PASSWORD)
            assert (conn.state, conn.error.code) == (S.failed, ErrorCode.auth_failed)
            assert "did not accept this SSH key" in conn.error.message
            assert KEY.get_fingerprint() in conn.error.hint
            assert len(b.keys_offered) == attempt
        assert b.logins == []
        with pytest.raises(AppError) as error:
            await connect(port)
        assert error.value.info.code is ErrorCode.login_paused


async def test_server_without_key_login():
    b = Behaviour()
    b.password_method = True
    async with fake_server(b) as port:
        conn = await connect(port, password="only for sudo")
        assert conn.state is S.awaiting_challenge, conn.error
        assert b.logins == []
        await answer(conn, PASSWORD)
        assert b.logins == [[PASSWORD]]


async def test_password_for_a_server_that_only_takes_keys():
    b = key_server()
    async with fake_server(b) as port:
        conn = await connect(port, key="", password=PASSWORD)
        assert conn.error.code is ErrorCode.auth_failed
        assert "choose SSH key" in conn.error.hint
        assert (b.logins, b.keys_offered) == ([], [])


@pytest.mark.parametrize("form", ["openssh", "pkcs1-pem", "pkcs8-pem"])
async def test_protected_key(form):
    key = KEYS["ssh-rsa"]
    b = key_server(key)
    protected = text(key, PASSPHRASE, form)
    async with fake_server(b) as port:
        for passphrase in (None, "wrong"):
            with pytest.raises(AppError) as error:
                await connect(port, key=protected, passphrase=passphrase)
            assert error.value.info.code is ErrorCode.key_passphrase
            assert ("does not open" in error.value.info.message) == bool(passphrase)
        assert not b.connections  # the server never heard of it
        assert (await connect(port, key=protected, passphrase=PASSPHRASE)).state is S.ready


@pytest.mark.parametrize(("given", "says"), [
    (KEY.export_public_key().decode(), "public half"),
    (KEY.export_public_key("pkcs8-pem").decode(), "public half"),
    ("PuTTY-User-Key-File-3: ssh-ed25519\nEncryption: none\n", "PuTTY"),
    ("hello", "not a private key"),
    (text()[:150], "private key"),
    (text().replace("b3Bl", "AAAA"), "private key"),
])
async def test_unusable_keys_are_explained(given, says):
    with pytest.raises(AppError) as error:
        await private_key.load(given, "")
    assert error.value.info.code is ErrorCode.key_invalid
    assert says in error.value.info.message
    assert error.value.__cause__ is None


@pytest.mark.parametrize("change", [
    lambda key: key.replace("\n", "\r\n"), lambda key: "\ufeff" + key, lambda key: f"\n  {key.strip()}  \n\n"])
async def test_copied_keys_with_other_white_space(change):
    assert (await private_key.load(change(text()), "")).get_fingerprint() == KEY.get_fingerprint()


async def test_key_is_forgotten_after_login_and_never_logged(caplog):
    caplog.set_level(logging.DEBUG)
    protected = text(passphrase=PASSPHRASE)
    b = key_server()
    async with fake_server(b) as port:
        conn = await connect(port, key=protected, passphrase=PASSPHRASE)
        assert conn.state is S.ready
        assert conn._key is None
        shown = caplog.text + repr(vars(conn)) + conn.to_schema().model_dump_json()
    for secret in (PASSPHRASE, protected.splitlines()[3], text().splitlines()[2]):
        assert secret not in shown

    refused = key_server(asyncssh.generate_private_key("ssh-ed25519"))
    async with fake_server(refused) as port:
        assert (await connect(port))._key is None
