# Local lab

Four SSH servers with their own Docker, and a private registry, on this PC. The app talks to them exactly as it talks to real servers.

Everything here is throwaway: the logins are for local containers and the ports listen on `127.0.0.1` only. The servers run as privileged containers, so do not run the lab on a shared machine.

## Start

The app's Compose project creates the network `serverferry`, so start that first.

```
docker compose up -d
docker compose -f lab/docker-compose.yml up -d --build
docker compose -f lab/docker-compose.yml ps
```

The first start takes one to three minutes. The servers are ready when they are `healthy`.

| Command | Does |
|---|---|
| `docker compose -f lab/docker-compose.yml stop` / `start` | Pause the lab. Everything is kept |
| `bash lab/reset.sh` or `powershell -ExecutionPolicy Bypass -File lab\reset.ps1` | Delete the lab's containers and volumes and build it again. Host keys change too, so the app will report a changed host key |
| `uv run --no-project --with asyncssh python lab/selftest.py` | Check logins, sudo, Docker and the registry from outside |

## Servers

Login: user `deploy`, password `deploy-lab-pass`. sudo asks for the same password.

| | `lab-password` | `lab-otp-first` | `lab-otp-last` |
|---|---|---|---|
| Address in the app | `lab-password`, port 22 | `lab-otp-first`, port 22 | `lab-otp-last`, port 22 |
| From this PC | `ssh -p 2201 deploy@127.0.0.1` | port 2202 | port 2203 |
| Login asks for | password | one-time code, then password | password, then one-time code |
| SSH method | `password` | `keyboard-interactive` | `keyboard-interactive` |
| sudo allows | everything | only `su` (also with arguments) | only `su` without arguments |
| crane | installed | installed | **not installed** |
| Docker image store | overlay2 (older installs) | containerd (new default) | containerd |
| Registry login (root) | logged in | logged in | **logged out** |

One-time code: `python lab/otp.py`. Secret for an authenticator app: `JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP`. Codes can be reused and there is no rate limit.

The fourth server, `lab-systemd` (port 2204 from this PC), logs in like `lab-password` and runs systemd as its first process. Use it for the Systemctl tab. Its sample services are in `systemd/units/`:

| Service | Behaviour |
|---|---|
| `acme-api` | Healthy, supports reload, has fake secrets in its file |
| `acme-broken` | Ends with exit code 3 one second after every start |
| `acme-crashloop` | The same, and systemd starts it again every 5 seconds |
| `acme-stubborn` | Needs 8 seconds to stop |
| `acme-cleanup` | A job, run every night by a timer |
| `acme-web` | Needs `acme-cache`, so it stops together with it |
| `acme-shard@1`, `acme-shard@2` | Two copies of one template |
| `acme-legacy` | Writes its log to `/var/log/acme-legacy.log`, not to the journal |

It also has nginx, to try the check before saving in the Files tab.

`lab-ctl kill-ssh` and `new-host-keys` are not meant for it. No server has skopeo, only `lab-systemd` has systemd, and `deploy` cannot use Docker without root. If the app does not run in Docker, use `127.0.0.1` with the ports above and add `127.0.0.1` to `ALLOWED_HOSTS`.

## Sample project

Each server has `/srv/acme`, owned by root, with 7 services plus `worker-scheduler` (shares `WORKER_TAG` with `worker`), `edge-proxy` and `db` (both with a fixed tag). `analytics` uses `${ANALYTICS_TAG:-v0.9.4}`.

What you should see at the start:

| | State |
|---|---|
| `web-app`, all servers | Tag `latest`, and the registry has a newer image |
| `notifier` on `lab-otp-first` | Runs `v2.9.0-hotfix`, which is no longer in the registry |
| `analytics` on `lab-otp-last` | No line in `.env`; the default is used |
| `lab-otp-last` | Login required for every image |
| Everything else | Up to date |

Tags for testing failures:

| Tag | Behaviour |
|---|---|
| `billing:v1.5.0-broken` | Exits at once and keeps restarting |
| `auth-service:v2.3.0-unhealthy` | Keeps running, but becomes unhealthy after about 30 seconds |

`auth-service`, `billing`, `web-app` and `db` have a health check.

### Database

`db` runs PostgreSQL 17 with user `acme` and database `acme_db`. The password is `DB_PASSWORD` in that server's `.env`. The tables `customers` (4 rows) and `invoices` (100 rows) are created on the first start from `/srv/acme/db/init.sql`.

| | `psql` inside the container |
|---|---|
| `lab-password` (`fake-db-pa$$word#1`) | Always asks for the password |
| `lab-otp-first` (`fake-db-password-2`), `lab-otp-last` (`fake-db-password-3`) | No password needed, the image's default. A wrong one is accepted too |

