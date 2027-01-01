"""Admin panel: access history, usage, export, servers, mappings, settings."""

import csv
import io
import json
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import asyncssh
import pytest
from fake_server import PASSWORD, Behaviour, fake_server
from pydantic import SecretStr
from services_fixtures import SECRET, make_state
from sqlalchemy import event, select
from test_connections import body as connect_body
from test_connections import connect, wait_for

from app.config import settings
from app.db import Db, engine
from app.events import hub
from app.models import AppSetting, AuditEvent, Deployment, HostKey, Instance, MappingOverride, SshSession
from app.schemas import CloseReason
from app.services import admin_auth
from app.services.admin_auth import admins
from app.services.admin_data import csv_cell
from app.services.compose_service import _remember
from app.services.runtime import runtime
from app.ssh import hosts
from app.ssh.session_manager import sessions

NOW = datetime.now(UTC).replace(microsecond=0)
KEY = "10.0.0.5:22"


@pytest.fixture
async def admin(client, monkeypatch):
    monkeypatch.setattr(settings, "admin_username", "admin")
    monkeypatch.setattr(settings, "admin_password", SecretStr("only-for-this-test"))
    monkeypatch.setattr(admin_auth, "SCRYPT_N", 2**10)
    monkeypatch.setattr(admins, "limiter", admin_auth.LoginLimiter())
    monkeypatch.setattr(admins, "_by_token", {})
    response = await client.post("/api/admin/login", json={"username": "admin", "password": "only-for-this-test"})
    assert response.status_code == 200
    return client


@pytest.fixture
def names(monkeypatch):
    """Pretend DNS."""
    known = {"app-1.internal": ["10.0.0.5"], "localhost": ["127.0.0.1"], "meta": ["169.254.169.254"],
             "mixed": ["127.0.0.2", "10.0.0.6"], "10.0.0.5": ["10.0.0.5"], "0": ["0.0.0.0"], "::1": ["::1"],
             "fd00::5": ["fd00::5"]}
    real = hosts.lookup

    async def lookup(host, port):
        return known[host] if host in known else await real("does-not-exist.invalid", port)

    monkeypatch.setattr(hosts, "lookup", lookup)
    monkeypatch.setattr(settings, "allowed_hosts", "10.0.0.0/24")


async def add(*rows):
    async with Db() as db, db.begin():
        db.add_all(rows)


def session(**values):
    opened = values.setdefault("opened_at", NOW - timedelta(hours=1))
    return SshSession(**{"connection_id": "gone", "host": "app-1.internal", "host_key": KEY, "nickname": "Asha",
                         "ssh_user": "deploy", "source_ip": "10.8.0.4", "connected_at": opened,
                         "closed_at": opened + timedelta(minutes=30), "close_reason": "user"} | values)


def deployment(**values):
    return Deployment(**{"host_key": KEY, "project": "shop", "working_dir": "/srv/shop", "kind": "deploy",
                         "state": "succeeded", "step": "health", "services": ["auth"], "nickname": "Asha",
                         "ssh_user": "deploy", "started_at": NOW - timedelta(minutes=50), "log": "long log",
                         "changes": [{"env_var": "AUTH_TAG", "from_tag": "v1", "to_tag": "v2", "services": ["auth"],
                                      "env_path": "/srv/shop/.env"}]} | values)


def audit_event(**values):
    return AuditEvent(**{"host_key": KEY, "nickname": "Asha", "ssh_user": "deploy", "action": "connect",
                         "target": "app-1", "result": "ok", "detail": {}, "at": NOW} | values)


async def get(client, path, **params):
    response = await client.get(f"/api/admin/{path}", params=params)
    assert response.status_code == 200, response.text
    return response.json()


async def read_csv(client, name, **params):
    response = await client.get(f"/api/admin/export/{name}.csv", params=params)
    assert response.status_code == 200, response.text
    assert response.content.startswith(b"\xef\xbb\xbf")
    assert response.headers["content-type"] == "text/csv; charset=utf-8"
    assert response.headers["content-disposition"] == f'attachment; filename="{name}.csv"'
    assert response.headers["cache-control"] == "no-store"
    return list(csv.DictReader(io.StringIO(response.content.decode("utf-8-sig"), newline="")))


