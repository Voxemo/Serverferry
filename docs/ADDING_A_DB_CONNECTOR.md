# Adding a Database Connector

Serverferry's Database tab uses a single connector abstraction so new engines (for example Oracle, Elasticsearch, or Cassandra) can be added without modifying the rest of the application.

## 1. Non-negotiable rules

Before writing a connector, make sure it follows Serverferry's core invariants:

1. **Zero outbound / zero telemetry:** Do **not** import HTTP clients (`httpx`, `requests`, `aiohttp`, `urllib3`, `urllib.request`, `http.client`) inside `backend/app/`. Use native wire protocols or SSH commands. `backend/tests/test_no_outbound.py` enforces this automatically.
2. **Memory-only credentials:** Passwords, connection pools, and tunnels live strictly in `db_sessions.py` inside the single backend worker process. Never write them to Postgres, logs, audit records, CLI arguments (`ps`), environment variables, or browser storage.
3. **Read-only by default:** Every new connection opens with `read_only=True`. Enforce read-only at the engine level whenever the database supports it (transaction mode, URI `mode=ro`, ClickHouse `readonly=1`, or a command allowlist).
4. **No secret or row-data auditing:** Route handlers send `Cache-Control: no-store` and `X-Content-Type-Options: nosniff`. Audit events record only metadata (engine, database, table/collection/key name, counts, duration, status) — never passwords, query text, literals, or values.
5. **Clean licensing:** Use permissive open-source drivers (MIT, Apache 2.0, BSD, stdlib). Do not bundle proprietary binaries.

## 2. Backend steps

1. **Create the connector module:**
   Add `backend/app/services/db_connectors/<engine>.py` subclassing `DbConnector` from `base.py`.
   - Declare accurate `DbCapabilities`:
     ```python
     capabilities = DbCapabilities(
         engine="your_engine",
         supports_sql=True,           # False for document / KV stores
         supports_transactions=True,
         supports_explain=True,
         supports_fk=True,
         supports_ddl=True,
         supports_cancel=True,
         supports_dump=False,
         supports_edit=True,
     )
     ```
   - Implement `open(cls, target: DbConnectTarget, local_port: int)` (or accept `RootRunner` for file-based engines like SQLite).
   - Map driver exceptions explicitly to `AppError` codes (`db_connection_failed`, `db_read_only`, `db_query_cancelled`, `db_query_failed`, `conflict`). Avoid swallowing errors with blind `except Exception`.
   - Never pass secrets on shell command lines: stream credentials over `stdin` into `0600` temp files with `trap 'rm -f ...' EXIT INT TERM`.
2. **Register capabilities and class:**
   - Update `DbEngine` literal in `backend/app/schemas.py` and `frontend/lib/types.ts`.
   - Update `CAPABILITIES` and `get_connector_class()` in `backend/app/services/db_connectors/__init__.py`.
   - Add image-name detection and default port in `backend/app/services/docker_service.py` (never read password env vars).
   - Dispatch `connector_cls` in `backend/app/services/db_sessions.py`.
3. **Add native endpoints (non-SQL engines only):**
   SQL engines automatically work through the existing `/objects`, `/structure`, `/er`, `/browse`, `/edits/*`, `/query`, `/explain`, `/activity`, `/export`, and `/import` routes. Non-SQL engines add thin routes in `backend/app/routes/database.py` with `dependencies=[NoStore]` and document them in `docs/contract.md`.

## 3. Frontend steps

1. Add the engine to `ENGINE_OPTIONS` in `frontend/components/database/db-connect-dialog.tsx`.
2. Add dialect quoting rules in `frontend/lib/db-format.ts` and unit tests in `frontend/tests/db-format.test.ts`.
3. For SQL engines, select the closest CodeMirror dialect in `frontend/components/database/query-console.tsx`.
4. For non-SQL engines, route to a dedicated view component inside `frontend/components/database/database-tab.tsx` using only `app/globals.css` theme tokens (`tip()` instead of `title`).
5. Update `frontend/components/help/content.tsx`.

## 4. Required tests

1. **Unit & security tests:** Add cases to `backend/tests/test_db_sql.py` or a dedicated test file covering identifier escaping, literal formatting, read-only blocking, and injection guards.
2. **Real-container integration tests:** Spin up the real Docker image in `backend/tests/test_db_multi_engine.py` and verify introspection, pagination, read-only rejection, writes (when unlocked), cross-user `404` isolation, and metadata-only `audit_events`.
3. **Outbound check:** Run `pytest backend/tests/test_no_outbound.py` to confirm zero forbidden imports or external URLs.
4. **Live browser pass:** Verify connect, browse, copy script, read-only block, write flow, and light/dark themes in a real browser.
