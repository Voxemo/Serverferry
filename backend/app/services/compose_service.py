"""Compose projects on a server, and which .env variable holds the tag of which service."""

import copy
import hashlib
import json
import logging
import posixpath
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from shlex import quote
from urllib.parse import quote as quote_url
from urllib.parse import unquote

import yaml
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert

from app.config import settings
from app.db import Db
from app.errors import AppError
from app.models import ComposeSnapshot, Deployment, MappingOverride
from app.schemas import (
    REPO_PATTERN,
    TAG_PATTERN,
    ContainerSummary,
    EnvFileInfo,
    ErrorCode,
    FoundService,
    MappingSource,
    NameConflict,
    NameSource,
    Project,
    ProjectName,
    ProjectNames,
    Service,
    ServicesView,
    TagSource,
    UnmappedVar,
)
from app.services import env_parser
from app.services.env_parser import EnvFile, Var, split_template
from app.services.runtime import runtime
from app.services.shell import CLEAN, EMIT, Section, compose, default_env_path, parse_sections
from app.ssh.session_manager import InstanceConnection

log = logging.getLogger(__name__)

LABEL = "com.docker.compose."
PATH_HINT = "Open the right folder, or ask an admin to change the project folder of this server."
TAG_LIKE = re.compile(r"(^|_)(TAG|VERSION|IMAGE)$", re.IGNORECASE)
COMPOSE_FILES = ("docker-compose.yml", "docker-compose.yaml", "compose.yaml", "compose.yml")  # the first one is used
CONTAINER_FORMAT = (
    '{"id":{{json .Id}},"name":{{json .Name}},"image_id":{{json .Image}},"ref":{{json .Config.Image}},'
    '"state":{{json .State}},"restarts":{{json .RestartCount}},"policy":{{json .HostConfig.RestartPolicy.Name}},'
    '"labels":{{json .Config.Labels}}}'
)
OWNERS = f'[{{{{json (.Label "{LABEL}project")}}}},{{{{json (.Label "{LABEL}project.working_dir")}}}},{{{{json (.Label "{LABEL}service")}}}}]'


@dataclass(frozen=True)
class ContainerState:
    id: str
    name: str
    image_id: str
    ref: str
    state: str
    health: str | None
    exit_code: int
    restarts: int
    policy: str
    started_at: str
    status_text: str
    trouble: bool = False  # out of memory, or Docker could not start it
    files: tuple[str, ...] = ()  # the compose files that made it

    @property
    def completed(self) -> bool:
        """A one-off task that ended well, such as a migration."""
        return self.state == "exited" and self.exit_code == 0 and self.policy not in ("always", "unless-stopped")

    @property
    def stopped_by_someone(self) -> bool:
        """Docker does not record who stopped a container, so this is a guess:

        - With `always` or `unless-stopped` Docker restarts whatever crashes. If it stays exited, someone stopped it.
        - Otherwise 143 and 137 are the signals `docker stop` sends, unless memory ran out.
        A program without a restart policy that ends with 0 when stopped looks like a finished task. For that case
        ServiceState.stopped_here knows what was done in this app.
        """
        return self.state == "exited" and not self.trouble and (
            self.policy in ("always", "unless-stopped") or self.exit_code in (137, 143))


@dataclass
class ServiceState:
    service: Service
    ref: str  # image as compose sees it, all variables filled in
    build: bool = False
    optional: bool = False  # behind a profile that is not active
    may_be_absent: bool = False  # scaled to 0, or to a number we cannot read
    stopped_here: bool = False  # stopping it was the last thing done with it in this app
    containers: list[ContainerState] = field(default_factory=list)

    @property
    def stopped(self) -> bool:
        return bool(self.containers) and all(
            container.stopped_by_someone or (self.stopped_here and container.state == "exited" and not container.trouble)
            for container in self.containers)

    @property
    def registry_ref(self) -> str | None:
        """What to ask the registry for. None: nothing to ask, or no usable tag."""
        service = self.service
        if self.build or not service.repo or not service.tag or not re.fullmatch(REPO_PATTERN, service.repo):
            return None
        return make_ref(service.repo, service.tag)


@dataclass(frozen=True)
class TagVar:
    name: str
    is_image: bool = False  # the variable holds repo:tag instead of only the tag
    services: tuple[str, ...] = ()
    repo: str | None = None  # what to write in front of the tag when the variable is not set yet


@dataclass
class ServerState:
    project: Project
    env: EnvFile
    info: EnvFileInfo
    services: dict[str, ServiceState]
    tag_vars: dict[str, TagVar]
    redact: "Redactor"
    unmapped: list[UnmappedVar] = field(default_factory=list)
    name_conflict: NameConflict | None = None

    def tag_of(self, name: str, env: EnvFile | None = None) -> str | None:
        """The tag a variable holds, in this .env or in another version of it."""
        value = (env or self.env).values().get(name)
        if value and self.tag_vars[name].is_image:
            return split_ref(value).tag or "latest"
        return value or None


SECRET_NAME = re.compile(r"PASS|PWD|SECRET|TOKEN|KEY|CREDENTIAL|AUTH|PRIVATE|SALT|DSN|URL|URI|CONN", re.IGNORECASE)
URL_PASSWORD = re.compile(r"://[^\s:/@]*:([^\s/]+)@")


def _encodings(value: str) -> set[str]:
    """The value itself and how it looks in a URL or in JSON, plus a password inside it if it is a URL."""
    values = {value, *URL_PASSWORD.findall(value)}
    values |= {unquote(part) for part in values}
    return values | {quote_url(part, safe="") for part in values} | {json.dumps(part)[1:-1] for part in values}


