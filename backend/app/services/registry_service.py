"""What the registry has, asked from the server itself with root's own `docker login`."""

import hashlib
import json
import re
import time
from collections.abc import Iterable
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from shlex import quote

from app.config import settings
from app.errors import AppError
from app.schemas import (
    ErrorCode,
    ServiceStatus,
    ServiceStatusInfo,
    TagCheck,
    TagCheckResult,
    TagList,
)
from app.services.compose_service import ServerState, ServiceState, make_ref, split_ref
from app.services.shell import EMIT, Section, parse_sections
from app.ssh.session_manager import InstanceConnection

PER_IMAGE_SECONDS = 15
PARALLEL = 8
MAX_TAGS = 5000

# The registries Docker itself treats as insecure, and private CAs from /etc/docker/certs.d, which
# crane and skopeo would not know about.
REGISTRY_SETUP = """
insecure=" $(docker info --format '{{range $k, $v := .RegistryConfig.IndexConfigs}}{{if not $v.Secure}}\
{{$k}} {{end}}{{end}}' 2>/dev/null) "
flags_for() {
  flag=
  case "$insecure" in *" $1 "*) flag=--insecure ;; esac
  if [ -d "/etc/docker/certs.d/$1" ]; then export SSL_CERT_DIR="/etc/docker/certs.d/$1"; fi
}
have() { command -v "$1" >/dev/null 2>&1; }
"""

# Results: @tool, @digest<n>, @error<n>, @child<n> (manifest for this server's platform), @local<n>
CHECK = REGISTRY_SETUP + """
if have crane; then tool=crane
elif docker buildx version >/dev/null 2>&1; then tool=buildx
else tool=manifest; fi
printf %s $tool | emit tool 0
arch=$(docker version --format '{{.Server.Arch}}' 2>/dev/null)
remote() {
  n=$1 ref=$2 out="$T/$1.out" err="$T/$1.err"
  flags_for "$3"
  case $tool in
    crane) timeout SECONDS crane digest $flag "$ref" >"$out" 2>"$err"; code=$? ;;
    buildx) timeout SECONDS docker buildx imagetools inspect "$ref" >"$out" 2>"$err"; code=$? ;;
  esac
  if [ $tool = manifest ] || { [ $tool = buildx ] && [ $code != 0 ] && [ -n "$flag" ]; }; then
    timeout SECONDS docker manifest inspect $flag "$ref" >"$out" 2>"$err"; code=$?
  fi
  { emit digest$n $code <"$out"; emit error$n 0 <"$err"; } >"$T/$n.result"
  [ $code = 0 ] || return 0
  digest=$(grep -o 'sha256:[0-9a-f]*' "$out" | head -n 1)
  case "$(docker image inspect --format '{{json .RepoDigests}}' "$ref" 2>/dev/null)" in *"${digest:-none}"*) return 0 ;; esac
  case $tool in
    crane) timeout SECONDS crane manifest $flag --platform "linux/${arch:-amd64}" "$ref" 2>/dev/null ;;
    buildx) timeout SECONDS docker buildx imagetools inspect --raw "$ref" 2>/dev/null ;;
  esac >"$out" && emit child$n 0 <"$out" >>"$T/$n.result"
}
""".replace("SECONDS", str(PER_IMAGE_SECONDS))


@dataclass(frozen=True)
class LocalImage:
    id: str
    digests: frozenset[str] = frozenset()  # from RepoDigests

    def digest(self) -> str | None:
        return min(self.digests, default=None)


@dataclass(frozen=True)
class Remote:
    result: TagCheckResult
    digest: str | None = None
    message: str | None = None
    # The same image under another name: this platform's manifest digest and its config digest. Docker's
    # overlay2 store uses the config digest as image id, the containerd store the manifest or index digest.
    same_as: frozenset[str] = frozenset()

    def matches(self, local: LocalImage) -> bool:
        return self.digest in local.digests or bool(self.same_as & (local.digests | {local.id}))


# --- reading registry errors -----------------------------------------------------

UNREACHABLE = re.compile(
    r"dial tcp|no such host|i/o timeout|deadline exceeded|timed? ?out|connection (refused|reset)|network is unreachable"
    r"|no route to host|x509|tls:|certificate|http response to https|server misbehaving|unexpected eof|\bEOF\b"
    r"|too ?many ?requests|rate limit|\b(429|500|502|503|504)\b", re.IGNORECASE)
