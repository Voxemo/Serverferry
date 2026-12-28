"""An in-process SSH server with a pretend `sudo su`, to test login and sudo behaviour without a machine."""

import asyncio
import re
from collections.abc import Callable
from contextlib import asynccontextmanager

import asyncssh

PASSWORD = "s3cret-pass"
CODE = "123456"
ROOT_PASSWORD = "root pass"
HOST_KEY = asyncssh.generate_private_key("ssh-ed25519")

PROBE_ANSWER = "arch=x86_64\nos=Fake Linux\ndocker=29.0.0\ncompose=5.8.0\nbuildx=yes\ncrane=v0.22.1\n"


class Behaviour:
    """What the server asks and accepts. `rounds` = keyboard-interactive conversation."""

    sudo_rs = False  # the wording of sudo-rs, as in Ubuntu 26.04
    asks_root = False  # `Defaults targetpw`: sudo wants the password of root, which is ROOT_PASSWORD

    def __init__(self) -> None:
        self.password_method = False
        self.rounds: list[tuple[str, list[tuple[str, bool]]]] = [("", [("Password: ", False)])]
        self.expected: list[list[str]] = [[PASSWORD]]
        self.code_after_password = False  # AuthenticationMethods password,keyboard-interactive
        self.key: asyncssh.SSHKey | None = None  # the public key it accepts
        self.after_key: str | None = None  # AuthenticationMethods publickey,<this>
        self.key_only = False
        self.keys_offered: list[str] = []
        self.sudo = "password"  # password | nopasswd | denied | tty | wrong | code | code_first | silent | root
        self.script: Callable[[str, bytes], tuple[bytes, bytes, int]] = lambda script, data: (b"", b"", 0)
        # what happened
        self.logins: list[list[str]] = []
        self.failures = 0
        self.sudo_passwords: list[str] = []
        self.sudo_codes: list[str] = []
        self.sudo_delay = 0.0  # PAM's delay before it answers
        self.root_prompt = b"root@fake:/# "
        self.typed = b""  # in terminals, after becoming root
        self.connections: list[asyncssh.SSHServerConnection] = []


class FakeServer(asyncssh.SSHServer):
    def __init__(self, behaviour: Behaviour):
        self.b = behaviour
        self.round = 0
        self.password_done = False
        self.key_done = False

    def connection_made(self, conn: asyncssh.SSHServerConnection) -> None:
        self.b.connections.append(conn)

    def begin_auth(self, username: str) -> bool:
        return True

    def public_key_auth_supported(self) -> bool:
        return self.b.key is not None and not self.key_done

    def validate_public_key(self, username: str, key: asyncssh.SSHKey) -> bool:
        """Called for the offer and again for the signature."""
        self.b.keys_offered.append(key.get_fingerprint())
        return key.get_fingerprint() == self.b.key.get_fingerprint()

    def _without_key(self, method: str) -> bool:
        return self.key_done if self.b.after_key == method else not (self.b.key_only or self.b.after_key)

    def password_auth_supported(self) -> bool:
        return (self.b.password_method or self.b.code_after_password) and not self.password_done \
            and self._without_key("password")

    def validate_password(self, username: str, password: str) -> bool:
        self.b.logins.append([password])
        ok = password == PASSWORD
        self.b.failures += not ok
        return ok

    def kbdint_auth_supported(self) -> bool:
        if self.b.code_after_password:
            return self.password_done
        return not self.b.password_method and self._without_key("keyboard-interactive")

    def get_kbdint_challenge(self, username: str, lang: str, submethods: str):
        self.round = 0
        return self._challenge()

    def _challenge(self):
        instructions, prompts = self.b.rounds[self.round]
        return "", instructions, "", prompts

    def validate_kbdint_response(self, username: str, responses):
        self.b.logins.append(list(responses))
        if list(responses) != self.b.expected[self.round]:
            self.b.failures += 1
            return False
        self.round += 1
        return True if self.round == len(self.b.rounds) else self._challenge()


class PartialSuccessConnection(asyncssh.SSHServerConnection):
    """asyncssh servers cannot ask for two methods, so finish the first step as a partial success."""

    async def send_userauth_success(self) -> None:
        owner = self.get_owner()
        if owner.b.code_after_password and not owner.password_done:
            owner.password_done = True
            self.send_userauth_failure(True)
        elif owner.b.after_key and not owner.key_done:
            owner.key_done = True
            self.send_userauth_failure(True)
        else:
            await super().send_userauth_success()


