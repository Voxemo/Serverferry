"""All containers on a server, whether or not they belong to a compose project."""

import asyncio
import json
import re
from shlex import quote

from app.errors import AppError
from app.events import hub
from app.schemas import (
    CONTAINER_PATTERN,
    Container,
    ContainerAction,
    DatabaseInfo,
    ErrorCode,
    ServicesChangedEvent,
)
from app.services import audit
from app.services.compose_service import LABEL, docker_error, split_ref
from app.ssh.session_manager import InstanceConnection

FORMAT = (
    '{"id":{{json .ID}},"name":{{json .Names}},"image":{{json .Image}},"state":{{json .State}},'
    '"status_text":{{json .Status}},"ports":{{json .Ports}},'
    f'"project":{{{{json (.Label "{LABEL}project")}}}},"service":{{{{json (.Label "{LABEL}service")}}}}}}'
)


# Images that are, or are built on, the official Postgres image.
POSTGRES_IMAGE = re.compile(r"(postgres|postgresql|postgis|timescaledb|timescaledb-ha|pgvector|spilo-?\d*)")
USER_VARS, DATABASE_VARS = ("POSTGRES_USER", "POSTGRESQL_USERNAME"), ("POSTGRES_DB", "POSTGRESQL_DATABASE")
# Filtered on the server: no other variable, least of all the password, is ever sent to this app.
DATABASES = f"""
ids=$(docker ps -aq --no-trunc ONLY) || exit 1
[ -z "$ids" ] || docker inspect --format '@{{{{.Id}}}} {{{{.Config.Image}}}}{{{{range .Config.Env}}}}{{{{println}}}}\
{{{{.}}}}{{{{end}}}}' $ids 2>/dev/null | grep -E '^@[0-9a-f]{{64}} |^PGDATA=|^({"|".join(USER_VARS + DATABASE_VARS)})='
"""


FOUND = "{{.Id}} {{.Name}} {{.Config.Image}}"


def find_databases(text: str) -> dict[str, DatabaseInfo]:
    """Container id -> how to log in with psql. An own image counts if it has PGDATA, which it inherits from the
    official one; POSTGRES_USER alone does not, because applications use that name for their client settings too."""
    found = {}
    for block in re.split(r"^@", text, flags=re.MULTILINE)[1:]:
        (head, *lines) = block.splitlines()
        container_id, _, image = head.partition(" ")
        env = dict(line.split("=", 1) for line in lines)
        if not POSTGRES_IMAGE.fullmatch(split_ref(image).repo.rpartition("/")[2]) and "PGDATA" not in env:
            continue
        user = next((env[name] for name in USER_VARS if env.get(name)), "postgres")
        found[container_id] = DatabaseInfo(
            username=user, database=next((env[name] for name in DATABASE_VARS if env.get(name)), user))
    return found


async def list_containers(conn: InstanceConnection, container_id: str | None = None) -> list[Container]:
    only = f"--filter {quote(f'id={container_id}')}" if container_id else ""
    listing, details = await asyncio.gather(
        conn.runner.run(f"docker ps -a --no-trunc {only} --format {quote(FORMAT)}", timeout=30),
        conn.runner.run(DATABASES.replace("ONLY", only), timeout=30))
    result, databases = listing, find_databases(details.stdout)
    if result.exit_code:
        raise docker_error(result.stderr)
    containers = []
    for line in result.stdout.splitlines():
        item = json.loads(line)
        health = re.search(r"\((?:health: )?(healthy|unhealthy|starting)\)", item["status_text"])
        containers.append(Container(**item | {
            "health": health and health[1], "project": item["project"] or None, "service": item["service"] or None,
            "database": databases.get(item["id"])}))
    return sorted(containers, key=lambda item: (item.project or "~", item.name))


async def act(conn: InstanceConnection, container_id: str, action: ContainerAction) -> Container:
    if not re.fullmatch(CONTAINER_PATTERN, container_id):
        raise AppError(ErrorCode.invalid_request, "This is not a container id.")
    result = await conn.runner.run(
        f"found=$(docker container inspect --format {quote(FOUND)} {quote(container_id)}) || exit 44\n"
        f"echo \"$found\"; docker {action} \"${{found%% *}}\" >&2 || exit 1", timeout=90)
    if result.exit_code == 44 and "No such container" in result.stderr:
        raise AppError(ErrorCode.not_found, "This container no longer exists.", hint="Reload the list.")
    if result.exit_code:
        await audit.record(conn, f"container.{action}", container_id, "failed")
        raise AppError(ErrorCode.command_failed, f"Docker could not {action} this container.",
                       detail=result.stderr.strip()[-2000:] or None)
    full_id, name, image = result.stdout.split()
    name = name.lstrip("/")
    await audit.record(conn, f"container.{action}", name)
    hub.to_host(conn.host_key, lambda cid: ServicesChangedEvent(connection_id=cid))
    if found := await list_containers(conn, full_id):
        return found[0]
    # Started with --rm, so Docker deleted it as soon as it stopped.
    return Container(id=full_id, name=name, image=image, state="removed", status_text="Removed after it stopped")
