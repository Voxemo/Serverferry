"""Helpers for the service tests: a project without a server, and real shells without a server."""

import asyncio
import os
import shutil
import subprocess
import uuid
from contextlib import nullcontext
from types import SimpleNamespace

import pytest

from app.schemas import Capabilities, Project
from app.services import env_parser
from app.services.compose_service import ContainerState, ServerState, build_state
from app.ssh.root_runner import PRELUDE, CommandResult

SECRET = "s3cr3t-pa$$word"
ENV = f"""# Acme
AUTH_TAG='v2.1.0'
BILLING_TAG= 'v1.4.2'   # note
WORKER_TAG="staging"
WHOLE=registry.test/acme/whole:v3
REGISTRY=registry.test
DB_PASSWORD='{SECRET}'
OLD_SERVICE_VERSION=7.1
"""
CONFIG = {"services": {
    "auth": {"image": "registry.test/acme/auth:${AUTH_TAG}"},
    "billing": {"image": "${REGISTRY}/acme/billing:${BILLING_TAG:-v0}"},
    "worker": {"image": "registry.test/acme/worker:${WORKER_TAG}"},
    "worker-scheduler": {"image": "registry.test/acme/worker:${WORKER_TAG}"},
    "whole": {"image": "${WHOLE}"},
    "proxy": {"image": "nginx:1.27"},
    "built": {"build": {"context": "."}},
}}
PROJECT = Project(id="p1", name="acme", name_source="containers", working_dir="/srv/my acme", config_files=["/srv/my acme/compose.yml"],
                  env_path="/srv/my acme/.env")


def container(service="auth", ref="registry.test/acme/auth:v2.1.0", *, id=None, state="running", health=None,
              image_id="sha256:local", exit_code=0, restarts=0, policy="unless-stopped", started_at="t0",
              trouble=False):
    return ContainerState(id=id or f"id-{service}", name=f"acme-{service}-1", image_id=image_id, ref=ref, state=state,
                          health=health, exit_code=exit_code, restarts=restarts, policy=policy, started_at=started_at,
                          status_text="Up 4 hours", trouble=trouble)


def make_state(env: str = ENV, config: dict | None = None, containers=None, overrides=()) -> ServerState:
    return build_state(PROJECT, env_parser.parse(env), config or CONFIG, containers or {}, overrides)


class ShellRunner:
    """Runs scripts in a throwaway container, in the same way RootRunner does on a server."""

    def __init__(self, name: str, shell: str):
        self.name, self.shell = name, shell

    async def run(self, script: str, *, input: bytes | None = None, timeout: float = 60) -> CommandResult:
        return await asyncio.to_thread(self.run_now, script, input, timeout)

    def run_now(self, script: str, input: bytes | None = None, timeout: float = 60) -> CommandResult:
        done = subprocess.run(["docker", "exec", "-i", self.name, *self.shell.split(), "-c", PRELUDE + script],
                              input=input or b"", capture_output=True, timeout=timeout, check=False)
        return CommandResult(done.returncode, *(env_parser.decode(out) for out in (done.stdout, done.stderr)))


def fake_connection(runner, **values) -> SimpleNamespace:
    conn = SimpleNamespace(id="c1", session_id="s1", host="h", ip="10.0.0.1", port=22, username="deploy",
                           nickname="Asha", source_ip=None, host_key="10.0.0.1:22", capabilities=Capabilities(),
                           runner=runner, projects={}, hold=nullcontext, project_dir=None, env_path=None,
                           publish=lambda: None)
    conn.__dict__.update(values)
    return conn


# dash with coreutils, as on Debian and Ubuntu, and busybox for everything. TEST_IMAGES="centos:7 opensuse/leap:15.6"
# tries other systems instead.
SHELLS = {image: (image, "sh") for image in os.environ.get("TEST_IMAGES", "").split()} or {
    "dash": ("debian:12-slim", "sh"), "busybox": ("alpine:3.22", "sh")}


@pytest.fixture(scope="session", params=SHELLS)
def shell(request):
    if not shutil.which("docker") or subprocess.run(["docker", "info"], capture_output=True, check=False).returncode:
        pytest.skip("needs Docker")
    image, command = SHELLS[request.param]
    name = f"serverferry-test-{uuid.uuid4().hex[:8]}"
    subprocess.run(["docker", "run", "-d", "--rm", "--init", "--name", name, image, "sleep", "1800"], check=True,
                   capture_output=True)
    yield ShellRunner(name, command)
    subprocess.run(["docker", "kill", name], capture_output=True, check=False)
