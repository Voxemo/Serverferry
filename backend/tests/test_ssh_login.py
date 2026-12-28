"""Login and sudo against an in-process SSH server."""

import asyncio
import logging
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import asyncssh
import pytest
from conftest import eventually
from fake_server import CODE, PASSWORD, Behaviour, fake_server
from sqlalchemy import select

from app.config import settings
from app.db import Db
from app.errors import AppError
from app.models import AuditEvent, HostKey, Instance, SshSession
from app.schemas import (
    ChallengeAnswer,
    CloseReason,
    ConnectionState,
    ConnectRequest,
    ErrorCode,
    HostKeyAnswer,
    TerminalRequest,
)
from app.services import access_log, audit
from app.services.runtime import runtime
from app.ssh import hostkeys
from app.ssh.container_shell import ContainerCommand
from app.ssh.root_session import open_process
from app.ssh.session_manager import sessions
from app.ssh.terminals import TerminalSession

pytestmark = pytest.mark.usefixtures("database", "fresh_state")

@pytest.fixture(params=["sudo", "sudo-rs"])
def both_sudos(request, monkeypatch):
    monkeypatch.setattr(Behaviour, "sudo_rs", request.param == "sudo-rs")


S = ConnectionState
BUSY = (S.connecting, S.elevating, S.checking_tools)


async def connect(port, *, password=PASSWORD, session="browser-1", trust=True, username="jane"):
    conn = await sessions.connect(session, ConnectRequest(
        host="127.0.0.1", port=port, username=username, password=password, nickname="Jane"), "10.9.9.9")
    await settle(conn)
    if trust and conn.state is S.awaiting_host_key:
        conn.answer_host_key(HostKeyAnswer(prompt_id=conn.prompt.id, accept=True))
        await settle(conn)
    return conn


async def settle(conn):
    await eventually(lambda: conn.state not in BUSY)


async def answer(conn, *answers):
    conn.answer_challenge(ChallengeAnswer(prompt_id=conn.prompt.id, answers=list(answers)))
    await settle(conn)


async def audit_actions():
    async with Db() as db:
        return [(row.action, row.result) for row in await db.scalars(select(AuditEvent).order_by(AuditEvent.id))]


async def test_password_through_keyboard_interactive():
    b = Behaviour()
    async with fake_server(b) as port:
        conn = await connect(port)
        assert conn.state is S.ready, conn.error
        assert b.logins == [[PASSWORD]]
        caps = conn.to_schema().capabilities
        assert (caps.docker_version, caps.arch, caps.crane, caps.skopeo, caps.tag_listing) == (
            "29.0.0", "amd64", "v0.22.1", False, True)
        # reused, not opened twice
        assert await connect(port) is conn
        assert await connect(port, session="browser-2") is not conn
        assert len(sessions.ready_on(conn.host_key)) == 2


async def test_password_method():
    b = Behaviour()
    b.password_method = True
    async with fake_server(b) as port:
        assert (await connect(port)).state is S.ready
        assert b.logins == [[PASSWORD]]


async def test_wrong_password_is_sent_once_and_then_paused(caplog):
    caplog.set_level(logging.DEBUG)
    for password_method in (False, True):
        b = Behaviour()
        b.password_method = password_method
        async with fake_server(b) as port:
            for attempt in range(1, 4):
                conn = await connect(port, password="wrong-secret")
                assert (conn.state, conn.error.code) == (S.failed, ErrorCode.auth_failed)
                assert b.failures == attempt  # exactly one per connection
            with pytest.raises(AppError) as error:
                await connect(port)
            assert error.value.info.code is ErrorCode.login_paused
            assert 0 < error.value.info.retry_after <= 600
            assert b.failures == 3
            assert len(sessions.connections("browser-1")) >= 1  # the failed one stays listed
    assert "wrong-secret" not in caplog.text
    assert "wrong-secret" not in repr(vars(conn))


async def test_code_then_password_then_empty_round():
    b = Behaviour()
    b.rounds = [("Welcome", [("Verification code: ", False)]), ("", [("Password: ", False)]), ("Hello Jane", [])]
    b.expected = [[CODE], [PASSWORD], []]
    async with fake_server(b) as port:
        conn = await connect(port)
        prompt = conn.to_schema().prompt
        assert conn.state is S.awaiting_challenge
        assert (prompt.instructions, [f.prompt for f in prompt.fields]) == ("Welcome", ["Verification code: "])
        await answer(conn, CODE)
        assert conn.state is S.ready, conn.error
        assert b.logins == [[CODE], [PASSWORD], []]


