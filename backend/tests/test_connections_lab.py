"""Log and terminal WebSockets against the real lab."""

import asyncio
import json
import logging
import re
from shlex import quote
from urllib.parse import urlencode

import pytest
import websockets
from conftest import eventually
from sqlalchemy import select
from test_connections import browser, close_code, connect, wait_for  # noqa: F401 - browser is a fixture
from test_ssh_lab import LAB_PASSWORD, PASSWORD_ONLY, leftovers, otp

from app.config import settings
from app.db import Db
from app.models import AuditEvent
from app.ssh.session_manager import sessions

pytestmark = [pytest.mark.lab, pytest.mark.usefixtures("lab")]


async def ready(browser, port=PASSWORD_ONLY):  # noqa: F811
    found = await connect(browser.http, port, username="deploy", password=LAB_PASSWORD)
    while found["state"] == "awaiting_challenge":  # at login, and after `sudo su` if the lab server is set to that
        code = {"prompt_id": found["prompt"]["id"], "answers": [otp.totp(otp.lab_secret())]}
        await browser.http.post(f"/api/connections/{found['id']}/challenge", json=code)
        found = await wait_for(browser.http, found["id"], "ready", "failed", "awaiting_challenge")
    assert found["state"] == "ready", found
    return sessions.get(browser.http.cookies[settings.session_cookie], found["id"])


async def read_until(ws, wanted):
    seen = type(wanted)()
    async with asyncio.timeout(15):
        while wanted not in seen:
            seen += await ws.recv()
    return seen


async def run(conn, script, timeout=60):
    result = await conn.runner.run(script, timeout=timeout)
    assert result.exit_code == 0, result.stderr
    return result.stdout


@pytest.fixture
async def chatty(browser):  # noqa: F811
    """(connection, container name) of a container with 300 lines in its log, one more every 0.3 s."""
    conn = await ready(browser)
    name = f"log-test-{conn.id.strip('-_').lower()}"
    image = (await run(conn, "docker images --format '{{.ID}} {{.Repository}}' | grep acme/worker | head -1")).split()[0]
    await run(conn, f"docker run -d --name {name} --entrypoint sh {image} -c "
              "'i=0; while [ $i -lt 300 ]; do i=$((i+1)); echo \"line $i É\"; done; echo \"Oops -x [a-z]*\" >&2; "
              "while true; do i=$((i+1)); echo \"line $i é\"; sleep 0.3; done'")
    yield conn, name
    if conn.state == "ready":
        await run(conn, f"docker rm -f {name}")


async def everything(ws):
    seen = ""
    async with asyncio.timeout(15):
        try:
            while True:
                seen += await ws.recv()
        except websockets.ConnectionClosedOK as closed:
            assert closed.rcvd.code == 1000
            return seen


async def test_logs_are_shared_and_stopped(browser, chatty):  # noqa: F811
    conn, name = chatty
    follow = f"logs -f --tail 50 {name}"
    url = f"/ws/logs/{conn.id}/{name}?lines=50"
    async with browser.ws(url) as first:
        await read_until(first, "line 302 é")
        async with browser.ws(url) as second, browser.ws(url + "&timestamps=true") as other:
            assert "line 290 É" in await read_until(second, "line 303 é")  # replayed
            assert "Z line 290" in await read_until(other, "line 303 é")
            assert len(conn.logs._shared) == 2
        await read_until(first, "line 306")  # survives the other tab
        await eventually(lambda: len(conn.logs._shared) == 1)
    await eventually(lambda: not conn.logs._shared)
    await asyncio.sleep(2)
    assert not await leftovers(conn, follow)

    async with browser.ws(url) as ws:  # the container goes away: a normal end
        await read_until(ws, "line")
        await run(conn, f"docker stop -t 0 {name}")
        assert await close_code(ws) == 1000
    async with browser.ws(f"/ws/logs/{conn.id}/no-such-container?search=x") as ws:
        assert "no such container" in (await read_until(ws, "container")).lower()


