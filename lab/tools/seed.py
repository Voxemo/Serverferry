"""Fill the lab registry with small sample images (stdlib only, registry HTTP API).

  lab-seed                        create everything that is missing (the default)
  lab-seed update <repo> <tag>    push a new image under an existing tag
  lab-seed add <repo> <tag>       push a new tag
  lab-seed remove <repo> <tag>    delete a tag from the registry

Run by hand:  docker compose -f lab/docker-compose.yml run --rm --no-deps seed lab-seed ...

Images whose repo is in INDEX_REPOS are multi-platform (the tag points at an
index); the others are single manifests. Real registries hold a mix of both.
"""
import base64
import datetime as dt
import gzip
import hashlib
import io
import json
import os
import ssl
import subprocess
import sys
import tarfile
import urllib.error
import urllib.parse
import urllib.request

LAB_HOST = "registry.lab.test"
HOST = os.environ.get("LAB_REGISTRY_HOST", LAB_HOST)
AUTH = "Basic " + base64.b64encode(
    f"{os.environ['LAB_REGISTRY_USER']}:{os.environ['LAB_REGISTRY_PASSWORD']}".encode()
).decode()
PREFIX = "acme"  # the sample repos always live here; own images are never seeded
PINS = "/seed/pins"

# Oldest first. "=x" makes the tag point at the same image as x.
TAGS = {
    "auth-service": ["v2.0.0", "v2.0.1", "v2.1.0", "v2.1.1", "v2.2.0", "v2.2.1",
                     "v2.3.0-rc.1", "v2.3.0-unhealthy", "staging", "latest=v2.2.1"],
    "billing": ["v1.2.0", "v1.3.0", "v1.3.1", "v1.4.0", "v1.4.1", "v1.4.2", "v1.4.3",
                "v1.5.0-broken", "v1.5.0", "staging", "latest=v1.5.0"],
    "web-app": ["v3.2.0", "v3.2.1", "v3.3.0", "v3.3.1", "v3.4.0", "v3.4.1", "v3.5.0",
                "main-4f2a9c1", "main-b81d07e", "staging", "latest=v3.5.0"],
    "worker": ["v0.12.0", "v0.12.1", "v0.13.0", "v0.14.0", "v0.14.1", "staging",
               "latest=v0.14.1"],
    "notifier": ["v2.8.0", "v3.0.0", "v3.0.1", "v3.1.0-beta.2", "v3.1.0", "staging",
                 "latest=v3.1.0"],
    "search-engine": ["v1.6.0", "v1.7.0", "v1.7.1", "v1.7.2", "v1.8.0", "v1.8.1",
                      "v1.9.0", "v1.9.1", "v1.10.0", "v1.10.1", "v1.11.0-rc.1",
                      "2026.11.3", "2026.12.1", "staging", "latest=v1.10.1"],
    "analytics": ["v0.9.0", "v0.9.1", "v0.9.2", "v0.9.3", "v0.9.4", "v0.10.0", "staging",
                  "latest=v0.10.0"],
    "edge-proxy": ["1.3.0", "1.4.0", "1.4.1"],
}
HEALTHCHECK_REPOS = {"auth-service", "billing", "web-app"}
HEALTHCHECK = {"Test": ["CMD-SHELL", "test -f /tmp/healthy && wget -qO /dev/null http://127.0.0.1/"],
               "Interval": 10_000_000_000, "Timeout": 3_000_000_000, "Retries": 3,
               "StartPeriod": 5_000_000_000, "StartInterval": 1_000_000_000}
# Writes thousands of log lines at start and then one a second.
CHATTY_REPOS = {"worker"}
POSTGRES = ("postgres", "17.12-alpine")  # the real image, for the db service
INDEX_REPOS = {"auth-service", "web-app", "worker", "search-engine", "analytics"}

# Images a server starts with that the registry no longer serves under that tag:
# (repo, tag, version). None = the tag was deleted, only the image itself is left.
OLD_IMAGES = [
    ("web-app", "latest", "v3.4.1"),       # latest has moved on since: update available
    ("notifier", "v2.9.0-hotfix", None),   # tag missing
]

APPLETS = ("sh ash cat ls ps kill sleep date echo env printenv hostname id whoami wget nc "
           "httpd touch tail head grep sed awk vi top df du free mkdir rm cp mv find test [ "
           "true false uname wc sort nslookup ping netstat ip mount").split()

OCI = "application/vnd.oci.image."
DOCKER = "application/vnd.docker."
ACCEPT = ", ".join([OCI + "index.v1+json", OCI + "manifest.v1+json",
                    DOCKER + "distribution.manifest.list.v2+json",
                    DOCKER + "distribution.manifest.v2+json"])
CTX = ssl.create_default_context(cafile="/certs/ca.crt")