async def test_two_fields_only_shows_the_unknown_one():
    b = Behaviour()
    b.rounds = [("", [("Password: ", False), ("Token: ", True)])]
    b.expected = [[PASSWORD, CODE]]
    async with fake_server(b) as port:
        conn = await connect(port)
        assert [(f.prompt, f.echo) for f in conn.prompt.fields] == [("Token: ", True)]
        with pytest.raises(AppError):
            conn.answer_challenge(ChallengeAnswer(prompt_id=conn.prompt.id, answers=["a", "b"]))
        await answer(conn, CODE)
        assert conn.state is S.ready


async def test_repeated_password_prompt_goes_to_the_user():
    b = Behaviour()
    b.rounds = [("", [("Password: ", False)]), ("", [("Password: ", False)])]
    b.expected = [[PASSWORD], ["second"]]
    async with fake_server(b) as port:
        conn = await connect(port)
        assert conn.state is S.awaiting_challenge
        await answer(conn, "second")
        assert conn.state is S.ready


async def test_partial_success_password_then_code():
    b = Behaviour()
    b.code_after_password = True
    b.rounds, b.expected = [("", [("Verification code: ", False)])], [[CODE]]
    async with fake_server(b) as port:
        conn = await connect(port)
        assert conn.state is S.awaiting_challenge, conn.error
        await answer(conn, CODE)
        assert conn.state is S.ready, conn.error
        assert (b.logins, b.failures) == ([[PASSWORD], [CODE]], 0)


async def test_wrong_code_counts_as_a_failed_login():
    b = Behaviour()
    b.code_after_password = True
    b.rounds, b.expected = [("", [("Verification code: ", False)])], [[CODE]]
    async with fake_server(b) as port:
        for _ in range(3):
            conn = await connect(port)
            await answer(conn, "000000")
            assert (conn.state, conn.error.code) == (S.failed, ErrorCode.auth_failed)
        assert b.failures == 3
        with pytest.raises(AppError, match="paused"):
            await connect(port)


async def test_unanswered_code_times_out_and_is_not_a_failed_login(monkeypatch):
    monkeypatch.setattr(settings, "challenge_timeout_seconds", 1)
    b = Behaviour()
    b.rounds = [("", [("Verification code: ", False)])]
    async with fake_server(b) as port:
        conn = await connect(port)
        prompt_id = conn.prompt.id
        await eventually(lambda: conn.state is S.failed)
        assert conn.error.code is ErrorCode.challenge_timeout
        assert not b.logins
        with pytest.raises(AppError):
            conn.answer_challenge(ChallengeAnswer(prompt_id=prompt_id, answers=[CODE]))
        for _ in range(3):
            assert (await connect(port)).state is S.awaiting_challenge
            sessions.remove(sessions.connections("browser-1")[0])


async def test_server_hangs_up_during_the_question():
    b = Behaviour()
    b.rounds = [("", [("Verification code: ", False)])]
    async with fake_server(b) as port:
        conn = await connect(port)
        b.connections[-1].abort()
        await eventually(lambda: conn.state is S.failed)
        assert conn.error.code is ErrorCode.challenge_timeout


# --- host keys ---


async def test_host_key_is_shown_once_and_a_change_is_flagged():
    b = Behaviour()
    async with fake_server(b) as port:
        conn = await connect(port, trust=False)
        assert conn.state is S.awaiting_host_key
        assert conn.prompt.fingerprint.startswith("SHA256:")
        assert conn.prompt.previous_fingerprint is None
        old = conn.prompt.fingerprint
        assert not b.logins
        conn.answer_host_key(HostKeyAnswer(prompt_id=conn.prompt.id, accept=True))
        await settle(conn)
        assert conn.state is S.ready
        assert (await connect(port, trust=False, session="browser-2")).state is S.ready
    for key_type in ("ssh-ed25519", "ecdsa-sha2-nistp256"):
        b = Behaviour()
        async with fake_server(b, key=asyncssh.generate_private_key(key_type), port=port):
            conn = await connect(port, trust=False, session=f"browser-{key_type}")
            assert conn.state is S.awaiting_host_key
            assert conn.prompt.previous_fingerprint == old
            assert not b.logins  # nothing sent to an unverified server
            conn.answer_host_key(HostKeyAnswer(prompt_id=conn.prompt.id, accept=False))
            await settle(conn)
            assert conn.error.code is ErrorCode.host_key_rejected
            assert not b.logins
            conn = await connect(port, trust=False, session=f"browser-{key_type}")
            yes = HostKeyAnswer(prompt_id=conn.prompt.id, accept=True)
            with pytest.raises(AppError) as error:  # it would count for everyone
                conn.answer_host_key(yes)
            assert error.value.info.code is ErrorCode.admin_login_required
            assert (conn.state, conn.prompt.previous_fingerprint) == (S.awaiting_host_key, old)  # an admin still can
            assert not b.logins
            conn.answer_host_key(yes, "boss")
            await settle(conn)
            assert conn.state is S.ready
            async with Db() as db:
                row = await db.get(HostKey, ("127.0.0.1", port))
                assert row.accepted_by == "boss"
                old = row.fingerprint
    actions = await audit_actions()
    assert ("host_key.accepted", "ok") in actions
    assert ("host_key.changed", "denied") in actions
    assert ("host_key.changed", "ok") in actions