async def test_log_options(browser, chatty):  # noqa: F811
    conn, name = chatty

    async def logs(**options):
        async with browser.ws(f"/ws/logs/{conn.id}/{name}?" + urlencode(options)) as ws:
            return (await everything(ws)).splitlines()

    assert await logs(mode="head", lines=3) == ["line 1 É", "line 2 É", "line 3 É"]
    assert len(await logs(lines=20, follow=False)) == 20
    assert await logs(search="LINE 30 é", follow=False) == ["line 30 É"]
    assert await logs(search="line 1", follow=False, mode="head", lines=2) == ["line 1 É", "line 10 É"]
    assert (await logs(search="É", follow=False, lines=1))[0].startswith("line 3")
    assert await logs(search="oops -X [A-Z]*", follow=False) == ["Oops -x [a-z]*"]  # literal, stderr included
    assert await logs(search="'; echo injected; '", follow=False) == []
    assert await logs(since="1d", mode="head", lines=1) == ["line 1 É"]
    assert await logs(since="2099-01-01", follow=False) == []

    before = (await logs(lines=1, follow=False))[0].split()[1]
    async with browser.ws(f"/ws/logs/{conn.id}/{name}?" + urlencode({"search": "LINE", "lines": 2})) as ws:
        seen = (await read_until(ws, f"line {int(before) + 8} ")).split("line ")[1:]
        numbers = [int(part.split()[0]) for part in seen]
        assert numbers == list(range(numbers[0], numbers[0] + len(numbers)))  # no gap, nothing twice
    for bad in ({"lines": 0}, {"lines": 50001}, {"since": "yesterday"}, {"search": "a\nb"}, {"search": "x" * 201}):
        async with browser.ws(f"/ws/logs/{conn.id}/{name}?" + urlencode(bad)) as ws:
            assert await close_code(ws) == 1008
    await asyncio.sleep(1)
    assert not await leftovers(conn, "logs -f --since")


async def test_log_download(browser, chatty, monkeypatch):  # noqa: F811
    conn, name = chatty
    url = f"/api/connections/{conn.id}/containers/{name}/logs.txt"
    response = await browser.http.get(url)
    assert response.status_code == 200
    assert response.headers["content-type"] == "text/plain; charset=utf-8"
    assert re.fullmatch(rf'attachment; filename="{name}_\d{{8}}_\d{{6}}\.txt"', response.headers["content-disposition"])
    assert response.text.startswith("line 1 É\nline 2 É\n")
    assert len(response.text.splitlines()) > 300
    assert (await browser.http.get(url, params={"search": "line 299"})).text == "line 299 É\n"
    response = await browser.http.get(url.replace(name, "nope"))
    assert (response.status_code, response.json()["error"]["code"]) == (404, "not_found")
    assert (await browser.http.get(url, params={"lines": -1})).status_code == 400

    monkeypatch.setattr("app.routes.connections.MAX_DOWNLOAD", 1000)
    response = await browser.http.get(url)
    assert "Cut off here" in response.text.splitlines()[-1]
    assert len(response.content) < 1200
    monkeypatch.undo()

    # Cancelled half way: the remote command must stop and give its slot back.
    monkeypatch.setattr("app.ssh.log_streams.ContainerLogQuery.script", lambda query: "yes endless-download")
    async with browser.http.stream("GET", url) as response:
        async for _ in response.aiter_bytes():
            break
    await eventually(lambda: not conn.runner._download.locked())
    assert not await leftovers(conn, "yes endless-download")


async def open_terminal(browser, conn, **request):  # noqa: F811
    response = await browser.http.post(f"/api/connections/{conn.id}/terminals", json=request)
    assert response.status_code == 200, response.text
    return response.json()


@pytest.mark.parametrize("port", [PASSWORD_ONLY, 2203])
async def test_container_shell(browser, port):  # noqa: F811
    conn = await ready(browser, port)
    listed = await run(conn, "docker ps --format '{{.ID}} {{.Names}}'")
    container, name = next(line.split() for line in listed.splitlines() if "worker-1" in line)
    terminal = await open_terminal(browser, conn, kind="container", container_id=container, prefill="echo $((40+2))x")
    assert (terminal["title"], terminal["kind"], terminal["container_id"]) == (name, "container", container)
    async with browser.ws(f"/ws/terminal/{conn.id}/{terminal['id']}") as ws:
        seen = await read_until(ws, b"echo $((40+2))x")
        assert b"docker exec" not in seen
        assert b"SERVERFERRY" not in seen
        await ws.send(b"\r")
        await read_until(ws, b"42x\r\n")
        await ws.send(b"hostname; sleep 4714 & sleep 4715\r")
        await read_until(ws, container.encode())
        await asyncio.sleep(0.5)
    assert await leftovers(conn, "sleep 4714")
    assert (await browser.http.delete(f"/api/connections/{conn.id}/terminals/{terminal['id']}")).status_code == 204
    await asyncio.sleep(7)
    for command in ("sleep 4714", "sleep 4715", conn.id, "docker exec -e DEPLOY"):
        assert not await leftovers(conn, command)

    # Leaving normally closes it too.
    terminal = await open_terminal(browser, conn, kind="container", container_id=name)
    async with browser.ws(f"/ws/terminal/{conn.id}/{terminal['id']}") as ws:
        await ws.send(b"exit\r")
        assert await close_code(ws) == 1000