class Redactor:
    """Removes .env values from any text that leaves the backend. Only image tags and repos may be shown.

    It works by comparing text, so it cannot catch: values of one or two characters; values that are also the name of
    a service, image or folder of the project (a password `postgres` next to a service `postgres`); values the program
    transformed (base64, hashed, shortened, spread over lines); and secrets that are in neither .env nor the
    container's environment, such as mounted files, or what a program reads from a database or a secret store."""

    def __init__(self, env: EnvFile, public_vars: Iterable[str] = (), public_text: str = ""):
        self._public = public_text
        public_vars = set(public_vars)
        secrets = {env.line_text(number).strip() for number in env.bad_lines}
        for key, value in env.values().items():
            if key not in public_vars:
                secrets.add(value)
        for entry in env.entries:
            if entry.key not in public_vars:
                secrets.add(entry.raw)
        pieces = {line.strip() for secret in secrets for value in _encodings(secret) for line in value.splitlines()}
        pieces |= {part for number in env.bad_lines for part in re.split(r"[\s=:]+", env.line_text(number))}
        self._loose = {piece for piece in pieces if len(piece) > 5}  # also hidden inside longer words
        self._whole = {piece for piece in pieces if len(piece) > 2}
        self._compile()

    def _compile(self) -> None:
        words = sorted((word for word in self._whole | self._loose if word not in self._public
                        and word.lower() not in ("true", "false", "null", "none", "yes")), key=len, reverse=True)
        self._pattern = re.compile("|".join(
            re.escape(word) if word in self._loose else rf"(?<!\w){re.escape(word)}(?!\w)" for word in words
        )) if words else None

    def with_container_env(self, env: dict[str, str]) -> "Redactor":
        """Also hides a container's own variables. Most of those are harmless settings (`production`, `en_US.UTF-8`, a
        port), and hiding them would make the log unreadable. So one whose name does not sound secret only counts
        with 8 characters or more and if it is not just a word, number, version or path."""
        other = copy.copy(self)
        other._whole = set(self._whole)
        for key, value in env.items():
            harmless = len(value) < 8 or re.fullmatch(r"[A-Za-z]+|[\d.:]+|v?\d+(\.\d+)+\S*|[a-z]+(_[A-Z]+)?\.UTF-8|/\S*", value)
            if SECRET_NAME.search(key) and len(value) > 3:
                other._whole |= {line.strip() for part in _encodings(value) for line in part.splitlines()
                                 if len(line.strip()) > 3}
            elif not harmless:
                other._whole |= {value, *URL_PASSWORD.findall(value)}
        other._compile()
        return other

    def __call__(self, text: str) -> str:
        return self._pattern.sub("***", text) if self._pattern else text


# --- image references ----------------------------------------------------------


@dataclass(frozen=True)
class ImageRef:
    repo: str
    tag: str | None
    digest: str | None = None


def split_ref(ref: str) -> ImageRef:
    name, _, digest = ref.partition("@")
    colon = name.rfind(":")
    if colon > name.rfind("/"):
        return ImageRef(name[:colon], name[colon + 1 :], digest or None)
    return ImageRef(name, None, digest or None)


def make_ref(repo: str, tag: str) -> str:
    return f"{repo}@{tag}" if tag.startswith("sha256:") else f"{repo}:{tag}"


def tag_span(template: str) -> tuple[int, int] | None:
    """Where the tag is in an image template, ignoring colons inside ${...}."""
    masked = list(template)
    for part, start, end in split_template(template):
        if isinstance(part, Var):
            masked[start:end] = "x" * (end - start)
    name = "".join(masked).partition("@")[0]
    colon = name.rfind(":")
    return (colon + 1, len(name)) if colon > name.rfind("/") else None


def find_tag_var(template: str, env: EnvFile, depth: int = 0) -> tuple[str, bool] | None:
    """(variable, whether it holds the whole image). Follows a variable that only points to another one."""
    if depth > 5:
        return None

    def follow(name: str) -> str:
        entry = env.get(name)
        return entry.raw if entry and entry.quote != "'" and "$" in entry.raw else ""

    parts = split_template(template)
    if len(parts) == 1 and isinstance(parts[0][0], Var):
        name = parts[0][0].name
        return find_tag_var(follow(name), env, depth + 1) or (name, True)
    if not (span := tag_span(template)):
        return None
    inside = [part for part, start, end in parts if end > span[0] and start < span[1]]
    for _ in range(5):
        if len(inside) != 1 or not isinstance(inside[0], Var):
            return None
        name = inside[0].name
        deeper = [part for part, _, _ in split_template(follow(name))]
        if len(deeper) != 1 or not isinstance(deeper[0], Var):
            return name, False
        inside = deeper
    return None


def template_vars(template: str) -> set[str]:
    names = set()
    for part, _, _ in split_template(template):
        if isinstance(part, Var):
            names |= {part.name} | template_vars(part.arg)
    return names


# --- projects ----------------------------------------------------------------


def project_id(host_key: str, working_dir: str, name: str, env_path: str, chosen: str = "") -> str:
    """`chosen`: the compose files somebody asked for. Without them, a project keeps its id when its files change."""
    text = "\n".join(filter(None, (host_key, working_dir, name, env_path, chosen)))
    return hashlib.sha256(text.encode()).hexdigest()[:16]


@dataclass(frozen=True)
class Folder:
    """What _read_folder found, before it is settled under which name Compose runs it."""

    typed: str
    path: str
    env_path: str
    files: list[str]
    own_name: str  # what Compose itself would call it, "" if it has no answer
    own_source: NameSource  # file, env or folder
    chosen: bool  # somebody asked for exactly these files
    error: str | None


