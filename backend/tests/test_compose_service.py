import json

import pytest
from services_fixtures import CONFIG, ENV, SECRET, container, make_state

from app.models import MappingOverride
from app.schemas import MappingSource, TagSource
from app.services import env_parser
from app.services.compose_service import Override, Redactor, find_tag_var, rank_overrides, split_ref


@pytest.mark.parametrize(("ref", "expected"), [
    ("nginx", ("nginx", None, None)), ("nginx:1.27", ("nginx", "1.27", None)),
    ("localhost:5000/a/b", ("localhost:5000/a/b", None, None)), ("localhost:5000/a:v1", ("localhost:5000/a", "v1", None)),
    ("r/a@sha256:ab", ("r/a", None, "sha256:ab")), ("r/a:v1@sha256:ab", ("r/a", "v1", "sha256:ab")),
])
def test_split_ref(ref, expected):
    image = split_ref(ref)
    assert (image.repo, image.tag, image.digest) == expected


@pytest.mark.parametrize(("template", "env", "expected"), [
    ("r/a:${T}", "", ("T", False)), ("r/a:$T", "", ("T", False)), ("${R}/a:${T:-v1}", "", ("T", False)),
    ("${R:-host:5000}/a:${T}", "", ("T", False)), ("${IMG}", "", ("IMG", True)), ("${IMG:-r/a:v1}", "", ("IMG", True)),
    ("r/a:v1", "", None), ("${R}/a", "", None), ("r/a:v${T}", "", None), ("r/a:${T}-alpine", "", None),
    ("r/a:${T}", "T=${REAL}\nREAL=v1", ("REAL", False)), ("r/a:${T}", "T='${REAL}'", ("T", False)),
    ("${IMG}", "IMG=r/a:${T}", ("T", False)), ("${IMG}", "IMG=${R}/a:v1", ("IMG", True)),
    ("r/a:${T}", "T=${T}", None), ("r/a:${T}@sha256:abc", "", ("T", False)),
])
def test_find_tag_var(template, env, expected):
    assert find_tag_var(template, env_parser.parse(env)) == expected


def test_services_from_a_mixed_project():
    state = make_state(containers={"auth": [container()], "worker": [container("worker", "registry.test/acme/worker:old")]})
    services = {name: item.service for name, item in state.services.items()}
    table = {name: (s.repo, s.tag_source, s.env_var, s.tag, s.running_tag) for name, s in services.items()}
    assert table == {
        "auth": ("registry.test/acme/auth", TagSource.env, "AUTH_TAG", "v2.1.0", "v2.1.0"),
        "billing": ("registry.test/acme/billing", TagSource.env, "BILLING_TAG", "v1.4.2", None),
        "worker": ("registry.test/acme/worker", TagSource.env, "WORKER_TAG", "staging", "old"),
        "worker-scheduler": ("registry.test/acme/worker", TagSource.env, "WORKER_TAG", "staging", None),
        "whole": ("registry.test/acme/whole", TagSource.env_image, "WHOLE", "v3", None),
        "proxy": ("nginx", TagSource.fixed, None, "1.27", None),
        "built": (None, TagSource.build, None, None, None),
    }
    assert services["worker"].shares_tag_with == ["worker-scheduler"]
    assert services["worker-scheduler"].display_name == "Worker scheduler"
    assert [(u.env_var, u.tag) for u in state.unmapped] == [("OLD_SERVICE_VERSION", "7.1")]
    assert not state.info.warnings


def test_defaults_missing_and_odd_tags():
    config = {"services": {"a": {"image": "r/a:${A_TAG:-v0.9}"}, "b": {"image": "r/b:${B_TAG}"},
                           "c": {"image": "r/c:v${C}-x"}, "d": {"image": "r/d"}, "e": {"image": "r/e:${E_TAG}"}}}
    state = make_state("C=1\nE_TAG=v1\t# note\nA_TAG=\nJUNK secret-junk\n", config)
    assert [item.service.tag for item in state.services.values()] == ["v0.9", None, "v1-x", "latest", None]
    text = "\n".join(state.info.warnings)
    for part in ("Line 4", "B_TAG is used by b", "The tag of c", "a tab before the #"):
        assert part in text
    assert "secret-junk" not in text