AUTH = re.compile(
    r"unauthori[sz]ed|authentication required|no basic auth|access denied|\bdenied\b|forbidden|insufficient_scope"
    r"|failed to authorize|authorization (failed|token has expired)|docker-credential|getting credentials"
    r"|status(?: code)?:? (401|403)|\b(401|403) ", re.IGNORECASE)
NOT_FOUND = re.compile(
    r"manifest[_ ]unknown|name[_ ]unknown|not[_ ]found|no such manifest|does not exist|tag invalid|\b404\b", re.IGNORECASE)


def classify_error(text: str, exit_code: int = 1) -> TagCheckResult:
    # crane first prints a note about a failed HEAD request; only its last line is the real error.
    text = "\n".join(re.findall(r"^Error: .*", text, re.MULTILINE)) or text
    if exit_code in (124, 137, 143):
        return TagCheckResult.unreachable
    # Order matters: "lookup x: no such host" is not a missing tag, and Docker Hub answers "denied:
    # repository does not exist or may require login" for both, where logging in is the useful advice.
    if UNREACHABLE.search(text):
        return TagCheckResult.unreachable
    if AUTH.search(text):
        return TagCheckResult.auth_required
    if NOT_FOUND.search(text):
        return TagCheckResult.not_found
    return TagCheckResult.unreachable


def clean_error(text: str) -> str:
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    text = re.sub(r"^\d{4}/\d\d/\d\d \d\d:\d\d:\d\d ", "", lines[-1]) if lines else "No answer in time."
    text = re.sub(r"//[^/@\s]+@", "//", text)
    return re.sub(r"\?[^\s\":]+", "", text)[:400]


# --- asking ---------------------------------------------------------------------

_cache: dict[tuple[str, str], tuple[float, Remote]] = {}
_tag_cache: dict[tuple[str, str], tuple[float, TagList]] = {}


def forget(host_key: str) -> None:
    for cache in (_cache, _tag_cache):
        for key in [key for key in cache if key[0] == host_key]:
            del cache[key]


def registry_host(ref: str) -> str:
    first, slash, _ = ref.partition("/")
    return first if slash and ("." in first or ":" in first or first == "localhost") else "docker.io"


