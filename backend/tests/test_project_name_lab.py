"""`docker compose -p` and `-f`: which project name and compose file the app works with, checked on the server itself."""

import json

import pytest
from test_deploy_lab import clean_module_state, connect, one_at_a_time  # noqa: F401 - fixtures
from test_truth_lab import server

from app.services.runtime import runtime

pytestmark = [pytest.mark.lab, pytest.mark.usefixtures("lab")]

FOLDER, OTHER, LINK = "/srv/names", "/srv/names-two", "/srv/names-link"
R = "registry.lab.test/acme"
MAIN = f'services:\n  one: {{image: "{R}/worker:${{ONE_TAG}}", stop_grace_period: 1s}}\n'
EXTRA = f'services:\n  extra: {{image: "{R}/worker:${{EXTRA_TAG}}", stop_grace_period: 1s}}\n'
DECOY = f'services:\n  decoy: {{image: "{R}/worker:v0.14.1"}}\n'


def containers() -> set[tuple[str, str, str, str]]:
    """(project, service, tag, state) of everything made from these folders."""
    ids = server("docker ps -aq").split()
    return {(labels["com.docker.compose.project"], labels["com.docker.compose.service"],
             item["Config"]["Image"].rpartition(":")[2], item["State"]["Status"])
            for item in (json.loads(server(f"docker inspect {' '.join(ids)}")) if ids else [])
            if (labels := item["Config"]["Labels"]).get("com.docker.compose.project.working_dir", "").startswith(FOLDER)}


def clean() -> None:
    server("""for d in /srv/names /srv/names-two /srv/names-two/third /srv/names-link; do
  ids=$(docker ps -aq --filter label=com.docker.compose.project.working_dir=$d); [ -z "$ids" ] || docker rm -f $ids >/dev/null
done; docker network ls -q --filter label=com.docker.compose.project | xargs -n1 docker network rm >/dev/null 2>&1
rm -rf /srv/names /srv/names-two /srv/names-link""")


def write(folder: str, **files: str) -> None:
    server(f"mkdir -p {folder} && printf 'ONE_TAG=v0.14.1\\nEXTRA_TAG=v0.14.1\\n' >{folder}/.env")
    for name, text in files.items():
        server(f"cat >{folder}/{name.replace('__', '-')}.yml", input=text)


@pytest.fixture
async def api(client, one_at_a_time):  # noqa: F811
    clean()
    write(FOLDER, docker__compose=MAIN, compose=DECOY, extra=EXTRA)
    yield await connect(client, 2202)
    clean()


async def open_(api, path=FOLDER, status=200, **more):
    project = await api.call("POST", f"{api.c}/projects", status, path=path, **more)
    if status == 200:
        api.p = f"{api.c}/projects/{project['id']}"
    return project


async def act(api, action, *services):
    return (await api.finished(await api.call("POST", f"{api.p}/services/action", 202, action=action,
                                              services=services)))[0]


def defaults(monkeypatch, api, *, everywhere="", server=None):
    monkeypatch.setattr(runtime, "_stored", {"default_project_name": everywhere})
    api.conn.project_name = server


def by_hand(name: str | None, folder=FOLDER, more="") -> None:
    server(f"cd {folder} && docker compose {f'-p {name}' if name else ''} -f docker-compose.yml {more} up -d 2>&1")


async def names(api, path=FOLDER, **more):
    query = "&".join(f"{key}={value}" for key, value in {"path": path, **more}.items())
    return await api.call("GET", f"{api.c}/project-names?{query}")


async def conflict(api):
    return (await api.call("GET", f"{api.p}/services"))["name_conflict"]


def found(project):
    return project["name"], project["name_source"]


