# Internal contract

`backend/app/schemas.py` is the authority for every payload. This file adds routes and module boundaries.
Errors are always `{"error": ErrorInfo}` with a non-2xx status (`app/errors.py: AppError`).

## REST (prefix `/api`, authenticated session cookie set by `POST /api/auth/login`)

C = `/api/connections/{cid}`, P = `C/projects/{pid}`

| Method, path | Body -> result |
|---|---|
| GET /health | `{status, database}` |
| GET /auth/session | -> UserSessionStatus (`{user, has_users}`). `no-store` |
| POST /auth/login | UserLoginRequest -> UserSession. Sets session cookie (`serverferry_session`, with `COOKIE_SECURE` `__Host-serverferry_session`). Rate limited per IP |
| POST /auth/logout | 204, clears cookie and closes that session's SSH connections |
| POST /auth/password | UserPasswordRequest -> UserSession. Changes own password, clears `must_change_password`, ends other sessions of that user |
| GET /session | 204, verifies the signed-in session |
| GET /instances | -> KnownInstance[] |
| DELETE /instances/{host}/{port} | 204, forget it |
| GET /connections | -> Connection[] |
| POST /connections | ConnectRequest -> Connection (202). Same host+port+user already live in this browser: that one is returned. With `private_key`, `password` is only for sudo: if the login wants one too, that is asked with a challenge. An unusable key is 400 `key_invalid` or `key_passphrase`, before the server is contacted |
| DELETE C | 204, closes SSH and drops the password. A private key is dropped as soon as the login is over |
| POST C/challenge | ChallengeAnswer -> Connection. `prompt.stage` says who asks: `login` or `sudo` (after `sudo su`) |
| POST C/host-key | HostKeyAnswer -> Connection. Accepting a changed key (`prompt.previous_fingerprint`) is 401 `admin_login_required`; the question stays open |
| PATCH C/label | LabelRequest -> Connection |
| POST C/crane | -> Capabilities. Installs crane; may take a minute |
| GET C/projects | -> Project[] |
| POST C/projects | OpenProjectRequest -> Project (a folder not listed by `docker compose ls`, or other files or another name) |
| GET C/compose-files?path= | -> ComposeFiles (what can be chosen in a folder; the first one is the default) |
| GET C/project-names?path= &env_path= &compose_file= | -> ProjectNames (the name each choice leads to, before opening; see below) |
| GET P/services | -> ServicesView. Fast: no registry access |
| GET P/status?refresh=bool | -> ServiceStatusInfo[]. Slower: asks the registry |
| GET P/tags?repo= &refresh= | -> TagList |
| GET P/tags/check?repo=&tag= | -> TagCheck |
| POST P/env/preview | EnvPreviewRequest -> EnvPreview |
| POST P/env | SaveTagsRequest -> EnvFileInfo ("Save tag": verifies tags, writes .env, restarts nothing) |
| GET P/env/backups | -> EnvBackup[] newest first |
| POST P/env/restore | RestoreBackupRequest -> EnvFileInfo |
| PUT P/mapping/{env_var} | MappingRequest -> 204. This project's own mapping |
| DELETE P/mapping/{env_var} | 204. Back to the wider mapping, or to the compose file |
| POST P/deployments | DeployRequest -> Deployment (202) |
| POST P/down | ComposeDownRequest -> Deployment (202) |
| GET C/deployments?limit=50 | -> Deployment[] newest first, for this server |
| GET C/deployments/{id} | -> Deployment |
| GET C/deployments/{id}/log?offset=0 | -> DeployLog |
| POST C/deployments/{id}/rollback | -> Deployment (202). Restores only the variables that deployment changed |
| POST C/deployments/{id}/cancel | -> Deployment. Kills the running step on the server; before `start` the old .env comes back. Ends as `failed` with "Cancelled by <name>". Any user connected to that server may cancel; audited |
| GET C/containers | -> Container[] whole server |
| POST C/containers/{id}/{action} | -> Container |
| GET C/units | -> Unit[] all systemd services; 400 on a server without systemd (`Capabilities.systemd` is false) |
| POST C/units/actions | UnitActionRequest -> UnitActionResult[] in the same order. Waits for the result |
| GET C/units/{name}/file | -> UnitFile, secrets already replaced |
| GET C/files?path= | -> Folder |
| GET C/files/search?path= &name= | -> FileSearch. By name, in this folder and everything below |
| GET C/files/content?path= &part=start\|end &version= | -> FileContent |
| POST C/files/check | CheckFileRequest -> FileCheck. Writes nothing |
| POST C/files/content | SaveFileRequest -> SavedFile |
| GET C/files/versions?path= | -> FileVersion[] newest first |
| POST C/files/folder | NewFolderRequest -> FileEntry |
| POST C/files/rename | RenameFileRequest -> FileEntry |
| POST C/files/transfer | TransferFilesRequest -> FileResult[] in the same order |
| POST C/files/delete | FilePathsRequest -> FileResult[] in the same order. Into the trash |
| GET C/files/trash | -> TrashItem[] newest first |
| POST C/files/trash/restore | TrashRequest -> FileResult[] in the same order |
| POST C/files/trash/empty | TrashRequest -> FileResult[] in the same order. For good |
| GET C/files/owners | -> FileOwners |
| POST C/files/permissions | FilePermissionsRequest -> FileEntry |
| POST C/files/upload?path= &overwrite=bool | the file as the raw body -> FileEntry. `path` includes the name |
| GET C/files/download?path= | the file, or a folder as .tar.gz |
| GET C/git/repos?also= | -> GitRepos. `also`: folders to look at too, may be repeated |
| GET C/git/repo?path= | -> GitDetail |
| POST C/git/fetch | GitPathRequest -> GitRepo |
| GET C/git/incoming?path= | -> GitIncoming. Does not fetch |
| POST C/git/pull | GitPullRequest -> GitResult. Only forward, and exactly to the commit that was shown. Does not fetch |
| POST C/git/switch | GitSwitchRequest -> GitResult |
| POST C/git/go-back | GitGoBackRequest -> GitResult |
| POST C/git/commit | GitCommitRequest -> GitResult. Only the files it names |
| GET C/git/outgoing?path= | -> GitOutgoing. Does not fetch |
| POST C/git/push | GitPushRequest -> GitResult. Exactly the commit that was shown, never forced |
| GET C/git/history?path= &skip= | -> GitCommit[], 50 at a time |
| GET C/git/commit?path= &sha= | -> GitCommitDetail |
| GET C/git/diff?path= &file= &sha= &from= | -> GitDiff of one file: what `sha` changed; with `from`, from there to `sha`; without both, the changes not in a commit |
| GET C/audit?limit=100 | -> AuditEntry[] |
| GET C/db/discover | -> DbDiscovered[] (postgres, mysql, mariadb, redis, mongodb, clickhouse; never reads passwords) |
| GET C/db/connections | -> DbConnection[] (`no-store`) |
| POST C/db/connections | DbConnectRequest -> DbConnection (201). SSH tunnel; SSRF-checked; password in memory only |
| DELETE C/db/connections/{db_id} | 204. Closes pool and tunnel |
| PATCH C/db/connections/{db_id}/mode | DbModeRequest -> DbConnection |
| GET C/db/connections/{db_id}/objects | -> DbSchemaObjects |
| GET C/db/connections/{db_id}/structure?schema_name=&table= | -> DbTableStructure (columns, indexes, FKs, constraints, DDL) |
| GET C/db/connections/{db_id}/er?schema_name= | -> DbErGraph (tables, FK edges, Mermaid source) |
| POST C/db/connections/{db_id}/browse | DbBrowseRequest -> DbQueryResult |
| POST C/db/connections/{db_id}/edits/preview | DbEditsRequest -> DbEditsPreview |
| POST C/db/connections/{db_id}/edits/commit | DbEditsRequest -> DbEditsResult (atomic tx + optimistic-concurrency check) |
| POST C/db/connections/{db_id}/query | DbQueryRequest -> DbQueryResponse (sqlglot risk checks + dry-run count) |
| POST C/db/connections/{db_id}/query/{query_id}/cancel | -> `{cancelled}` |
| POST C/db/connections/{db_id}/explain | DbExplainRequest -> DbExplainResult |
| GET C/db/connections/{db_id}/activity | -> DbActiveQuery[] |
| POST C/db/connections/{db_id}/activity/{pid}/cancel?terminate= | -> `{stopped}` |
| POST C/db/connections/{db_id}/export | DbExportRequest -> streamed CSV/TSV/JSON/JSONL/SQL (`no-store`) |
| GET C/db/connections/{db_id}/dump?schema_name= | streamed `pg_dump` (credentials via stdin 0600 temp `.pgpass`) |
| POST C/db/connections/{db_id}/import | DbImportRequest -> DbImportResult (dry-run validation + atomic tx) |
| GET C/terminals | -> Terminal[] |
| POST C/terminals | TerminalRequest -> Terminal |
| DELETE C/terminals/{tid} | 204 |

