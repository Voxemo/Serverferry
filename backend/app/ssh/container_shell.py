"""Shells and psql inside a container, always through root's `docker exec`."""

import re
from dataclasses import dataclass
from shlex import quote

from app.errors import AppError
from app.schemas import CONTAINER_PATTERN, ErrorCode, TerminalRequest
from app.ssh.root_runner import RootRunner

# The default, Ctrl-P Ctrl-Q, would swallow Ctrl-P (previous command) and leave the shell running.
DETACH_KEYS = r"ctrl-\,ctrl-\,ctrl-\,ctrl-_"


@dataclass(frozen=True)
class ContainerCommand:
    container: str  # name
    title: str
    options: str  # of `docker exec`, with the program and its arguments
    keep_errors: bool = False  # stay open after a failure, so its message can be read

    def script(self, token: str) -> str:
        # Docker leaves the process running when the terminal goes away. Everything started here inherits
        # this variable, so terminals.HANGUP_GUARD can find it.
        run = f"docker exec -e SERVERFERRY_TERMINAL={token} {self.options}"
        if not self.keep_errors:
            return f"exec {run}"
        return run + r""" || { printf "\r\n[psql ended with an error. Press Enter to close.]"; read -r _; }"""


async def container_name(runner: RootRunner, container_id: str, *, running: bool = False) -> str:
    if not re.fullmatch(CONTAINER_PATTERN, container_id):
        raise AppError(ErrorCode.invalid_request, "This is not a container id.")
    result = await runner.run(
        f"docker container inspect --format '{{{{.State.Status}}}} {{{{.Name}}}}' {quote(container_id)}", timeout=20)
    if result.exit_code:
        if "no such container" in result.stderr.lower():
            raise AppError(ErrorCode.not_found, "This container no longer exists.", hint="Reload the list.")
        raise AppError(ErrorCode.docker_unavailable, "Docker did not answer on this server.",
                       detail=result.stderr.strip()[-2000:] or None)
    state, name = result.stdout.split()
    name = name.lstrip("/")
    if running and state != "running":
        raise AppError(ErrorCode.command_failed, f"{name} is not running (it is {state}).", hint="Start it first.")
    return name


async def prepare(runner: RootRunner, request: TerminalRequest) -> ContainerCommand:
    """Check that it can work before a terminal opens, so problems are explained and not just printed."""
    if not request.container_id or (request.kind == "psql" and not request.psql):
        raise AppError(ErrorCode.invalid_request, "Choose a container, and a user and database for psql.")
    name = await container_name(runner, request.container_id, running=True)
    target = quote(name)
    options = f"-it --detach-keys={quote(DETACH_KEYS)} -e TERM=xterm-256color"
    if request.kind == "container":
        probe = await runner.run(
            f"for shell in bash sh; do docker exec {target} $shell -c : >/dev/null 2>&1 && echo $shell && break; done",
            timeout=20)
        if not (shell := probe.stdout.strip()):
            raise AppError(ErrorCode.command_failed, f"{name} has no shell.",
                           hint="Minimal images often leave it out. Its logs are still available.")
        return ContainerCommand(name, name, f"{options} {target} {shell}")
    assert request.psql
    login = request.psql
    probe = await runner.run(f"docker exec {target} psql --version", timeout=20)
    if probe.exit_code:
        raise AppError(ErrorCode.command_failed, f"psql is not installed in {name}.",
                       hint="Choose the container that runs Postgres.",
                       detail=(probe.stderr + probe.stdout).strip()[-2000:] or None)
    # A bare name with "=" or "://" would be read as a connection string, so always send a proper one.
    database = "dbname='" + login.database.replace("\\", "\\\\").replace("'", "\\'") + "'"
    options += " -e LC_MESSAGES=C"  # the password prompt is recognised by its English text
    if login.read_only:
        options += " -e PGOPTIONS='-c default_transaction_read_only=on'"
    return ContainerCommand(
        name, f"{login.database} on {name}",
        f"{options} {target} psql {quote(f'--username={login.username}')} {quote(f'--dbname={database}')}",
        keep_errors=True)