async def test_a_new_folder_gets_the_name_and_file_compose_would_use(api):
    project = await open_(api)
    assert (*found(project), project["config_files"]) == ("names", "folder", [f"{FOLDER}/docker-compose.yml"])
    result, _ = await api.finished(await api.deploy("one"))
    assert result["state"] == "succeeded", result
    assert containers() == {("names", "one", "v0.14.1", "running")}
    made = server("docker ps -a --filter label=com.docker.compose.project=names --format '{{.ID}} {{.Names}}'").split()
    by_hand(None)  # what somebody types on the server continues with the same container
    assert server("docker ps -a --filter label=com.docker.compose.project=names --format '{{.ID}} {{.Names}}'").split() == made
    assert made[1] == "names-one-1"
    again = await open_(api)
    assert (again["id"], *found(again)) == (project["id"], "names", "containers")
    for action, state in (("stop", "exited"), ("start", "running"), ("restart", "running")):
        assert (await act(api, action, "one"))["state"] == "succeeded"
        assert containers() == {("names", "one", "v0.14.1", state)}
    assert (await api.finished(await api.deploy("one", ONE_TAG="v0.13.0")))[0]["state"] == "succeeded"
    last = (await api.call("GET", f"{api.c}/deployments"))[0]
    assert (await api.finished(await api.call("POST", f"{api.c}/deployments/{last['id']}/rollback", 202)))[0]["state"] == "succeeded"
    assert containers() == {("names", "one", "v0.14.1", "running")}
    assert (await api.finished(await api.call("POST", f"{api.p}/down", 202, confirm="names")))[0]["state"] == "succeeded"
    assert containers() == set()


@pytest.mark.parametrize("folder", [FOLDER, LINK])
async def test_a_running_project_keeps_its_name(api, folder, monkeypatch):
    """No default may start a second copy. Also when the folder is reached through a link."""
    defaults(monkeypatch, api, everywhere="everywhere", server="here")
    server(f"ln -s {FOLDER} {LINK}")
    by_hand("shop", folder)
    for path in (FOLDER, LINK):
        project = await open_(api, path)
        assert (*found(project), project["working_dir"]) == ("shop", "containers", folder)
    env, services = await api.services()
    assert not env["warnings"] and not await conflict(api)
    assert services["one"]["containers"]
    result, _ = await api.finished(await api.deploy("one", ONE_TAG="v0.13.0"))
    assert result["state"] == "succeeded"
    assert containers() == {("shop", "one", "v0.13.0", "running")}


@pytest.mark.parametrize("choice", [{"project_name": "other"}, {"no_project_name": True}])
@pytest.mark.parametrize("folder", [FOLDER, LINK])
async def test_another_name_than_the_containers_needs_a_yes(api, choice, folder):
    server(f"ln -s {FOLDER} {LINK}")
    by_hand("shop", folder)
    project = await open_(api, **choice)
    name = choice.get("project_name", "names")
    assert found(project) == (name, "typed" if "project_name" in choice else "folder")
    problem = await conflict(api)
    assert (problem["name"], problem["second_copy"]) == ("shop", True)
    assert not (await api.services())[1]["one"]["containers"]

    refused = await api.deploy("one", status=409)
    assert refused["error"]["code"] == "second_copy" and "shop" in refused["error"]["hint"]
    refused = await api.deploy(kind="deploy_all", status=409)
    assert refused["error"]["code"] == "second_copy"
    await api.call("POST", f"{api.p}/services/action", 409, action="start", services=["one"])
    assert containers() == {("shop", "one", "v0.14.1", "running")}

    env, _ = await api.services()  # said yes: that is allowed, and then both are there
    started = await api.call("POST", f"{api.p}/deployments", 202, kind="deploy", services=["one"], changes=[],
                             expected_sha256=env["sha256"], second_copy=True)
    assert (await api.finished(started))[0]["state"] == "succeeded"
    assert containers() == {("shop", "one", "v0.14.1", "running"), (name, "one", "v0.14.1", "running")}
    assert not await conflict(api)
    assert "also has containers under the project name shop" in (await api.services())[0]["warnings"][0]