## WebSockets (cookie + Origin checked; close code 4401 no session, 4403 origin, 4404 unknown id, 4429 channel limit)

- `/ws/events`: JSON, server to browser only. First message `hello`, then the `*Event` models in schemas.py.
  Browser reconnects with backoff; `hello` restores all state.
- `/ws/logs/{cid}/{container_id}?tail=200`: text frames of log output. One remote process is shared by tabs of the
  same browser and killed when the last one leaves. A new subscriber first gets the buffered recent output.
- `/ws/unit-logs/{cid}/{name}`: the same for a systemd service (journalctl).
- `/ws/terminal/{cid}/{tid}`: binary frames both ways (raw bytes). Text frames browser to server are JSON
  `{"type":"resize","cols":n,"rows":n}`. Attaching replays the last 256 KB, so a refresh keeps the terminal.
  When the shell exits the server closes with 1000 and the terminal is gone.

## Backend module boundaries

`app/ssh/root_runner.py`
```python
@dataclass
class CommandResult: exit_code: int; stdout: str; stderr: str

class RootRunner:
    async def run(self, script: str, *, input: bytes | None = None, timeout: float = 60) -> CommandResult
        # POSIX sh script run as root. Does NOT raise on non-zero exit. AppError on timeout / lost connection.
        # `input` is readable by the script on stdin, followed by EOF. Decoded utf-8 with surrogateescape.
        # Waits for one of `command_channels` slots.
    def stream(self, script: str, *, interactive: bool = True) -> AsyncContextManager[AsyncIterator[bytes]]
        # Merged stdout+stderr chunks as they arrive. Leaving the context kills the remote process, even as root.
        # interactive=True uses an interactive slot and raises channel_limit at once if none is free;
        # interactive=False waits for a command slot.
```
Every value interpolated into a script goes through `shlex.quote` after regex validation.