async def lookup(conn: InstanceConnection, refs: Iterable[str], *, refresh: bool = False,
                 local: Iterable[str] = ()) -> tuple[dict[str, Remote], dict[str, LocalImage]]:
    """Ask the registry about `refs`, and the local Docker about `local`, in one go."""
    refs, local = list(dict.fromkeys(refs)), list(dict.fromkeys(local))
    now, known = time.monotonic(), {}
    if not refresh:
        for ref in refs:
            at, remote = _cache.get((conn.host_key, ref), (0.0, None))
            if remote and now - at < settings.registry_cache_seconds:
                known[ref] = remote
    ask = [ref for ref in refs if ref not in known]
    lines = [EMIT]
    if ask:
        lines.append(CHECK)
        for index, ref in enumerate(ask):
            lines.append(f"remote {index} {quote(ref)} {quote(registry_host(ref))} &")
            if index % PARALLEL == PARALLEL - 1:
                lines.append("wait")
        lines.append('wait; cat "$T"/*.result')
    for index, ref in enumerate(local):
        lines.append(f"docker image inspect --format '{{{{json .Id}}}} {{{{json .RepoDigests}}}}' {quote(ref)} "
                     f'>"$T/l" 2>/dev/null; emit local{index} $? <"$T/l"')
    if ask or local:
        batches = -(-len(ask) // PARALLEL)
        result = await conn.runner.run("\n".join(lines), timeout=30 + batches * 2 * PER_IMAGE_SECONDS)
        sections = parse_sections(result)
    images = {}
    for index, ref in enumerate(local):
        section = sections.get(f"local{index}")
        if section and section.code == 0:
            image_id, _, digests = section.text.partition(" ")
            images[ref] = LocalImage(json.loads(image_id), frozenset(
                item.partition("@")[2] for item in json.loads(digests) or []))
    for index, ref in enumerate(ask):
        known[ref] = remote = read_remote(sections, index)
        if remote.result in (TagCheckResult.exists, TagCheckResult.not_found):
            _cache[conn.host_key, ref] = now, remote
        else:
            _cache.pop((conn.host_key, ref), None)
    return known, images


def read_remote(sections: dict[str, Section], index: int) -> Remote:
    section = sections.get(f"digest{index}")
    if not section:
        return Remote(TagCheckResult.unreachable, message="The registry could not be asked.")
    if section.code:
        error = sections[f"error{index}"].text if f"error{index}" in sections else ""
        return Remote(classify_error(error, section.code), message=clean_error(error))
    if sections["tool"].text == "manifest" or section.text.lstrip().startswith("{"):
        # `docker manifest inspect` proves the tag exists, but does not tell the digest.
        return Remote(TagCheckResult.exists, message="Install crane to see whether this tag has a newer image.")
    match = re.search(r"^(?:Digest:\s+)?(sha256:[0-9a-f]{64})\s*$", section.text, re.MULTILINE)
    remote = Remote(TagCheckResult.exists, match and match[1])
    if child := sections.get(f"child{index}"):
        remote = replace(remote, same_as=same_images(child.data))
    return remote


def same_images(manifest: bytes) -> frozenset[str]:
    """From this platform's manifest (crane), or from the raw index (buildx)."""
    try:
        content = json.loads(manifest)
    except ValueError:
        return frozenset()
    if "manifests" in content:
        real = [item["digest"] for item in content["manifests"]
                if (item.get("platform") or {}).get("os") != "unknown"]
        # With several platforms we cannot tell which one is ours, so only a single one is safe to use.
        return frozenset(real) if len(real) == 1 else frozenset()
    config = (content.get("config") or {}).get("digest")
    return frozenset({f"sha256:{hashlib.sha256(manifest).hexdigest()}"} | ({config} if config else set()))


async def check_tag(conn: InstanceConnection, repo: str, tag: str, *, refresh: bool = False) -> TagCheck:
    ref = make_ref(repo, tag)
    remote = (await lookup(conn, [ref], refresh=refresh))[0][ref]
    return TagCheck(repo=repo, tag=tag, result=remote.result, digest=remote.digest, message=remote.message)


def registry_error(result: TagCheckResult, name: str, message: str | None, repo: str) -> AppError:
    host = registry_host(repo)
    if result == TagCheckResult.not_found:
        return AppError(ErrorCode.tag_not_found, f"{name} does not exist in the registry.",
                        hint="Check the tag, or wait until its build has finished.", detail=message)
    if result == TagCheckResult.auth_required:
        return AppError(ErrorCode.registry_login_required, f"The registry {host} wants a login to read {name}.",
                        hint=f"Open the terminal and run: docker login {host}", detail=message)
    return AppError(ErrorCode.registry_unreachable, f"The registry {host} could not be reached from the server.",
                    hint="Try again in a moment.", detail=message)


async def verify(conn: InstanceConnection, refs: Iterable[str]) -> None:
    """Raises unless every image exists. All missing ones are named at once."""
    remotes, _ = await lookup(conn, refs, refresh=True)
    for result in (TagCheckResult.not_found, TagCheckResult.auth_required, TagCheckResult.unreachable):
        if found := [ref for ref, remote in remotes.items() if remote.result == result]:
            error = registry_error(result, ", ".join(found), remotes[found[0]].message, split_ref(found[0]).repo)
            error.info.message += " Nothing was changed."
            raise error


# --- tags --------------------------------------------------------------------------


async def list_tags(conn: InstanceConnection, repo: str, *, refresh: bool = False) -> TagList:
    key = (conn.host_key, repo)
    at, cached = _tag_cache.get(key, (0.0, None))
    if cached and not refresh and time.monotonic() - at < settings.registry_cache_seconds:
        return cached
    name = quote(repo)
    result = await conn.runner.run(EMIT + REGISTRY_SETUP + f"""
flags_for {quote(registry_host(repo))}
if have crane; then timeout 45 crane ls $flag {name} >"$T/o" 2>"$T/e"; code=$?
elif have skopeo; then timeout 45 skopeo list-tags ${{flag:+--tls-verify=false}} docker://{name} >"$T/o" 2>"$T/e"; code=$?
else exit 4; fi
emit tags $code <"$T/o"; emit error 0 <"$T/e"
""", timeout=60)
    if result.exit_code == 4:
        raise AppError(ErrorCode.tag_listing_unavailable, "crane is not installed on this server, so tags cannot be listed.",
                       hint="Install crane, or type the tag by hand. Typed tags are still checked.")
    sections = parse_sections(result)
    if "tags" not in sections or sections["tags"].code:
        error = sections["error"].text if "error" in sections else result.stderr
        raise registry_error(classify_error(error, sections["tags"].code if "tags" in sections else 1),
                             repo, clean_error(error), repo)
    text = sections["tags"].text
    tags = json.loads(text)["Tags"] if text.lstrip().startswith("{") else text.split()
    listed = TagList(repo=repo, tags=sort_tags(tags)[:MAX_TAGS], total=len(tags))
    _tag_cache[key] = time.monotonic(), listed
    return listed


VERSION = re.compile(r"(?:v\d+|\d+(?=\.\d))((?:\.\d+)*)(.*)", re.IGNORECASE)


def _natural(text: str) -> list[tuple[int, int, str]]:
    # Numbers sort below words, as semver wants for pre-release parts: rc.1 < rc.2 < rc.10.
    return [(0, int(part), "") if part.isdigit() else (1, 0, part.lower()) for part in re.findall(r"\d+|[^\d]+", text)]


def _version_key(tag: str) -> tuple | None:
    match = VERSION.fullmatch(tag)
    if not match or (match[2] and match[2][0] not in "-+_."):
        return None
    numbers = [int(number) for number in re.findall(r"\d+", tag[: match.start(2)])]
    while numbers and numbers[-1] == 0:
        numbers.pop()
    # v1.2.0 above v1.2.0-rc.1, while a build suffix such as +5 is newer than none.
    return numbers, 0 if match[2] and match[2][0] != "+" else 1, _natural(match[2]), tag


def sort_tags(tags: Iterable[str]) -> list[str]:
    """Versions first, newest first; then everything else in natural descending order."""
    tags = set(tags)
    versions = {tag: key for tag in tags if (key := _version_key(tag))}
    return (sorted(versions, key=versions.__getitem__, reverse=True)
            + sorted(tags - versions.keys(), key=lambda tag: (_natural(tag), tag), reverse=True))


# --- status ------------------------------------------------------------------------


def decide(item: ServiceState, local: LocalImage | None, remote: Remote | None) -> tuple[ServiceStatus, str | None]:
    """Pure. What is known without the registry goes first, except that a missing tag beats everything."""
    service, containers = item.service, item.containers
    active = [container for container in containers if container.state == "running" or container.completed]
    if remote and remote.result == TagCheckResult.not_found:
        return ServiceStatus.tag_missing, f"The registry has no {service.tag} for {service.repo}."
    if not item.build and service.tag is None:
        return ServiceStatus.unknown, "No usable tag is set."
    if item.stopped:
        return ServiceStatus.stopped, None
    if containers and service.tag is not None and any(is_other_image(item, container.ref) for container in containers):
        return ServiceStatus.saved_not_deployed, None
    if not local and not (item.build and active):
        return ServiceStatus.not_pulled, "Not built yet." if item.build else None
    if not item.optional and len(active) < max(1, len(containers)) and not (item.may_be_absent and not containers):
        some = f"{len(active)} of {len(containers)} containers are running." if active else None
        return ServiceStatus.not_running, some
    exists = remote and remote.result == TagCheckResult.exists
    if exists and remote.digest and local and not remote.matches(local):
        return ServiceStatus.update_available, None
    if local and any(container.image_id != local.id for container in containers):
        return ServiceStatus.restart_needed, None
    finished = bool(containers) and all(container.completed for container in containers)
    if item.build:
        return ServiceStatus.finished if finished else ServiceStatus.built_locally, None
    if remote and remote.result == TagCheckResult.auth_required:
        return ServiceStatus.login_required, remote.message
    if finished:  # "up to date" would sound as if it runs
        return ServiceStatus.finished, None
    if remote and remote.result == TagCheckResult.unreachable:
        return ServiceStatus.registry_unreachable, remote.message
    if not exists or not remote.digest:
        return ServiceStatus.unknown, remote.message if remote else None
    return ServiceStatus.up_to_date, "Runs only on request (profile)." if item.optional else None


def is_other_image(item: ServiceState, container_ref: str) -> bool:
    if container_ref.startswith("sha256:"):
        return False  # its tag has moved to a newer image; that is "restart needed"
    wanted, actual = split_ref(item.ref), split_ref(container_ref)
    return (wanted.repo, wanted.tag or "latest", wanted.digest) != (actual.repo, actual.tag or "latest", actual.digest)


async def statuses(conn: InstanceConnection, state: ServerState, *, refresh: bool = False) -> list[ServiceStatusInfo]:
    items = state.services.values()
    remotes, images = await lookup(conn, [ref for item in items if (ref := item.registry_ref)], refresh=refresh,
                                   local=[item.ref for item in items])
    checked = datetime.now(UTC)
    result = []
    for item in items:
        local, remote = images.get(item.ref), remotes.get(item.registry_ref or "")
        status, message = decide(item, local, remote)
        result.append(ServiceStatusInfo(
            service=item.service.name, status=status, message=state.redact(message) if message else None,
            remote_digest=remote.digest if remote else None, local_digest=local.digest() if local else None,
            checked_at=checked))
    return result
