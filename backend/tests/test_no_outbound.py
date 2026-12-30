"""Guards the privacy promise: no unexpected outbound URLs, HTTP clients, or telemetry."""

import ast
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent.parent
BACKEND_APP = ROOT / "backend" / "app"
BACKEND_SCRIPTS = ROOT / "backend" / "scripts"
FRONTEND = ROOT / "frontend"

# Every literal http(s)/ws(s) URL allowed in runtime or build code, with the reason it is there.
ALLOWED_URLS: dict[str, set[str]] = {
    # Optional crane download for servers without it; checksum-pinned, only on user click or image build.
    "backend/app/services/crane_service.py": {
        "https://github.com/google/go-containerregistry/releases/download/{VERSION}/",
    },
    # SVG XML namespace, never requested over the network.
    "frontend/app/icon.svg": {
        "http://www.w3.org/2000/svg",
    },
    # Example comment only.
    "frontend/Caddyfile": {
        "https://serverferry.internal.example:8801",
    },
}

URL_PATTERN = re.compile(r"\b(?:https?|wss?)://[^\s\"'`<>(),;]+")
PROTOCOL_RELATIVE_PATTERN = re.compile(r"""(?:src|href|url|action)\s*=\s*["']//[A-Za-z0-9]""")
TEXT_SUFFIXES = {
    ".py", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".css", ".svg", ".html", ".json", ".sh",
}
SKIP_DIRS = {"node_modules", ".next", "out", "__pycache__", ".venv"}

# Libraries that let the backend make outbound HTTP/WebSocket calls directly.
# Adding one here must be deliberate (never for analytics, telemetry, or update checks).
FORBIDDEN_IMPORTS = {
    "aiohttp",
    "curl_cffi",
    "http.client",
    "httpx",
    "pycurl",
    "requests",
    "urllib.request",
    "urllib3",
    "websockets",
}


def _iter_files(*targets: Path):
    for target in targets:
        if not target.exists():
            continue
        if target.is_file():
            yield target
            continue
        for path in sorted(target.rglob("*")):
            if not path.is_file():
                continue
            if any(part in SKIP_DIRS for part in path.relative_to(ROOT).parts):
                continue
            if path.suffix in TEXT_SUFFIXES or path.name in {"Dockerfile", "Caddyfile", "Caddyfile.dev"}:
                yield path


def _urls_in(path: Path) -> set[str]:
    text = path.read_text(encoding="utf-8", errors="ignore")
    return {match.group(0).rstrip(".:]") for match in URL_PATTERN.finditer(text)}


def test_no_unexpected_backend_urls():
    found: list[str] = []
    for path in _iter_files(BACKEND_APP, BACKEND_SCRIPTS):
        rel = path.relative_to(ROOT).as_posix()
        allowed = ALLOWED_URLS.get(rel, set())
        for url in sorted(_urls_in(path) - allowed):
            found.append(f"{rel}: {url}")
    assert not found, "Unexpected URL(s) in backend code:\n" + "\n".join(found)


def test_no_unexpected_frontend_urls():
    if not FRONTEND.is_dir():
        pytest.skip("frontend directory is not present")
    targets = (
        FRONTEND / "app",
        FRONTEND / "lib",
        FRONTEND / "components",
        FRONTEND / "hooks",
        FRONTEND / "scripts",
        FRONTEND / "next.config.ts",
        FRONTEND / "Dockerfile",
        FRONTEND / "Caddyfile",
        FRONTEND / "Caddyfile.dev",
    )
    found: list[str] = []
    for path in _iter_files(*targets):
        rel = path.relative_to(ROOT).as_posix()
        allowed = ALLOWED_URLS.get(rel, set())
        for url in sorted(_urls_in(path) - allowed):
            found.append(f"{rel}: {url}")
        text = path.read_text(encoding="utf-8", errors="ignore")
        if "sendBeacon" in text:
            found.append(f"{rel}: uses sendBeacon")
        if PROTOCOL_RELATIVE_PATTERN.search(text):
            found.append(f"{rel}: protocol-relative external URL")
    assert not found, "Unexpected URL(s) or beacon in frontend code:\n" + "\n".join(found)


def test_no_outbound_http_clients_in_backend_app():
    found: list[str] = []
    for path in sorted(BACKEND_APP.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        rel = path.relative_to(ROOT).as_posix()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name in FORBIDDEN_IMPORTS or alias.name.split(".")[0] in FORBIDDEN_IMPORTS:
                        found.append(f"{rel}:{node.lineno}: import {alias.name}")
            elif isinstance(node, ast.ImportFrom) and node.module:
                full = node.module
                if full in FORBIDDEN_IMPORTS or full.split(".")[0] in FORBIDDEN_IMPORTS:
                    found.append(f"{rel}:{node.lineno}: from {full} import ...")
                elif full == "urllib" and any(alias.name == "request" for alias in node.names):
                    found.append(f"{rel}:{node.lineno}: from urllib import request")
    assert not found, "Unexpected outbound HTTP client import(s) in backend/app:\n" + "\n".join(found)


def test_frontend_telemetry_off_and_csp_self():
    if not FRONTEND.is_dir():
        pytest.skip("frontend directory is not present")
    dockerfile = (FRONTEND / "Dockerfile").read_text(encoding="utf-8")
    assert "NEXT_TELEMETRY_DISABLED=1" in dockerfile
    csp_script = (FRONTEND / "scripts" / "csp-hashes.mjs").read_text(encoding="utf-8")
    assert "default-src 'self'" in csp_script