`app/ssh/session_manager.py`
```python
class InstanceConnection:
    id, session_id, host, ip, port, username, nickname, source_ip, capabilities: Capabilities
    host_key: str               # "ip:port", key for locks, history and broadcasts
    runner: RootRunner          # raises not_connected unless ready
    projects: dict[str, Project]
    def to_schema(self) -> Connection
    def hold(self)              # context manager: do not close for inactivity while held (used by deploys)

sessions: SessionManager        # module singleton
    def get(self, session_id: str, cid: str) -> InstanceConnection   # AppError not_found
    def ready_on(self, host_key: str) -> list[InstanceConnection]
    on_ready: list[Callable[[InstanceConnection], Awaitable[None]]]  # deploy_service registers reconcile here
```

`app/ssh/coordinator.py`
```python
coordinator.deploy_lock(host_key) -> asyncio.Lock     # callers use .locked() to fail fast with deploy_locked
coordinator.active: dict[str, Deployment]              # host_key -> running deployment, shown on Connection
```

`app/events.py`
```python
hub.to_session(session_id: str, event: BaseModel) -> None
hub.to_host(host_key: str, make: Callable[[str], BaseModel]) -> None   # make(connection_id) per ready connection
```
Non-blocking; a slow browser is disconnected rather than slowing others.