async def _process(b: Behaviour, process: asyncssh.SSHServerProcess) -> None:
    if process.command is None:  # a terminal
        process.stdout.write(b"$ ")
        await process.stdin.read()
        return process.exit(0)
    command = process.command
    if command.startswith("exec sudo"):
        return await _root_terminal(b, process)
    if command == "id -u":
        process.stdout.write(b"0\n" if b.sudo == "root" else b"1000\n")
        return process.exit(0)
    if command == "exec sh" and b.sudo == "root":
        return await _shell(b, process)
    if "-n su" in command and "SUDO_PROMPT" not in command:
        if b.sudo == "nopasswd":
            return process.exit(0) if "</dev/null" in command else await _shell(b, process)
        process.stderr.write(b"sudo: a password is required\n")
        return process.exit(1)
    if checking := re.search(r"SUDO_PROMPT=(\S+) .*echo (\S+)", command):
        marker = checking[1].replace("%p", "root" if b.asks_root else "jane").encode()
    else:
        marker = re.search(r"-p (\S+)", command)[1].encode()
    again_text = b"Sorry, try again.\n"
    if b.sudo_rs:
        marker = b"[sudo: " + (b"authenticate" if checking else marker) + b"] Password: "
        again_text = b"sudo: Authentication failed, try again.\n"
    if b.sudo == "tty":
        process.stderr.write(b"sudo: sorry, you must have a tty to run sudo\n")
        return process.exit(1)
    if b.sudo == "silent":
        process.stderr.write(b"Tap your security key\n")
        await process.stdin.read()
        return process.exit(1)
    process.stderr.write(b"We trust you have received the usual lecture.\n")
    if b.sudo == "code_first":
        process.stderr.write(b"Verification code: ")
        b.sudo_codes.append((await process.stdin.readline()).decode().rstrip("\n"))
    if b.asks_root:
        process.stderr.write(b"\nWe trust you have received the usual lecture from the local System\nAdministrator. It usually boils down "
                             b"to these three things:\n\n    #3) With great power comes great responsibility.\n\nFor security reasons, "
                             b"the password you type will not be visible.\n\n")
    process.stderr.write(marker)
    password = (await process.stdin.readline()).decode().rstrip("\n")
    b.sudo_passwords.append(password)
    await asyncio.sleep(b.sudo_delay)
    if password != (ROOT_PASSWORD if b.asks_root else PASSWORD) or b.sudo == "wrong":
        process.stderr.write(again_text + marker)
        if again := await process.stdin.readline():
            b.sudo_passwords.append(again.decode())
        process.stderr.write(b"sudo: 1 incorrect password attempt\n")
        return process.exit(1)
    if b.sudo == "code":  # PAM wants a verification code as well
        process.stderr.write(b"\n[sudo: authenticate] Verification code: " if b.sudo_rs else b"\nVerification code: ")
        b.sudo_codes.append((await process.stdin.readline()).decode().rstrip("\n"))
    if b.sudo_codes and b.sudo_codes[-1] != CODE:
        process.stderr.write(b"\nSorry, try again.\n" + marker)
        if again := await process.stdin.readline():
            b.sudo_passwords.append(again.decode())
        return process.exit(1)
    if checking:
        process.stderr.write(checking[2].encode() + b"\n")
        await process.stdin.readline()  # the lab has the real thing that comes next
        return process.exit(1)
    if b.sudo == "denied":
        process.stderr.write(b"sudo: I'm sorry jane. I'm afraid I can't do that\n" if b.sudo_rs else
                             b"Sorry, user jane is not allowed to execute '/usr/bin/su' as root on fake.\n")
        return process.exit(1)
    await _shell(b, process)


async def _root_terminal(b: Behaviour, process: asyncssh.SSHServerProcess) -> None:
    prompt = re.search(r"-p (\S+)", process.command)[1].encode()
    if b.sudo_rs:
        prompt = b"[sudo: " + prompt + b"] Password: "
    waiting = b""
    while True:
        process.stdout.write(prompt)
        while b"\n" not in waiting:
            if not (data := await process.stdin.read(1000)):
                return process.exit(1)
            waiting += data.replace(b"\r", b"\n")
        password, _, waiting = waiting.partition(b"\n")
        b.sudo_passwords.append(password.decode())
        if b.sudo_rs:
            process.stdout.write(b"*" * len(password) + b"\x08 \x08" * len(password))
        await asyncio.sleep(b.sudo_delay)
        if password.decode() == PASSWORD and b.sudo != "wrong":
            break
        process.stdout.write(b"\r\nsudo: Authentication failed, try again.\r\n" if b.sudo_rs else b"\r\nSorry, try again.\r\n")
    process.stdout.write(b"\r\n" + b.root_prompt)
    b.typed += waiting
    while data := await process.stdin.read(1000):
        b.typed += data
        if mark := re.search(rb'start-"(\w+)""(\w+)".*\r$', data):
            process.stdout.write(data + b"\n\x02start-" + mark[1] + mark[2] + b"\r\nin the container # ")
    process.exit(0)


async def _shell(b: Behaviour, process: asyncssh.SSHServerProcess) -> None:
    line = b""
    while not line.endswith(b"\n") or line.replace(b"'\"'\"'", b"").count(b"'") % 2:  # inside quotes
        line += await process.stdin.readline()
    ready = re.search(rb"serverferry-[0-9a-f]+", line)[0]
    process.stdout.write(b"\n" + ready + b"\n")
    process.stderr.write(b"\n" + ready + b"\n")
    script = line.decode()
    if "show arch" in script:
        process.stdout.write(PROBE_ANSWER.encode())
        return process.exit(0)
    out, err, code = b.script(script, await process.stdin.read())
    process.stdout.write(out)
    process.stderr.write(err)
    process.exit(code)


@asynccontextmanager
async def fake_server(behaviour: Behaviour, *, key: asyncssh.SSHKey = HOST_KEY, port: int = 0):
    async def handle(process: asyncssh.SSHServerProcess) -> None:
        try:
            await _process(behaviour, process)
        except (asyncssh.Error, OSError, asyncio.CancelledError):
            process.close()

    options = {"server_factory": lambda: FakeServer(behaviour), "server_host_keys": [key],
               "process_factory": handle, "encoding": None}
    if behaviour.code_after_password or behaviour.after_key:
        loop = asyncio.get_running_loop()
        built = await asyncssh.SSHServerConnectionOptions.construct(None, **options)
        server = await loop.create_server(
            lambda: PartialSuccessConnection(loop, built, wait=None), "127.0.0.1", port)
        real_port = server.sockets[0].getsockname()[1]
    else:
        server = await asyncssh.listen("127.0.0.1", port, **options)
        real_port = server.get_port()
    try:
        yield real_port
    finally:
        server.close()
        for conn in behaviour.connections:
            conn.abort()
