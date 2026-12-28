# Running Serverferry for a team

How to put it on a server, every setting, and how to look after it. To try it on your own PC, the
[quick start](../README.md#quick-start) is enough.

- [Put it on a server](#put-it-on-a-server)
- [Which servers it works with](#which-servers-it-works-with)
- [Settings](#settings)
- [Look after it](#look-after-it)
- [What is stored](#what-is-stored)
- [Common problems](#common-problems)

There is no login for normal use: people log in to the *servers* with their own SSH user. **Keep the app behind a VPN.**

## Put it on a server

The server needs Docker with Compose, and must reach the other servers over SSH.

1. Copy this folder to the server (without `.env`, `node_modules` and `.venv`).
2. Create `.env` from `.env.example` and set:

   | Setting | Value |
   |---|---|
   | `POSTGRES_PASSWORD`, `ADMIN_PASSWORD` | New, strong values |
   | `ALLOWED_HOSTS` | The ranges your servers are in, e.g. `10.20.0.0/16` |
   | `SITE_HOST` | The name people type, e.g. `deploy.internal.example` |
   | `FRONTEND_BIND` | The server's VPN/LAN address |

3. Start with HTTPS:
   ```
   docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d --build
   ```
4. Open `https://<SITE_HOST>:8801`.
5. Go to `/admin`, change the password, then add your servers with their name, environment, project folder and `.env`
   location.
6. Try one server that is not critical first.

**Certificate.** By default Caddy signs with its own CA and browsers warn until each PC trusts it. Copy that CA with
`docker compose cp frontend:/data/caddy/pki/authorities/local/root.crt .`. To use your own certificate instead, put
`site.crt` and `site.key` in `./certs` and set `TLS_DIRECTIVE=tls /certs/site.crt /certs/site.key`.

**fail2ban.** All SSH logins come from this one server. The app pauses after 3 failed logins in 10 minutes, below
fail2ban's usual limit of 5. Allow-listing this server's IP on the others is safer still.

| Port | What | Reachable from |
|---|---|---|
| 8801 | Web app | The machine it runs on, until you change `FRONTEND_BIND` |
| 8800 | Backend API | That machine only |
| 5440 | Postgres | That machine only |

## Which servers it works with

Each one needs SSH with a password or an SSH key (one-time codes are fine, also after `sudo su`), the right to run `sudo su`,
and Docker with the Compose plugin for the Docker pages. `crane` is optional: without it people cannot browse tags, only type them. There is an
**Install crane** button.

**Tested on:** Ubuntu 22.04, 24.04 and 26.04, Debian 12 and 13, Rocky Linux 9 and 10, AlmaLinux 8, Fedora 45, Amazon Linux 2023,
openSUSE Leap 15.6 and 16, Arch, Alpine 3.23 and CentOS 7. Each ran in a container, on an Intel/AMD processor. Alpine has no systemd, so no
Systemctl tab. On CentOS 7 that tab has not been tested.

## Settings

In `.env`; run `up -d` again after a change.

| Name | Default | Meaning |
|---|---|---|
| `BACKEND_PORT`, `FRONTEND_PORT`, `POSTGRES_PORT` | 8800, 8801, 5440 | Ports on this machine. `FRONTEND_PORT` does not change the HTTPS port in `docker-compose.prod.yml` |
| `FRONTEND_BIND` | `127.0.0.1` | Address the web app listens on |
| `POSTGRES_PASSWORD` | none | Database password. Set it before the first start; changing it later needs an `ALTER USER` too |
| `ADMIN_USERNAME`, `ADMIN_PASSWORD` | `admin`, none | Create the admin account on the first start only. Change the password in the panel afterwards. Put values with `$` or `#` in single quotes |
| `ALLOWED_HOSTS` | private ranges | Servers the app may contact: CIDRs, IPs, names, wildcards |
| `LOGIN_FAILURE_LIMIT`, `LOGIN_FAILURE_WINDOW_SECONDS` | 3, 600 | Failed logins per server before a pause |
| `IDLE_TIMEOUT_SECONDS` | 1800 | Disconnect when nobody uses the app |
| `SESSION_GRACE_SECONDS` | 600 | Disconnect after the last tab closes |
| `SITE_HOST` | – | Name people type in the browser. Without it, only IP addresses and `localhost` work |
| `TLS_DIRECTIVE` | `tls internal` | Certificate, production file only |

Timeouts and login limits can also be changed in the admin panel. Once saved there, the panel's values win over `.env`.

## Look after it

| Task | Command |
|---|---|
| State | `docker compose ps` |
| Logs | `docker compose logs -f backend` |
| Update after changing the code | the same `up -d --build` command; database migrations run by themselves |
| Stop | `docker compose down` (data is kept; `-v` would delete the database) |
| Locked out of the admin panel | `docker compose exec backend python -m app.reset_admin`, resets it to the values in `.env` |
| Back up the database | `docker compose exec -T db pg_dump -U serverferry -Fc serverferry > serverferry.dump` (run in Linux or Git Bash; PowerShell 5 damages binary output) |
| Restore it | stop `backend`, then `docker compose exec -T db pg_restore -U serverferry -d serverferry --clean --if-exists < serverferry.dump` |

Restarting the app closes all SSH connections. A deploy that is running continues on its server and is picked up at the
next login to that server.

## What is stored

- **In Postgres:** deployments with their output, activity, access history (typed name, SSH user, IP, times), server list, SSH
  host fingerprints, mappings, settings, and the admin password as a hash.
- **Never stored:** SSH and sudo passwords, SSH keys and their passphrases, one-time codes, database passwords, `.env` and other file contents. Passwords are held in memory
  while connected, a key only until the login is over. Python cannot guarantee that memory is wiped afterwards.
- **On each server:** `.env.bak.*` next to `.env` (newest 20), and job files in `/var/tmp/serverferry` (removed after 7 days
  when the next deploy runs). For the Files tab, only readable by root: older versions of edited files in
  `/var/lib/serverferry/versions` (newest 20 per file) and deleted files in a trash folder, until someone empties it in the app.

Names are typed by users, so they are not proof of identity. The SSH user and IP address are. With a shared SSH user,
the app cannot tell people apart reliably, and other programs of that user on the server can get at its root access. Personal SSH users are safer. On Docker Desktop every visitor shows Docker's own IP; on a Linux server the
real one is shown.

## Common problems

| Problem | Reason and fix |
|---|---|
| `set ADMIN_PASSWORD in .env` when starting | `.env` is missing or incomplete, see above |
| The page opens, but everything fails with a message about `SITE_HOST` | Set `SITE_HOST` in `.env` to the name in the address bar and run `up -d` again |
| "not on the list of servers" | Add the server in the admin panel, or its range to `ALLOWED_HOSTS` |
| The admin panel shows the same IP, such as `172.18.0.1`, for everyone | Docker Desktop hides visitor addresses. On a Linux server they are the real ones |
| Name of a server not found, but it works from your PC | Containers use the server's DNS. Use the IP address |
| Everything says "Docker login required" | Root on that server is logged out of the registry. The button opens a terminal with `docker login` ready |
| Login paused | Too many failed logins for that server. Wait for the countdown |
| Fingerprint changed | The server was reinstalled, or something is intercepting the connection. Only an admin can accept it: find out why it changed, sign in to the admin panel, connect to the server in the same browser, compare and accept |
| "sudo only works from a terminal" | `requiretty` is set in that server's sudoers |

The full list is on the app's `/help` page.