`app/services/audit.py`
```python
async def record(conn: InstanceConnection | None, action: str, target=None, result="ok", **detail) -> None
    # never raises; never receives secrets
```

`app/routes/deps.py`
```python
Conn    = Annotated[InstanceConnection, Depends(...)]   # from path cid + cookie
ProjectDep = Annotated[Project, Depends(...)]           # from path pid
SessionId = Annotated[str, Depends(...)]
```
Each routes module exposes `router = APIRouter()` with paths relative to `/api` (ws.py: absolute `/ws/...`).

---

# Additions: idle close, access history, admin panel

## Behaviour
- **Disconnect** button: `DELETE C`, close reason `user`.
- **Idle close**: a browser session with no *activity* for `runtime.values.idle_timeout_minutes` (30) closes all its SSH
  connections, reason `idle`. Activity = `POST /api/activity` (the UI sends it on real mouse/keyboard/touch use, at most
  once a minute), terminal keystrokes, and any state-changing API call. Polling GETs and open sockets do NOT count.
  A running deployment holds connections open. `Connection.idle_closes_at` drives the "Still there?" warning.
- Closing the last tab still closes after the grace period, reason `tab_closed`.
- A closed connection stays listed as `closed` with `close_reason` and an ErrorInfo-style explanation, so the UI can say why.
- Every connection attempt is one `ssh_sessions` row. Rows still open at startup are closed as `app_stopped`.
- Nickname is required when `require_name` (default). It is self-declared; the SSH user and source IP are the facts.
- `instance.enabled = false` or (`only_registered_instances` and not registered) refuses connecting (`instance_disabled`,
  `host_not_allowed`). A registered instance is allowed even outside ALLOWED_HOSTS, except loopback/link-local.
- Mapping precedence: project > whole server > every server > service_mapping.json > detection from compose.
  `Service.image_line` and `found_repo` are what the compose file says, `mapping` tells which of these applied, `repo` is the result.
  An own mapping only changes where tags are looked up. Docker pulls what the image line says.
- A variable that no image line uses is `unmapped`. A mapping cannot tie it to a service: changing it would change no container.

## REST
| Method, path | Body -> result |
|---|---|
| POST /activity | 204 |
| GET /settings | -> PublicSettings |

Admin (`/api/admin`, own cookie `serverferry_admin`, Path=/api/admin, HttpOnly, SameSite=Strict, 8 h; everything except login
answers `admin_login_required` without it; login attempts limited per IP; Origin check as elsewhere; all changes audited)