async def test_what_is_not_a_name(api):
    await open_(api, project_name="Bad Name", status=422)
    await open_(api, project_name="-f", status=422)
    await open_(api, project_name="shop", no_project_name=True, status=422)


async def test_a_name_in_the_file_or_env_counts_more_than_a_default(api, monkeypatch):
    defaults(monkeypatch, api, everywhere="everywhere", server="here")
    write(FOLDER, docker__compose="name: named\n" + MAIN)
    assert found(await open_(api)) == ("named", "file")
    write(FOLDER, docker__compose="name: names\n" + MAIN)  # the same as the folder, but written down
    assert found(await open_(api)) == ("names", "file")
    server(f"echo COMPOSE_PROJECT_NAME=from-env >>{FOLDER}/.env")
    for choice in ({}, {"no_project_name": True}):
        assert found(await open_(api, **choice)) == ("from-env", "env")
    assert found(await open_(api, project_name="typed")) == ("typed", "typed")
    await open_(api)
    assert (await api.finished(await api.deploy("one")))[0]["state"] == "succeeded"
    assert containers() == {("from-env", "one", "v0.14.1", "running")}
    by_hand(None)  # Compose itself agrees about which of the two wins
    assert containers() == {("from-env", "one", "v0.14.1", "running")}


async def test_defaults_of_an_admin(api, monkeypatch):
    write(OTHER, docker__compose=MAIN)
    defaults(monkeypatch, api, everywhere="everywhere")
    assert found(await open_(api)) == ("everywhere", "app_default")
    assert found(await open_(api, no_project_name=True)) == ("names", "folder")
    defaults(monkeypatch, api, everywhere="everywhere", server="here")
    assert found(await open_(api)) == ("here", "server_default")
    assert (await api.finished(await api.deploy("one")))[0]["state"] == "succeeded"
    assert containers() == {("here", "one", "v0.14.1", "running")}
    assert found(await open_(api, OTHER)) == ("everywhere", "app_default")  # `here` is the name of the first folder now
    assert (await api.finished(await api.deploy("one")))[0]["state"] == "succeeded"
    third = f"{OTHER}/third"
    write(third, docker__compose=MAIN)
    assert found(await open_(api, third)) == ("third", "folder")  # both are taken
    assert containers() == {("here", "one", "v0.14.1", "running"), ("everywhere", "one", "v0.14.1", "running")}


async def test_what_each_choice_would_do(api, monkeypatch):
    defaults(monkeypatch, api, server="here")
    assert await names(api) == {"automatic": {"name": "here", "source": "server_default"},
                                "without": {"name": "names", "source": "folder"}, "existing": []}
    by_hand("shop")
    assert await names(api) == {"automatic": {"name": "shop", "source": "containers"},
                                "without": {"name": "names", "source": "folder"}, "existing": ["shop"]}
    await api.call("GET", f"{api.c}/project-names?path={FOLDER}&compose_file=nope.yml", 404)


async def test_a_name_that_was_taken_down_is_remembered(api):
    """Its volumes have that name, so a deploy under another one would start with an empty database."""
    await open_(api, project_name="shop")
    assert (await api.finished(await api.deploy("one")))[0]["state"] == "succeeded"
    assert (await api.finished(await api.call("POST", f"{api.p}/down", 202, confirm="shop")))[0]["state"] == "succeeded"
    known = next(p for p in await api.call("GET", f"{api.c}/projects") if p["working_dir"] == FOLDER)
    assert found(known) == ("shop", "typed") or found(known) == ("shop", "previous")
    assert found(await open_(api)) == ("names", "folder")
    problem = await conflict(api)
    assert (problem["name"], problem["second_copy"]) == ("shop", False)
    assert (await api.finished(await api.deploy("one")))[0]["state"] == "succeeded"  # only a warning
    assert not await conflict(api)


