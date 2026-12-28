# Technical guide

How the app works and why it is built this way, for people and for AI assistants. It describes the code as it is; when they disagree, the
code is right and this file needs a fix.

| You want to | Read |
|---|---|
| Understand the app in ten minutes | Sections 1 to 4 |
| Change something | Section 17, then the section of that part. The rules that must not be broken are in [AGENTS.md](../AGENTS.md) |
| Know a route, payload or event | [contract.md](contract.md), and `backend/app/schemas.py` for the exact fields |
| Run it for a team | [OPERATIONS.md](OPERATIONS.md) |
| Review the security | Sections 5, 6 and 13, and [SECURITY.md](../SECURITY.md) |

## Contents

1. [Overview](#1-overview)
2. [Vocabulary](#2-vocabulary)
3. [Repository map](#3-repository-map)
4. [One request, from click to server](#4-one-request-from-click-to-server)
5. [Life of a connection](#5-life-of-a-connection)
6. [Running commands as root](#6-running-commands-as-root)
7. [From compose file to services table](#7-from-compose-file-to-services-table)
8. [Editing `.env`](#8-editing-env)
9. [A deployment](#9-a-deployment)
10. [Terminals, logs, systemctl, files and git](#10-terminals-logs-systemctl-files-and-git)
11. [Live updates](#11-live-updates)
12. [Database](#12-database)
13. [Security](#13-security)
14. [Frontend](#14-frontend)
15. [Development setup](#15-development-setup)
16. [Tests](#16-tests)
17. [How to add something](#17-how-to-add-something)
18. [Finding a problem](#18-finding-a-problem)
19. [Limits](#19-limits)

## 1. Overview

```mermaid
flowchart LR
  B[Browser] -->|":8801"| C["Caddy<br>static pages, HTTPS"]
  C -->|"/api, /ws"| F["FastAPI on :8800<br>one worker"]
  F --> P[("Postgres")]
  F -->|"SSH, then sudo su"| S["Your servers"]
  S -->|"docker login of root"| R["Image registry"]
```

- **frontend/**: Next.js static export, no server-side code. Everything comes from the API.
- **backend/**: keeps all live state in memory: SSH connections, passwords, locks, running jobs, admin sessions.
- **Postgres**: only what must survive a restart or be shared. Never secrets.
- **Target servers**: nothing is installed on them except, on request, `crane`.

Because live state is in one process, the app cannot be scaled to several workers or replicas. That is deliberate: moving it
elsewhere would mean storing passwords outside the process.

The decisions that shape everything else:

| Decision | Reason |
|---|---|
| Everything runs through `sudo su`, never `sudo <command>` | Many servers allow only that. See section 6 |
| No agent, only POSIX `sh` scripts sent over SSH | Works on servers where nothing may be installed, from CentOS 7 to Alpine |
| Passwords only in memory, one process | Nothing to steal from disk. The price: a restart means logging in again |
| Deployments run detached on the server | They survive a lost VPN, a closed laptop and a restart of this app |
| The server is the truth, not an exit code | After every action the state is read again, and that is what the user is told |
| `.env` is edited in place, by position | People write these files by hand. Quotes, comments and spacing are theirs |
| The backend decides, the page only shows | What is refused comes from the backend with its reason (`refused`, `locked`), and is checked again on every request |

## 2. Vocabulary

| Term | Meaning |
|---|---|
| browser session | One browser, identified by the `serverferry_session` cookie. All its tabs share connections |
| connection | One SSH login by one browser session: `InstanceConnection` |
| `host_key` | `"ip:port"` of a server after name resolution. Key for locks, history and broadcasts. Not the SSH host key |
| project | A Compose project: name + folder + compose files + `.env` path |
| instance | A row in the server list (admin panel) |
| job | One detached deployment on a server |

## 3. Repository map

```
backend/
  app/main.py            the app: Origin and Host checks, error handlers, routers
  app/schemas.py         every payload and event. The authority for the whole contract
  app/models.py          database tables
  app/config.py          settings from the environment
  app/errors.py          AppError, and which HTTP status each code gets
  app/events.py          the hub that sends events to browsers
  app/routes/            thin: check the input, call a service
  app/services/          the logic
  app/ssh/               connections, root, terminals, logs
  config/                optional variable -> repository mapping
  migrations/            Alembic
  tests/
frontend/
  app/                   three pages: / (the app), /help, /admin. globals.css has the design tokens
  components/<tab>/      one folder per tab. ui/ has the shared parts, shell/ the frame around the tabs
  lib/                   API client, live state, cache, and pure functions
  hooks/                 shared React hooks
lab/                     test servers and a registry, all in Docker
docs/                    this guide, contract.md, OPERATIONS.md
```

### Backend modules

| Module | Does |
|---|---|
| **`ssh/session_manager.py`** | `InstanceConnection` (one login) and `sessions` (all of them): connect, timeouts, closing |
| `ssh/hosts.py`, `hostkeys.py` | Which servers may be contacted; accepted fingerprints |
| `ssh/auth_client.py`, `private_key.py` | Answers the server's login questions |
| **`ssh/root_runner.py`** | The one way to run a command as root. `root_session.py` takes over where sudo asks for a code |
| `ssh/terminals.py`, `container_shell.py` | Interactive shells, `docker exec`, psql |
| `ssh/log_streams.py`, `output.py` | Live logs, shared by several tabs |
| `ssh/coordinator.py` | Per server, across all users: login pause, deploy lock, running deployment |
| **`services/compose_service.py`** | Finds projects, reads compose files and containers, ties each `.env` variable to its services |
| `services/env_parser.py`, `env_service.py` | Editing `.env`: the pure part, and the part on the server |
| `services/registry_service.py`, `crane_service.py` | Tags and digests; installing `crane` |
| **`services/deploy_service.py`** | Deployments: the script, following it, health, rollback |
| `services/docker_service.py`, `systemd_service.py` | Containers; systemd services |
| `services/file_*.py` | Files tab: `rules` (what is refused), `look` (reading), `service` (saving), `checks`, `moves` (copy, move, trash), `transfers` |
| `services/git_*.py` | Git tab: `shell` (runs git as the right user), `state`, `parse`, `service`, `send` (commit, push), `text` (words for people) |
| `services/shell.py` | Shared parts of the scripts |
| `services/audit.py`, `access_log.py` | Who did what; who was connected |
| `services/runtime.py`, `admin_*.py` | Settings that an admin can change while the app runs; the admin panel |

Start with the four in bold. The rest makes sense from there.

## 4. One request, from click to server

What happens on **Containers → Restart**. Every feature follows this path.

| Step | Where |
|---|---|
| 1. The button calls `api.containerAction(...)`, which is `POST /api/connections/{cid}/containers/{id}/restart` | `frontend/lib/api.ts` |
| 2. `OriginCheck` refuses the request unless it comes from the app's own page | `main.py` |
| 3. `Conn` finds the connection by the session cookie *and* the id. Somebody else's connection is "not found" | `routes/deps.py` |
| 4. The path is checked against `CONTAINER_PATTERN` before the function runs | `routes/containers.py` |
| 5. `act()` builds a small script, with the id through `quote`, and calls `conn.runner.run(script, timeout=90)` | `services/docker_service.py` |
| 6. The runner opens an SSH channel, runs `sudo su`, sends the password after sudo's marker, then the script | `ssh/root_runner.py` |
| 7. An exit code other than 0 becomes an `AppError` with a sentence, a hint and Docker's own words as `detail` | `errors.py` |
| 8. `audit.record` writes who did it, also when it failed | `services/audit.py` |
| 9. `hub.to_host` tells everyone who is connected to that server | `events.py` |
| 10. Their browsers mark the lists as old, and fetch again what is on screen | `lib/app.ts`, `lib/resource.ts` |
| 11. The container is read again. The answer is its state now, not "ok" | `services/docker_service.py` |

**Errors** are always `{"error": {code, message, hint, detail, retry_after}}`. `code` is for the program, `message` and `hint` are shown to
the user as they are. Raise `AppError` anywhere; never put a secret in it. Unexpected exceptions are logged and become `internal`.

## 5. Life of a connection

```mermaid
sequenceDiagram
  participant B as Browser
  participant A as Backend
  participant S as Server
  B->>A: POST /connections (user, password)
  A-->>B: 202, state "connecting"
  A->>S: SSH handshake, only to read the fingerprint
  A-->>B: event: unknown fingerprint, accept?
  B->>A: POST /host-key
  A->>S: SSH login with that fingerprint pinned
  S-->>A: asks for a one-time code
  A-->>B: event: question of the server
  B->>A: POST /challenge
  A->>S: sudo su, checks the password once
  A->>S: which tools are there?
  A-->>B: event: state "ready"
```

`ssh/session_manager.py`, `InstanceConnection._connect`:

1. **Permission**: host name resolved once and checked (`ssh/hosts.py`). The checked IP is the one contacted, so DNS cannot be
   switched afterwards. Loopback and link-local are refused unless listed explicitly. The admin's rules apply (disabled server,
   registered servers only).
2. **Host key**: known key -> pinned. Unknown -> fetched in a separate handshake, shown to the user, stored, then pinned. asyncssh
   validates host keys synchronously and cannot wait for a person, hence two handshakes. Changed -> loud warning, and
   only an admin can accept it, because a stored key counts for everyone. If two people answer about different keys, the second is refused.
3. **Login** (`ssh/auth_client.py`): the key if there is one, then keyboard-interactive, then password. The password is sent once, and only to a prompt
   recognised as a password prompt. Anything else (one-time code, combined, unknown) becomes a question in the browser, 60 s.
   A second round of questions means the first was wrong, so the attempt ends there.
   Keys (`ssh/private_key.py`) are read before anything is sent, so a wrong passphrase costs no failed login. A key is offered once.
   If it is refused, nothing else is tried. The password that came with a key is meant for sudo and never used to log in: a server
   that wants a key and then a password or code asks the user. The key is dropped as soon as the login is over.
4. **Root** (`ssh/root_runner.py`): finds out once whether sudo is needed and what it asks for, and checks the password.
5. **Probe**: Docker, Compose, buildx, crane, skopeo, architecture.
6. **Ready**: `sessions.on_ready` callbacks run. The deploy service uses this to pick up unfinished jobs.

States are published as `connection.updated` events with the full object, so a refreshed tab only needs `hello`.

**Login protection** (`ssh/coordinator.py`), per server across all users: at most 3 handshakes at once, 400 ms apart (OpenSSH
`MaxStartups`), and a pause after 3 rejected logins in 10 minutes (fail2ban).

**Closing**: Disconnect, 30 min idle, 10 min after the last tab, connection loss, admin, shutdown. Idle means no *use*: the UI
reports real input through `POST /api/activity`; polling does not count. `conn.hold()` prevents idle closing during a deploy.
Every attempt is one `ssh_sessions` row (`services/access_log.py`).

## 6. Running commands as root

Each command is its own SSH channel without a PTY (except when sudo asks for a code, see below):

```
sudo -k -S -p '<random marker>' su      <- channel command
<password>                              <- only after the marker appeared on stderr
printf ready-marker; exec sh -c '<script>'
<input for the script>                  <- only after the ready marker
```

- Exactly `sudo su`, because some sudoers files allow `su` only, or only without arguments.
- `-k` ignores cached sudo credentials, so whether the prompt appears is predictable. A password sent without a prompt would be
  executed by root's shell as a command.
- `stream()` is for output that never ends. The login user cannot signal root's processes, so a watcher on the server kills the
  process group when stdin closes, which also happens when the connection drops.
- `sudo su` *terminals* leave root shells behind when a window closes, because sudo does not pass on the hangup. A small detached
  helper on the server cleans up after each terminal.
- Commands and terminals take turns at sudo's password prompt and stop for good after one refusal. If the password changes while
  connected, it is tried once, not once per command (`pam_faillock` would lock the account).
- sshd allows 10 channels at once (`MaxSessions`) and frees a place only when its processes have ended, a moment after the app counts
  it as free. So a refused channel is asked for again for a few seconds (`open_process`). That is safe: it has run nothing and seen no
  password.
- **sudo that also asks for a code** (`ssh/root_session.py`). A code works once, so `sudo su` cannot run per command. On connect
  `SudoDialog` runs `sudo -v` with `SUDO_PROMPT`, which marks only the password question and leaves others their own text (`-p` would
  replace them all). Password: sent once. Anything else: asked in the browser (`ChallengePrompt.stage = "sudo"`). If nothing was
  asked of the user, everything goes on as above. Otherwise the same process continues with `sudo -n su`, where sudo still knows the
  answers; with `timestamp_timeout=0` it does not, so `sudo su` runs directly and the user is asked once more.
- That root shell (`RootSession`) stays open for the whole connection and takes orders on its stdin. A command gets its own channel
  that runs as the login user and passes bytes through named pipes made by root in `/run`, so output, errors and exit codes stay
  exact. A terminal gets a channel with a PTY that root takes over with `setsid -c`. Jobs start with a double `setsid`, not `&`,
  because `&` makes a shell's children ignore Ctrl+C. If the root shell ends, the connection is closed: only the user can log in again.
- The pipes belong to the login user, have unguessable names and are deleted once open. Scripts go only through the root shell's own
  stdin. No shell of the login user may keep that stdin: any other process of the same user could open it in `/proc` and write
  commands as root. So sudo is started with `exec`, except after `sudo -v`, where sudo only remembers the answers for the same parent
  process. There the parent stays and closes its own copy (`BECOME_ROOT`; not possible with busybox). The password is forgotten as soon as this session is open.
- **Whose password sudo wants**: `SUDO_PROMPT` contains `%p`, which sudo replaces with that user. If it is root (`targetpw`, normal on
  SUSE, or `rootpw`) and the app only has the login password, that is not sent. The user is asked for the password of root.
- **sudo-rs** (Ubuntu since 25.10) ignores `SUDO_PROMPT` and `%p`, wraps `-p` in `[sudo: ...] Password: `, prints stars while a password goes
  in and has its own error texts. Both kinds are handled; `Behaviour.sudo_rs` in the tests imitates it.
- An empty password in the connect form means that every question goes to the user: password and code typed together, or another
  password for sudo.
- Channels: 5 for terminals and logs (error when used up), 3 for commands (wait, included in the command's timeout), 1 for log
  downloads, and 1 for the open root session where there is one. OpenSSH allows 10 per connection. Open terminals and slow downloads must never block a deploy.

`services/shell.py` has the shared script parts: `emit`/`parse_sections` (several binary-safe results from one command) and
`clean` (runs Compose with an empty environment, because shell variables override `.env`).

## 7. From compose file to services table

`services/compose_service.py` reads everything in one root script: `docker compose config --no-interpolate --format json`,
`.env`, containers, local images. `--no-interpolate` keeps `repo:${TAG}` as written, which shows the variable behind each image.

- `repo:${VAR}` and `${VAR:-default}` -> tag can be changed. `${VAR}` holding `repo:tag` -> only the tag part is changed.
  Literal tags and `build:` services are shown but cannot be changed here.
- One variable may drive several services. They always change and deploy together.
- The repository name comes from the image line too, with variables in it filled from `.env`. Registry logins are never asked for:
  root's `docker login` on the server is used.
- Own mappings replace the repository in which tags are looked up: this project > this server > every server >
  `backend/config/service_mapping.json` > detection. They do not change what Docker pulls, so a variable that no image line uses
  stays "unmapped" whatever is mapped.
- What was found is kept in `compose_snapshots`, so the admin panel can show it while nobody is connected.
- **Location**: `instances.project_dir` / `env_path` from the admin panel, else what `docker compose ls` finds, else a folder typed
  by the user. A non-standard `.env` path adds `--env-file` to every Compose command.
- **Compose files and project name**: every command gets explicit `-f` and `-p`. `_read_folder` finds the files, `_settle` decides the
  name; the order is in `docs/contract.md`. The name of existing containers comes before every default, because another `-p` starts a
  second copy of everything instead of replacing it. There is no built-in default. `check_name` finds a folder whose containers have
  another name than the open project; `deploy_service._start` then refuses to create containers until the request says `second_copy`.
  `deployments.config_files` lets a rollback use the same files. Take down only counts containers made from these files.
- `Redactor` removes `.env` values from any output that could contain them.

`services/registry_service.py` asks the registry *from the server*, with root's `docker login`: crane, else buildx, else
`docker manifest`. `decide()` turns that into one status and is table-tested.

- Digests are compared without `--platform`: `RepoDigests` holds the index digest, `--platform` returns a child digest.
- A container's `.Image` and an image's `.Id` are only comparable on the same server; their meaning depends on the image store.
- "Login required" is tested before "not found": Docker's message for the first contains the words of the second.
- "Stopped" versus "crashed" is a judgement (restart policy, exit code, last action here), because Docker does not record it.

## 8. Editing `.env`

`services/env_parser.py` scans the text and records the exact position of every value; an edit replaces only those characters.
Quotes, spacing, `export`, comments, CRLF, BOM and duplicates (last one wins, as in Compose) survive. Property tests check that.

`services/env_service.py` writes on the server, as root: compare SHA-256 with what the user saw -> temp file on the same disk with the same
owner and mode -> verify -> back up to `.env.bak.<UTC time>` -> rename. If the checksum differs, someone else edited the file:
`env_changed`, nothing is written.

The project folder may belong to a normal user, who can swap a file or the whole folder for a link at any moment, and root would follow it.
So everything goes through `HOLD` (`services/shell.py`), as in the Files tab: the folder is opened once, compared with the one that was
checked, and the temp file is made in a folder that only root can enter. A backup that is a link is no backup.
`test_swapping_links_while_env_is_saved_gains_nothing` plays that user.

## 9. A deployment

```mermaid
sequenceDiagram
  participant B as Browsers on this server
  participant A as Backend
  participant S as Server
  participant R as Registry
  B->>A: POST /deployments (tags, checksum of .env)
  A->>A: lock for this server
  A->>S: does every tag exist?
  S->>R: asks with root's docker login
  A->>A: row in the database
  A-->>B: 202, event deploy.updated
  A->>S: uploads run.sh, starts it detached
  Note over S: save .env, build, pull, up -d
  loop until run.sh is done
    A->>S: what is new in the log?
    A-->>B: event deploy.log
  end
  A->>S: are the containers healthy, on the right image?
  A-->>B: event deploy.updated: succeeded or failed
```

`services/deploy_service.py`:

1. Takes the lock for that server and checks that every tag exists. One missing tag stops everything before any change.
2. Inserts the `deployments` row and answers the browser. The rest runs in the background.
3. Uploads `run.sh` to `/var/tmp/serverferry/<id>/` (root only) and starts it with `setsid nohup`.
4. `run.sh`: `flock` per project -> save `.env` -> build -> pull -> `up -d` -> writes one line to `exit`. If build or pull fails, it puts
   the old `.env` back, unless someone edited it meanwhile. Nothing was restarted at that point.
5. The backend follows `log` by byte offset with short commands over *any* live connection to that server. Markers become
   `step`; text is redacted and broadcast as `deploy.log`.
6. `HealthWatch` decides: healthy, or without a health check running for 6 s without restarts, on the expected image. Limit 90 s.
   This is needed because `up -d` succeeds even when the container crashes at once. A service that is no longer in the compose file
   is a failure, not skipped. A container without a health check that dies after those 6 s is reported as deployed.
7. Result and log go to the database.

**Time limits** (`LIMITS`): build 60 min, pull 30, everything else 10. `run.sh` enforces them itself, so servers need no `timeout`.
**Cancel** (`POST C/deployments/{id}/cancel`) works from any connection to that server until the health check starts. Each step runs in
its own process session with the deployment id in its environment, and only processes matching both are stopped. Before containers
start, the old `.env` comes back; after that, containers that already started keep running and the error says so.
**Script killed** (`died`): the new tags may still be in `.env`. The error says so and rollback is offered (`kept` in `changes`).
**Slow start**: a script that has not begun after about 2 minutes is reported as "did not start" and can no longer start late.
**Lost contact**: state `unknown`. The next login to that server by anyone, also after an app restart, picks the job up again.
**Rollback** is a new deployment that sets only the variables the old one changed. It does not undo other people's changes.
**Stop, start, restart, down** use the same mechanism, without registry checks or rollback. Their result is checked with Docker as
well: after a take down, any container of the project that is left makes it a failure.

## 10. Terminals, logs, systemctl, files and git

- `ssh/terminals.py`: PTY for `sudo su`, `docker exec -it` (bash, else sh) or psql. 256 KB replay buffer, so a refresh keeps the terminal.
- The psql password is typed only into psql's own first prompt. It never appears in arguments or environment variables.
  "Read only" sets a session default; it is not a permission.
- `ssh/log_streams.py`: `docker logs` and `journalctl` with head/tail/search. Tabs of one browser with equal options share one remote process.

### Systemctl services

`services/systemd_service.py`. The list is one script: names from `list-unit-files` and `list-units --all`, then one `systemctl show` for
all of them. Its key=value output is the same in old and new versions, `--json` is not.

- **Templates (`app@.service`) must be left out**: one of them makes `show` stop, and everything after it would be missing.
- **Aliases** (`sshd` for `ssh`) give the same `Id`, which is how they are merged.
- **Own or system**: the folder the file is in. An `/etc/init.d` script counts as own when no package owns it.
- **A crash loop looks healthy between two crashes.** So several restarts and less than a minute of running also count as looping.
- **`systemctl start` exits 0 for a program that dies a second later.** `judge` therefore compares what systemd says before, right after
  and 3 seconds later, and never trusts the exit code alone.
- **Protected services** (`protection`, `refusal`): ssh, network, firewall, VPN, login, dbus, systemd itself, Docker. Stopping something
  they need is refused too, through all levels of `RequiredBy`, `BoundBy`, `RequisiteOf` and `ConsistsOf`.
- **Secrets**: `Environment` and `ExecStart` are never asked for in the list. `mask` replaces them in the service file, and hides too much
  rather than too little. It cannot know every format, and the UI says so.
- **Logs**: `journalctl -a`, because without it a line with colours is shown as `[42B blob data]`.

### Files

`services/file_*.py`. Every value a script prints ends with a NUL, because a file name can hold anything else. Paths and contents go in through
stdin: a script may not be longer than 128 KB, and arguments are visible in `ps`.

- **Saving** (`file_service.py`): checksum, check, backup, temp file on the same disk, rename. A save halfway leaves the old file.
- **Folders that belong to a normal user** (`HOLD` in `shell.py`): that user can swap a file or folder for a link at any moment, and
  root would follow it. So a script opens the folder once (`hold`), compares it with the one that was checked, and works only through
  the open folder (`$F`, `$A`, `$B`). New things are made in a folder that only root can enter (`box`). Never use the plain path to
  change something. `test_links_that_appear_meanwhile` plays that user.
- **The check before saving** (`file_checks.py`): `nginx -t`, `sshd -t`, `visudo -c`, `docker compose config` and `dockerd --validate` read a copy of
  their settings with the new text in it. So a mistake is found while the real file is still the old one. A wrong sudoers file is never
  saved: it would lock everyone out of `sudo su`. A file elsewhere that is linked from these settings is checked in the same way.
- **What is refused** (`file_rules.py`): pure functions on the real path, after links. Add a system folder there.
- **Older versions** are not next to the file, because nginx, sudo and cron load whole folders.
- **A saved file is a new file with the same name**, as with most editors. Another hard link to the old one, or a container that mounts this
  single file, still sees the old content.
- **Trash** (`file_moves.py`): on the same disk, so deleting is a rename. Between two disks a move copies, compares and only then deletes.
- **Uploads and downloads** (`file_transfers.py`) are streamed, never held in memory. `RootRunner.feed` sends the input.

### Git

`services/git_*.py`. The outer shell is root, finds out who owns the repository and starts git as that user (`git_shell.py`). It is root
only if everything that git takes settings or programs from is root's: `.git`, its config and hooks, `core.hooksPath`, included
settings, and the folder itself.

- **Never git as root in somebody else's repository**: its settings and hooks can start any program.
- **git must never wait for an answer**: no terminal, no askpass, ssh in batch mode, and a time limit that also ends its children.
- **Exactly what the person saw**: pull and push send the commit that was on screen, and `expected_head`. Not "the newest".
- **Ignored files**: git overwrites an ignored file without a word if a commit brings one with the same name. A server's own `.env` is
  such a file, so the app looks for them first.
- **Exit codes are not trusted**: the repository is read again afterwards, and the answer says what is true then.
- **Secrets** (`git_text.py`, `git_send.py`): file names and private keys are looked for in every commit that a push would send, also in one that a
  later commit deletes again.

## 11. Live updates

Each browser tab has one WebSocket, `/ws/events`, from server to browser only.

| Event | Sent to | Meaning |
|---|---|---|
| `hello` | the tab that connects | All connections of this browser. Restores everything after a lost socket |
| `connection.updated`, `connection.removed` | this browser | The whole connection object, on every change |
| `deploy.updated`, `deploy.log` | everyone on that server | A deployment and its output. `offset` is the position in bytes |
| `services.changed` | everyone on that server | `.env` or containers changed |
| `units.changed`, `files.changed`, `git.changed` | everyone on that server | The same for the other tabs. Never with contents |

- **Events say "look again", not what changed**, apart from connections and deployments. The page then fetches with its own rights.
- **A slow browser is disconnected**, not waited for: 1000 waiting events at most. When it comes back, `hello` restores its state.
- **Nothing is lost in the deployment log**: a gap in `offset` makes the page fetch the missing part.
- **The cache** (`lib/resource.ts`): `useResource(key, fetcher)` shows the last data at once and refreshes it behind. `invalidate(prefix)`
  fetches again what is on screen, and marks the rest as old. All keys are in `keys`.

Terminals and logs have WebSockets of their own, see [contract.md](contract.md).

## 12. Database

Models in `app/models.py`, migrations in `backend/migrations/versions`, applied by the `migrate` container before each start.

| Table | Content |
|---|---|
| `instances` | Servers: label, environment, location, `project_dir`, `env_path`, `compose_file`, `project_name`, enabled, last use |
| `host_keys` | Accepted SSH fingerprints per IP and port |
| `mapping_overrides` | Variable -> repo exceptions, by scope |
| `compose_snapshots` | Image lines and variables as last read from each project's compose files. No tags or other `.env` values |
| `deployments` | What, who, result, last 256 KB of output |
| `ssh_sessions` | Every connection attempt and how it ended |
| `audit_events` | Every change and sensitive action |
| `admin_accounts` | Admin user, scrypt hash |
| `app_settings` | Settings changed in the admin panel (`services/runtime.py`) |

`ssh_sessions`, `audit_events` and `compose_snapshots` are pruned after `retention_days` (365).

## 13. Security

**Threats considered**: other websites acting through a user's browser, one user reaching another's connection, input reaching the
root shell, secrets leaking into storage or output, the app being used to probe the network.

- Cookies `HttpOnly`, `SameSite=Strict`, `Secure` in production. There the session cookie is also named `__Host-...`, so that another
  site under the same domain cannot plant one it knows. Origin checked on every change and WebSocket.
- The `Host` header must be an IP address, localhost or a name in `SITE_HOST`. This stops DNS rebinding, where a hostile site points
  its own name at this app.
- Addresses are reduced to one spelling (`::ffff:10.0.0.5` is `10.0.0.5`) before any rule or lock uses them.
- Connections, terminals and logs are looked up by browser session; another session gets "not found".
- Strict regex for tags, repos, names and ids, then `shlex.quote`.
- Admin panel: separate cookie, 8 h, scrypt, rate limit. Admin sessions end on restart.
- Validation errors never repeat the input. The psql and SSH passwords, SSH keys and passphrases are `SecretStr`.

**Limits of hiding secrets in output**: values from `.env` and container environments are removed from deployment logs, but not a
value that is also an ordinary name (`postgres`), a very short one, or one the app cannot know, such as a secret read from a file.
Container logs, terminals and the Files and Git tabs are shown as they are: whoever is connected is root and could read it all anyway.
So `.env` is shown in full in the Files tab, by the owner's decision. Contents still never reach the database, logs, audit or errors.

**Accepted risks**: anyone on the VPN can open the page and try to log in to an allowed server. Names are self-declared. A connected
user is root on that server, exactly as with SSH. Passwords stay in memory while connected. The first person to connect to a server
confirms its fingerprint for everyone.

Another program that already runs under the same login user on a server is not kept out: it can wait for the moment of the login, change
that user's `.bashrc`, or read what a running command prints where sudo asks for a code (the pipes in section 6). The same is true of
`sudo su` in any terminal. So give people their own SSH users instead of a shared one that also runs programs.

Caddy talks to the backend over plain HTTP, but only inside the Docker network of this app on one machine.

## 14. Frontend

- `lib/app.ts` holds connections and deployments from the one `/ws/events` socket, in a very small store (`lib/store.ts`).
  `lib/resource.ts` fetches lists. No state library. See section 11.
- `lib/api.ts` throws the backend's `ErrorInfo`; `components/ui/error-note.tsx` shows message, hint and countdown.
- `lib/route.ts` keeps the place (server, project, tab, open folder, file or log) in the URL, so a reload, the back button and a link to a
  colleague all work: `#/10.0.0.10:22/files?path=/etc/nginx`.
- `app/globals.css` has all design tokens for both themes. `components/ui/tag-change.tsx` is the one way to show `old -> new`.
- `components/ui/dialog.tsx` is the one modal dialog. `lib/backdrop.ts` decides what counts as a press outside it: the browser reports a
  press on the dialog's own scroll bar like one on the backdrop, so the position is checked. Wide content scrolls in its own box.
- What the browser draws itself ignores the theme, so it is not used: hover texts are `{...tip(text)}` (`lib/tip.ts`) and never `title`,
  days are `DateInput`, forms are `noValidate` with their own messages. The linter refuses `title`, `alert` and native date fields.
- `app/error.tsx` and, for the layout itself, `app/global-error.tsx` show `components/ui/crash.tsx` after a crash. Without them Next.js shows
  its own page, without our theme.
- An effect must not return what `scrollIntoView` or `scrollTo` returns: in newer browsers that is a promise, and React crashes on it.
- `groupServices` in `lib/services.ts` puts services that share one `.env` variable under one row with their tag.
- The export is served with a Content-Security-Policy made at build time (`scripts/csp-hashes.mjs`).

Design rules: warm cream pages, and a maroon frame (class `side`, which gives the same tokens other values). Maroon (`accent`) is for
the main action and for what is selected, never for an error: errors are orange-red (`red`), and every state also has a shape and text.
Newsreader (`font-display`) for titles, Figtree for text, IBM Plex Mono for anything typed into a machine. No decoration.

## 15. Development setup

You need Docker, and for work outside the containers [uv](https://docs.astral.sh/uv/) and Node.js 22 or newer.

```
cp .env.example .env            # then set the two passwords
docker compose -f docker-compose.yml -f docker-compose.dev.yml up      # the app on :8801, with live reload
docker compose -f lab/docker-compose.yml up -d --build                 # test servers, in another terminal
```

| | Command |
|---|---|
| Fast backend tests | `cd backend && uv run pytest -m "not lab"` (needs only the `db` container) |
| All backend tests | `cd backend && uv run pytest` (needs the lab too) |
| Lint | `cd backend && uv run ruff check .` |
| Frontend | `cd frontend && npm ci && npm run typecheck && npm run lint && npm run build` |
| New migration | change `app/models.py`, `uv run alembic revision --autogenerate -m "..."`, read it, `uv run alembic upgrade head` |

- Backend changes restart the backend in this mode, which closes all SSH connections.
- Caddy stays in front here too, so cookies and the Origin check work as in production.
- `alembic` outside Docker uses `DATABASE_URL`, by default Postgres on `127.0.0.1:5440` with the password `change-me`.
- **Images**: `backend/Dockerfile` also downloads `crane` and checks its checksum, for servers without internet. `frontend/Dockerfile` builds the
  static pages, collects the hashes of their inline scripts for the Content-Security-Policy, and puts both into Caddy.
- **Start order**: `db`, then `migrate` (runs once), then `backend`, then `frontend`.

### Configuration

| Where | What |
|---|---|
| `.env` → `docker-compose.yml` → `app/config.py` | Read at start. The list is in [OPERATIONS.md](OPERATIONS.md#settings) |
| Admin panel → table `app_settings` → `services/runtime.py` | Timeouts, login limits, rules. Applied at once, and they win over `.env` |
| `app/config.py` only | Limits that few people need: channels, health timeout, cache time |

A new setting needs a line in `config.py`, `docker-compose.yml`, `.env.example` and OPERATIONS.md.

## 16. Tests

| Where | What |
|---|---|
| `backend/tests/test_*.py` | Unit tests, API tests with a temporary Postgres database, login tests against in-process SSH servers |
| marked `lab` | Real SSH, sudo, Docker and registry in `lab/`: deploys, rollback, crashes, lost connections, app restarts |
| `tests/test_truth_lab.py` | What the app reports against what `docker` on the lab server says, for every action, failures included |
| `tests/test_file_*.py`, `test_git_*.py` | Files and Git tab: scripts in dash and busybox, and the real thing on `lab-systemd` and `lab-password` |
| `tests/test_git_systems.py` | The Git tab with real git in containers of its own, with remotes over ssh (key) and https (password) |
| `lab/selftest.py` | The lab itself |

`TEST_IMAGES="centos:7 ubuntu:20.04" uv run pytest tests/test_file_service.py tests/test_git_systems.py` tries other systems. Run it after a
change to a file or git script: old tools (CentOS 7 has git 1.8) and busybox differ most.

Lab tests change the shared lab servers, so run one test process at a time. Tests refuse to run on a database that is not theirs.

## 17. How to add something

1. Payload in `schemas.py`, route in `docs/contract.md`, mirror in `frontend/lib/types.ts`.
2. Logic in `services/`, thin route in `routes/`. Server commands through `conn.runner`. New table or column: add a migration.
3. State-changing? Record it with `audit.record`, and give it wording in `frontend/lib/admin-text.ts`.
4. Tests: pure logic as unit tests, shell scripts against the lab.
5. UI from `components/ui`, in both themes, at phone width too. Update the help page.

**As an example**, "pause a container" would be: `pause` in `ContainerAction` (`schemas.py`, `types.ts`, `contract.md`), a check that
`docker_service.act` still says the truth for it, the wording in `admin-text.ts`, a menu item in `components/containers/container-row.tsx`, a
sentence in `components/help/content.tsx`, and a lab test that asks Docker whether the container is paused.

**When you write a script for the server:**

- Only POSIX `sh`. No arrays, no `[[`, no `local`, no `pipefail`. Test it in dash and busybox (`tests/test_server_scripts.py` shows how).
- Every value through `shlex.quote`, after a regex. Secrets and long texts through `input=`, never in the script or an argument.
- `run()` does not raise when the script fails. Look at `exit_code`.
- Several results from one command: `emit` and `parse_sections` in `services/shell.py`.
- Compose always through `compose()` and `clean`, so that shell variables cannot override `.env`.

## 18. Finding a problem

| You see | Look at |
|---|---|
| Something fails without a clear reason | `docker compose logs -f backend`. Expected errors are not logged, they are on the screen |
| What happened on a server, and who did it | History → Activity, or the admin panel |
| A deployment that hangs or is `unknown` | On the server as root: `/var/tmp/serverferry/<id>/`. `run.sh` is what ran, `log` its output, `exit` its result |
| "This request did not come from the app's own page" | The address in the browser and `SITE_HOST`. Another proxy in front must pass on the `Host` header; if it cannot, add `ALLOWED_ORIGINS` to the backend's `environment` in `docker-compose.yml` |
| A service without a tag, or "unmapped" | `docker compose config --no-interpolate` on the server. That is what the app reads |
| A status that seems wrong | `docker image inspect --format '{{.RepoDigests}}'` on the server, and `crane digest <image>` |
| Commands that wait, or "channel limit" | Open terminals and logs. 5 of them per connection, see section 6 |
| A lab test that fails now and then | The state of the lab: `lab-ctl status`, or `lab/reset.sh` |

`lab-ctl` can imitate a lost VPN, an expired registry login, odd sudo rules and more: [lab/README.md](../lab/README.md#simulate-problems).

## 19. Limits

- **One process.** Two copies of the app would not know each other's locks and connections.
- **No user accounts.** Everyone who can open the page can try to log in to an allowed server.
- **Tested in containers**, on Intel/AMD processors. The list is in [OPERATIONS.md](OPERATIONS.md#which-servers-it-works-with).
- **Hiding secrets in deployment output is not perfect.** Section 13 says what can slip through.
- **Compose v2 only.** The old `docker-compose` program is not used.

Ideas for later: user accounts and roles, SSH certificates and agents, jump hosts, scheduled deploys, Swarm or Kubernetes, merging
in the Git tab, servers where some people may only look. User accounts would matter most, because they would make names in the history trustworthy.