async def _running(conn: InstanceConnection) -> tuple[list[Project], dict[str, str]]:
    """What has containers, and where the folders lead when they are links."""
    labels = " ".join(f'{{{{json (.Label "{LABEL}project{suffix}")}}}},' for suffix in
                      ("", ".working_dir", ".environment_file", ".config_files"))
    result = await conn.runner.run(EMIT + f"""
docker compose ls -a --format json >"$T/o" 2>"$T/e"; emit ls $? <"$T/o"; emit error 0 <"$T/e"
docker ps -a --filter label={LABEL}project --format {quote(labels)} 2>/dev/null | sort -u | emit labels 0
docker ps -a --filter label={LABEL}project --format '{{{{.Label "{LABEL}project.working_dir"}}}}' 2>/dev/null | sort -u |
  while IFS= read -r d; do printf '%s\n%s\n' "$d" "$(readlink -f "$d" || printf %s "$d")"; done | emit real 0
""", timeout=30)
    sections = parse_sections(result)
    listed = sections.get("ls")
    if not listed or listed.code:
        raise docker_error(sections["error"].text if "error" in sections else result.stderr)
    folders: dict[str, dict[str, tuple[str, list[str]]]] = {}  # name -> folder -> (.env, files)
    for line in sections["labels"].text.splitlines():
        name, folder, env_file, files = json.loads(f"[{line.rstrip(',')}]")
        known = folders.setdefault(name, {}).setdefault(folder, (env_file, []))
        known[1].extend(file for file in files.split(",") if file and file not in known[1])
    pairs = sections["real"].text.splitlines() if "real" in sections else []
    real = dict(zip(pairs[::2], pairs[1::2], strict=False))
    main_dir, main_env = default_project(conn)
    found = []
    for item in json.loads(listed.text or "[]") or []:
        files = [file for file in item["ConfigFiles"].split(",") if file]
        places = {folder: value for folder, value in folders.get(item["Name"], {}).items() if folder}
        if not places:
            places = {posixpath.dirname(files[0]) if files else "": ("", files)}
        elif len(places) == 1:
            places = {folder: (env_file, files) for folder, (env_file, _) in places.items()}
        for folder, (env_file, own) in places.items():  # the same -p in several folders: each has its own files
            if not folder.startswith("/") or not own or not all(file.startswith("/") for file in own):
                continue
            if main_env and main_dir in (folder, real.get(folder)):
                env_file = main_env
            elif not env_file or "," in env_file:  # several --env-file options are more than we can edit safely
                env_file = default_env_path(folder)
            env_file = posixpath.join(folder, env_file)
            found.append(Project(id=project_id(conn.host_key, folder, item["Name"], env_file), name=item["Name"],
                                 name_source=NameSource.containers, working_dir=folder, config_files=own, env_path=env_file, status=item["Status"]))
    return found, real


async def list_projects(conn: InstanceConnection) -> list[Project]:
    """What `docker compose ls -a` knows, the folder an admin set for this server, and folders opened by hand."""
    running, real = await _running(conn)
    found = {project.id: project for project in running}
    for pid, project in conn.projects.items():
        if pid in found or not project.config_files:
            continue
        twin = next((other for other in running if (other.name, other.working_dir) == (project.name, project.working_dir)
                     and set(other.config_files) == set(project.config_files)), None)
        if twin and twin.env_path == project.env_path:  # opened with its files, and now it runs: keep the id people use
            found.pop(twin.id, None)
            found[pid] = project.model_copy(update={"status": twin.status, "is_default": False,
                                                    "name_source": NameSource.containers})
        # After a deployment with another .env, `ls` reports that one. Then the entry with the default is outdated.
        elif not twin or project.env_path != default_env_path(project.working_dir):
            source = NameSource.previous if project.name_source == NameSource.containers else project.name_source
            found[pid] = project.model_copy(update={"status": None, "is_default": False, "name_source": source})
    main_dir, main_env = default_project(conn)
    if main_dir:
        here = [] if conn.compose_file else [
            project for project in running if main_dir in (project.working_dir, real.get(project.working_dir))]
        main = here[0] if len(here) == 1 else None
        if not main:
            try:
                folder = await _read_folder(conn, main_dir, main_env, conn.compose_file)
                main = _settle(conn, folder, running, real)
                main = next((project for project in here if project.name == main.name), main)
            except AppError as exc:
                if exc.info.code == ErrorCode.not_connected:
                    raise
                # Still listed: opening it (see load_state) tells what is wrong with this folder.
                name = conn.project_name or posixpath.basename(main_dir) or main_dir
                env_file = main_env or default_env_path(main_dir)
                main = Project(id=project_id(conn.host_key, main_dir, name, env_file, conn.compose_file or ""), name=name,
                               name_source=NameSource.server_default if conn.project_name else NameSource.folder,
                               working_dir=main_dir, config_files=[], env_path=env_file)
        # The same project may be in the list already. One entry stays, and it says whether it runs.
        same = [found.pop(pid) for pid in list(found) if pid == main.id or _same(found[pid], main)]
        status = main.status or next((project.status for project in same if project.status), None)
        found[main.id] = main.model_copy(update={"status": status, "is_default": True})
    conn.projects.clear()
    conn.projects.update(found)
    return sorted(found.values(), key=lambda project: (not project.is_default, project.name, project.working_dir))


def _same(one: Project, other: Project) -> bool:
    return (one.name, one.working_dir, one.env_path, set(one.config_files)) == (
        other.name, other.working_dir, other.env_path, set(other.config_files))


