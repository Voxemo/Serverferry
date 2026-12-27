import asyncio
import ipaddress
import itertools
import time
from shlex import quote
from unittest.mock import AsyncMock

import pytest

from app.config import settings
from app.errors import AppError
from app.main import host_allowed, origin_allowed
from app.schemas import ErrorCode
from app.services import access_log, audit
from app.ssh.auth_client import is_password_prompt
from app.ssh.coordinator import Coordinator
from app.ssh.hosts import canonical, choose, is_allowed, lookup
from app.ssh.log_streams import ContainerLogQuery
from app.ssh.output import REPLAY_BYTES, Broadcast
from app.ssh.root_runner import explain_sudo


@pytest.mark.parametrize("prompt", [
    "Password: ", "password:", "Password", "(jane@10.0.0.5) Password: ", "jane@host's password: ",
    "(deploy@otp-server) Password:", "Password for jane@CORP.LOCAL: ", "LDAP Password: ", "UNIX password: ",
    "Enter your password:", "Passwort: ", "Mot de passe : ", "First Factor: ", "Welcome to prod\n\nPassword: ",
])
def test_password_prompts(prompt):
    assert is_password_prompt(prompt)


@pytest.mark.parametrize("prompt", [
    "Verification code: ", "Password & verification code: ", "One-time password: ", "One-time password (OATH) for `x': ",
    "OTP: ", "Password+OTP: ", "New password: ", "Retype new password: ", "Current password: ",
    "(current) UNIX password: ", "Enter PASSCODE: ", "Passcode or option (1-3): ", "Second Factor (optional): ",
    "PIN: ", "Token password: ", "Password followed by your YubiKey: ", "Yubikey for jane: ", "", "\n", ":",
    "Your password has expired.\nPassword: ", "Dynamic password: ",
])
def test_prompts_left_to_the_user(prompt):
    assert not is_password_prompt(prompt)


def test_context_makes_a_password_prompt_suspicious():
    assert not is_password_prompt("Password: ", echo=True)
    assert not is_password_prompt("Password: ", instructions="Your password has expired")
    assert is_password_prompt("Password: ", instructions="Authorised users only")


@pytest.mark.parametrize(("host", "ip", "allowed", "expected"), [
    ("10.1.2.3", "10.1.2.3", "10.0.0.0/8", True),
    ("11.1.2.3", "11.1.2.3", "10.0.0.0/8", False),
    ("10.1.2.3", "10.1.2.3", " 10.1.2.3 , ", True),
    ("api.corp.example", "11.0.0.1", "*.corp.example", True),
    ("API.corp.example.", "11.0.0.1", "api.corp.example", True),
    ("corp.example.evil.com", "11.0.0.1", "*.corp.example", False),
    ("anything", "10.1.2.3", "", False),
    # never by accident
    ("127.0.0.1", "127.0.0.1", "0.0.0.0/0", False),
    ("evil.corp.example", "127.0.0.1", "*.corp.example", False),
    ("169.254.169.254", "169.254.169.254", "0.0.0.0/0", False),
    ("0.0.0.0", "0.0.0.0", "0.0.0.0/0", False),
    ("::1", "::1", "::/0,0.0.0.0/0", False),
    ("::ffff:127.0.0.1", "::ffff:127.0.0.1", "::/0,0.0.0.0/0", False),
    ("127.0.0.1", "127.0.0.1", "127.0.0.1", True),
    ("127.0.0.1", "127.0.0.1", "127.0.0.0/8", True),
    ("localhost", "127.0.0.1", "localhost", True),
])
def test_allowed_hosts(host, ip, allowed, expected):
    assert is_allowed(host, ipaddress.ip_address(ip), allowed) is expected


async def test_resolve_checks_the_address_not_the_spelling(monkeypatch):
    monkeypatch.setattr(settings, "allowed_hosts", "10.0.0.0/8")
    for spelling in ("127.0.0.1", "localhost"):
        with pytest.raises(AppError) as error:
            choose(spelling, await lookup(spelling, 22), registered=True)
        assert error.value.info.code is ErrorCode.host_not_allowed
    assert choose("10.0.0.7", await lookup("10.0.0.7", 22)) == "10.0.0.7"
    assert choose("x", ["11.0.0.1", "10.0.0.7"]) == "10.0.0.7"
    assert choose("x", ["11.0.0.1"], registered=True) == "11.0.0.1"
    # A name that also points to a registered server opens nothing else.
    assert choose("x", ["11.0.0.1", "11.0.0.2"], registered_addresses={"11.0.0.2"}) == "11.0.0.2"
    with pytest.raises(AppError):
        choose("x", ["11.0.0.1"], registered_addresses={"11.0.0.2"})


@pytest.mark.parametrize(("origin", "host", "expected"), [
    ("http://localhost:8801", "localhost:8801", True),
    ("https://deploy.example", "deploy.example", True),
    ("https://deploy.example", "deploy.example:443", True),
    ("https://DEPLOY.example", "deploy.example", True),
    ("http://localhost:8801", "localhost:8800", False),
    ("https://evil.example", "deploy.example", False),
    ("https://deploy.example.evil.com", "deploy.example", False),
    ("null", "deploy.example", False),
    (None, "deploy.example", False),
    ("", "deploy.example", False),
    ("http://dev.example:3000", "backend:8800", True),
])
def test_origin(monkeypatch, origin, host, expected):
    monkeypatch.setattr(settings, "allowed_origins", "http://dev.example:3000/, http://other")
    assert origin_allowed(origin, host) is expected


