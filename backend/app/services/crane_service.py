"""Installs crane, the tool that lists registry tags. Only ever runs after a click on the button."""

import os
from pathlib import Path

from app.errors import AppError
from app.schemas import Capabilities, ErrorCode
from app.services import audit, registry_service
from app.ssh.session_manager import InstanceConnection, sessions

VERSION = "v0.22.1"
SHA256 = {
    "x86_64": "0ab7a1d6932a213aed964ce97666c3077fe691c8606413674a8b3e0b9ec4cda0",
    "arm64": "898c0cff975f898a33e8c4580bdafb0e7c02c7faa33374e946762f97c4ab7110",
}
URL = f"https://github.com/google/go-containerregistry/releases/download/{VERSION}/"
BUNDLE_DIR = Path(os.environ.get("CRANE_BUNDLE_DIR", "/opt/crane"))  # filled by scripts/fetch_crane.py
TARGET = "/usr/local/bin"


def archive_name(arch: str) -> str:
    return f"go-containerregistry_Linux_{arch}.tar.gz"


# 20 download failed, 21 wrong checksum, 22 cannot be installed
INSTALL = f"""
T=$(mktemp -d) || exit 22
trap 'rm -rf "$T" {TARGET}/.crane.new' EXIT
if [ "$1" = upload ]; then cat >"$T/a.tgz"
else
  # curl tries every address of the host, busybox wget only the first one. `timeout` ends a download that hangs.
  {{ command -v curl >/dev/null && timeout 70 curl -fsSL --connect-timeout 8 --retry 2 --retry-connrefused \\
      -o "$T/a.tgz" "$3"; }} ||
  {{ command -v wget >/dev/null && timeout 45 wget -q -T 8 -O "$T/a.tgz" "$3"; }} ||
  {{ command -v curl >/dev/null || command -v wget >/dev/null || echo "neither curl nor wget is installed" >&2; exit 20; }}
fi
[ "$(sha256sum <"$T/a.tgz" | cut -c1-64)" = "$2" ] || {{ echo "the checksum does not match" >&2; exit 21; }}
tar -xzf "$T/a.tgz" -C "$T" crane || exit 22
mkdir -p {TARGET} && cp "$T/crane" {TARGET}/.crane.new && chown 0:0 {TARGET}/.crane.new &&
  chmod 755 {TARGET}/.crane.new && {TARGET}/.crane.new version >/dev/null && mv -f {TARGET}/.crane.new {TARGET}/crane ||
  exit 22
"""


async def install(conn: InstanceConnection) -> Capabilities:
    arch = {"amd64": "x86_64", "arm64": "arm64"}.get(conn.capabilities.arch or "")
    if not arch:
        raise AppError(ErrorCode.crane_install_failed,
                       f"There is no crane build for this server's processor ({conn.capabilities.arch or 'unknown'}).",
                       hint="You can still deploy and type tags by hand.")

    def script(how: str) -> str:
        return f"set -- {how} {SHA256[arch]} {URL}{archive_name(arch)}\n{INSTALL}"

    source = "github"
    result = await conn.runner.run(script("download"), timeout=150)
    if result.exit_code in (20, 21):
        bundled = BUNDLE_DIR / archive_name(arch)
        if not bundled.is_file():
            await _failed(conn, "The server could not download crane, and this app has no copy of it to upload.",
                          result.stderr)
        source = "bundled copy"
        result = await conn.runner.run(script("upload"), input=bundled.read_bytes(), timeout=300)
    if result.exit_code:
        await _failed(conn, "crane could not be installed.", result.stderr)
    await audit.record(conn, "crane.install", VERSION, source=source)
    registry_service.forget(conn.host_key)
    capabilities = await conn.refresh_capabilities()
    for other in sessions.ready_on(conn.host_key):
        if other is not conn:
            other.capabilities = capabilities.model_copy()
            other.publish()
    return capabilities


async def _failed(conn: InstanceConnection, message: str, stderr: str) -> None:
    await audit.record(conn, "crane.install", VERSION, "failed")
    raise AppError(ErrorCode.crane_install_failed, message, hint="You can still deploy and type tags by hand.",
                   detail=stderr.strip()[-1000:] or None)