def _here(folder: Folder, running: list[Project], real: dict[str, str]) -> list[Project]:
    """What runs from this folder. With chosen compose files, what was made from those if there is any."""
    here = [project for project in running if {project.working_dir, real.get(project.working_dir)} & {folder.typed, folder.path}]
    if folder.chosen:
        here = [project for project in here if set(project.config_files) & set(folder.files)] or here
    return here


def _settle(conn: InstanceConnection, folder: Folder, running: list[Project], real: dict[str, str],
            wanted: str | None = None, *, plain: bool = False) -> Project:
    """Under which name; NameSource has the order. Another one than its containers have would start everything a second
    time next to them, so the name in use comes before every default. `plain`: as Compose without -p."""
    here = _here(folder, running, real)
    names = [project.name for project in here]
    defaults = [(conn.project_name, NameSource.server_default),
                (runtime.values.default_project_name, NameSource.app_default)]
    taken = {project.name for project in running}  # by other folders, when it gets to the defaults
    name, source = folder.own_name, folder.own_source
    if wanted:
        name, source = wanted, NameSource.typed
    elif names and not plain:
        name = next((option for option in (folder.own_name, *(default for default, _ in defaults)) if option in names), names[0])
        source = NameSource.containers
    elif source == NameSource.folder and not plain:
        name, source = next(((default, origin) for default, origin in defaults if default and default not in taken),
                            (name, source))
    if not name:
        raise AppError(ErrorCode.compose_invalid, f"Docker Compose cannot read the project in {folder.path}.",
                       detail=folder.error)
    # The folder as its containers know it: Compose compares these labels.
    path = next((project.working_dir for project in here if project.name == name), folder.path)
    env_path = folder.env_path
    if env_path == default_env_path(folder.path):
        env_path = default_env_path(path)
    chosen = ",".join(folder.files) if folder.chosen else ""
    return Project(id=project_id(conn.host_key, path, name, env_path, chosen), name=name, name_source=source,
                   working_dir=path, env_path=env_path, config_files=folder.files)


def default_project(conn: InstanceConnection) -> tuple[str | None, str | None]:
    """(folder, .env path) an admin set for this server."""
    folder, env_file = conn.project_dir, conn.env_path
    if not folder:
        return None, None
    folder = posixpath.normpath(folder)
    return folder, posixpath.normpath(posixpath.join(folder, env_file)) if env_file else None


async def get_project(conn: InstanceConnection, pid: str) -> Project:
    if pid not in conn.projects:
        await list_projects(conn)
    if project := conn.projects.get(pid):
        return project
    raise AppError(ErrorCode.not_found, "This project was not found on the server.",
                   hint="Go back to the project list, or open its folder by path.")


async def find_project(conn: InstanceConnection, name: str, working_dir: str, env_path: str | None = None,
                       files: list[str] | None = None) -> Project:
    """The project of an earlier deployment, with the .env and the compose files it used if they are known."""
    for attempt in range(2):
        if attempt:
            await list_projects(conn)
        same = [p for p in conn.projects.values() if (p.name, p.working_dir) == (name, working_dir) and p.config_files]
        if not same:
            continue
        exact = [p for p in same if env_path in (None, p.env_path) and (not files or p.config_files == files)]
        if exact:
            return max(exact, key=lambda p: p.status is not None)
        project = max(same, key=lambda p: (not files or p.config_files == files, p.status is not None))
        env_path, files = env_path or project.env_path, files or project.config_files
        pid = project_id(conn.host_key, working_dir, name, env_path,
                         "" if files == project.config_files else ",".join(files))
        conn.projects[pid] = project.model_copy(update={"id": pid, "env_path": env_path, "config_files": files})
        return conn.projects[pid]
    raise AppError(ErrorCode.not_found, f"The project {name} in {working_dir} was not found on the server.",
                   hint="Open its folder by path first.")


async def open_project(conn: InstanceConnection, path: str, env_file: str | None = None, compose_file: str | None = None,
                       name: str | None = None, *, plain: bool = False) -> Project:
    """A folder, or a compose file in it. Without `env_file`, a project that is already listed keeps its own."""
    folder = await _read_folder(conn, path, env_file, compose_file, must_exist=True)
    running, real = await _running(conn)
    project = _settle(conn, folder, running, real, name, plain=plain)
    await list_projects(conn)
    for known in conn.projects.values():
        if known.status and (known.name, known.working_dir) == (project.name, project.working_dir) and (
                not folder.chosen or set(known.config_files) == set(project.config_files)) and (
                not env_file or known.env_path == project.env_path):
            return known
    if known := conn.projects.get(project.id):  # the same, but the name may have been found in another way this time
        project = known.model_copy(update={"name_source": project.name_source})
    conn.projects[project.id] = project
    return project


async def project_names(conn: InstanceConnection, path: str, env_file: str | None = None,
                        compose_file: str | None = None) -> ProjectNames:
    """What the name would be, to show while somebody chooses."""
    folder = await _read_folder(conn, path, env_file, compose_file, must_exist=True)
    running, real = await _running(conn)
    automatic, without = (_settle(conn, folder, running, real, plain=plain) for plain in (False, True))
    return ProjectNames(automatic=ProjectName(name=automatic.name, source=automatic.name_source),
                        without=ProjectName(name=without.name, source=without.name_source),
                        existing=sorted({project.name for project in _here(folder, running, real)}))


async def compose_files(conn: InstanceConnection, path: str) -> list[str]:
    """To choose from. Any name can be a compose file, so what counts is that it has services."""
    result = await conn.runner.run(EMIT + f"""
cd {quote(posixpath.normpath(path))} 2>/dev/null || exit 3
for f in *.yml *.yaml; do [ -f "$f" ] && grep -qE '^["'"'"']?services["'"'"']?[[:space:]]*:' "$f" && echo "$f"; done | emit files 0
""", timeout=20)
    if result.exit_code == 3:
        raise AppError(ErrorCode.not_found, f"There is no folder {path} on the server.", hint="Check the path.")
    files = parse_sections(result)["files"].text.splitlines()
    return sorted(files, key=lambda file: (COMPOSE_FILES.index(file) if file in COMPOSE_FILES else 9, file))