def call(method, path, body=None, headers=None):
    url = path if path.startswith("https://") else f"https://{LAB_HOST}{path}"
    req = urllib.request.Request(url, data=body, method=method,
                                 headers={"Authorization": AUTH, **(headers or {})})
    try:
        with urllib.request.urlopen(req, context=CTX, timeout=30) as res:
            return res.status, res.headers, res.read()
    except urllib.error.HTTPError as err:
        if err.code == 404 and method in ("HEAD", "GET"):
            return 404, err.headers, b""
        raise SystemExit(f"{method} {url}: HTTP {err.code} {err.read()[:300]!r}")


def sha(data):
    return "sha256:" + hashlib.sha256(data).hexdigest()


def digest_of(repo, ref):
    status, headers, _ = call("HEAD", f"/v2/{PREFIX}/{repo}/manifests/{ref}", headers={"Accept": ACCEPT})
    return headers["Docker-Content-Digest"] if status == 200 else None


def put_blob(repo, data):
    digest = sha(data)
    if call("HEAD", f"/v2/{PREFIX}/{repo}/blobs/{digest}")[0] != 200:
        _, headers, _ = call("POST", f"/v2/{PREFIX}/{repo}/blobs/uploads/", b"")
        where = urllib.parse.urljoin(f"https://{LAB_HOST}", headers["Location"])
        call("PUT", where + ("&" if "?" in where else "?") + "digest=" + urllib.parse.quote(digest),
             data, {"Content-Type": "application/octet-stream"})
    return digest


def put_manifest(repo, ref, manifest):
    body = json.dumps(manifest, indent=2).encode()
    ref = ref or sha(body)
    call("PUT", f"/v2/{PREFIX}/{repo}/manifests/{ref}", body, {"Content-Type": manifest["mediaType"]})
    return {"mediaType": manifest["mediaType"], "digest": sha(body), "size": len(body)}


def layer(files, links=()):
    """A gzipped tar that is byte-identical every time. files: path -> (bytes, mode)."""
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w", format=tarfile.USTAR_FORMAT) as tar:
        for path, (data, mode) in files.items():
            info = tarfile.TarInfo(path)
            info.mode = mode
            if data is None:
                info.type = tarfile.DIRTYPE
                tar.addfile(info)
            else:
                info.size = len(data)
                tar.addfile(info, io.BytesIO(data))
        for name in links:
            info = tarfile.TarInfo("bin/" + name)
            info.type, info.linkname = tarfile.SYMTYPE, "busybox"
            tar.addfile(info)
    return raw.getvalue(), gzip.compress(raw.getvalue(), mtime=0)


def read(path):
    with open(path, "rb") as handle:
        return handle.read()


def build(repo, version, created, ref=None, note=""):
    """Push one image. ref=None pushes it by digest, without any tag."""
    behaviour = next((b for b in ("broken", "unhealthy") if version.endswith("-" + b)), "ok")
    page = (f"<!doctype html><title>{repo}</title><h1>{repo} {version}</h1>"
            f"<p>Built {created}. {note}</p>\n").encode()
    app = layer({
        "app": (None, 0o755), "www": (None, 0o755),
        "app/run.sh": (read("/opt/lab/run.sh"), 0o755),
        "app/NAME": (repo.encode() + b"\n", 0o644),
        "app/VERSION": (version.encode() + b"\n", 0o644),
        "app/BEHAVIOUR": (behaviour.encode() + b"\n", 0o644),
        "www/index.html": (page, 0o644),
        **({"app/chatter.awk": (read("/opt/lab/chatter.awk"), 0o644)} if repo in CHATTY_REPOS else {}),
    })
    oci = repo in INDEX_REPOS
    kind = {
        "manifest": OCI + "manifest.v1+json" if oci else DOCKER + "distribution.manifest.v2+json",
        "config": OCI + "config.v1+json" if oci else DOCKER + "container.image.v1+json",
        "layer": OCI + "layer.v1.tar+gzip" if oci else DOCKER + "image.rootfs.diff.tar.gzip",
    }
    children = []
    for arch in ("amd64", "arm64") if oci else ("amd64",):
        base = layer({
            "bin": (None, 0o755), "etc": (None, 0o755), "tmp": (None, 0o1777), "root": (None, 0o700),
            "bin/busybox": (read(f"/opt/lab/busybox/{arch}"), 0o755),
            "etc/passwd": (b"root:x:0:0:root:/root:/bin/sh\n", 0o644),
            "etc/group": (b"root:x:0:\n", 0o644),
        }, APPLETS)
        config = json.dumps({
            "architecture": arch, "os": "linux", "created": created,
            "config": {
                "Env": ["PATH=/bin"], "Entrypoint": ["/app/run.sh"], "WorkingDir": "/",
                "ExposedPorts": {"80/tcp": {}},
                "Labels": {"org.opencontainers.image.title": repo,
                           "org.opencontainers.image.version": version},
                **({"Healthcheck": HEALTHCHECK} if repo in HEALTHCHECK_REPOS else {}),
            },
            "rootfs": {"type": "layers", "diff_ids": [sha(base[0]), sha(app[0])]},
            "history": [{"created": created, "created_by": "busybox"},
                        {"created": created, "created_by": f"COPY {repo} {version}"}],
        }).encode()
        for blob in (base[1], app[1], config):
            put_blob(repo, blob)
        manifest = {
            "schemaVersion": 2, "mediaType": kind["manifest"],
            "config": {"mediaType": kind["config"], "digest": sha(config), "size": len(config)},
            "layers": [{"mediaType": kind["layer"], "digest": sha(b), "size": len(b)}
                       for b in (base[1], app[1])],
        }
        if not oci:
            return put_manifest(repo, ref, manifest)["digest"]
        children.append(put_manifest(repo, None, manifest) | {"platform": {"architecture": arch, "os": "linux"}})
    return put_manifest(repo, ref, {"schemaVersion": 2, "mediaType": OCI + "index.v1+json",
                                    "manifests": children})["digest"]