def error(response):
    return response.status_code, response.json()["error"]["code"]


async def last_audit(action):
    async with Db() as db:
        return await db.scalar(select(AuditEvent).where(AuditEvent.action == action).order_by(AuditEvent.id.desc()))


# --- history ---


async def test_session_filters_combine(admin):
    await add(session(nickname="Asha", ssh_user="deploy"), session(nickname="Ravi_1", ssh_user="ops"),
              session(nickname=None, ssh_user="RAVIX1", closed_at=None, close_reason=None),
              session(nickname="Ravi_1", host_key="10.0.0.6:22", close_reason="idle", ssh_user="ops",
                      opened_at=NOW - timedelta(days=3)))

    async def people(**params):
        page = await get(admin, "sessions", **params)
        assert page["total"] == len(page["items"])
        return sorted((s["nickname"] or "-") + "/" + s["ssh_user"] for s in page["items"])

    assert len(await people()) == 4
    assert len(await people(person="", reason="", open="", host_key="", to="", **{"from": ""})) == 4
    assert await people(person="ravi") == ["-/RAVIX1", "Ravi_1/ops", "Ravi_1/ops"]
    assert await people(person="i_1") == ["Ravi_1/ops", "Ravi_1/ops"]  # _ is not a wildcard
    assert await people(person="%") == []
    assert await people(person="ravi", host_key="10.0.0.6:22", reason="idle", open="false") == ["Ravi_1/ops"]
    assert await people(open="true") == ["-/RAVIX1"]
    day = (NOW - timedelta(days=3)).date().isoformat()
    since = (NOW - timedelta(hours=2)).isoformat().replace("+00:00", "Z")
    assert await people(**{"from": day, "to": day}) == ["Ravi_1/ops"]  # a plain date includes the day
    assert len(await people(**{"from": since})) == 3
    assert len(await people(to=since)) == 1
    for bad in ({"reason": "nope"}, {"from": "yesterday"}, {"to": "9999-12-31"}, {"person": "a\0"}, {"limit": 201},
                {"limit": 0}, {"offset": -1}, {"open": "maybe"}):
        assert error(await admin.get("/api/admin/sessions", params=bad)) == (422, "invalid_request"), bad


async def test_session_pages_are_stable_and_need_few_queries(admin):
    await add(Instance(host="app-1.internal", port=22, ip="10.0.0.5", label="Shop", environment="production"),
              *(session(ssh_user=f"u{n}") for n in range(25)))  # all opened at the same moment
    statements = []
    listener = engine.sync_engine, "before_cursor_execute", lambda *args: statements.append(args[2])
    event.listen(*listener)
    seen = []
    for offset in (0, 10, 20):
        page = await get(admin, "sessions", limit=10, offset=offset)
        assert page["total"] == 25
        seen += [item["id"] for item in page["items"]]
        assert {(i["label"], i["environment"]) for i in page["items"]} == {("Shop", "production")}
    event.remove(*listener)
    assert len(set(seen)) == 25
    assert len(statements) <= 3 * 4 + 3
    assert (await get(admin, "sessions", offset=100)) == {"items": [], "total": 25}


async def test_deployments_of_a_session(admin):
    start, end = NOW - timedelta(hours=1), NOW - timedelta(minutes=30)
    await add(session(opened_at=start, closed_at=end),
              session(opened_at=NOW - timedelta(minutes=20), closed_at=None, close_reason=None, nickname=None),
              deployment(started_at=start), deployment(started_at=end), deployment(started_at=NOW, nickname=None),
              deployment(started_at=end + timedelta(seconds=1)), deployment(started_at=start, nickname="Ravi"),
              deployment(started_at=start, nickname=None), deployment(started_at=start, ssh_user="ops"),
              deployment(started_at=start, host_key="10.0.0.6:22"))
    page = await get(admin, "sessions")
    assert [(s["nickname"], s["deployments"]) for s in page["items"]] == [(None, 1), ("Asha", 2)]