async def _read_folder(conn: InstanceConnection, path: str, env_file: str | None = None, compose_file: str | None = None,
                       *, must_exist: bool = False) -> Folder:
    path = posixpath.normpath(path)
    wanted = [file.strip() for file in (compose_file or "").split(",") if file.strip()]
    result = await conn.runner.run(EMIT + CLEAN + f"""
p={quote(path)}; e={quote(env_file or "")}; file=
if [ -f "$p" ]; then file=${{p##*/}}; p=${{p%/*}}; fi
cd "${{p:-/}}" 2>/dev/null || exit 3
pwd -P | emit folder 0
echo "${{p:-/}}" | emit typed 0
if [ -f "${{e:-.env}}" ]; then emit env 0 <"${{e:-.env}}"; else e=${{e:+/dev/null}}; fi
set -- {" ".join(map(quote, wanted))}
if [ $# = 0 ] && [ -n "$file" ]; then set -- "$file"; fi
if [ $# -gt 0 ]; then
  echo | emit chosen 0
  for f do [ -f "$f" ] || printf '%s\n' "$f"; done | emit missing 0
elif [ -f "${{e:-.env}}" ] && grep -qE '^[[:space:]]*(export[[:space:]]+)?COMPOSE_FILE=.' "${{e:-.env}}"; then
  :  # Compose takes the files from there
else
  for f in {" ".join(COMPOSE_FILES)}; do
    [ -f "$f" ] || continue
    set -- "$f"
    for o in "${{f%.*}}.override.yaml" "${{f%.*}}.override.yml"; do [ -f "$o" ] && set -- "$f" "$o" && break; done
    break
  done
fi
if [ $# -gt 0 ]; then
  printf '%s\n' "$@" | emit files 0
  grep -hE '^["'"'"']?name["'"'"']?[[:space:]]*:' "$@" 2>/dev/null | emit named 0
fi
n=$#; while [ $n -gt 0 ]; do f=$1; shift; set -- "$@" -f "$f"; n=$((n-1)); done
clean docker compose ${{e:+--env-file "$e"}} --project-directory . "$@" config --no-interpolate --format json \
  >"$T/o" 2>"$T/e"; emit config $? <"$T/o"
emit error 0 <"$T/e"
""", timeout=30)
    if result.exit_code == 3:
        raise AppError(ErrorCode.not_found, f"There is no folder {path} on the server.", hint=PATH_HINT)
    sections = parse_sections(result)
    if "folder" not in sections:
        raise docker_error(result.stderr)
    folder = sections["folder"].text.removesuffix("\n")
    if missing := sections["missing"].text.splitlines() if "missing" in sections else []:
        raise AppError(ErrorCode.not_found, f"There is no compose file {missing[0]} in {folder}.",
                       hint="Check the name. A relative path starts at the project folder.")
    env_path = posixpath.normpath(posixpath.join(folder, env_file)) if env_file else default_env_path(folder)
    if must_exist and env_file and "env" not in sections:
        raise AppError(ErrorCode.not_found, f"There is no .env file at {env_path} on the server.",
                       hint="Check the path. A relative path starts at the project folder.")
    env = env_parser.parse(env_parser.decode(sections["env"].data)) if "env" in sections else EnvFile("")
    values = env.values()
    files = sections["files"].text.splitlines() if "files" in sections else []
    if not files and values.get("COMPOSE_FILE"):
        files = values["COMPOSE_FILE"].split(values.get("COMPOSE_PATH_SEPARATOR") or ":")
    if not files:
        raise AppError(ErrorCode.compose_invalid, f"There is no compose file in {folder}.",
                       hint=PATH_HINT)
    plain = re.sub(r"[^a-z0-9_-]", "", posixpath.basename(folder).lower()).lstrip("_-")
    try:
        name = json.loads(sections["config"].data)["name"]
    except (KeyError, ValueError):
        name = values.get("COMPOSE_PROJECT_NAME") or plain
    in_file = bool(sections["named"].text.strip()) if "named" in sections else False
    source = (NameSource.env if values.get("COMPOSE_PROJECT_NAME") else
              NameSource.file if in_file or name != plain else NameSource.folder)
    return Folder(typed=sections["typed"].text.removesuffix("\n"), path=folder, env_path=env_path,
                  files=[posixpath.normpath(posixpath.join(folder, file)) for file in files], own_name=name,
                  own_source=source, chosen="chosen" in sections,
                  error=(Redactor(env)(sections["error"].text)[-2000:] or None) if "error" in sections else None)


def docker_error(text: str) -> AppError:
    text = text.strip()[-2000:]
    if re.search(r"not a docker command|unknown shorthand flag|docker: not found|not found.*docker", text):
        return AppError(ErrorCode.docker_unavailable, "Docker Compose is not installed on this server.",
                        hint="Install Docker with its Compose plugin.", detail=text or None)
    return AppError(ErrorCode.docker_unavailable, "Docker did not answer on this server.",
                    hint="Check that the Docker service is running.", detail=text or None)


def containers_script(project_name: str) -> str:
    """Emits what read_containers needs."""
    ours = quote(f"label={LABEL}project={project_name}")
    return f"""
docker ps -a --no-trunc --filter {ours} --format '{{{{.ID}}}} {{{{.Status}}}}' >"$T/o" 2>"$T/e"; emit ps $? <"$T/o"
emit ps_error 0 <"$T/e"
ids=$(cut -d' ' -f1 "$T/o")
if [ -n "$ids" ]; then docker inspect --format {quote(CONTAINER_FORMAT)} $ids 2>/dev/null | emit containers 0; fi
"""