def copy_tag(repo, source, tag):
    _, headers, body = call("GET", f"/v2/{PREFIX}/{repo}/manifests/{source}", headers={"Accept": ACCEPT})
    call("PUT", f"/v2/{PREFIX}/{repo}/manifests/{tag}", body, {"Content-Type": headers["Content-Type"]})


def push_postgres():
    target = f"{LAB_HOST}/{PREFIX}/{POSTGRES[0]}:{POSTGRES[1]}"
    env = os.environ | {"SSL_CERT_FILE": "/certs/ca.crt", "DOCKER_CONFIG": "/tmp/crane"}
    subprocess.run(["crane", "auth", "login", LAB_HOST, "-u", os.environ["LAB_REGISTRY_USER"], "--password-stdin"],
                   input=os.environ["LAB_REGISTRY_PASSWORD"], text=True, env=env, check=True)
    subprocess.run(["crane", "push", "/opt/lab/postgres.tar", target], env=env, check=True)


def seed():
    if HOST != LAB_HOST:
        open(PINS, "w").close()
        print(f"LAB_REGISTRY_HOST is {HOST}: using your own images, nothing is seeded.")
        return
    first = dt.datetime(2026, 8, 3, 9, 30, tzinfo=dt.timezone.utc)
    pushed = 0
    for number, (repo, tags) in enumerate(TAGS.items()):
        for week, entry in enumerate(tags):
            tag, _, same_as = entry.partition("=")
            if digest_of(repo, tag):
                continue
            if same_as:
                copy_tag(repo, same_as, tag)
            else:
                created = (first + dt.timedelta(days=9 * week + number, minutes=37 * week)).isoformat()
                build(repo, tag, created, tag)
            pushed += 1
        print(f"{PREFIX}/{repo}: {len(tags)} tags")
    if not digest_of(*POSTGRES):
        push_postgres()
        pushed += 1
    lines = []
    for repo, tag, version in OLD_IMAGES:
        digest = digest_of(repo, version) if version else build(repo, tag, "2026-09-18T16:05:00+00:00")
        lines.append(f"{LAB_HOST}/{PREFIX}/{repo}:{tag} {LAB_HOST}/{PREFIX}/{repo}@{digest}\n")
    with open(PINS, "w") as handle:
        handle.writelines(lines)
    print(f"Done, {pushed} tags pushed.")


def main(args):
    if not args:
        return seed()
    if HOST != LAB_HOST:
        raise SystemExit(f"LAB_REGISTRY_HOST is {HOST}. This only changes the lab registry.")
    if len(args) != 3 or args[0] not in ("update", "add", "remove") or args[1] not in TAGS:
        raise SystemExit(__doc__ + "\nRepos: " + ", ".join(TAGS))
    action, repo, tag = args
    before = digest_of(repo, tag)
    if action == "add" and before:
        raise SystemExit(f"{repo}:{tag} already exists. Use update.")
    if action != "add" and not before:
        raise SystemExit(f"{repo}:{tag} does not exist.")
    if action == "remove":
        call("DELETE", f"/v2/{PREFIX}/{repo}/manifests/{tag}")
        print(f"Removed {repo}:{tag} ({before})")
    else:
        now = dt.datetime.now(dt.timezone.utc).isoformat()
        print(f"{repo}:{tag}  {before or 'new'} -> {build(repo, tag, now, tag, 'Pushed by hand.')}")


if __name__ == "__main__":
    main(sys.argv[1:])
