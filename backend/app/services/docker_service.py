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
    DbDiscovered,
    DbEngine,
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


# Images that are, or are built on, common database images.
POSTGRES_IMAGE = re.compile(r"(postgres|postgresql|postgis|timescaledb|timescaledb-ha|pgvector|spilo-?\d*)")
MYSQL_IMAGE = re.compile(r"(mysql|percona|percona-server)")
MARIADB_IMAGE = re.compile(r"(mariadb)")
REDIS_IMAGE = re.compile(r"(redis|valkey|keydb)")
MONGO_IMAGE = re.compile(r"(mongo|mongodb)")
CLICKHOUSE_IMAGE = re.compile(r"(clickhouse|clickhouse-server)")

USER_VARS, DATABASE_VARS = ("POSTGRES_USER", "POSTGRESQL_USERNAME"), ("POSTGRES_DB", "POSTGRESQL_DATABASE")
MYSQL_USER_VARS, MYSQL_DB_VARS = ("MYSQL_USER", "MARIADB_USER"), ("MYSQL_DATABASE", "MARIADB_DATABASE")
ALL_SAFE_VARS = USER_VARS + DATABASE_VARS + MYSQL_USER_VARS + MYSQL_DB_VARS + (
    "MONGO_INITDB_ROOT_USERNAME", "CLICKHOUSE_USER", "CLICKHOUSE_DB",
)
# Filtered on the server: no other variable, least of all passwords, is ever sent to this app.
DATABASES = f"""
ids=$(docker ps -aq --no-trunc ONLY) || exit 1
[ -z "$ids" ] || docker inspect --format '@{{{{.Id}}}} {{{{.Config.Image}}}}{{{{range .Config.Env}}}}{{{{println}}}}\
{{{{.}}}}{{{{end}}}}' $ids 2>/dev/null | grep -E '^@[0-9a-f]{{64}} |^PGDATA=|^({"|".join(ALL_SAFE_VARS)})='
"""


FOUND = "{{.Id}} {{.Name}} {{.Config.Image}}"

DEFAULT_PORTS: dict[DbEngine, int] = {
    "postgres": 5432,
    "mysql": 3306,
    "mariadb": 3306,
    "redis": 6379,
    "mongodb": 27017,
    "clickhouse": 9000,
}


def detect_engine(image: str, env: dict[str, str]) -> DbEngine | None:
    name = split_ref(image).repo.rpartition("/")[2].lower()
    if POSTGRES_IMAGE.fullmatch(name) or "PGDATA" in env:
        return "postgres"
    if MARIADB_IMAGE.fullmatch(name):
        return "mariadb"
    if MYSQL_IMAGE.fullmatch(name):
        return "mysql"
    if REDIS_IMAGE.fullmatch(name):
        return "redis"
    if MONGO_IMAGE.fullmatch(name):
        return "mongodb"
    if CLICKHOUSE_IMAGE.fullmatch(name):
        return "clickhouse"
    return None


def _suggest_login(engine: DbEngine, env: dict[str, str]) -> tuple[str | None, str | None]:
    if engine == "postgres":
        user = next((env[name] for name in USER_VARS if env.get(name)), "postgres")
        db = next((env[name] for name in DATABASE_VARS if env.get(name)), user)
        return user, db
    if engine in ("mysql", "mariadb"):
        user = next((env[name] for name in MYSQL_USER_VARS if env.get(name)), "root")
        db = next((env[name] for name in MYSQL_DB_VARS if env.get(name)), "") or None
        return user, db
    if engine == "mongodb":
        return env.get("MONGO_INITDB_ROOT_USERNAME") or None, "admin"
    if engine == "clickhouse":
        return env.get("CLICKHOUSE_USER") or "default", env.get("CLICKHOUSE_DB") or "default"
    return None, "0"


def find_all_databases(text: str) -> dict[str, tuple[DbEngine, str | None, str | None]]:
    """Container id -> (engine, suggested_user, suggested_db). Never reads password variables."""
    found: dict[str, tuple[DbEngine, str | None, str | None]] = {}
    for block in re.split(r"^@", text, flags=re.MULTILINE)[1:]:
        (head, *lines) = block.splitlines()
        container_id, _, image = head.partition(" ")
        env = dict(line.split("=", 1) for line in lines if "=" in line)
        engine = detect_engine(image, env)
        if engine is None:
            continue
        user, db = _suggest_login(engine, env)
        found[container_id] = (engine, user, db)
    return found


def find_databases(text: str) -> dict[str, DatabaseInfo]:
    """Postgres container id -> how to log in with psql."""
    found = {}
    for container_id, (engine, user, db) in find_all_databases(text).items():
        if engine == "postgres" and user and db:
            found[container_id] = DatabaseInfo(username=user, database=db)
    return found


async def discover_databases(conn: InstanceConnection) -> list[DbDiscovered]:
    listing, details = await asyncio.gather(
        conn.runner.run(f"docker ps -a --no-trunc --format {quote(FORMAT)}", timeout=30),
        conn.runner.run(DATABASES.replace("ONLY", ""), timeout=30),
    )
    if listing.exit_code:
        # Servers without Docker can still connect manually over SSH tunnel.
        return []
    detected = find_all_databases(details.stdout)
    out: list[DbDiscovered] = []
    for line in listing.stdout.splitlines():
        item = json.loads(line)
        info = detected.get(item["id"])
        if not info:
            continue
        engine, user, db = info
        out.append(DbDiscovered(
            container_id=item["id"],
            container_name=item["name"],
            image=item["image"],
            engine=engine,
            state=item["state"],
            ports=item["ports"],
            suggested_user=user,
            suggested_database=db,
            suggested_port=DEFAULT_PORTS.get(engine),
        ))
    return sorted(out, key=lambda entry: (entry.state != "running", entry.engine, entry.container_name))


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