# --- reading one project ----------------------------------------------------------


async def load_state(conn: InstanceConnection, project: Project) -> ServerState:
    if not project.config_files:  # the admin's folder could not be opened: say why, unless it was fixed meanwhile
        folder = await _read_folder(conn, project.working_dir, project.env_path, conn.compose_file)
        running, real = await _running(conn)
        project = _settle(conn, folder, running, real).model_copy(
            update={"id": project.id, "is_default": True})
        conn.projects[project.id] = project
    env_file = quote(project.env_path)
    files = "\n".join(f'cat {quote(file)} 2>/dev/null | emit file{index} 0'
                      for index, file in enumerate(project.config_files))
    result = await conn.runner.run(EMIT + CLEAN + f"""
cd {quote(project.working_dir)} || exit 3
if [ -f {env_file} ]; then {compose(project)} config --no-interpolate --format json
else {compose(project, env_file="/dev/null")} config --no-interpolate --format json; fi >"$T/o" 2>"$T/e"; code=$?
emit config $code <"$T/o"; emit error 0 <"$T/e"
if [ $code != 0 ]; then
{files or ":"}
fi
if [ -f {env_file} ]; then emit env 0 <{env_file}; fi
{containers_script(project.name)}
docker ps -a --filter label={LABEL}project --format {quote(OWNERS)} 2>/dev/null | sort -u | emit owners 0
h=$(pwd -P)
docker ps -a --filter label={LABEL}project --format '{{{{.Label "{LABEL}project.working_dir"}}}}' 2>/dev/null | sort -u |
  while IFS= read -r d; do [ "$(readlink -f "$d")" = "$h" ] && printf '%s\n' "$d"; done | emit links 0
""", timeout=45)
    if result.exit_code == 3:
        raise AppError(ErrorCode.not_found, f"There is no folder {project.working_dir} on the server.",
                       hint=PATH_HINT)
    sections = parse_sections(result)
    if "ps" not in sections or sections["ps"].code:
        raise docker_error(sections["ps_error"].text if "ps_error" in sections else result.stderr)
    data = sections["env"].data if "env" in sections else b""
    env = env_parser.parse(env_parser.decode(data))
    config = _read_config(sections, env)
    containers = read_containers(sections)
    overrides = await _own_mappings(conn.host_key, project)
    state = build_state(project, env, config, containers, overrides, sha256=hashlib.sha256(data).hexdigest(),
                        exists="env" in sections)
    owners = [json.loads(line) for line in sections["owners"].text.splitlines()] if "owners" in sections else []
    links = sections["links"].text.splitlines() if "links" in sections else []  # other ways to write this folder
    owners = [[name, project.working_dir if folder in links else folder, service] for name, folder, service in owners]
    state.name_conflict, warnings = check_name(project, state.services, owners, await _last_name(conn.host_key, project))
    state.info.warnings[:0] = warnings
    for name in await _stopped_here(conn.host_key, project):
        if name in state.services:
            state.services[name].stopped_here = True
    return state


def check_name(project: Project, services: Iterable[str], owners: Iterable[list[str]],
               last: str | None = None) -> tuple[NameConflict | None, list[str]]:
    """What goes wrong when `-p` is not the name the containers have. `owners`: project, folder, service. `last`: under
    which name this app deployed the folder most recently."""
    services, others, folders, ours = set(services), {}, {}, False
    for name, folder, service in owners:
        if service not in services:
            continue
        if folder == project.working_dir:
            if name == project.name:
                ours = True
            else:
                others.setdefault(name, set()).add(service)
        elif name == project.name:
            folders.setdefault(folder, set()).add(service)
    conflict, found = None, []
    if others and not ours:
        name = max(sorted(others), key=lambda name: len(others[name]))
        conflict = NameConflict(name=name, second_copy=True, message=(
            f"The containers of this folder have the project name {name}, but {project.name} is open. A deploy would start "
            f"a second copy of them next to the existing ones. Its named volumes start empty."))
    elif not others and not ours and last and last != project.name:
        conflict = NameConflict(name=last, second_copy=False, message=(
            f"This folder was last deployed under the project name {last}, and has no containers now. As {project.name}, "
            f"its named volumes start empty. Data in the volumes of {last}, such as a database, stays on the server but is not used."))
    for name, names in sorted(others.items()):
        if not conflict or name != conflict.name:
            found.append(f"This folder also has containers under the project name {name} ({', '.join(sorted(names))}). "
                         f"This page only works with those of {project.name}.")
    for folder, names in sorted(folders.items()):
        found.append(
            f"{folder} uses the project name {project.name} as well, and both have {', '.join(sorted(names))}. Docker Compose "
            f"takes them for the same service, so a deploy here replaces the container of the other folder.")
    return conflict, found


async def _last_name(host_key: str, project: Project) -> str | None:
    """Under which name this app last started something from this folder and these compose files."""
    try:
        async with Db() as db:
            rows = await db.execute(
                select(Deployment.project, Deployment.config_files)
                .where(Deployment.host_key == host_key, Deployment.working_dir == project.working_dir,
                       Deployment.state == "succeeded", Deployment.kind.in_(("deploy", "deploy_all", "rollback")))
                .order_by(Deployment.started_at.desc()).limit(20))
            return next((name for name, files in rows if not files or set(files) & set(project.config_files)), None)
    except Exception:  # noqa: BLE001 - only a warning depends on it
        return None