def test_own_mappings_replace_what_was_found():
    found = make_state().services["auth"].service
    assert (found.mapping, found.repo, found.found_repo) == ("compose", "registry.test/acme/auth", "registry.test/acme/auth")
    state = make_state(overrides=[
        Override("AUTH_TAG", "mirror.test/auth", MappingSource.server, None, "Login"),
        Override("AUTH_TAG", "other.test/auth", MappingSource.everywhere)])
    auth = state.services["auth"].service
    assert (auth.repo, auth.display_name, auth.mapping) == ("mirror.test/auth", "Login", "server")
    assert (auth.image_line, auth.found_repo) == (found.image_line, found.found_repo)  # still shown
    assert "${AUTH_TAG" in auth.image_line
    assert state.services["billing"].service.mapping == "compose"


def test_a_mapping_for_one_service_leaves_the_others_to_the_next_scope():
    state = make_state(overrides=[
        Override("WORKER_TAG", "r.test/only", MappingSource.project, "worker"),
        Override("WORKER_TAG", "r.test/all", MappingSource.everywhere)])
    assert [state.services[name].service.repo for name in ("worker", "worker-scheduler")] == ["r.test/only", "r.test/all"]


def test_a_mapping_cannot_connect_a_variable_the_image_line_does_not_use():
    """Compose would ignore the variable, so a deploy would report success and change nothing."""
    state = make_state(overrides=[Override("OLD_SERVICE_VERSION", "nginx", MappingSource.project, "proxy")])
    proxy = state.services["proxy"].service
    assert (proxy.env_var, proxy.tag, proxy.tag_source, proxy.mapping) == (None, "1.27", TagSource.fixed, "compose")
    assert [item.env_var for item in state.unmapped] == ["OLD_SERVICE_VERSION"]


def test_scopes():
    rows = [MappingOverride(id=n, host_key=host, working_dir=folder, env_var="T", repo=f"r/{n}")
            for n, (host, folder) in enumerate([("", ""), ("a:22", ""), ("a:22", "/x"), ("b:22", ""), ("a:22", "/y")])]
    assert [(item.id, item.source) for item in rank_overrides(rows, "a:22", "/x")] == [
        (2, "project"), (1, "server"), (0, "everywhere")]


def test_profiles_and_replicas():
    config = {"services": {"tool": {"image": "r/t:1", "profiles": ["x"]}, "zero": {"image": "r/z:1", "scale": 0},
                           "on": {"image": "r/o:1", "profiles": ["y"]}, "unknown": {
                               "image": "r/u:1", "deploy": {"replicas": "${N}"}}}}
    services = make_state("COMPOSE_PROFILES=y", config).services
    assert [name for name, item in services.items() if item.optional] == ["tool"]
    assert [name for name, item in services.items() if item.may_be_absent] == ["unknown", "zero"]


def test_no_other_env_value_ever_leaves():
    state = make_state(containers={"auth": [container()]})
    shown = json.dumps([item.service.model_dump(mode="json") for item in state.services.values()]
                       + [state.info.model_dump(), [u.model_dump() for u in state.unmapped]])
    assert SECRET not in shown
    assert "DB_PASSWORD" not in shown


def test_redactor():
    env = env_parser.parse(ENV + "PORT=80\nSHORT=abc\nFLAG=true\nPEM='line-one\nline-two'\nKEY=\"q\\\"uoted value\"\n"
                           "JUNK sup3r=x\n")
    redact = Redactor(env, {"AUTH_TAG", "BILLING_TAG", "WORKER_TAG", "WHOLE", "REGISTRY"}, "acme registry.test")
    text = redact(f"url postgres://u:{SECRET}@db abc abcd line-one line-two true 80 v2.1.0 registry.test "
                  'q"uoted value q\\"uoted value line 9: "JUNK sup3r=x" sup3r')
    assert text == ("url postgres://u:***@db *** abcd *** *** true 80 v2.1.0 registry.test "
                    '*** *** line 9: "***" ***')
    assert Redactor(env_parser.parse("A=1"))("a 1") == "a 1"


def test_config_is_not_changed():
    before = json.dumps(CONFIG)
    make_state()
    assert json.dumps(CONFIG) == before