async def test_audit_page(admin):
    await add(audit_event(action="deploy", target="shop"), audit_event(action="deploy.log", result="failed"),
              audit_event(action="deployed_x"), audit_event(host_key=None, nickname="Ravi", detail={"a": 1}))
    page = await get(admin, "audit", limit=2)
    assert page["total"] == 6 and len(page["items"]) == 2  # with the admin and user sign-ins of this test
    assert page["items"][0]["action"] == "admin.login"
    assert (await get(admin, "audit", action="deploy"))["total"] == 2
    assert (await get(admin, "audit", action="deploy", result="failed"))["items"][0]["host_key"] == KEY
    assert [i["detail"] for i in (await get(admin, "audit", person="rav"))["items"]] == [{"a": 1}]
    assert (await get(admin, "audit", host_key=KEY))["total"] == 3


async def test_deployment_page(admin):
    await add(Instance(host="app-1.internal", port=22, ip="10.0.0.5", label="Shop", environment="other"),
              deployment(), deployment(state="failed", step="pull", nickname="Ravi", host_key="10.0.0.9:22"))
    page = await get(admin, "deployments", person="asha", state="succeeded", host_key=KEY)
    [item] = page["items"]
    assert (page["total"], item["label"], item["host_key"], item["can_roll_back"]) == (1, "Shop", KEY, True)
    assert item["changes"] == [{"env_var": "AUTH_TAG", "from_tag": "v1", "to_tag": "v2", "services": ["auth"]}]
    page = await get(admin, "deployments", state="failed")
    assert [(i["label"], i["can_roll_back"]) for i in page["items"]] == [(None, False)]
    assert error(await admin.get("/api/admin/deployments?state=x")) == (422, "invalid_request")


async def test_deployment_log_of_any_server(admin):
    row = deployment(host_key="10.0.0.9:22", log="pulled \u00e9\n")
    await add(row)
    assert await get(admin, f"deployments/{row.id}/log") == {"text": "pulled \u00e9\n", "offset": 10}
    assert error(await admin.get(f"/api/admin/deployments/{uuid4()}/log"))[0] == 404


# --- closing ---


async def test_close_a_live_session(admin):
    settings_before = settings.allowed_hosts
    assert settings_before == "127.0.0.1"
    async with fake_server(Behaviour()) as port:
        conn = await connect(admin, port)
        assert conn["state"] == "ready"
        [row] = (await get(admin, "sessions", open="true"))["items"]
        assert (await admin.post(f"/api/admin/sessions/{row['id']}/close")).status_code == 204
        [row] = (await get(admin, "sessions"))["items"]
        assert (row["close_reason"], row["closed_at"] is not None) == ("admin", True)
        [listed] = (await admin.get("/api/connections")).json()
        assert (listed["state"], listed["close_reason"]) == ("closed", "admin")
        assert (await admin.post(f"/api/admin/sessions/{row['id']}/close")).status_code == 204  # again: nothing to do
    entry = await last_audit("admin.session.closed")
    assert (entry.nickname, entry.host_key, entry.detail["nickname"]) == ("admin", f"127.0.0.1:{port}", "Test User")
    assert PASSWORD not in repr(entry.detail)


async def test_close_a_stale_row(admin):
    last = NOW - timedelta(minutes=40)
    row = session(closed_at=None, close_reason=None, last_activity_at=last)
    await add(row)
    assert (await admin.post(f"/api/admin/sessions/{row.id}/close")).status_code == 204
    [item] = (await get(admin, "sessions"))["items"]
    assert item["close_reason"] == "app_stopped"
    assert datetime.fromisoformat(item["closed_at"]) == last
    assert error(await admin.post(f"/api/admin/sessions/{uuid4()}/close")) == (404, "not_found")


# --- usage ---


