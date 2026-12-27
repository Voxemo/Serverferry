"""Check the running lab from outside, over SSH, the way the app uses it.

  uv run --no-project --with asyncssh python lab/selftest.py

Makes one deliberately wrong sudo attempt per server and changes nothing.
"""
import asyncio
import json
import os
import sys

import asyncssh

import otp

HOST = "127.0.0.1"
USER = os.environ.get("LAB_SSH_USER", "deploy")
PASSWORD = os.environ.get("LAB_SSH_PASSWORD", "deploy-lab-pass")
SERVERS = {"lab-password": 2201, "lab-otp-first": 2202, "lab-otp-last": 2203, "lab-systemd": 2204}
PROMPTS = {"lab-password": [], "lab-systemd": [], "lab-otp-first": ["Verification code: ", "Password: "],
           "lab-otp-last": ["Password: ", "Verification code: "]}
MARK = "[[SUDO-PROMPT]]"
failed = False


def check(server, what, ok, detail=""):
    global failed
    failed |= not ok
    print(f"{'ok  ' if ok else 'FAIL'} {server:14} {what}{'  ' + str(detail) if detail != '' else ''}")


class Client(asyncssh.SSHClient):
    def __init__(self):
        self.prompts, self.password_requests = [], 0

    def password_auth_requested(self):
        self.password_requests += 1
        return PASSWORD if self.password_requests == 1 else None

    def kbdint_auth_requested(self):
        return ""

    def kbdint_challenge_received(self, name, instructions, lang, prompts):
        self.prompts += [text for text, _ in prompts]
        return [otp.totp(otp.lab_secret()) if "code" in text.lower() else PASSWORD for text, _ in prompts]


async def root(conn, script, password=PASSWORD):
    """One command as root: password line, then a script for the shell started by su."""
    return await conn.run(f"sudo -k -S -p '{MARK}' su", input=f"{password}\n{script}\n", timeout=60)


async def test(server, port):
    client = Client()
    options = dict(username=USER, known_hosts=None, client_keys=None, agent_path=None, config=None)
    conn, client = await asyncssh.create_connection(Client, HOST, port, **options)
    async with conn:
        check(server, "login", client.prompts == PROMPTS[server], client.prompts or "password method")
        out = await conn.run("id -nG; docker ps", check=False)
        check(server, "deploy user cannot use docker", "docker" not in out.stdout.split() and "permission denied" in out.stderr)
        out = await root(conn, "id -un; tty; echo done; exit 7")
        check(server, "sudo su, script on stdin, no PTY",
              out.stdout == "root\nnot a tty\ndone\n" and out.exit_status == 7 and out.stderr == MARK,
              (out.stdout, out.stderr, out.exit_status))
        out = await conn.run(f"sudo -k -S -p '{MARK}' -v", input=PASSWORD + "\n")
        check(server, "sudo -v", out.exit_status == 0, (out.stderr, out.exit_status))
        out = await root(conn, "id", "wrong")
        check(server, "wrong sudo password", out.exit_status == 1 and not out.stdout, (out.stderr, out.exit_status))
        out = await conn.run(f"sudo -k -S -p '{MARK}' su -c 'id -un'", input=PASSWORD + "\n")
        check(server, "sudo su -c, refused on lab-otp-last only", (out.stdout == "root\n") == (server != "lab-otp-last"),
              (out.stdout, out.stderr, out.exit_status))

        out = await root(conn, "cd /srv/acme && docker compose config --no-interpolate --format json")
        services = json.loads(out.stdout)["services"]
        check(server, "compose config --no-interpolate", len(services) >= 1,
              {name: service["image"].rpartition("/")[2] for name, service in services.items()})
        out = await root(conn, "stat -c '%U:%G %a' /srv/acme/.env; docker compose ls -a --format json")
        check(server, "project", out.stdout.startswith("root:root 600\n"), out.stdout.strip())
        out = await root(conn, "cd /srv/acme && docker compose ps --format '{{.Service}} {{.State}} {{.Health}}'")
        check(server, "containers", "running" in out.stdout, "; ".join(out.stdout.splitlines()))
        out = await root(conn, "cd /srv/acme && docker compose exec -T db psql -w -U acme -d acme_db -tAc 'select count(*) from invoices' </dev/null")
        if server == "lab-password":
            check(server, "psql needs a password", "no password supplied" in out.stderr)
        else:
            check(server, "psql without a password", out.stdout == "100\n", (out.stdout, out.stderr[len(MARK):]))
        out = await root(conn, "cd /srv/acme && P=$(docker compose exec -T db printenv POSTGRES_PASSWORD </dev/null)\n"
                               "PGPASSWORD=$P docker compose exec -T -e PGPASSWORD db psql -w -U acme -d acme_db -tAc 'select count(*) from customers' </dev/null")
        check(server, "psql with the password", out.stdout == "4\n", (out.stdout, out.stderr[len(MARK):]))
        out = await root(conn, "cd /srv/acme && docker compose logs --no-log-prefix worker | wc -l; docker compose logs worker | grep -c ERROR\n"
                               "for s in db worker; do docker compose exec -T $s sh -c 'command -v bash || echo no bash' </dev/null; done")
        lines = out.stdout.splitlines()
        check(server, "worker log, shells", int(lines[0]) > 4000 and int(lines[1]) > 0 and lines[2:] == ["/bin/bash", "no bash"], lines)
        out = await root(conn, "command -v crane skopeo; curl -sS -o /dev/null -w '%{http_code}' https://registry.lab.test/v2/")
        check(server, "tools / registry TLS trusted", out.stdout.endswith("401"), out.stdout.split())
        out = await root(conn, "docker buildx imagetools inspect registry.lab.test/acme/web-app:latest --format '{{json .Manifest}}'")
        if "no basic auth credentials" in out.stderr:
            check(server, "logged out of the registry", server == "lab-otp-last", "run: lab-ctl login")
            return
        digest = json.loads(out.stdout)["digest"]
        check(server, "buildx imagetools inspect", digest.startswith("sha256:"), digest)
        if server != "lab-otp-last":
            out = await root(conn, "crane digest registry.lab.test/acme/web-app:latest; crane ls registry.lab.test/acme/web-app")
            check(server, "crane digest, crane ls", out.stdout.startswith(digest + "\n"), out.stdout.split()[1:])


async def main():
    for server, port in SERVERS.items():
        try:
            await test(server, port)
        except (OSError, asyncssh.Error, ValueError, KeyError) as error:
            check(server, "stopped", False, repr(error))
    sys.exit(failed)


asyncio.run(main())