async def test_container_shell_problems(browser, chatty):  # noqa: F811
    conn, name = chatty

    async def problem(**request):
        response = await browser.http.post(f"/api/connections/{conn.id}/terminals", json=request)
        return response.json()["error"]

    assert (await problem(kind="container"))["code"] == "invalid_request"
    assert (await problem(kind="psql", container_id=name))["code"] == "invalid_request"
    assert (await problem(kind="container", container_id="nope"))["code"] == "not_found"
    login = {"username": "acme", "database": "acme_db"}
    assert "psql is not installed" in (await problem(kind="psql", container_id=name, psql=login))["message"]
    assert (await problem(kind="psql", container_id=name, psql=login | {"password": "a\nb"}))["code"] == "invalid_request"
    await run(conn, f"docker exec {name} sh -c 'rm -f /bin/sh /bin/bash'")
    assert "has no shell" in (await problem(kind="container", container_id=name))["message"]
    await run(conn, f"docker stop -t 0 {name}")
    assert "not running" in (await problem(kind="container", container_id=name))["message"]


async def test_psql(browser, caplog):  # noqa: F811
    caplog.set_level(logging.DEBUG)
    conn = await ready(browser)
    name = f"psql-test-{conn.id.strip('-_').lower()}"
    secret, database = "db pass'\"$1", "odd 'db' = x"
    image = (await conn.runner.run("docker images --format '{{.Repository}}:{{.Tag}}' | grep postgres | head -1")
             ).stdout.strip() or "postgres:17-alpine"
    await run(conn, f"docker run -d --name {name} -e POSTGRES_USER=acme -e POSTGRES_PASSWORD={quote(secret)} "
              f"-e POSTGRES_DB={quote(database)} -e POSTGRES_INITDB_ARGS=--auth-local=scram-sha-256 {image}", 300)
    try:
        await run(conn, f"for i in $(seq 60); do docker exec {name} pg_isready -h 127.0.0.1 && exit; sleep 0.5; done; exit 1")
        login = {"username": "acme", "database": database, "password": secret}

        async def psql(**changes):
            terminal = await open_terminal(browser, conn, kind="psql", container_id=name, psql=login | changes)
            return terminal, browser.ws(f"/ws/terminal/{conn.id}/{terminal['id']}")

        terminal, socket = await psql()
        assert terminal["title"] == f"{database} on {name}"
        async with socket as ws:
            seen = await read_until(ws, b"=# ")
            assert seen.startswith(b"Password for user acme: ")
            await ws.send(b"select current_user || '!', 40+2;\r")
            seen += await read_until(ws, b"acme!")
            await ws.send(b"create table t(i int);\r")
            seen += await read_until(ws, b"read-only transaction")
            assert secret.encode() not in seen
            assert secret not in (await run(conn, "ps -eo args; cat /proc/[0-9]*/environ | tr '\\0' '\\n' | grep -v ^POSTGRES_PASS"))
            assert conn.terminals[terminal["id"]]._request.psql.password is None
            await ws.send(b"\\q\r")
            assert await close_code(ws) == 1000

        _, socket = await psql(read_only=False)
        async with socket as ws:
            await read_until(ws, b"=# ")
            await ws.send(b"create table t(i int);\r")
            await read_until(ws, b"CREATE TABLE")
            await ws.send(b"select pg_sleep(4716);\r")
            await asyncio.sleep(0.5)
        for terminal in list(conn.terminals.values()):
            terminal.close()
        await asyncio.sleep(7)
        assert not await leftovers(conn, "psql --username")

        _, socket = await psql(password="wrong-db-pass")
        async with socket as ws:
            seen = await read_until(ws, b"Press Enter")
            assert b"password authentication failed" in seen
            assert b"wrong-db-pass" not in seen
            await ws.send(b"\r")
            assert await close_code(ws) == 1000

        _, socket = await psql(password=None)  # psql asks the user
        async with socket as ws:
            await read_until(ws, b"Password for user acme: ")
            await ws.send(secret.encode() + b"\r")
            await read_until(ws, b"=# ")
        # Trusted connections do not ask, and then nothing is typed.
        await run(conn, f"docker exec {name} sh -c 'sed -i s/^local.*/local\\ all\\ all\\ trust/ $PGDATA/pg_hba.conf'; "
                  f"docker kill -s HUP {name}; sleep 1")
        _, socket = await psql()
        async with socket as ws:
            seen = await read_until(ws, b"=# ")
            assert b"Password" not in seen
            assert secret.encode() not in seen
        async with Db() as db:
            events = list(await db.scalars(select(AuditEvent).where(
                AuditEvent.action == "terminal.psql", AuditEvent.target == name).order_by(AuditEvent.at)))
        assert [event.detail for event in events] == [
            {"user": "acme", "database": database, "read_only": read_only}
            for read_only in (True, False, True, True, True)]
        assert secret not in caplog.text
        assert "wrong-db-pass" not in caplog.text
    finally:
        await conn.runner.run(f"docker rm -fv {name}")