async def test_usage(admin):
    old = NOW - timedelta(days=40)
    today, yesterday = NOW.date().isoformat(), (NOW - timedelta(days=1)).date().isoformat()
    y = NOW - timedelta(days=1)
    await add(
        Instance(host="app-1.internal", port=22, ip="10.0.0.5", label="Shop", environment="production"),
        Instance(host="new.internal", port=2222, registered=True, environment="staging"),
        Instance(host="typed.internal", port=22, environment="other"),
        session(opened_at=NOW, closed_at=None, close_reason=None),
        session(opened_at=y, closed_at=y + timedelta(minutes=10), close_reason="idle"),
        session(opened_at=y, connected_at=None, close_reason="login_failed", error_code="auth_failed"),
        session(opened_at=y, connected_at=None, close_reason="login_cancelled"),
        session(opened_at=y, host="other", host_key="10.0.0.6:22", closed_at=y + timedelta(minutes=5)),
        session(opened_at=old, host="old", host_key="10.0.0.7:22"),
        session(opened_at=old, host="long", host_key="10.0.0.8:22", closed_at=None, close_reason=None,
                nickname="Zed"),
        deployment(started_at=y), deployment(started_at=y, state="failed"), deployment(started_at=old),
        deployment(started_at=y, nickname="Ravi", ssh_user="ops"))
    report = await get(admin, "usage", days=30)

    assert len(report["days"]) == 30
    assert [d["day"] for d in report["days"]] == sorted(d["day"] for d in report["days"])
    days = {d["day"]: d for d in report["days"]}
    assert days[today] == {"day": today, "sessions": 1, "failed_logins": 0, "deployments": 0, "failed_deployments": 0}
    assert days[yesterday] == {"day": yesterday, "sessions": 2, "failed_logins": 1, "deployments": 3,
                               "failed_deployments": 1}
    assert sum(d["sessions"] for d in report["days"]) == 3

    people = {(p["nickname"], p["ssh_user"]): p for p in report["people"]}
    asha = people["Asha", "deploy"]
    assert (asha["sessions"], asha["failed_logins"], asha["deployments"], asha["servers"]) == (3, 1, 2, 2)
    open_for = (datetime.now(UTC) - NOW).total_seconds()  # NOW is when this file was loaded
    assert 900 <= asha["connected_seconds"] <= 901 + open_for  # 10 + 5 minutes and the open one
    assert datetime.fromisoformat(asha["last_seen_at"]) == NOW
    assert (people["Ravi", "ops"]["sessions"], people["Ravi", "ops"]["deployments"]) == (0, 1)
    assert set(people) == {("Asha", "deploy"), ("Ravi", "ops")}

    servers = {i["host"]: i for i in report["instances"]}
    assert set(servers) == {"app-1.internal", "new.internal", "other", "long"}
    shop = servers["app-1.internal"]
    assert (shop["label"], shop["environment"], shop["host_key"]) == ("Shop", "production", KEY)
    assert (shop["sessions"], shop["failed_logins"], shop["deployments"], shop["failed_deployments"],
            shop["open_now"]) == (2, 1, 3, 1, 1)
    assert servers["long"]["open_now"] == 1
    assert (servers["new.internal"]["sessions"], servers["new.internal"]["last_accessed_at"]) == (0, None)
    assert report["closed_by"] == dict.fromkeys(CloseReason, 0) | {
        "user": 1, "idle": 1, "login_failed": 1, "login_cancelled": 1}
    for days in (0, 366, "x"):
        assert error(await admin.get(f"/api/admin/usage?days={days}")) == (422, "invalid_request")


async def test_usage_of_an_empty_app(admin):
    report = await get(admin, "usage", days=1)
    assert (len(report["days"]), report["people"], report["instances"]) == (1, [], [])


# --- CSV ---


@pytest.mark.parametrize("text", ["=1+1", "+1", "-1", "@SUM(A1)", "\t=1", "\r=1", "  =1", "\uff1d1"])
def test_formulas_are_neutralised(text):
    assert csv_cell(text) == f"'{text}"