async def test_two_answers_about_different_keys():
    """Both people see the first question. The second answer must not replace what the first one trusted."""
    b = Behaviour()
    async with fake_server(b) as port:
        first, second = [await connect(port, trust=False, session=f"browser-{n}") for n in (1, 2)]
        assert first.prompt.previous_fingerprint is second.prompt.previous_fingerprint is None
        other = asyncssh.generate_private_key("ssh-ed25519")
        await hostkeys.store("127.0.0.1", port, other, "somebody")
        second.answer_host_key(HostKeyAnswer(prompt_id=second.prompt.id, accept=True))
        await settle(second)
        assert (second.state, second.error.code) == (S.failed, ErrorCode.host_key_rejected)
        assert not b.logins
        assert (await hostkeys.stored("127.0.0.1", port)).fingerprint == other.get_fingerprint()


async def test_two_answers_about_the_same_key():
    b = Behaviour()
    async with fake_server(b) as port:
        both = [await connect(port, trust=False, session=f"browser-{n}") for n in (1, 2)]
        for conn in both:
            conn.answer_host_key(HostKeyAnswer(prompt_id=conn.prompt.id, accept=True))
            await settle(conn)
            assert conn.state is S.ready, conn.error


async def test_not_an_ssh_port():
    async def silent(_, writer):
        await asyncio.sleep(0.2)
        writer.close()

    server = await asyncio.start_server(silent, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    conn = await connect(port)
    assert (conn.state, conn.error.code) == (S.failed, ErrorCode.host_unreachable)
    server.close()
    conn = await connect(port)
    assert conn.error.code is ErrorCode.host_unreachable


# --- becoming root ---


@pytest.mark.parametrize(("sudo", "code", "sent"), [
    ("wrong", ErrorCode.sudo_wrong_password, 1),
    ("denied", ErrorCode.sudo_not_permitted, 2),  # once to check it, once for the first command
    ("tty", ErrorCode.sudo_unsupported, 0),
])
@pytest.mark.usefixtures("both_sudos")
async def test_sudo_failures(sudo, code, sent):
    b = Behaviour()
    b.sudo = sudo
    async with fake_server(b) as port:
        conn = await connect(port)
        assert (conn.state, conn.error.code) == (S.failed, code)
        assert b.sudo_passwords == [PASSWORD] * sent
        assert conn._password is None


@pytest.mark.parametrize("order", ["code", "code_first"])
@pytest.mark.usefixtures("both_sudos")
async def test_a_wrong_sudo_code_is_tried_once(order, caplog):
    """What happens after a right one needs a real server, see test_ssh_lab.py."""
    b = Behaviour()
    b.sudo = order
    async with fake_server(b) as port:
        conn = await connect(port)
        assert conn.state is S.awaiting_challenge
        assert (conn.prompt.stage, [f.prompt for f in conn.prompt.fields]) == ("sudo", ["Verification code:"])
        await answer(conn, "000000")
        assert (conn.state, conn.error.code) == (S.failed, ErrorCode.sudo_wrong_password)
        assert "or code" in conn.error.message
        assert (b.sudo_passwords, b.sudo_codes) == ([PASSWORD], ["000000"])
        assert "000000" not in caplog.text
        assert conn._password is None


async def test_nobody_answers_the_sudo_code(monkeypatch):
    monkeypatch.setattr(settings, "challenge_timeout_seconds", 1)
    b = Behaviour()
    b.sudo = "code"
    async with fake_server(b) as port:
        conn = await connect(port)
        await eventually(lambda: conn.state is S.failed)
        assert conn.error.code is ErrorCode.challenge_timeout
        assert b.sudo_codes in ([], [""])  # nothing but the end of the input


@pytest.mark.usefixtures("both_sudos")
async def test_an_empty_password_means_asking_for_each_one():
    """For a server that wants the password and the code typed together, or another password for sudo."""
    together = PASSWORD + CODE
    b = Behaviour()
    b.expected = [[together]]
    async with fake_server(b) as port:
        conn = await connect(port, password="")
        assert (conn.prompt.stage, conn.prompt.fields[0].prompt.strip()) == ("login", "Password:")
        await answer(conn, together)
        assert (conn.state, conn.prompt.stage) == (S.awaiting_challenge, "sudo")
        assert "assword" in conn.prompt.fields[0].prompt
        await answer(conn, "not it")
        assert conn.error.code is ErrorCode.sudo_wrong_password
        assert (b.logins, b.sudo_passwords) == ([[together]], ["not it"])


async def test_sudo_wants_the_password_of_root():
    """`Defaults targetpw`, normal on SUSE. What happens after the right one needs a real server."""
    b = Behaviour()
    b.asks_root = True
    async with fake_server(b) as port:
        conn = await connect(port)
        assert (conn.prompt.stage, [f.prompt for f in conn.prompt.fields]) == ("sudo", ["Password of root"])
        assert conn.prompt.instructions == "This server wants the password of root here, not yours."
        assert not b.sudo_passwords  # the login password is not even tried
        await answer(conn, "not it")
        assert (conn.state, conn.error.code) == (S.failed, ErrorCode.sudo_wrong_password)
        assert b.sudo_passwords == ["not it"]


async def test_sudo_asking_something_unexpected(monkeypatch):
    monkeypatch.setattr("app.ssh.root_runner.SUDO_TIMEOUT", 1)
    b = Behaviour()
    b.sudo = "silent"
    async with fake_server(b) as port:
        conn = await connect(port)
        assert conn.error.code is ErrorCode.sudo_unsupported
        assert "Tap your security key" in conn.error.detail
        assert not b.sudo_passwords


@pytest.mark.parametrize("sudo", ["root", "nopasswd", "password"])
@pytest.mark.usefixtures("both_sudos")
async def test_run(sudo):
    b = Behaviour()
    b.sudo = sudo
    b.script = lambda script, data: (data.upper() + b"\xff", b"warning", 3)
    async with fake_server(b) as port:
        conn = await connect(port)
        assert conn.state is S.ready, conn.error
        result = await conn.runner.run("echo 'hi there'\n", input=b"abc")
        assert (result.exit_code, result.stdout, result.stderr) == (3, "ABC\udcff", "warning")
        assert bool(b.sudo_passwords) == (sudo == "password")


@pytest.mark.usefixtures("both_sudos")
async def test_password_changed_while_connected_is_not_retried():
    b = Behaviour()
    async with fake_server(b) as port:
        conn = await connect(port)
        b.sudo = "wrong"
        before = len(b.sudo_passwords)
        for _ in range(3):
            with pytest.raises(AppError) as error:
                await conn.runner.run("true")
            assert error.value.info.code is ErrorCode.sudo_wrong_password
        assert b.sudo_passwords[before:].count(PASSWORD) == 1


@pytest.mark.usefixtures("both_sudos")
async def test_parallel_commands_try_a_changed_password_only_once():
    b = Behaviour()
    async with fake_server(b) as port:
        conn = await connect(port)
        b.sudo, b.sudo_delay = "wrong", 0.3
        before = len(b.sudo_passwords)
        results = await asyncio.gather(
            *(conn.runner.run("true") for _ in range(3)), conn.open_terminal(TerminalRequest()),
            conn.open_terminal(TerminalRequest()), return_exceptions=True)
        assert [r.info.code for r in results if isinstance(r, AppError)][:3] == [ErrorCode.sudo_wrong_password] * 3
        await asyncio.sleep(0.5)
        assert b.sudo_passwords[before:].count(PASSWORD) == 1
        with pytest.raises(AppError) as error:
            await conn.open_terminal(TerminalRequest())
        assert error.value.info.code is ErrorCode.sudo_wrong_password


async def output_of(terminal):
    """Everything until the terminal ends."""
    recent, queue = terminal.replay()
    async with asyncio.timeout(10):
        while (data := await queue.get()) is not None:
            recent += data
    return recent


@pytest.mark.usefixtures("both_sudos")
async def test_a_terminal_reports_a_changed_password(monkeypatch):
    monkeypatch.setattr("app.ssh.terminals.HANGUP_GUARD", "true")
    b = Behaviour()
    async with fake_server(b) as port:
        conn = await connect(port)
        monkeypatch.setattr(conn.runner, "run", AsyncMock())  # only the terminal uses sudo
        b.sudo = "wrong"
        before = len(b.sudo_passwords)
        terminal = await conn.open_terminal(TerminalRequest())
        await eventually(lambda: b"[sudo] password for jane: " in terminal.replay()[0])
        assert b.sudo_passwords[before:] == [PASSWORD]
        with pytest.raises(AppError) as error:
            conn.runner._check()
        assert error.value.info.code is ErrorCode.sudo_wrong_password
        assert not conn.runner._sudo_lock.locked()


@pytest.mark.usefixtures("both_sudos")
async def test_a_terminal_starts_with_the_prompt(monkeypatch):
    b = Behaviour()
    async with fake_server(b) as port:
        terminal = await (await connect(port)).open_terminal(TerminalRequest())
        await eventually(lambda: b.root_prompt in terminal.replay()[0])
        assert terminal.replay()[0] == b.root_prompt  # nothing of sudo's question


@pytest.mark.usefixtures("both_sudos")
async def test_terminals_give_the_password_back(monkeypatch):
    b = Behaviour()
    async with fake_server(b) as port:
        conn = await connect(port)
        b.sudo_delay = 0.4
        terminal = await conn.open_terminal(TerminalRequest())
        await eventually(lambda: terminal._sudo_checking or terminal._sudo_waiting)
        await terminal.write(b"early\r")  # must not become part of the password
        await eventually(lambda: b"early" in b.typed)
        assert set(b.sudo_passwords) == {PASSWORD}
        async with asyncio.timeout(3):
            await conn.runner.run("true")
        # Closed while its password is being checked: others go on.
        again = await conn.open_terminal(TerminalRequest())
        await eventually(lambda: again._sudo_checking)
        again.close()
        async with asyncio.timeout(3):
            await conn.runner.run("true")


INSIDE = ContainerCommand("web", "web", "-it web sh")


async def container_terminal(conn, monkeypatch):
    monkeypatch.setattr("app.ssh.container_shell.prepare", AsyncMock(return_value=INSIDE))
    return await conn.open_terminal(TerminalRequest(kind="container", container_id="web"))


@pytest.mark.usefixtures("both_sudos")
async def test_early_input_reaches_the_container(monkeypatch):
    b = Behaviour()
    async with fake_server(b) as port:
        conn = await connect(port)
        terminal = await container_terminal(conn, monkeypatch)
        await terminal.write(b"rm -rf /data\r")
        await eventually(lambda: b"in the container" in terminal.replay()[0])
        await eventually(lambda: b"rm -rf" in b.typed)
        assert b.typed.index(b"docker exec") < b.typed.index(b"rm -rf")
        assert b"docker exec" not in terminal.replay()[0]


@pytest.mark.parametrize(("sudo", "root_prompt", "message"), [
    ("password", b"Choose a menu item:", b"did not get ready"),  # not a prompt we recognise
    ("password", b"root@fake:/# ", b"did not start in the container"),
    ("wrong", b"", b"no longer accepts your password"),
])
async def test_early_input_never_reaches_the_servers_root_shell(monkeypatch, sudo, root_prompt, message):
    monkeypatch.setattr("app.ssh.terminals.START_TIMEOUT", 1)
    b = Behaviour()
    b.root_prompt = root_prompt
    async with fake_server(b) as port:
        conn = await connect(port)
        monkeypatch.setattr(conn.runner, "run", AsyncMock())
        monkeypatch.setattr(ContainerCommand, "script", lambda self, token: "never starts\n")
        if message == b"did not start in the container":
            monkeypatch.setattr(TerminalSession, "_start_command", lambda self: "something that prints no mark")
        b.sudo = sudo
        terminal = await container_terminal(conn, monkeypatch)
        await terminal.write(b"rm -rf /data\r")
        assert message in await output_of(terminal)
        await terminal.write(b"rm -rf /data\r")
        await asyncio.sleep(0.2)
        assert b"rm -rf" not in b.typed
        assert "rm -rf /data" not in b.sudo_passwords


class FullServer:
    """Refuses the first channels, as sshd does when all places are taken."""
    def __init__(self, refusals, closed=False):
        self.left, self.closed, self.asked = refusals, closed, 0

    def is_closed(self):
        return self.closed

    async def create_process(self, command, **options):
        self.asked += 1
        if self.left:
            self.left -= 1
            raise asyncssh.ChannelOpenError(asyncssh.OPEN_CONNECT_FAILED, "open failed")
        return command, options


async def test_a_full_server_is_asked_again(monkeypatch):
    server = FullServer(3)
    assert await open_process(server, "id", encoding=None) == ("id", {"encoding": None})
    assert server.asked == 4

    monkeypatch.setattr("app.ssh.root_session.PLACE_WAIT", 0.3)
    with pytest.raises(asyncssh.ChannelOpenError):  # full for good: say so
        await open_process(FullServer(1000), "id")
    gone = FullServer(1000, closed=True)
    with pytest.raises(asyncssh.ChannelOpenError):  # no waiting for a connection that is gone
        await open_process(gone, "id")
    assert gone.asked == 1


async def test_downloads_have_their_own_slot(monkeypatch):
    monkeypatch.setattr("app.ssh.root_runner.DOWNLOAD_WAIT", 0.2)
    async with fake_server(Behaviour()) as port:
        conn = await connect(port)
        async with conn.runner.download_slot():
            with pytest.raises(AppError) as error:
                async with conn.runner.stream("logs", download=True):
                    pass
            assert error.value.info.code is ErrorCode.channel_limit
            assert (await conn.runner.run("true", timeout=5)).exit_code == 0
        async with conn.runner.download_slot():
            pass


async def test_waiting_for_a_slot_counts_as_time():
    async with fake_server(Behaviour()) as port:
        conn = await connect(port)
        for _ in range(settings.command_channels):
            await conn.runner._commands.acquire()
        with pytest.raises(AppError) as error:
            async with asyncio.timeout(3):
                await conn.runner.run("true", timeout=1)
        assert error.value.info.code is ErrorCode.command_timeout
        for _ in range(settings.command_channels):
            conn.runner._commands.release()
        assert (await conn.runner.run("true")).exit_code == 0


# --- lifetime ---


async def test_lost_connection():
    b = Behaviour()
    async with fake_server(b) as port:
        conn = await connect(port)
        runner = conn.runner
        b.connections[-1].abort()
        await eventually(lambda: conn.state is S.closed)
        assert conn.error.code is ErrorCode.not_connected
        assert conn.close_reason is CloseReason.connection_lost
        assert conn._password is None
        for attempt in (lambda: conn.runner, lambda: runner):
            with pytest.raises(AppError) as error:
                await attempt().run("true")
            assert error.value.info.code is ErrorCode.not_connected
        again = await connect(port)
        assert again is not conn
        assert sessions.connections("browser-1") == [again]
        await eventually(lambda: again.state is S.ready)
        await asyncio.sleep(0.2)
        assert ("disconnect", "failed") in await audit_actions()


async def rows():
    async with Db() as db:
        return list(await db.scalars(select(SshSession).order_by(SshSession.opened_at)))


async def test_grace_period_and_hold(monkeypatch):
    monkeypatch.setattr(settings, "session_grace_seconds", 1)
    async with fake_server(Behaviour()) as port:
        sessions.socket_opened("browser-1")
        sessions.socket_opened("browser-1")
        conn = await connect(port)
        sessions.socket_closed("browser-1")
        await asyncio.sleep(1.3)
        assert conn.state is S.ready  # one tab is still open
        with conn.hold():
            sessions.socket_closed("browser-1")
            await asyncio.sleep(1.3)
            assert conn.state is S.ready  # a deployment holds it
        await eventually(lambda: conn.state is S.closed, 1)
        assert conn._password is None
        assert (conn.close_reason, conn.error.code) == (CloseReason.tab_closed, ErrorCode.not_connected)

        sessions.socket_opened("browser-1")
        conn = await connect(port)
        sessions.socket_closed("browser-1")
        await asyncio.sleep(0.5)
        sessions.socket_opened("browser-1")  # page refresh
        await asyncio.sleep(1)
        assert conn.state is S.ready


async def test_idle_close(monkeypatch):
    async with fake_server(Behaviour()) as port:
        sessions.socket_opened("browser-1")  # an open tab alone does not count as activity
        used, unused = await connect(port), await connect(port, session="browser-2")
        sessions.socket_opened("browser-2")
        sessions.touch("browser-1")
        monkeypatch.setattr(settings, "idle_timeout_seconds", 3)  # not earlier: a busy PC logs in slowly
        assert used.to_schema().idle_closes_at > datetime.now(UTC)
        for _ in range(10):
            await asyncio.sleep(0.4)
            sessions.touch("browser-1")
        assert used.state is S.ready
        assert (unused.state, unused.close_reason) == (S.closed, CloseReason.idle)
        assert "nobody used the app" in unused.error.message
        assert unused.to_schema().idle_closes_at is None
        assert sessions.connections("browser-2") == [unused]
        with used.hold():
            assert used.to_schema().idle_closes_at is None
            await asyncio.sleep(3.5)
            assert used.state is S.ready
        await asyncio.sleep(0.5)
        assert used.state is S.ready  # time to read the result
        await eventually(lambda: used.state is S.closed, 6)
        assert used.close_reason is CloseReason.idle


async def test_idle_deadline_is_announced_only_when_it_moves(monkeypatch):
    published = []
    monkeypatch.setattr("app.ssh.session_manager.hub.to_session", lambda sid, event: published.append(event))
    async with fake_server(Behaviour()) as port:
        conn = await connect(port)
        published.clear()
        for _ in range(20):
            sessions.touch("browser-1")
        await asyncio.sleep(0.3)
        assert published == []
        runtime._stored = {"idle_timeout_minutes": 10}  # an admin shortens it
        await eventually(lambda: published)
        assert len(published) == 1
        closes = published[0].connection.idle_closes_at
        assert timedelta(minutes=9) < closes - datetime.now(UTC) < timedelta(minutes=10.1)
        assert conn.state is S.ready


# --- access history ---


async def test_history_of_every_attempt():
    b = Behaviour()
    async with fake_server(b) as port:
        await connect(port, password="wrong")
        conn = await connect(port)
        await conn.open_terminal(TerminalRequest(root=False))
        sessions.touch("browser-1")
        sessions.close(conn.id, CloseReason.admin)
        assert conn.close_reason is CloseReason.admin
        assert "administrator" in conn.to_schema().error.message
        with pytest.raises(AppError):
            sessions.close(conn.id, CloseReason.admin)
        lost = await connect(port, session="browser-2")
        b.connections[-1].abort()
        await eventually(lambda: lost.state is S.closed)
        mine = await connect(port, session="browser-3")
        sessions.remove(mine)
        b.rounds = [("", [("Verification code: ", False)])]
        cancelled = await connect(port, session="browser-4")
        sessions.remove(cancelled)
        with pytest.raises(AppError):
            await sessions.connect("browser-5", ConnectRequest(
                host="10.0.0.1", username="jane", password="x", nickname="Jane"), "10.9.9.9", "Firefox")
        await sessions.close_all()
        found = await rows()
        assert [(r.close_reason, r.error_code, bool(r.connected_at)) for r in found] == [
            ("login_failed", "auth_failed", False), ("admin", None, True), ("connection_lost", None, True),
            ("user", None, True), ("login_cancelled", None, False), ("login_failed", "host_not_allowed", False)]
        assert all(r.closed_at for r in found)
        assert (found[1].nickname, found[1].ssh_user, found[1].source_ip) == ("Jane", "jane", "10.9.9.9")
        assert found[1].terminals_opened == 1
        assert found[1].last_activity_at
        assert found[5].user_agent == "Firefox"
        assert found[5].host_key == "10.0.0.1:22"


async def test_restart_closes_rows_and_old_ones_are_removed():
    long_ago = datetime.now(UTC) - timedelta(days=400)
    recently = datetime.now(UTC) - timedelta(days=2)
    common = {"connection_id": "x", "host": "h", "host_key": "h:22", "ssh_user": "jane"}
    async with Db() as db, db.begin():
        db.add(SshSession(**common, opened_at=long_ago, closed_at=long_ago))
        db.add(SshSession(**common, opened_at=recently, last_activity_at=recently + timedelta(hours=1)))
        db.add(AuditEvent(action="old", result="ok", at=long_ago))
        db.add(AuditEvent(action="new", result="ok", at=recently))
    async with fake_server(Behaviour()) as port:
        await connect(port)
        await asyncio.sleep(0.3)
        assert await access_log.start_up()
        await access_log.prune()
        crashed, current = await rows()
        assert (crashed.close_reason, crashed.closed_at) == ("app_stopped", recently + timedelta(hours=1))
        assert current.closed_at is None
        actions = {action for action, _ in await audit_actions()}
        assert "new" in actions
        assert "old" not in actions


async def test_a_broken_database_does_not_break_connections(monkeypatch):
    async with fake_server(Behaviour()) as port:
        def broken():
            raise ConnectionRefusedError

        monkeypatch.setattr("app.services.access_log.Db", broken)
        monkeypatch.setattr("app.services.audit.Db", broken)
        conn = await connect(port)
        assert conn.state is S.ready
        assert not await access_log.start_up()


async def test_how_it_ended_is_saved_later(monkeypatch):
    monkeypatch.setattr(access_log, "RETRY_SECONDS", 0.1)
    async with fake_server(Behaviour()) as port:
        conn = await connect(port)
        await eventually(lambda: not conn.record_lock.locked())
        await asyncio.sleep(0.2)

        def broken():
            raise ConnectionRefusedError

        monkeypatch.setattr(access_log, "Db", broken)
        conn.user_agent = "Fire\0fox"
        conn.close(CloseReason.idle)
        await eventually(lambda: access_log._unsaved)
        maintenance = asyncio.create_task(access_log.maintain(True))
        await asyncio.sleep(0.3)
        assert access_log._unsaved
        assert (await rows())[0].closed_at is None
        monkeypatch.setattr(access_log, "Db", Db)
        await eventually(lambda: not access_log._unsaved)
        maintenance.cancel()
        row = (await rows())[0]
        assert (row.close_reason, row.user_agent, bool(row.closed_at)) == ("idle", "Firefox", True)


async def test_audit_survives_strange_characters():
    await audit.record(None, "x", "name\0\udcff", detail="a\0b")
    assert await audit_actions() == [("x", "ok")]


# --- who may connect where ---


async def add_instance(**values):
    async with Db() as db, db.begin():
        db.add(Instance(**{"host": "127.0.0.1", "environment": "other"} | values))


async def refused(port, **changes):
    request = {"host": "127.0.0.1", "port": port, "username": "jane", "password": "x", "nickname": "Jane"} | changes
    with pytest.raises(AppError) as error:
        await sessions.connect("browser-1", ConnectRequest(**request))
    assert sessions.connections("browser-1") == []
    return error.value.info.code


async def test_rules_set_by_an_admin(monkeypatch):
    async with fake_server(Behaviour()) as port:
        assert await refused(port, nickname="  ") is ErrorCode.invalid_request
        runtime._stored = {"only_registered_instances": True, "require_name": False}
        assert await refused(port, nickname=None) is ErrorCode.host_not_allowed
        await add_instance(port=port, registered=True, label="prod", environment="production", location="Mumbai",
                           project_dir="/srv/acme", env_path="conf/.env")
        conn = await connect(port)
        shown = conn.to_schema()
        assert (shown.label, shown.environment, shown.location) == ("prod", "production", "Mumbai")
        assert (shown.default_project_dir, shown.default_env_path) == ("/srv/acme", "conf/.env")
        assert shown.connected_at
        async with Db() as db:
            row = await db.get(Instance, ("127.0.0.1", port))
            assert (row.ip, row.last_username, row.label) == ("127.0.0.1", "jane", "prod")
        row.label = "renamed"
        sessions.instance_changed(row)
        assert conn.to_schema().label == "renamed"
        sessions.remove(conn)

        # Turned off under another name, but the same machine.
        await add_instance(host="old-name", port=port, ip="127.0.0.1", enabled=False)
        assert await refused(port) is ErrorCode.instance_disabled


async def test_another_spelling_does_not_get_around_a_block():
    await add_instance(host="127.0.0.1", port=22, ip="127.0.0.1", enabled=False)
    assert await refused(22, host="::ffff:127.0.0.1") is ErrorCode.instance_disabled
    async with fake_server(Behaviour()) as port:
        conn = await sessions.connect("browser-1", ConnectRequest(
            host="::ffff:127.0.0.1", port=port, username="jane", password=PASSWORD, nickname="Jane"))
        assert (conn.host, conn.host_key) == ("127.0.0.1", f"127.0.0.1:{port}")


async def test_a_name_with_a_registered_and_another_address(monkeypatch):
    monkeypatch.setattr("app.ssh.session_manager.TCP_TIMEOUT", 0.2)
    monkeypatch.setattr("app.ssh.hosts.lookup", AsyncMock(return_value=["10.255.255.9", "10.255.255.1"]))
    assert await refused(22, host="evil.example") is ErrorCode.host_not_allowed
    await add_instance(host="10.255.255.1", port=22, registered=True)

    async def chosen(session, host):
        return (await sessions.connect(session, ConnectRequest(
            host=host, username="jane", password="x", nickname="Jane"))).ip

    assert await chosen("a", "evil.example") == "10.255.255.1"
    monkeypatch.setattr(settings, "allowed_hosts", "10.0.0.0/8")
    assert await chosen("b", "evil.example") == "10.255.255.9"  # allowed by itself
    runtime._stored = {"only_registered_instances": True}
    assert await chosen("c", "evil.example") == "10.255.255.1"
    await add_instance(host="prod.example", port=22, registered=True)
    assert await chosen("d", "prod.example") == "10.255.255.9"  # the name itself is registered


async def test_registered_servers_need_no_allowed_hosts_entry(monkeypatch):
    monkeypatch.setattr(settings, "allowed_hosts", "192.168.0.0/16")
    monkeypatch.setattr("app.ssh.session_manager.TCP_TIMEOUT", 0.2)
    assert await refused(22, host="10.255.255.1") is ErrorCode.host_not_allowed
    await add_instance(host="10.255.255.1", port=22, registered=True)
    conn = await sessions.connect("browser-1", ConnectRequest(
        host="10.255.255.1", username="jane", password="x", nickname="Jane"))
    assert conn.ip == "10.255.255.1"
    # Never this machine itself, whatever an admin typed.
    await add_instance(host="127.0.0.1", port=22, registered=True)
    await add_instance(host="localhost", port=22, registered=True)
    for host in ("127.0.0.1", "localhost"):
        with pytest.raises(AppError) as error:
            await sessions.connect("browser-2", ConnectRequest(
                host=host, username="jane", password="x", nickname="Jane"))
        assert error.value.info.code is ErrorCode.host_not_allowed


async def test_on_ready_callbacks_cannot_break_a_connection():
    called = []

    async def good(conn):
        called.append(conn.id)

    async def bad(conn):
        raise RuntimeError("boom")

    sessions.on_ready.extend([bad, good])
    async with fake_server(Behaviour()) as port:
        conn = await connect(port)
        await eventually(lambda: called == [conn.id])
        assert conn.state is S.ready