@pytest.mark.parametrize("port", [PASSWORD_ONLY, 2203])
async def test_psql_in_the_sample_project(browser, port):  # noqa: F811
    conn = await ready(browser, port)
    container = (await run(conn, "docker ps -q --filter label=com.docker.compose.service=db")).split()[0]
    secret = (await run(conn, "sed -n 's/^DB_PASSWORD=//p' /srv/acme/.env")).strip().strip("'\"")
    login = {"username": "acme", "database": "acme_db", "password": secret}
    terminal = await open_terminal(browser, conn, kind="psql", container_id=container, psql=login)
    async with browser.ws(f"/ws/terminal/{conn.id}/{terminal['id']}") as ws:
        seen = await read_until(ws, b"acme_db=")
        assert (b"Password for user" in seen) == (port == PASSWORD_ONLY)
        await ws.send(b"select 'rows=' || count(*) from invoices;\r")
        seen += await read_until(ws, b"rows=100")
        await ws.send(b"delete from invoices;\r")
        seen += await read_until(ws, b"read-only transaction")
    assert secret.encode() not in seen


async def test_terminal_survives_a_refresh(browser):  # noqa: F811
    conn = await ready(browser)
    base = f"/api/connections/{conn.id}/terminals"
    terminal = (await browser.http.post(base, json={"root": True, "prefill": "echo $((40+2))x"})).json()
    assert terminal["title"].startswith("root@")
    url = f"/ws/terminal/{conn.id}/{terminal['id']}"
    async with browser.ws(url) as ws:
        await read_until(ws, b"echo $((40+2))x")
        await ws.send(b"\r")
        await read_until(ws, b"42x\r\n")
        await ws.send(json.dumps({"type": "resize", "cols": 77, "rows": 22}))
        await ws.send(json.dumps({"type": "resize", "cols": "x"}))
        await ws.send("not json")
        await ws.send(b"stty size\r")
        await read_until(ws, b"22 77\r\n")
    assert (await browser.http.get(base)).json() == [terminal]
    async with browser.ws(url) as ws, browser.ws(url) as other_tab:
        assert b"22 77\r\n" in await read_until(ws, b"22 77\r\n")
        await ws.send(b"id -un\r")
        await read_until(other_tab, b"root\r\n")

        # A flood must not break the connection or grow without limit.
        await ws.send(b"seq 1 300000; echo flood-$((1+1))\r")
        await asyncio.gather(read_until(ws, b"flood-2\r\n"), read_until(other_tab, b"flood-2\r\n"))
        assert len(conn.terminals[terminal["id"]]._replay) <= 256 * 1024
        await ws.send(b"exit\r")
        assert await close_code(ws) == 1000
        assert await close_code(other_tab) == 1000
    assert (await browser.http.get(base)).json() == []
    async with browser.ws(url) as ws:
        assert await close_code(ws) == 4404


async def test_channel_limit(browser):  # noqa: F811
    conn = await ready(browser)
    base = f"/api/connections/{conn.id}/terminals"
    opened = [(await browser.http.post(base, json={"root": False})).json()["id"]
              for _ in range(settings.interactive_channels)]
    response = await browser.http.post(base, json={"root": False})
    assert (response.status_code, response.json()["error"]["code"]) == (429, "channel_limit")
    async with browser.ws(f"/ws/logs/{conn.id}/abc") as ws:
        assert await close_code(ws) == 4429
    assert (await browser.http.delete(f"{base}/{opened[0]}")).status_code == 204
    assert (await browser.http.post(base, json={"root": False})).status_code == 200