async def _stopped_here(host_key: str, project: Project) -> set[str]:
    """Services whose most recent successful action in this app was `stop`."""
    try:
        async with Db() as db:
            rows = await db.execute(
                select(Deployment.kind, Deployment.services)
                .where(Deployment.host_key == host_key, Deployment.project == project.name,
                       Deployment.working_dir == project.working_dir, Deployment.state == "succeeded")
                .order_by(Deployment.started_at.desc()).limit(100))
            last: dict[str, str] = {}
            for kind, services in rows:
                for name in services:
                    last.setdefault(name, kind)
            return {name for name, kind in last.items() if kind == "stop"}
    except Exception:  # noqa: BLE001 - only makes the status less precise
        return set()


class _ComposeLoader(yaml.SafeLoader):
    pass


_ComposeLoader.add_multi_constructor("!", lambda loader, suffix, node: None)  # !reset, !override


def _read_config(sections: dict[str, Section], env: EnvFile) -> dict:
    if sections["config"].code == 0:
        return json.loads(sections["config"].data)
    # Old Compose versions, or a file it refuses: the images can still be read from the YAML itself.
    services: dict[str, dict] = {}
    index = 0
    while section := sections.get(f"file{index}"):
        index += 1
        try:
            content = yaml.load(section.data, _ComposeLoader)
            for name, value in content["services"].items():
                services.setdefault(str(name), {}).update({k: v for k, v in (value or {}).items() if v is not None})
        except (yaml.YAMLError, KeyError, TypeError, AttributeError, ValueError):
            continue
    if services:
        return {"services": services}
    raise AppError(ErrorCode.compose_invalid, "Docker Compose cannot read this project's files.",
                   hint="Fix the compose file on the server, then reload.",
                   detail=Redactor(env)(sections["error"].text)[-2000:] or None)


def read_containers(sections: dict[str, Section]) -> dict[str, list[ContainerState]]:
    status = dict(line.split(" ", 1) for line in sections["ps"].text.splitlines() if " " in line)
    containers: dict[str, list[ContainerState]] = {}
    for line in sections["containers"].text.splitlines() if "containers" in sections else []:
        item = json.loads(line)
        labels, state = item["labels"] or {}, item["state"]
        if labels.get(f"{LABEL}oneoff") == "True":
            continue
        containers.setdefault(labels.get(f"{LABEL}service", ""), []).append(ContainerState(
            id=item["id"], name=item["name"].lstrip("/"), image_id=item["image_id"], ref=item["ref"],
            state=state["Status"], health=(state.get("Health") or {}).get("Status") or None,
            exit_code=state["ExitCode"], restarts=item["restarts"] or 0, policy=item["policy"] or "no",
            started_at=state["StartedAt"], status_text=status.get(item["id"], state["Status"]),
            trouble=bool(state.get("OOMKilled") or state.get("Error")),
            files=tuple(filter(None, (labels.get(f"{LABEL}project.config_files") or "").split(","))),
        ))
    return containers


@dataclass(frozen=True)
class Override:
    """An own mapping. It decides where tags are looked up; Docker still pulls what the compose file says."""

    env_var: str
    repo: str
    source: MappingSource
    service_name: str | None = None  # None: every service that uses the variable
    display_name: str | None = None
    id: int | None = None


def override_for(overrides: Sequence[Override], env_var: str | None, service: str) -> Override | None:
    return next((item for item in overrides if env_var and item.env_var == env_var
                 and item.service_name in (None, service)), None)


def rank_overrides(rows: Iterable[MappingOverride], host_key: str, working_dir: str) -> list[Override]:
    """The ones that apply here. This project beats the whole server, which beats every server."""
    scopes = {(host_key, working_dir): MappingSource.project, (host_key, ""): MappingSource.server,
              ("", ""): MappingSource.everywhere}
    found = [Override(row.env_var, row.repo, scope, row.service_name, row.display_name, row.id)
             for row in rows if (scope := scopes.get((row.host_key, row.working_dir)))]
    return sorted(found, key=lambda item: list(scopes.values()).index(item.source))


async def _own_mappings(host_key: str, project: Project) -> list[Override]:
    rows: list[MappingOverride] = []
    try:
        async with Db() as db:
            rows = list(await db.scalars(select(MappingOverride).where(
                MappingOverride.host_key.in_([host_key, ""]),
                MappingOverride.working_dir.in_([project.working_dir, ""]))))
    except Exception as exc:  # noqa: BLE001 - the page must keep working without the database
        log.warning("own mappings were not read: %s", type(exc).__name__)
    return rank_overrides(rows, host_key, project.working_dir) + file_overrides(project.name)


def file_overrides(project_name: str) -> list[Override]:
    try:
        entries = json.loads(settings.service_mapping_path.read_text("utf-8"))["services"]
        return [Override(entry["env_var"], entry["repo"], MappingSource.file, entry.get("service_name"),
                         entry.get("display_name")) for entry in entries
                if entry.get("project") in (None, project_name) and re.fullmatch(REPO_PATTERN, entry["repo"])]
    except (OSError, ValueError, KeyError, TypeError):
        return []


async def _remember(host_key: str, project: Project, state: ServerState) -> None:
    """For the Mapping page of the admin panel."""
    found = [FoundService(name=item.name, tag_source=item.tag_source, env_var=item.env_var,
                          image_line=item.image_line, repo=item.found_repo).model_dump(mode="json")
             for item in (entry.service for entry in state.services.values())]
    values = {"config_files": project.config_files, "services": found, "seen_at": func.now()}
    try:
        async with Db() as db, db.begin():
            await db.execute(
                insert(ComposeSnapshot)
                .values(host_key=host_key, working_dir=project.working_dir, project=project.name, **values)
                .on_conflict_do_update(index_elements=["host_key", "working_dir", "project"], set_=values))
    except Exception as exc:  # noqa: BLE001 - only the admin panel misses it
        log.warning("mappings found in a compose file were not stored: %s", type(exc).__name__)


