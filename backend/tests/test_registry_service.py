import hashlib
import json
import random

import pytest
from services_fixtures import container, fake_connection, make_state

from app.schemas import ServiceStatus as S
from app.schemas import TagCheckResult as R
from app.services import registry_service
from app.services.registry_service import (
    LocalImage,
    Remote,
    classify_error,
    clean_error,
    decide,
    same_images,
    sort_tags,
)
from app.services.shell import Section
from app.ssh.root_runner import CommandResult


@pytest.mark.parametrize(("expected", "text"), [
    # crane
    (R.not_found, ("Error: GET https://registry.test/v2/acme/auth/manifests/nope: MANIFEST_UNKNOWN: manifest unknown; "
                  "map[Tag:nope]")),
    (R.auth_required, ("Error: GET https://index.docker.io/v2/library/x/manifests/1: UNAUTHORIZED: authentication "
                      "required; [map[Action:pull Class: Name:library/x Type:repository]]")),
    (R.unreachable, "Error: Get \"https://registry.nope.test/v2/\": dial tcp: lookup registry.nope.test: no such host"),
    (R.unreachable, "Error: Get \"https://10.0.0.9/v2/\": dial tcp 10.0.0.9:443: connect: connection refused"),
    (R.unreachable, ('Get "https://r.test/v2/": tls: failed to verify certificate: x509: certificate signed by '
                    "unknown authority")),
    (R.unreachable, 'Get "https://r:5000/v2/": http: server gave HTTP response to HTTPS client'),
    # Docker Hub
    (R.auth_required, ("ERROR: pull access denied, repository does not exist or may require authorization: server "
                      "message: insufficient_scope: authorization failed")),
    (R.unreachable, "toomanyrequests: You have reached your pull rate limit."),
    # buildx
    (R.not_found, "ERROR: localhost:5000/acme/auth:nope: not found"),
    (R.auth_required, ("ERROR: failed to authorize: failed to fetch anonymous token: unexpected status from GET request "
                      "to https://ghcr.io/token?scope=x: 403 Forbidden")),
    (R.not_found, "no such manifest: docker.io/library/nginx:nope"),
    # ECR
    (R.auth_required, "denied: Your authorization token has expired. Reauthenticate and try again."),
    (R.auth_required, "no basic auth credentials"),
    (R.not_found, "NAME_UNKNOWN: The repository with name 'x' does not exist in the registry with id '1234'"),
    (R.not_found, "MANIFEST_UNKNOWN: Requested image not found"),
    # GitLab, GHCR, Harbor
    (R.auth_required, "GET https://gitlab.test/jwt/auth?scope=repository: DENIED: access forbidden"),
    (R.auth_required, "unauthorized: HTTP Basic: Access denied"),
    (R.auth_required, "GET https://ghcr.io/token?scope=repository%3Aa: DENIED: denied"),
    (R.not_found, "NOT_FOUND: artifact library/app:v9 not found"),
    (R.auth_required, "UNAUTHORIZED: unauthorized to access repository: library/app, action: pull"),
    # a missing credential helper is a login problem, although the text says "not found"
    (R.auth_required, ('error getting credentials - err: exec: "docker-credential-ecr-login": executable file not '
                      "found in $PATH, out: ``")),
    (R.unreachable, "something nobody has seen before"),
])
def test_classify_error(text, expected):
    assert classify_error(text) == expected


def test_timeouts_count_as_unreachable():
    assert classify_error("MANIFEST_UNKNOWN", 124) == R.unreachable


def test_clean_error_drops_credentials_and_query_strings():
    assert clean_error("2026/12/23 10:00:00 noise\n2026/12/23 10:00:01 GET https://u:p@r.test/v2/x?sig=abc: DENIED\n\n") \
        == "GET https://r.test/v2/x: DENIED"
    assert clean_error("") == "No answer in time."


def test_sort_tags():
    ordered = ["2026.12.1", "2026.11.3", "v1.11.0", "v1.11.0-rc.10", "v1.11.0-rc.2", "v1.11.0-rc.1", "v1.10.0+5", "v1.10",
               "1.9.1", "v1.9.0", "v1.9.0-alpine", "v1", "staging", "main-b81d07e", "main-20", "main-4", "latest",
               "1234567"]
    for _ in range(20):
        assert sort_tags(random.sample(ordered, len(ordered))) == ordered


LOCAL = LocalImage("sha256:local", frozenset({"sha256:index"}))
SAME, NEWER = Remote(R.exists, "sha256:index"), Remote(R.exists, "sha256:new")
MISSING, LOGIN, DOWN = Remote(R.not_found), Remote(R.auth_required, message="m"), Remote(R.unreachable, message="m")
OK, OLD_IMAGE = container(), container(image_id="sha256:older")
OTHER_TAG = container(ref="registry.test/acme/auth:v2.0.0", image_id="sha256:older")
EXITED = container(state="exited", exit_code=1)