| Method, path | Body -> result |
|---|---|
| POST /admin/login | AdminLoginRequest -> AdminSession |
| POST /admin/logout | 204 |
| GET /admin/session | -> AdminSession |
| POST /admin/password | AdminPasswordRequest -> 204, ends other admin sessions |
| GET /admin/usage?days=30 | -> UsageReport |
| GET /admin/sessions?open=&host_key=&person=&reason=&from=&to=&limit=50&offset=0 | -> SshSessionPage newest first |
| POST /admin/sessions/{id}/close | 204, reason `admin` |
| GET /admin/audit?host_key=&person=&action=&result=&from=&to=&limit=&offset= | -> AuditPage |
| GET /admin/deployments?host_key=&person=&state=&from=&to=&limit=&offset= | -> AdminDeploymentPage |
| GET /admin/deployments/{id}/log?offset=0 | -> DeployLog |
| GET /admin/export/{sessions,audit,deployments}.csv + same filters | CSV; cells starting with = + - @ are neutralised |
| GET /admin/instances | -> AdminInstance[] |
| GET /admin/users | -> AdminUser[] (never returns password hashes) |
| POST /admin/users | AdminUserCreateRequest -> AdminUser (201) |
| PATCH /admin/users/{user_id} | AdminUserUpdateRequest -> AdminUser. Disabling revokes sessions and closes SSH connections |
| POST /admin/users/{user_id}/password | AdminUserPasswordRequest -> AdminUser. Revokes sessions and closes SSH connections |
| DELETE /admin/users/{user_id} | 204. Revokes sessions and closes SSH connections; history stays |
| PUT /admin/instances/{host}/{port} | AdminInstanceRequest -> AdminInstance (create or replace, sets registered) |
| DELETE /admin/instances/{host}/{port} | 204; history is kept |
| DELETE /admin/instances/{host}/{port}/host-key | 204, forget the fingerprint so the next login asks again |
| POST /admin/connections/{cid}/host-key | HostKeyAnswer -> Connection. For a connection of this browser. The only way to accept a changed key |
| GET /admin/mappings/found | -> FoundProject[]: what the compose files say, as last read on a Services page |
| GET /admin/mappings | -> AdminMapping[] |
| POST /admin/mappings | AdminMappingRequest -> AdminMapping |
| PUT /admin/mappings/{id} | AdminMappingRequest -> AdminMapping |
| DELETE /admin/mappings/{id} | 204 |
| GET, PUT /admin/settings | RuntimeSettings |

## Module boundaries
- `app/services/runtime.py`: `runtime.values.<setting>`, read at the time of use. main.py loads it at startup.
- `app/services/access_log.py` (SSH agent): writes `ssh_sessions`.
- `sessions.close(cid, reason: CloseReason)` and `sessions.everywhere()` are what the admin routes use.
- `app/routes/admin.py`, `app/services/admin_auth.py`, `app/services/admin_data.py`, `app/reset_admin.py` (admin agent).

## Where the app works on a server
- `Instance.project_dir` = the folder the app goes to after `sudo su`; `Instance.env_path` = its .env when that is not
  `<project_dir>/.env`. Both are set per server in the admin panel and arrive as `Connection.default_project_dir` /
  `default_env_path`. A user can still open another folder (and .env) with `POST C/projects {path, env_path, compose_file, project_name, no_project_name}`.
- `GET C/projects` includes the default project even if `docker compose ls` does not list it, and puts it first.
- `Instance.compose_file` (relative or absolute, several with commas) and `Instance.project_name` (a default) are optional; empty = automatic.
  Files: chosen > `COMPOSE_FILE` in .env > docker-compose.yml, docker-compose.yaml, compose.yaml, compose.yml, plus its override file.