def build_state(project: Project, env: EnvFile, config: dict, containers: dict[str, list[ContainerState]],
                overrides: Sequence[Override] = (), *, sha256: str = "", exists: bool = True) -> ServerState:
    """Pure: everything the UI shows about a project, from what the server returned."""
    values = env.values()
    warnings = [f"Line {number} of the .env file is not valid. Docker Compose will refuse the whole file."
                for number in env.bad_lines]
    profiles = set((values.get("COMPOSE_PROFILES") or "").split(","))
    services: dict[str, ServiceState] = {}
    using: dict[str, list[str]] = {}
    images: dict[str, bool] = {}
    public = set()

    for name, item in sorted((config.get("services") or {}).items()):
        item = item or {}
        template = str(item.get("image") or "")
        built = bool(item.get("build"))
        public |= template_vars(template)
        ref = env_parser.interpolate(template, values.get) or f"{project.name}-{name}"
        image = split_ref(ref)
        env_var, whole = find_tag_var(template, env) or (None, False)
        if env_var:
            using.setdefault(env_var, []).append(name)
            images[env_var] = whole
            source = TagSource.env_image if whole else TagSource.env
        else:
            source = TagSource.fixed
            if (span := tag_span(template)) and template_vars(template[slice(*span)]):
                warnings.append(f"The tag of {name} is put together from several parts, so it cannot be changed here.")
        tag = image.digest if image.digest and not image.tag else image.tag
        if tag is None and template and not env_var:
            tag = "latest"
        if env_var and not whole:
            tag = values.get(env_var) or tag
        if tag is not None and not image.digest and not re.fullmatch(TAG_PATTERN, tag):
            tag = None
        if env_var and tag is None:
            warnings.append(f"{env_var} is used by {name} but has no valid tag in the .env file.")
        override = override_for(overrides, env_var, name)
        found_repo = image.repo if template else None
        own = containers.get(name, [])
        running = next((c for c in own if c.state == "running"), own[0] if own else None)
        running_ref = split_ref(running.ref) if running and not running.ref.startswith("sha256:") else None
        replicas = item.get("scale", (item.get("deploy") or {}).get("replicas"))
        wanted = set(item.get("profiles") or [])
        services[name] = ServiceState(
            Service(
                name=name,
                display_name=(override and override.display_name) or re.sub(r"[-_]+", " ", name).capitalize(),
                repo=override.repo if override else found_repo,
                tag_source=TagSource.build if built else source,
                env_var=env_var,
                tag=tag if template else None,
                running_tag=(running_ref.tag or running_ref.digest or "latest") if running_ref and template else None,
                containers=[_summary(container) for container in own],
                image_line=template or None,
                found_repo=found_repo,
                mapping=override.source if override else MappingSource.compose,
            ),
            ref=ref, build=built, containers=own,
            optional=bool(wanted) and not wanted & profiles and "*" not in profiles and not own,
            may_be_absent=replicas is not None and not (isinstance(replicas, int) and replicas > 0),
        )

    tag_vars = {}
    for var, names in using.items():
        tag_vars[var] = TagVar(var, images[var], tuple(names), services[names[0]].service.repo)
        for name in names:
            services[name].service.shares_tag_with = [other for other in names if other != name]
        entries = [entry for entry in env.entries if entry.key == var]
        if len(entries) > 1:
            warnings.append(f"{var} is set {len(entries)} times. The last one, on line {entries[-1].line}, counts.")
        if entries and not entries[-1].quote and re.search(r"\s#", entries[-1].raw):
            warnings.append(f"Docker Compose reads the comment behind {var} as part of the tag, because there is "
                            "a tab before the #. Changing the tag here replaces both.")
    unmapped = []
    for var in dict.fromkeys(entry.key for entry in env.entries):
        if var in tag_vars or var in public or not TAG_LIKE.search(var):
            continue
        value = values[var]
        whole = "/" in value or ":" in value
        tag = split_ref(value).tag if whole else value
        if tag and re.fullmatch(TAG_PATTERN, tag) and env.get(var).editable:
            if whole and not re.fullmatch(REPO_PATTERN, split_ref(value).repo):
                continue
            tag_vars[var] = TagVar(var, whole)
            unmapped.append(UnmappedVar(env_var=var, tag=tag))

    if not exists:
        warnings.insert(0, f"There is no .env file at {project.env_path}. If it is somewhere else, open the project "
                           "again with the right path, or ask an admin to set it for this server.")
    known = "\n".join([project.name, project.working_dir, *services, *(state.ref for state in services.values())])
    info = EnvFileInfo(path=project.env_path, sha256=sha256, exists=exists, warnings=list(dict.fromkeys(warnings)))
    return ServerState(project, env, info, services, tag_vars, Redactor(env, public | set(tag_vars), known), unmapped)


def _summary(container: ContainerState) -> ContainerSummary:
    ref = split_ref(container.ref)
    return ContainerSummary(id=container.id, name=container.name, state=container.state, health=container.health,
                            status_text=container.status_text, running_tag=ref.tag)


async def services_view(conn: InstanceConnection, project: Project) -> ServicesView:
    state = await load_state(conn, project)
    await _remember(conn.host_key, project, state)
    return ServicesView(project=state.project, name_conflict=state.name_conflict, env=state.info, unmapped=state.unmapped,
                        services=[item.service for item in state.services.values()])