@pytest.mark.parametrize(("containers", "local", "remote", "expected"), [
    ([OK], LOCAL, SAME, S.up_to_date),
    ([OK], LOCAL, NEWER, S.update_available),
    ([OLD_IMAGE], LOCAL, SAME, S.restart_needed),
    ([OLD_IMAGE], LOCAL, NEWER, S.update_available),
    ([OK, OLD_IMAGE], LOCAL, SAME, S.restart_needed),
    # what is known without the registry is shown even if it does not answer
    ([OLD_IMAGE], LOCAL, LOGIN, S.restart_needed),
    ([OTHER_TAG], LOCAL, DOWN, S.saved_not_deployed),
    ([OTHER_TAG], None, SAME, S.saved_not_deployed),
    ([OTHER_TAG], None, MISSING, S.tag_missing),
    ([OK], LOCAL, MISSING, S.tag_missing),
    ([], None, SAME, S.not_pulled),
    ([], None, LOGIN, S.not_pulled),
    ([], LOCAL, SAME, S.not_running),
    ([EXITED], LOCAL, SAME, S.stopped),
    ([OK, EXITED], LOCAL, NEWER, S.not_running),
    ([container(state="exited", policy="no")], LOCAL, SAME, S.finished),
    ([container(state="exited", policy="no")], LOCAL, DOWN, S.finished),
    ([container(state="exited", policy="no")], LOCAL, NEWER, S.update_available),
    ([container(state="exited")], LOCAL, SAME, S.stopped),
    ([OK], LOCAL, LOGIN, S.login_required),
    ([OK], LOCAL, DOWN, S.registry_unreachable),
    ([OK], LOCAL, Remote(R.exists), S.unknown),
    ([OK], LOCAL, None, S.unknown),
    # the same image under another digest is not an update
    ([OK], LOCAL, Remote(R.exists, "sha256:new", same_as=frozenset({"sha256:index"})), S.up_to_date),
    ([OK], LOCAL, Remote(R.exists, "sha256:new", same_as=frozenset({"sha256:local"})), S.up_to_date),
    ([container(ref="sha256:older", image_id="sha256:older")], LOCAL, SAME, S.restart_needed),
])
def test_decide(containers, local, remote, expected):
    item = make_state(containers={"auth": containers}).services["auth"]
    assert decide(item, local, remote)[0] == expected


def test_decide_for_built_services():
    def status(containers, local):
        return decide(make_state(containers={"built": containers}).services["built"], local, None)[0]
    running = container("built", "acme-built")
    assert status([running], LOCAL) == S.built_locally
    assert status([container("built", "acme-built", image_id="sha256:older")], LOCAL) == S.restart_needed
    assert status([], LOCAL) == S.not_running
    assert status([], None) == S.not_pulled


def test_decide_without_a_usable_tag():
    item = make_state("AUTH_TAG=\n").services["auth"]
    assert decide(item, None, None)[0] == S.unknown


def test_same_images():
    manifest = json.dumps({"config": {"digest": "sha256:cfg"}, "layers": []}).encode()
    assert same_images(manifest) == {"sha256:cfg", f"sha256:{hashlib.sha256(manifest).hexdigest()}"}
    attestation = {"digest": "sha256:att", "platform": {"os": "unknown", "architecture": "unknown"}}
    one = {"digest": "sha256:a", "platform": {"os": "linux", "architecture": "amd64"}}
    assert same_images(json.dumps({"manifests": [one, attestation]}).encode()) == {"sha256:a"}
    assert same_images(json.dumps({"manifests": [one, one | {"digest": "sha256:b"}]}).encode()) == frozenset()
    assert same_images(b"") == frozenset()


def test_read_remote_from_each_tool():
    digest = "sha256:" + "a" * 64

    def read(tool, code, out, error=""):
        return registry_service.read_remote({"tool": Section(0, tool.encode()), "digest0": Section(code, out.encode()),
                                             "error0": Section(0, error.encode())}, 0)
    assert read("crane", 0, digest + "\n").digest == digest
    assert read("buildx", 0, f"Name:      r/a:1\nMediaType: x\nDigest:    {digest}\n           \n").digest == digest
    manifest = read("manifest", 0, '{\n "schemaVersion": 2}')
    assert (manifest.result, manifest.digest) == (R.exists, None)
    assert "crane" in manifest.message
    assert read("crane", 1, "", "MANIFEST_UNKNOWN").result == R.not_found


async def test_answers_are_cached_but_failures_are_not():
    calls = []

    class Runner:
        async def run(self, script, **_):
            calls.append(script)
            ref_missing = "/b:1" in script
            code, error = (1, "ZGVuaWVk") if ref_missing else (0, "")
            return CommandResult(0, f"@tool 0 Y3JhbmU=\n@digest0 {code} \n@error0 0 {error}\n", "")

    registry_service.forget("10.0.0.1:22")
    conn = fake_connection(Runner())
    for ref, expected in (("r/a:1", 2), ("r/b:1", 4)):
        calls.clear()
        await registry_service.lookup(conn, [ref])
        await registry_service.lookup(conn, [ref])
        await registry_service.lookup(conn, [ref], refresh=True)
        await registry_service.lookup(conn, [ref])
        assert len(calls) == expected
    registry_service.forget("10.0.0.1:22")