### Logs and shells

- `worker` writes 4000 lines when it starts (dated over the last hours) and then one a second: four levels in colour, request ids, some errors with a stack trace, and non-ASCII text. `seq=` counts the entries, so gaps are easy to spot.
- `db` has `bash`. All other services have only `sh`.

### Git repositories

Every server has four, made by `server/lab-repos.sh` on the first start. Their origins are folders in `/var/lib/lab/origin`.

| | State |
|---|---|
| `/srv/shop` | Owned by `deploy`, a Docker project. Fetching finds two new commits; the branch `feature/new-cart` is only at origin |
| `/srv/site` | The server and origin both have a commit of their own, so it cannot be pulled |
| `/srv/tools` | Owned by root. A changed file is in the way of the next pull |
| `/srv/private-app` | No access to its origin |

To get them back to this state: `rm -rf /srv/shop`, then `lab-repos` as root on that server.

## Registry

`registry.lab.test`, user `deployer`, password `registry-lab-pass`. It uses HTTPS with the lab's own CA, which the servers trust. It can only be reached from inside Docker.

Change its content:

```
docker compose -f lab/docker-compose.yml run --rm --no-deps seed lab-seed update web-app latest
docker compose -f lab/docker-compose.yml run --rm --no-deps seed lab-seed add billing v1.6.0
docker compose -f lab/docker-compose.yml run --rm --no-deps seed lab-seed remove worker v0.13.0
```

`update` pushes a new image under the same tag, which gives "Update available". Each `up` runs the seeder again and brings back removed sample tags; it does not touch existing ones.

## Simulate problems

```
docker compose -f lab/docker-compose.yml exec <server> lab-ctl <command>
```

| To test | Command |
|---|---|
| Registry login expired | `logout`, and `login` to undo |
| No internet; SSH and the registry still work | `offline` (refused at once) or `offline drop` (hangs until timeout), and `online` |
| Changed SSH host key | `new-host-keys` |
| Lost VPN: traffic silently dropped | `drop-ssh 30` (seconds; restores itself), or `restore-ssh` |
| SSH connection cut at once | `kill-ssh` |
| User is not in sudoers | `sudo-deny` |
| sudo allowed, but not for `su` | `sudo-no-su` |
| sudo refuses without a terminal | `sudo-tty` |
| sudo without a password | `sudo-nopasswd` |
| sudo wants the password of root, as on SUSE (`root-` and the normal one) | `sudo-rootpw` |
| Login with an SSH key | See below |
| `sudo su` also asks for a code | `sudo-code` (password first), `sudo-code-first`, or `sudo-code-always` (sudo never remembers it) |
| Normal sudo rights again | `sudo-reset` |
| What is changed right now | `status` |

To log in with a key, make one without a passphrase (`ssh-keygen -t ed25519 -f labkey`), copy its public half to the server and allow keys only:

```
docker cp labkey.pub serverferry-lab-lab-password-1:/tmp/labkey.pub
docker compose -f lab/docker-compose.yml exec lab-password sh -c "lab-ctl add-key < /tmp/labkey.pub"
docker compose -f lab/docker-compose.yml exec lab-password lab-ctl login-key
```

`login-key-more` asks for the key and then for what the server normally wants, and `login-reset` puts it back. Not meant for `lab-systemd`. Do not commit the key.

A server restart also ends `offline` and `drop-ssh`. Changed sudo rights stay until `sudo-reset`.

"Pulled, not deployed" (image pulled, container still old): in a root shell on the server, `cd /srv/acme && docker compose pull web-app`.

To restart a server: `docker compose -f lab/docker-compose.yml restart lab-password`. A crane installed by the app survives a restart, but not a rebuild of the container.

## Use your own registry and images

1. Copy `lab/.env.example` to `lab/.env`.
2. Set `LAB_REGISTRY_HOST` and `LAB_REPO_PREFIX`.
3. For each image set `LAB_<NAME>_REPO`, `LAB_<NAME>_VAR` and `LAB_<NAME>_TAG`. For services you do not need, leave `_REPO` empty.
4. If the registry's certificate comes from a company CA, put the CA certificate in `lab/extra-ca/` as a `.crt` file.
5. Run the reset script. The project files are only written on a server's first start, so a plain `up` does not apply changes.
6. Connect with the app, open its terminal and run `docker login <your registry>` as root. Then use **Deploy all**.

Seeding is skipped whenever `LAB_REGISTRY_HOST` is not `registry.lab.test`. The servers then try to start the project without a login. That works for public images; for private ones they carry on without containers until you log in and deploy.

`db` and `edge-proxy` are left out with your own registry.

Your images get no settings beyond the sample environment variables. One that needs a database or other variables will stop; add them to `/srv/acme/docker-compose.yml` on that server.