@pytest.mark.parametrize(("host", "expected"), [
    ("localhost:8801", True), ("LOCALHOST", True), ("127.0.0.1:8800", True), ("10.1.2.3", True), ("[::1]:8801", True),
    ("deploy.example", True), ("Deploy.Example.:8801", True),
    ("evil.example", False), ("deploy.example.evil.com", False), ("localhost.evil.com", False), ("10.1.2.3.evil.com", False),
    ("evil.example:localhost", False), ("[bad", False), ("", False), (None, False),
])
def test_host_names(monkeypatch, host, expected):
    monkeypatch.setattr(settings, "site_hosts", "deploy.example, ")
    assert host_allowed(host) is expected


async def test_one_spelling_per_address():
    assert await lookup("::ffff:10.0.0.5", 22) == ["10.0.0.5"]
    assert await lookup("::FFFF:a00:5", 22) == ["10.0.0.5"]
    assert canonical("2001:DB8:0:0::1") == "2001:db8::1"
    assert canonical("prod.example") == "prod.example"
    with pytest.raises(AppError):
        await lookup("a\0b", 22)


async def test_login_limit_pauses_and_recovers(monkeypatch):
    monkeypatch.setattr(settings, "login_failure_window_seconds", 1)
    limits = Coordinator()
    for _ in range(3):
        assert limits.check_login("a")
        limits.login_rejected("a")
    with pytest.raises(AppError) as error:
        async with limits.handshake("a"):
            pass
    assert error.value.info.code is ErrorCode.login_paused
    assert error.value.info.retry_after == 1
    assert limits.check_login("b") == 3
    await asyncio.sleep(1.05)
    assert limits.check_login("a") == 3


async def test_parallel_logins_cannot_exceed_the_limit_together():
    limits = Coordinator()
    limits.login_rejected("a")
    limits.login_rejected("a")  # one attempt left
    running = most = 0
    paused = 0

    async def wrong_login():
        nonlocal running, most, paused
        try:
            async with limits.handshake("a"):
                running += 1
                most = max(most, running)
                await asyncio.sleep(0.05)
                running -= 1
                limits.login_rejected("a")
        except AppError:
            paused += 1

    await asyncio.gather(*(wrong_login() for _ in range(4)))
    assert (most, paused) == (1, 3)


async def test_handshakes_are_spaced_and_capped():
    limits = Coordinator()
    starts: list[float] = []
    running = most = 0

    async def login():
        nonlocal running, most
        async with limits.handshake("a"):
            starts.append(time.monotonic())
            running += 1
            most = max(most, running)
            await asyncio.sleep(1.5)
            running -= 1

    await asyncio.gather(*(login() for _ in range(4)))
    assert most == 3
    assert all(b - a > 0.35 for a, b in itertools.pairwise(starts))


async def test_broadcast_replays_and_waits_for_readers():
    output = Broadcast()
    for i in range(3000):
        await output.publish(b"line %d %s\n" % (i, b"x" * 200))
    recent, queue = output.subscribe()
    assert REPLAY_BYTES - 1000 < len(recent) <= REPLAY_BYTES
    assert recent.startswith(b"line ")
    for _ in range(16):
        await output.publish(b"more")
    blocked = asyncio.create_task(output.publish(b"last"))
    await asyncio.sleep(0.05)
    assert not blocked.done()  # a reader that does not read stops the source
    assert await queue.get() == b"more"
    await asyncio.wait_for(blocked, 1)


@pytest.mark.parametrize(("text", "code"), [
    ("jane is not in the sudoers file.  This incident will be reported.", ErrorCode.sudo_not_permitted),
    ("Sorry, user jane is not allowed to execute '/usr/bin/su' as root on x.", ErrorCode.sudo_not_permitted),
    ("Sorry, user jane may not run sudo on x.", ErrorCode.sudo_not_permitted),
    ("sudo: sorry, you must have a tty to run sudo", ErrorCode.sudo_unsupported),
    ("sudo: a terminal is required to read the password", ErrorCode.sudo_unsupported),
    ("sudo: 1 incorrect password attempt", ErrorCode.sudo_wrong_password),
    ("env: 'sudo': No such file or directory", ErrorCode.sudo_unsupported),
    ("Tap your key", ErrorCode.sudo_unsupported),
])
def test_sudo_messages(text, code):
    error = explain_sudo(text).info
    assert error.code is code
    if code is not ErrorCode.sudo_wrong_password:
        assert error.detail == text


@pytest.mark.parametrize("options", [
    {"lines": 0}, {"lines": 50_001}, {"since": "yesterday"}, {"since": "1h; id"}, {"search": "a\nb"}, {"search": "x" * 201}])
def test_log_options_are_checked(options):
    with pytest.raises(AppError) as caught:
        ContainerLogQuery("web", **options).check()
    assert caught.value.info.code == "invalid_request"


def test_log_options_for_the_shell():
    ContainerLogQuery("web", lines=0, since="1h30m").check(download=True)
    script = ContainerLogQuery("web", search="'; id; '", since="2d", follow=False).script()
    assert quote("'; id; '") in script
    assert "--since 48h" in script
    with pytest.raises(AppError):
        ContainerLogQuery("web; id").check()


async def test_start_up_without_a_database(monkeypatch):
    async def down():
        raise OSError("no database")

    monkeypatch.setattr("app.services.admin_auth.ensure_admin", down)
    monkeypatch.setattr(access_log.runtime, "load", AsyncMock())
    assert await access_log.start_up() is False


def test_what_postgres_refuses_is_removed():
    assert audit.storable({"a\0": ["b\0c", "\udcff", 1, None]}) == {"a": ["bc", "?", 1, None]}