- Project name, always passed as `-p`. The first that exists, reported as `Project.name_source`:
  `typed` (`project_name`) > `containers` (the folder's containers have it) > `env` (`COMPOSE_PROJECT_NAME`) or `file` (`name:`) >
  `server_default` (`Instance.project_name`) > `app_default` (`RuntimeSettings.default_project_name`) > `folder`.
  Both defaults are empty unless an admin sets them, and are skipped when another folder on the server runs under that name.
  `no_project_name` = what Compose does without `-p`: only `env`, `file`, `folder`. It cannot be combined with `project_name` (422).
  `previous`: the project was listed with containers, and they are gone now.
- `GET C/project-names?path&env_path&compose_file` -> ProjectNames: what `automatic` and `without` would give, and the names that
  containers of the folder have now. Changes nothing; 404 for a missing folder or file.
- `ServicesView.name_conflict`: the folder has containers, but only under another name (`second_copy: true`), or its last successful
  deployment here had another name and nothing is left (`second_copy: false`, the volumes belong to the old name). With
  `second_copy: true`, whatever would create containers fails with 409 `second_copy` unless `DeployRequest.second_copy` is true.
- `Project.is_default` marks the folder set for the server.
- `Project.env_path` is always absolute. When it is not `<working_dir>/.env`, EVERY compose command gets `--env-file`.
  A missing folder or .env gives a specific error naming the path, not an empty table.
- The Services page always shows where it is working: server, folder, compose file(s), .env path, all copyable.
- `POST C/terminals {cwd}`: the shell starts there (after becoming root); the UI passes the open project's folder.

## Services stop/start, container shells, psql, logs
- `POST P/services/action` ServiceActionRequest -> Deployment (202). Same lock, job, live output and history as a deploy
  (kinds stop, start, restart). `docker compose stop|start|restart <services>`; `start` falls back to `up -d --no-deps` when
  the container does not exist. A service stopped on purpose shows status `stopped`;
  one that ended with exit code 0 and has no restart policy shows `finished`, never `up_to_date`.
- `POST C/terminals` with `kind`:
  - `container`: `docker exec -it <id>` as root on the server, bash if present, else sh. No shell in the image -> clear error.
  - `psql`: `docker exec -it <id> psql -U .. -d ..`; answers psql's password prompt once if it appears.
  Same websocket, replay, channel limits and idle rules as server terminals. Audited with container, user and database.
- `/ws/logs/{cid}/{container_id}?mode=tail|head&lines=200&follow=true&timestamps=false&search=&since=`
  - `lines` 1..50000. `head` = the first lines, never follows. `follow=false` closes with 1000 at the end of the output.
  - `search`: case-insensitive fixed string, filtered on the server over the whole log (not just what is loaded);
    then `lines` counts matching lines.
- `GET C/containers/{id}/logs.txt` same parameters except follow -> text/plain download, streamed, `lines=0` = everything,
  capped at 100 MB with a final line saying so. File name `<container>_<YYYYMMDD_HHMMSS>.txt`.

## Systemctl services
- `Unit.name` always ends in `.service`. `Unit.refused` has every action the server would refuse now, with the reason; the UI shows
  it and never decides for itself. `POST .../units/actions` checks again and answers 400 with the same text. If one of the names is
  refused, nothing is done to the others.
- `UnitActionResult.ok` and `message` say what systemd reports afterwards, for start and restart about 3 seconds later. A program that
  started and ended with an error is `ok: false` with `log_tail`. HTTP 200 only means that it was tried.
- systemctl gets 45 seconds (150 with Docker). If it needs longer, `ok` is true, `unit.state` is `starting` or `stopping` and systemd
  goes on by itself.
- `docker.service` holds the server's deploy lock while it restarts: 409 `deploy_locked` during a deployment, and the other way round.
- `ssh.service` is only touched after `sshd -t` accepted its settings, else 502 `command_failed`.
- `/ws/unit-logs/{cid}/{name}` and `GET C/units/{name}/logs.txt` take the same parameters as the container logs, but `since` only as a
  duration (`30m`, `1h30m`, `2d`). A live log goes on when the service stops.
- Event `units.changed` after every action. Audited as `unit.<action>` with the service's name, one row per service.

## Files
- File contents are shown in full to everyone who can log in to the server, `.env` included: they could read it in the terminal too.
  That is the only place. Contents never go to the database, the log, the audit, an exception or `ErrorInfo`, except what a checking
  program prints in `FileCheck.output` / `ErrorInfo.detail`. The Services page still gets only tags and repo names. Responses with
  contents are sent with `Cache-Control: no-store`.
- Paths are absolute, without `.` and `..`. `GET C/files` follows links and answers with the real `path`; the UI goes on from there.
- `FileEntry.locked` and `Folder.read_only` say what is refused and why; the UI shows it and never decides for itself. The server checks
  again: 400 `file_refused`. Locked: the top folders, everything the system needs to start or to let people in (`/usr` except
  `/usr/local`, `/boot`, `/etc/ssh`, `/etc/passwd`, `/etc/sudoers`...), home folders themselves, mount points. `/proc`, `/sys` and `/dev`
  are read only. Editing is allowed everywhere else.
- `GET C/files/content`: up to 1 MB whole, `part: all`. Larger: the first or last 1 MB on whole lines, `part: start|end`, not editable.
  With a zero byte: `text: null`. Not UTF-8, or with mixed line ends: shown, not editable, `reason` says why. `text` has `\n` only;
  `eol` says what is in the file and must be sent back. With `version`: that older version, never editable.
- `POST C/files/content`: link followed, 409 `file_changed` if the checksum is not `expected_sha256`, 409 `file_exists` for a new file
  that is already there. The check runs first: 400 `file_check_failed` with its output in `detail`, unless `ignore_check`; a wrong
  sudoers file is always refused, because it would lock everyone out of `sudo su`. Then backup, temp file, rename; owner, permissions
  and SELinux label stay. New files and folders get the owner of the folder they are in. A project's compose file and `.env` hold the
  server's deploy lock while they are written (409 `deploy_locked`) and send `services.changed`.
- Versions are kept in `/var/lib/serverferry/versions` on the server, only for root, because a copy next to the file would be read by
  programs that load a whole folder (nginx, sudo, cron). A project's `.env` gets `.env.bak.*` next to it instead, as with tags, so History can restore it.
- Rename and move never replace anything: 409 `file_exists`, or `ok: false` for that one. Copying into the same folder makes "b copy.txt", "b copy 2.txt";
  the new one is in `entry`.
- Trash: `.serverferry-trash` on the same disk (`/var/lib/serverferry/trash` on the main one), so deleting is a rename and also works for large folders. Kept until
  someone empties it. Restoring never replaces anything.
- Upload: streamed to a temp file, checksum compared, renamed. At most 2 GB. 409 `file_exists` without `overwrite`. With it, the old
  one is kept as a version if it is not larger than 10 MB. One upload or download at a time per connection.
- Download: byte for byte. If it breaks, the connection is cut, so the browser reports it as failed.
- Event `files.changed` with the folders after every change. Audited as `file.<action>` with the path, one row per path. Opening a
  file is not audited, downloading is.

## Git
- git runs as the owner of the repository's `.git`, not as root, so new files belong to them and hooks do not run as root. If
  `.git` is root's but its settings, hooks or the folder itself are somebody else's, it runs as that user. It uses the access
  that user already has on the server (key or credential helper). The app has no login of its own and stores none.
- git can never wait for an answer: no terminal, no askpass, ssh in batch mode with the repository's own `core.sshCommand` kept. Then:
  502 `git_no_access`, with what to do in `hint`. Logins inside an address are cut out of everything that is sent, stored or logged.
- `GET C/git/repos` looks in the folders of the Docker projects (also upwards), then /opt, /srv, /home, /var/www and /root, and in `also`.
- `GitRepo.refused` has every action the server would refuse now, with the reason. Checked again: 409 `git_refused`.
- pull: fetch first, show `GitIncoming`, then send its `to`. Only `merge --ff-only`. Commits on both sides: refused with an explanation.
- switch: to a branch that is only at origin creates it here, tracking origin. A tag is checked out without a branch.
- go back: `reset --keep` to a commit that this server was on before (`GitEarlier`). Refused if it would lose commits that are nowhere else.
- Changed files are never overwritten. If one is in the way nothing happens: `ok: false` with `blocked_by`. This includes files that
  git ignores, such as the server's own `.env`: git itself would overwrite those without a word.
- commit: exactly the named files as they are on the server now, new and deleted ones too. What someone else staged stays staged and is not
  part of it. Message through stdin. Author from git's settings for that user; without one, 409 `git_refused` unless the request has a
  name and email. They count for this commit only, or are written into the repository's own settings with `remember_author`; the
  user's global settings are never changed. If it fails, for example in a hook, the list of staged files is as before.
- push: fetch first, show `GitOutgoing`, then send its `to` and `target`. No force, no tags. A branch that is not at the remote yet is
  created there and followed. If the remote has commits that are not here: refused, pull first. The app never merges, so with commits on
  both sides it says that someone has to merge in a terminal. No write access (a read-only deploy key is common): 502 `git_no_access`.
  If the remote refuses it (protected branch, a hook), its own words are shown.
- `GitChange.secret` marks `.env` files (not `.env.example` and the like), private keys, key stores and login files, by name, and by content for a
  private key. commit and push refuse such files, 409 `git_refused` with their names, unless `allow_secrets`. A deleted file is not marked in
  changes, but the outgoing commits are looked at one by one: a secret that was added and deleted again would still be sent.
- commit and push do not take the deploy lock, because they change no file of the project.
- pull, switch and go back hold the server's deploy lock: 409 `deploy_locked` during a deployment.
- None of them touches containers. After pull, switch and go back `services.changed` is sent for the projects in it. Event `git.changed`; audited as
  `git.<action>` with the folder, commit before and after; commit and push without message or file names.
- `409 git_refused` "someone else changed it" if `expected_head` is not the current commit any more.
- `GitDiff.text` is what git prints from the first `@@` on, at most 1 MB.

## Database client
- Supports **PostgreSQL**, **MySQL**, **MariaDB**, **SQLite** (over SSH via stdlib `sqlite3`, no TCP tunnel), **ClickHouse** (native TCP via `asynch`, zero HTTP imports), **Redis / Valkey**, and **MongoDB**.
- All connections, pools, tunnels, and query history live strictly in memory inside the single backend worker. Every response with rows, documents, keys, or DDL sends `Cache-Control: no-store` and `X-Content-Type-Options: nosniff`.
- Audit records (`db.*`) contain only metadata (engine, database/target, table/collection name, Redis DB index, counts, duration, status) — never passwords, SQL/command arguments, Redis key names, search needles, row data, or values.
- Manual tunnel targets pass `check_tunnel_target()` (allows loopback and `ALLOWED_HOSTS`; blocks link-local/metadata/unspecified/multicast).
- Connections open read-only by default. Switching mode via `PATCH C/db/connections/{db_id}/mode` toggles engine-level read-only enforcement (`SET TRANSACTION READ ONLY` / `mode=ro` / ClickHouse `readonly=1` / Redis read-only command allowlist / MongoDB write guards).
- SQL engines share `GET /discover`, `GET|POST /connections`, `DELETE /connections/{db_id}`, `PATCH /connections/{db_id}/mode`, `GET /objects` (includes tables, views, materialized views, sequences, functions/routines, and triggers), `GET /structure`, `GET /routine`, `GET /schema-columns`, `GET /er`, `POST /browse` (with `limit`, `offset`, `has_more`, optional `count_exact`), `POST /edits/preview`, `POST /edits/commit`, `POST /query`, `POST /query/{query_id}/cancel`, `POST /format`, `POST /switch-database`, `POST /table-action` (`dry_run` preview + execution for `truncate`, `refresh_mv`, `vacuum_analyze`, `reset_sequence`, `add_column`, `drop_column`, `rename_column`, `add_index`, `drop_index`), `POST /search-data` (bounded text search; search needle is never audited), `POST /schema-diff` (cross-schema or cross-connection structural diff), `POST /explain`, `GET /activity`, `POST /activity/{pid}/cancel`, `POST /export` (`csv`/`tsv`/`json`/`jsonl`/`sql`/`html`/`ascii`), `GET /dump`, and `POST /import`.
- Redis routes (all under `C/db/connections/{db_id}/redis/`): `GET scan` (cursor `SCAN`, never `KEYS *`), `GET key`, `PUT key`, `PATCH ttl`, `DELETE key`, `GET info`, `POST command` (allowlisted in read-only mode; `FLUSHALL`, `FLUSHDB`, `SHUTDOWN`, `DEBUG`, `SLAVEOF`, `REPLICAOF`, `MODULE`, `SCRIPT`, and `KEYS` always blocked).
- MongoDB routes (all under `C/db/connections/{db_id}/mongo/`): `GET collections`, `POST find` (rejects `$where`, `$function`, `$accumulator`), `GET indexes`, `POST insert`, `PUT update`, `POST delete`, `POST export` (`json` / `jsonl`).
- See [ADDING_A_DB_CONNECTOR.md](ADDING_A_DB_CONNECTOR.md) for contributor guidelines.