def test_other_cells():
    ist = datetime(2026, 1, 2, 5, 30, tzinfo=UTC).astimezone()
    assert [csv_cell(v) for v in (None, 5, True, "a=b", "v1.2", ist)] == [
        "", "5", "true", "a=b", "v1.2", "2026-01-02T05:30:00Z"]


async def test_csv_export(admin):
    await add(session(nickname='=HYPERLINK("http://evil")', user_agent='a,"b"\nc'), session(nickname="Zoë"),
              deployment(error="-boom"), audit_event(target="@x", detail={"k": "é"}))
    rows = await read_csv(admin, "sessions")
    assert {r["name"] for r in rows} == {"'=HYPERLINK(\"http://evil\")", "Zoë"}
    assert rows[0]["connected_seconds"] == "1800"
    assert rows[0]["opened_at"] == (NOW - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    assert 'a,"b"\nc' in {r["browser"] for r in rows}
    assert [r["name"] for r in await read_csv(admin, "sessions", person="zo")] == ["Zoë"]

    [row] = await read_csv(admin, "deployments", state="succeeded")
    assert (row["error"], row["tag_changes"], row["services"]) == ("'-boom", "AUTH_TAG: v1 -> v2", "auth")
    assert "log" not in row
    [row] = await read_csv(admin, "audit", action="connect")
    assert (row["target"], json.loads(row["detail"])) == ("'@x", {"k": "é"})
    entry = await last_audit("admin.exported")
    assert (entry.target, entry.detail) == ("audit", {"filters": {"action": "connect"}})
    assert error(await admin.get("/api/admin/export/sessions.csv?reason=x")) == (422, "invalid_request")


async def test_csv_export_has_no_limit(admin):
    await add(*(session(ssh_user=f"u{n}") for n in range(1203)))
    assert len({r["ssh_user"] for r in await read_csv(admin, "sessions")}) == 1203


# --- servers ---


async def test_instances(admin, names):
    body = {"label": " Shop ", "environment": "production", "project_dir": "//srv/shop/", "env_path": "conf/.env",
            "notes": "", "location": "Mumbai", "default_username": "deploy"}
    response = await admin.put("/api/admin/instances/%20App-1.Internal./22", json=body)
    assert response.status_code == 200, response.text
    saved = response.json()
    assert (saved["host"], saved["ip"], saved["label"], saved["notes"]) == ("app-1.internal", "10.0.0.5", "Shop", None)
    assert (saved["project_dir"], saved["env_path"]) == ("/srv/shop", "conf/.env")
    assert (saved["registered"], saved["enabled"], saved["host_fingerprint"], saved["open_now"]) == (
        True, True, None, 0)

    async with Db() as db, db.begin():
        row = await db.get(Instance, ("app-1.internal", 22))
        row.last_username, row.last_connected_at = "jane", NOW
        db.add(HostKey(host="10.0.0.5", port=22, public_key="k", fingerprint="SHA256:abc"))
        db.add_all([session(closed_at=None, close_reason=None), session()])
    response = await admin.put("/api/admin/instances/app-1.internal/22", json={"enabled": False, "label": "Shop"})
    saved = response.json()
    assert (saved["enabled"], saved["environment"], saved["project_dir"]) == (False, "other", None)
    assert (saved["last_username"], saved["host_fingerprint"], saved["open_now"]) == ("jane", "SHA256:abc", 1)
    assert await get(admin, "instances") == [saved]
    changes = (await last_audit("admin.instance.saved")).detail["changes"]
    assert changes["enabled"] == {"old": True, "new": False}
    assert changes["project_dir"] == {"old": "/srv/shop", "new": None}
    assert "label" not in changes

    assert (await admin.delete("/api/admin/instances/app-1.internal/22/host-key")).status_code == 204
    assert (await last_audit("admin.host_key.deleted")).detail == {"fingerprint": "SHA256:abc"}
    assert error(await admin.delete("/api/admin/instances/app-1.internal/22/host-key")) == (404, "not_found")
    assert (await admin.delete("/api/admin/instances/app-1.internal/22")).status_code == 204
    assert error(await admin.delete("/api/admin/instances/app-1.internal/22")) == (404, "not_found")
    assert (await get(admin, "sessions"))["total"] == 2  # history stays


async def test_which_hosts_can_be_registered(admin, names):
    async def put(host, port=22, **body):
        return await admin.put(f"/api/admin/instances/{host}/{port}", json=body)

    for host in ("localhost", "meta", "0", "::1"):
        assert error(await put(host)) == (403, "host_not_allowed"), host
    response = await put("mixed")
    assert (response.status_code, response.json()["ip"]) == (200, "10.0.0.6")
    assert (await put("[fd00::5]")).json()["host"] == "fd00::5"  # outside ALLOWED_HOSTS is fine
    response = await put("not-yet-in-dns.internal")
    assert (response.status_code, response.json()["ip"]) == (200, None)
    for host in ("a%20b", "-x", "a_b;c", "x" * 254, "fe80::1%25eth0", "user@host", "%00"):
        assert error(await put(host)) == (400, "invalid_request"), host
    for port in (0, 65536, "x"):
        assert error(await put("mixed", port)) == (422, "invalid_request")
    assert error(await put("mixed", env_path="/x/.env")) == (400, "invalid_request")
    assert error(await put("mixed", default_username="a b")) == (400, "invalid_request")
    assert error(await put("mixed", project_dir="srv")) == (422, "invalid_request")
    assert error(await put("mixed", notes="a\0b")) == (422, "invalid_request")


async def test_host_key_of_a_server_without_a_known_address(admin):
    await add(Instance(host="app-1.internal", port=22, environment="other"), session(), session(host_key="10.1.1.1:23"),
              HostKey(host="10.0.0.5", port=22, public_key="k", fingerprint="SHA256:abc"),
              HostKey(host="10.0.0.6", port=22, public_key="k", fingerprint="SHA256:def"))
    assert (await admin.delete("/api/admin/instances/app-1.internal/22/host-key")).status_code == 204
    async with Db() as db:
        assert [k.host for k in await db.scalars(select(HostKey))] == ["10.0.0.6"]


async def test_open_connections_show_the_new_details(admin):
    async with fake_server(Behaviour()) as port:
        await connect(admin, port)
        body = {"label": "Lab", "location": "Desk", "project_dir": "/srv/app", "env_path": "/srv/x.env",
                "enabled": False}
        response = await admin.put(f"/api/admin/instances/127.0.0.1/{port}", json=body)
        assert (response.status_code, response.json()["open_now"]) == (200, 1), response.text
        [conn] = (await admin.get("/api/connections")).json()
        assert (conn["state"], conn["label"], conn["location"]) == ("ready", "Lab", "Desk")  # not closed
        assert (conn["default_project_dir"], conn["default_env_path"]) == ("/srv/app", "/srv/x.env")


async def test_only_an_admin_replaces_a_host_key(admin):
    async with fake_server(Behaviour()) as port:
        await connect(admin, port)
    new = asyncssh.generate_private_key("ssh-ed25519")
    b = Behaviour()
    async with fake_server(b, key=new, port=port):
        response = await admin.post("/api/connections", json=connect_body(port, username="john"))
        cid = response.json()["id"]
        prompt = (await wait_for(admin, cid, "awaiting_host_key"))["prompt"]
        assert prompt["previous_fingerprint"] and prompt["fingerprint"] == new.get_fingerprint()
        yes = {"prompt_id": prompt["id"], "accept": True}

        assert error(await admin.post(f"/api/connections/{cid}/host-key", json=yes)) == (401, "admin_login_required")
        signed_in = admin.cookies.get("serverferry_admin", path="/api/admin")
        admin.cookies.delete("serverferry_admin", domain="localhost.local", path="/api/admin")
        assert error(await admin.post(f"/api/admin/connections/{cid}/host-key", json=yes)) == (401, "admin_login_required")
        assert (await wait_for(admin, cid, "awaiting_host_key"))["prompt"] == prompt
        assert not b.logins

        admin.cookies.set("serverferry_admin", signed_in, domain="localhost.local", path="/api/admin")
        response = await admin.post(f"/api/admin/connections/{cid}/host-key", json=yes)
        assert response.status_code == 200, response.text
        await wait_for(admin, cid, "ready")
    changed = await last_audit("host_key.changed")
    assert (changed.result, changed.detail["admin"], changed.detail["fingerprint"]) == ("ok", "admin", new.get_fingerprint())


# --- mappings ---


async def test_mappings(admin):
    body = {"host_key": KEY, "working_dir": "/srv/shop/", "env_var": "AUTH_TAG", "repo": "registry.test/acme/auth",
            "service_name": "auth", "display_name": " Auth "}
    response = await admin.post("/api/admin/mappings", json=body)
    assert response.status_code == 200, response.text
    first = response.json()
    assert (first["working_dir"], first["display_name"], first["host_key"]) == ("/srv/shop", "Auth", KEY)
    everywhere = {"env_var": "AUTH_TAG", "repo": "registry.test/acme/other"}
    second = (await admin.post("/api/admin/mappings", json=everywhere)).json()
    assert (second["host_key"], second["working_dir"]) == ("", "")
    assert await get(admin, "mappings") == [second, first]

    for method, path, json_body in (("POST", "mappings", body), ("POST", "mappings", everywhere),
                                    ("PUT", f"mappings/{second['id']}", body)):
        response = await admin.request(method, f"/api/admin/{path}", json=json_body)
        assert error(response) == (400, "invalid_request")
        assert "already has a mapping" in response.json()["error"]["message"]

    changed = await admin.put(f"/api/admin/mappings/{first['id']}", json=body | {"repo": "registry.test/new"})
    assert changed.json()["repo"] == "registry.test/new"
    assert changed.json()["updated_at"] > first["updated_at"]
    assert (await last_audit("admin.mapping.saved")).detail["changes"] == {
        "repo": {"old": "registry.test/acme/auth", "new": "registry.test/new"}}
    assert (await admin.delete(f"/api/admin/mappings/{first['id']}")).status_code == 204
    assert (await last_audit("admin.mapping.deleted")).detail["repo"] == "registry.test/new"
    assert error(await admin.delete(f"/api/admin/mappings/{first['id']}")) == (404, "not_found")
    assert error(await admin.put(f"/api/admin/mappings/{first['id']}", json=body)) == (404, "not_found")
    async with Db() as db:
        assert len(list(await db.scalars(select(MappingOverride)))) == 1


async def test_mappings_found_in_compose_files(admin):
    assert await get(admin, "mappings/found") == []
    state = make_state()
    project = state.project
    await _remember(KEY, project, state)
    await _remember(KEY, project, state)  # opened again
    [found] = await get(admin, "mappings/found")
    assert (found["host_key"], found["working_dir"], found["project"]) == (KEY, project.working_dir, project.name)
    services = {item["name"]: item for item in found["services"]}
    auth = services["auth"]
    assert "${AUTH_TAG" in auth["image_line"]
    assert {key: auth[key] for key in ("env_var", "repo", "mapping", "mapping_id", "own_repo")} == {
        "env_var": "AUTH_TAG", "repo": "registry.test/acme/auth", "mapping": "compose", "mapping_id": None,
        "own_repo": None}
    assert (services["proxy"]["env_var"], services["proxy"]["tag_source"]) == (None, "fixed")
    assert SECRET not in json.dumps(found) and "v2.1.0" not in json.dumps(found)

    own = (await admin.post("/api/admin/mappings", json={"env_var": "AUTH_TAG", "repo": "mirror.test/auth"})).json()
    [found] = await get(admin, "mappings/found")
    auth = next(item for item in found["services"] if item["name"] == "auth")
    assert (auth["mapping"], auth["mapping_id"], auth["own_repo"]) == ("everywhere", own["id"], "mirror.test/auth")
    assert auth["repo"] == "registry.test/acme/auth"
    await admin.delete(f"/api/admin/mappings/{own['id']}")
    [found] = await get(admin, "mappings/found")
    assert {item["mapping"] for item in found["services"]} == {"compose"}


async def test_mapping_rules(admin):
    good = {"env_var": "A_TAG", "repo": "registry.test/a"}
    for bad in ({"working_dir": "/srv/x"}, {"host_key": "app-1.internal:22"}, {"host_key": "10.0.0.5"},
                {"host_key": "10.0.0.5:0"}, {"host_key": "10.0.0.5:²"}):
        assert error(await admin.post("/api/admin/mappings", json=good | bad)) == (400, "invalid_request"), bad
    for bad in ({"env_var": "A B"}, {"repo": "UPPER; rm"}, {"working_dir": "srv"}, {"service_name": "$x"}):
        assert error(await admin.post("/api/admin/mappings", json=good | bad)) == (422, "invalid_request"), bad
    assert error(await admin.delete("/api/admin/mappings/99999999999")) == (422, "invalid_request")


async def test_mapping_changes_reach_open_connections(admin):
    async with fake_server(Behaviour()) as port:
        conn = await connect(admin, port)
        subscriber = hub.subscribe(next(sessions.everywhere()).session_id)

        async def told():
            events = [json.loads(subscriber.queue.get_nowait()) for _ in range(subscriber.queue.qsize())]
            return [e["connection_id"] for e in events if e["type"] == "services.changed"]

        body = {"env_var": "A_TAG", "repo": "registry.test/a"}
        created = (await admin.post("/api/admin/mappings", json=body)).json()
        assert await told() == [conn["id"]]
        path = f"/api/admin/mappings/{created['id']}"
        await admin.put(path, json=body | {"host_key": f"127.0.0.1:{port}"})
        assert await told() == [conn["id"]]
        await admin.put(path, json=body | {"host_key": "10.9.9.9:22"})  # moved away from this server
        assert await told() == [conn["id"]]
        await admin.put(path, json=body | {"host_key": "10.9.9.9:22", "repo": "registry.test/b"})
        await admin.delete(path)
        assert await told() == []


# --- settings ---


async def test_settings(admin, monkeypatch):
    monkeypatch.setattr(settings, "session_grace_seconds", 90)
    monkeypatch.setattr(settings, "idle_timeout_seconds", 60)
    values = await get(admin, "settings")
    assert (values["idle_timeout_minutes"], values["session_grace_minutes"]) == (5, 2)  # fits the form
    assert values["login_failure_limit"] == settings.login_failure_limit
    new = values | {"idle_timeout_minutes": 45, "only_registered_instances": True}
    response = await admin.put("/api/admin/settings", json=new)
    assert (response.status_code, response.json()) == (200, new)
    assert (runtime.values.idle_timeout_minutes, runtime.values.only_registered_instances) == (45, True)
    assert await get(admin, "settings") == new
    async with Db() as db:
        assert (await db.get(AppSetting, "idle_timeout_minutes")).value == 45
    changes = (await last_audit("admin.settings.saved")).detail["changes"]
    assert changes["only_registered_instances"] == {"old": False, "new": True}
    assert "require_name" not in changes
    assert error(await admin.put("/api/admin/settings", json=new | {"idle_timeout_minutes": 1})) == (
        422, "invalid_request")
    assert runtime.values.idle_timeout_minutes == 45


async def test_a_new_timeout_applies_to_open_connections(admin):
    async with fake_server(Behaviour()) as port:
        await connect(admin, port)
        before = datetime.fromisoformat((await admin.get("/api/connections")).json()[0]["idle_closes_at"])
        new = await get(admin, "settings") | {"idle_timeout_minutes": 60}
        await admin.put("/api/admin/settings", json=new)
        after = datetime.fromisoformat((await admin.get("/api/connections")).json()[0]["idle_closes_at"])
        assert timedelta(minutes=29) < after - before < timedelta(minutes=32)
