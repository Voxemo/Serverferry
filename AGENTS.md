# Briefing for AI assistants (and new developers)

Serverferry is a web app to run Linux servers over SSH, as root through `sudo su`: deploying Docker Compose projects, containers,
systemctl services, logs and terminals. FastAPI + asyncssh backend, static
Next.js frontend behind Caddy, Postgres. Mistakes here break production servers: prefer small, tested changes.

Read next: [docs/TECHNICAL.md](docs/TECHNICAL.md) (how it works and why), [docs/contract.md](docs/contract.md) (every route and
event), `backend/app/schemas.py` (authority for every payload). Running it for a team: [docs/OPERATIONS.md](docs/OPERATIONS.md).

## Commands

| What | Command |
|---|---|
| Run everything | `docker compose up -d --build`, then http://localhost:8801 |
| Live reload | `docker compose -f docker-compose.yml -f docker-compose.dev.yml up` |
| Test servers | `docker compose -f lab/docker-compose.yml up -d --build` (see `lab/README.md`) |
| Backend tests, fast | `cd backend && uv run pytest -m "not lab"` (needs the `db` container) |
| Backend tests, all | `cd backend && uv run pytest` (needs the lab; never two runs at once) |
| Lint | `cd backend && uv run ruff check .` |
| Frontend checks | `cd frontend && npm ci && npm run typecheck && npm run lint && npm run build` |
| New migration | change `app/models.py`, `uv run alembic revision --autogenerate -m "..."`, read it, `uv run alembic upgrade head` |

## Rules that must not be broken

1. **One backend worker.** SSH connections, passwords, locks and running jobs live in that process's memory.
2. **No secrets anywhere durable or visible.**
   - *Login secrets* (SSH, sudo and psql passwords, SSH keys, one-time codes) never go to the database, logs, audit, exceptions,
     process arguments, environment variables or back to the browser. No exceptions.
   - *`.env` values and what is in files* never go to the database, app logs, audit, process arguments or environment variables either.
     The browser **may** get them only when the user opens that content: a file, an older version or a download in the Files tab, the
     result of checking the text they are saving, or a diff in the Git tab. There they are shown in full on purpose, because the user
     has root on that server anyway. Do not mask them there or remove this. Terminals, container shells and container or service logs
     also show what the server prints, unchanged.
   - Everywhere else the browser **may not** get them: services, tag previews, `.env` backups, deployments and their logs, history, admin
     panel, events, and the Systemctl tab's service file, which stays masked. There, only image tags, repo names and the lines being
     changed are sent. Lists of files and repositories show names, never contents.
   - Answers with contents are sent with `no-store` and only to the user who asked, never as an event. The browser keeps them in memory
     only (`lib/file-drafts.ts`), never in `localStorage` or `sessionStorage`. Older versions and the trash stay on that server,
     for root only; `.env.bak.*` lies next to `.env` with the same owner and permissions.
3. **Every value in a shell script goes through `shlex.quote`**, after validation. Scripts run as root and must work in POSIX
   `sh` (dash, busybox), not only bash.
4. **All root commands go through `RootRunner`**, which uses exactly `sudo su`. Do not "simplify" to `sudo <cmd>` or
   `su -c`: many servers only allow `sudo su`. Never send the password before sudo's marker appears. If sudo asks for a code,
   one root shell stays open and everything goes through it.
5. **Never retry a password.** Failed logins can get this app's IP banned for the whole team.
6. **`.env` is edited in place**: only the characters of the value change. Always checksum, backup, temp file, rename.
7. **Deployments run detached on the server.** The job folder there is the truth; the backend only follows it.
8. **`docker compose up -d` exiting 0 does not mean the container works.** Keep the health check after it.
9. **Compose runs with a clean environment** (`clean` in `services/shell.py`), because shell variables override `.env`.
10. **Compare image digests without `--platform`**, and test for "login required" before "not found".
11. `schemas.py`, `docs/contract.md` and `frontend/lib/types.ts` (admin: `lib/admin-types.ts`) change together.
12. UI colours come only from the tokens in `app/globals.css`, in both themes. Maroon (`accent`) is only for the frame, the main
    action and what is selected, never for an error. Every other colour means state, always with a shape and text.
    Tag changes are always shown with the `TagChange` component. Hover texts use `tip()`, never `title`.
13. User-visible behaviour changes also go into the help page (`frontend/components/help/content.tsx`).

## Where to look

| To change | Look in |
|---|---|
| Login, SSH keys, one-time codes, host keys | `backend/app/ssh/auth_client.py`, `private_key.py`, `hostkeys.py`, `session_manager.py` |
| Running commands as root | `backend/app/ssh/root_runner.py`; when sudo asks for a code: `root_session.py` |
| Terminals, container shells, psql | `backend/app/ssh/terminals.py`, `container_shell.py` |
| Logs | `backend/app/ssh/log_streams.py`, `backend/app/routes/ws.py`, `frontend/components/logs/` |
| Systemctl services | `backend/app/services/systemd_service.py`, `frontend/components/systemctl/` |
| Files tab: listing, saving, checks, trash, uploads | `backend/app/services/file_*.py` (what is refused: `file_rules.py`), `frontend/components/files/` |
| Git tab: pull, switch, commit, push | `backend/app/services/git_*.py` (as which user git runs: `git_shell.py`), `frontend/components/git/` |
| Idle and tab-close timeouts, access history | `session_manager.py`, `backend/app/services/access_log.py` |
| `.env` parsing, writing, backups | `backend/app/services/env_parser.py`, `env_service.py` |
| Which variable belongs to which service | `backend/app/services/compose_service.py` |
| Tag lists, digests, statuses | `backend/app/services/registry_service.py` |
| Deploying, rollback, stop/start | `backend/app/services/deploy_service.py` |
| Admin panel | `backend/app/routes/admin.py`, `services/admin_*.py`, `frontend/components/admin/` |
| Main screens | `frontend/components/{shell,connect,services,deploy,containers,systemctl,terminal,history}/` |

Real server addresses, company names and passwords do not belong in this repository, including tests and docs.