async def test_a_typed_name_of_another_folder_gives_a_warning(api):
    by_hand("shop")
    write(OTHER, docker__compose=MAIN)
    assert found(await open_(api, OTHER)) == ("names-two", "folder")
    assert found(await open_(api, OTHER, project_name="shop")) == ("shop", "typed")
    env, _ = await api.services()
    assert f"{FOLDER} uses the project name shop as well" in env["warnings"][0]


async def test_the_same_name_in_two_folders_is_two_projects(api):
    write(OTHER, docker__compose=EXTRA)
    for folder in (FOLDER, OTHER):
        by_hand("shop", folder)
    listed = [p for p in await api.call("GET", f"{api.c}/projects") if p["name"] == "shop"]
    assert {p["working_dir"]: p["config_files"] for p in listed} == {
        folder: [f"{folder}/docker-compose.yml"] for folder in (FOLDER, OTHER)}


async def test_choosing_the_compose_file(api):
    listed = await api.call("GET", f"{api.c}/compose-files?path={FOLDER}")
    assert listed == {"files": ["docker-compose.yml", "compose.yml", "extra.yml"]}
    error = await open_(api, compose_file="nope.yml", status=404)
    assert "no compose file nope.yml" in error["error"]["message"]

    both = await open_(api, compose_file="docker-compose.yml, extra.yml")
    assert both["config_files"] == [f"{FOLDER}/docker-compose.yml", f"{FOLDER}/extra.yml"]
    assert set((await api.services())[1]) == {"one", "extra"}

    await open_(api)
    assert (await api.finished(await api.deploy("one")))[0]["state"] == "succeeded"
    extra = await open_(api, compose_file="extra.yml")
    assert (extra["name"], extra["config_files"]) == ("names", [f"{FOLDER}/extra.yml"])
    assert set((await api.services())[1]) == {"extra"}
    result, _ = await api.finished(await api.deploy("extra", EXTRA_TAG="v0.13.0"))
    assert result["state"] == "succeeded"
    assert containers() == {("names", "one", "v0.14.1", "running"), ("names", "extra", "v0.13.0", "running")}

    # A rollback uses the same file, also after a new login that knows nothing of it.
    api.conn.projects.clear()
    back, _ = await api.finished(await api.call("POST", f"{api.c}/deployments/{result['id']}/rollback", 202))
    assert (back["state"], back["services"]) == ("succeeded", ["extra"])
    assert ("names", "extra", "v0.14.1", "running") in containers()

    await open_(api, compose_file="extra.yml")
    down, _ = await api.finished(await api.call("POST", f"{api.p}/down", 202, confirm="names"))
    assert down["state"] == "succeeded", down
    assert containers() == {("names", "one", "v0.14.1", "running")}  # not in that file, so it stays


async def test_what_an_admin_set_for_the_server(api):
    api.conn.project_dir, api.conn.compose_file, api.conn.project_name = FOLDER, "extra.yml", "shop"
    first = (await api.call("GET", f"{api.c}/projects"))[0]
    assert (first["is_default"], first["name"], first["config_files"]) == (True, "shop", [f"{FOLDER}/extra.yml"])
    api.p = f"{api.c}/projects/{first['id']}"
    assert (await api.finished(await api.deploy("extra")))[0]["state"] == "succeeded"
    assert containers() == {("shop", "extra", "v0.14.1", "running")}
    again = [p for p in await api.call("GET", f"{api.c}/projects") if p["working_dir"] == FOLDER]
    assert [(p["id"], bool(p["status"])) for p in again] == [(first["id"], True)]  # still one, with the same id


async def test_a_running_folder_of_the_server_keeps_its_name(api, monkeypatch):
    by_hand("shop")
    defaults(monkeypatch, api, server="here")
    api.conn.project_dir = FOLDER
    first = (await api.call("GET", f"{api.c}/projects"))[0]
    assert (first["is_default"], *found(first)) == (True, "shop", "containers")
