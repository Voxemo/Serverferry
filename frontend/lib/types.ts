// Mirrors backend/app/schemas.py. Change both together.

export type Environment = 'production' | 'staging' | 'other'

export const TAG_PATTERN = /^[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}$/
export const REPO_PATTERN = /^[a-z0-9]([a-zA-Z0-9._-]*)(:[0-9]{1,5})?(\/[a-z0-9]+([._-]+[a-z0-9]+)*)*$/
export const USERNAME_PATTERN = /^[A-Za-z0-9_][A-Za-z0-9_.@\\-]*$/
export const USER_ID_PATTERN = /^[A-Za-z0-9][A-Za-z0-9_.-]{1,39}$/

// --- errors

export type ErrorCode =
  | 'host_not_allowed'
  | 'host_unreachable'
  | 'auth_failed'
  | 'key_invalid'
  | 'key_passphrase'
  | 'challenge_timeout'
  | 'host_key_rejected'
  | 'login_paused'
  | 'sudo_wrong_password'
  | 'sudo_not_permitted'
  | 'sudo_unsupported'
  | 'not_found'
  | 'not_connected'
  | 'channel_limit'
  | 'command_timeout'
  | 'command_failed'
  | 'docker_unavailable'
  | 'compose_invalid'
  | 'env_changed'
  | 'env_invalid'
  | 'file_changed'
  | 'file_exists'
  | 'file_refused'
  | 'file_check_failed'
  | 'git_no_access'
  | 'git_refused'
  | 'tag_not_found'
  | 'registry_login_required'
  | 'registry_unreachable'
  | 'tag_listing_unavailable'
  | 'deploy_locked'
  | 'second_copy'
  | 'crane_install_failed'
  | 'db_connection_failed'
  | 'db_read_only'
  | 'db_query_failed'
  | 'db_query_cancelled'
  | 'db_conflict'
  | 'db_tunnel_blocked'
  | 'invalid_request'
  | 'origin_rejected'
  | 'database_unavailable'
  | 'internal'
  | 'admin_login_required'
  | 'admin_login_failed'
  | 'login_required'
  | 'login_failed'
  | 'password_change_required'
  | 'user_disabled'
  | 'instance_disabled'

export interface UserSession {
  user_id: string
  display_name: string | null
  expires_at: string
  must_change_password: boolean
}

export interface UserSessionStatus {
  user: UserSession | null
  has_users: boolean
}

// --- database client

export type DbEngine = 'postgres' | 'mysql' | 'mariadb' | 'sqlite' | 'redis' | 'mongodb' | 'clickhouse'
export type DbObjectKind = 'table' | 'view' | 'materialized_view' | 'sequence' | 'function' | 'trigger'
export type DbFilterOp =
  | '=' | '!=' | '>' | '>=' | '<' | '<=' | 'like' | 'ilike' | 'in' | 'not_in' | 'is_null' | 'is_not_null'
export type DbRiskKind =
  | 'drop' | 'truncate' | 'alter' | 'delete_all' | 'update_all' | 'grant' | 'explain_write' | 'multi_write'
export type DbExportFormat = 'csv' | 'tsv' | 'json' | 'jsonl' | 'sql' | 'html' | 'ascii'
export type DbTableActionKind =
  | 'truncate'
  | 'refresh_mv'
  | 'vacuum_analyze'
  | 'reset_sequence'
  | 'add_column'
  | 'drop_column'
  | 'rename_column'
  | 'add_index'
  | 'drop_index'

export interface DbCapabilities {
  engine: DbEngine
  supports_sql: boolean
  supports_transactions: boolean
  supports_explain: boolean
  supports_fk: boolean
  supports_ddl: boolean
  supports_cancel: boolean
  supports_dump: boolean
  supports_edit: boolean
}

export interface DbDiscovered {
  container_id: string
  container_name: string
  image: string
  engine: DbEngine
  state: string
  ports: string
  suggested_user: string | null
  suggested_database: string | null
  suggested_port: number | null
}

export interface DbConnectRequest {
  engine: DbEngine
  container_id?: string | null
  host?: string | null
  port?: number | null
  username: string
  password: string
  database: string
  read_only: boolean
  label?: string | null
}

export interface DbConnection {
  id: string
  engine: DbEngine
  label: string
  container_id: string | null
  host: string
  port: number
  username: string
  database: string
  read_only: boolean
  server_version: string | null
  via: 'tunnel' | 'direct'
  connected_at: string
  capabilities: DbCapabilities
}

export interface DbObjectSummary {
  schema_name: string
  name: string
  kind: DbObjectKind
  row_estimate: number | null
  size_bytes: number | null
  index_bytes: number | null
  total_bytes: number | null
  table_name?: string | null
  signature?: string | null
  language?: string | null
}

export interface DbRoutineDetail {
  schema_name: string
  name: string
  kind: DbObjectKind
  language: string | null
  return_type: string | null
  args: string | null
  table_name: string | null
  ddl: string
}

export interface DbSchemaColumnsResponse {
  schema_name: string
  columns: Record<string, DbColumnInfo[]>
}

export interface DbFormatResponse {
  sql: string
}

export interface DbTableActionRequest {
  action: DbTableActionKind
  schema_name: string
  name: string
  dry_run: boolean
  column_name?: string | null
  new_name?: string | null
  data_type?: string | null
  nullable?: boolean
  default_expr?: string | null
  index_name?: string | null
  index_columns?: string[]
  index_unique?: boolean
  cascade?: boolean
  sequence_value?: number | null
}

export interface DbTableActionResult {
  dry_run: boolean
  executed: boolean
  statements: string[]
  message: string
}

export interface DbSearchDataRequest {
  schema_name: string
  query: string
  max_tables?: number
  max_hits_per_table?: number
  case_sensitive?: boolean
}

export interface DbSearchDataHit {
  schema_name: string
  table: string
  column: string
  pk: Record<string, unknown>
  preview: string
}

export interface DbSearchDataResponse {
  hits: DbSearchDataHit[]
  tables_scanned: number
  truncated: boolean
  duration_ms: number
}

export interface DbSchemaDiffRequest {
  source_schema: string
  target_schema: string
  target_db_id?: string | null
}

export interface DbColumnDiffItem {
  name: string
  status: 'added' | 'removed' | 'changed'
  source_type: string | null
  target_type: string | null
  detail: string | null
}

export interface DbTableDiffItem {
  table: string
  status: 'added' | 'removed' | 'changed'
  columns: DbColumnDiffItem[]
  indexes_added: string[]
  indexes_removed: string[]
  fks_added: string[]
  fks_removed: string[]
}

export interface DbSchemaDiffResponse {
  source_label: string
  target_label: string
  tables: DbTableDiffItem[]
  identical: boolean
  summary: string
}

export interface DbSchemaObjects {
  database: string
  databases: string[]
  schemas: string[]
  objects: DbObjectSummary[]
}

export interface DbColumnInfo {
  name: string
  data_type: string
  nullable: boolean
  default: string | null
  is_pk: boolean
  is_unique: boolean
  is_generated: boolean
  comment: string | null
}

export interface DbForeignKey {
  name: string
  column: string
  ref_schema: string
  ref_table: string
  ref_column: string
  on_update: string | null
  on_delete: string | null
}

export interface DbIndexInfo {
  name: string
  columns: string[]
  unique: boolean
  primary: boolean
  method: string
  size_bytes: number | null
  scans: number | null
  definition: string
}

export interface DbConstraintInfo {
  name: string
  kind: string
  definition: string
}

export interface DbTableStructure {
  schema_name: string
  name: string
  kind: DbObjectKind
  columns: DbColumnInfo[]
  primary_key: string[]
  foreign_keys: DbForeignKey[]
  referenced_by: DbForeignKey[]
  indexes: DbIndexInfo[]
  constraints: DbConstraintInfo[]
  ddl: string
  row_estimate: number | null
  total_bytes: number | null
}

export interface DbErEdge {
  name: string
  from_schema: string
  from_table: string
  from_column: string
  to_schema: string
  to_table: string
  to_column: string
}

export interface DbErTable {
  schema_name: string
  name: string
  columns: DbColumnInfo[]
}

export interface DbErGraph {
  schema_name: string
  tables: DbErTable[]
  edges: DbErEdge[]
  mermaid: string
}

export interface DbFilter {
  column: string
  op: DbFilterOp
  value?: unknown
}

export interface DbSort {
  column: string
  direction: 'asc' | 'desc'
}

export interface DbBrowseRequest {
  schema_name: string
  table: string
  filters?: DbFilter[]
  where_sql?: string | null
  sorts?: DbSort[]
  limit?: number
  offset?: number
  count_exact?: boolean
}

export interface DbResultColumn {
  name: string
  data_type: string
}

export interface DbQueryResult {
  columns: DbResultColumn[]
  rows: unknown[][]
  row_count: number
  total_count: number | null
  has_more: boolean
  duration_ms: number
  command_tag: string | null
  truncated: boolean
  query_id: string | null
  notice: string | null
}

export type DbEditOp =
  | { kind: 'insert'; values: Record<string, unknown> }
  | { kind: 'update'; pk: Record<string, unknown>; original: Record<string, unknown>; changes: Record<string, unknown> }
  | { kind: 'delete'; pk: Record<string, unknown>; original: Record<string, unknown> }

export interface DbEditsRequest {
  schema_name: string
  table: string
  ops: DbEditOp[]
}

export interface DbEditsPreview {
  statements: string[]
  count: number
}

export interface DbEditsResult {
  committed: boolean
  affected: number
  statements: string[]
  duration_ms: number
}

export interface DbRiskWarning {
  kind: DbRiskKind
  message: string
  statement: string
  affected_estimate: number | null
}

export interface DbQueryResponse {
  blocked: boolean
  warnings: DbRiskWarning[]
  results: DbQueryResult[]
}

export interface DbExplainResult {
  plan: unknown
  raw: string
  execution_ms: number | null
  planning_ms: number | null
  warnings: DbRiskWarning[]
}

export interface DbActiveQuery {
  pid: string
  username: string | null
  database: string | null
  state: string | null
  wait_event: string | null
  duration_seconds: number | null
  client_addr: string | null
  blocked_by: string[]
  query: string
  is_self: boolean
}

export interface DbExportRequest {
  schema_name?: string | null
  table?: string | null
  sql?: string | null
  filters?: DbFilter[]
  where_sql?: string | null
  sorts?: DbSort[]
  format: DbExportFormat
  neutralize_formulas?: boolean
  on_conflict_nothing?: boolean
  batch_size?: number
}

export interface DbImportRequest {
  schema_name: string
  table: string
  format: 'csv' | 'json'
  content: string
  column_map?: Record<string, string>
  dry_run: boolean
  empty_as_null?: boolean
}

export interface DbImportResult {
  ok: boolean
  dry_run: boolean
  row_count: number
  columns: string[]
  preview_rows: unknown[][]
  errors: string[]
  duration_ms: number
}

// --- redis

export interface RedisKeySummary {
  key: string
  type: string
  ttl: number
}

export interface RedisScanResult {
  cursor: number
  keys: RedisKeySummary[]
  done: boolean
  dbsize: number
}

export interface RedisKeyDetail {
  key: string
  type: string
  ttl: number
  memory_bytes: number | null
  size: number
  value: unknown
  truncated: boolean
}

export interface RedisSetKeyRequest {
  key: string
  type: 'string' | 'hash' | 'list' | 'set' | 'zset'
  value: unknown
  ttl?: number | null
}

export interface RedisInfoSummary {
  version: string
  mode: string
  uptime_seconds: number
  connected_clients: number
  used_memory_human: string
  used_memory_bytes: number
  maxmemory_human: string
  dbsize: number
  hit_rate_pct: number | null
  ops_per_sec: number
  role: string
}

export interface RedisCommandResult {
  command: string
  result: unknown
  duration_ms: number
}

// --- mongodb

export interface MongoCollectionInfo {
  name: string
  document_count: number
  size_bytes: number | null
  index_count: number | null
}

export interface MongoCollectionsResponse {
  database: string
  databases: string[]
  collections: MongoCollectionInfo[]
}

export interface MongoFindRequest {
  collection: string
  filter?: Record<string, unknown>
  projection?: Record<string, unknown> | null
  sort?: Record<string, number>
  skip?: number
  limit?: number
}

export interface MongoFindResult {
  documents: Record<string, unknown>[]
  count: number
  total_count: number
  has_more: boolean
  duration_ms: number
}

export interface MongoIndexInfo {
  name: string
  keys: { field: string; direction: string }[]
  unique: boolean
  sparse: boolean
}

export interface ErrorInfo {
  code: ErrorCode
  message: string
  hint?: string | null
  retry_after?: number | null
  detail?: string | null
}

// --- connections

export interface ConnectRequest {
  host: string
  port: number
  username: string
  password: string
  /** With a key, `password` is mostly for sudo. */
  private_key?: string | null
  key_passphrase?: string | null
  nickname: string | null
}

export type ConnectionState =
  | 'connecting'
  | 'awaiting_host_key'
  | 'awaiting_challenge'
  | 'elevating'
  | 'checking_tools'
  | 'ready'
  | 'failed'
  | 'closed'

export type CloseReason =
  'user' | 'idle' | 'tab_closed' | 'connection_lost' | 'admin' | 'login_failed' | 'login_cancelled' | 'app_stopped'

export interface HostKeyPrompt {
  kind: 'host_key'
  id: string
  fingerprint: string
  key_type: string
  previous_fingerprint: string | null
}

export interface ChallengeField {
  prompt: string
  echo: boolean
}

export interface ChallengePrompt {
  kind: 'challenge'
  id: string
  stage: 'login' | 'sudo'
  instructions: string | null
  fields: ChallengeField[]
  expires_at: string
}

export interface Capabilities {
  docker_version: string | null
  compose_version: string | null
  buildx: boolean
  crane: string | null
  skopeo: boolean
  arch: string | null
  os_name: string | null
  tag_listing: boolean
  /** It runs the services of this server, so systemctl works. */
  systemd: boolean
}

export interface Connection {
  id: string
  host: string
  port: number
  username: string
  nickname: string | null
  label: string | null
  environment: Environment
  state: ConnectionState
  prompt: HostKeyPrompt | ChallengePrompt | null
  error: ErrorInfo | null
  capabilities: Capabilities | null
  active_deployment: Deployment | null
  connected_at: string | null
  /** Closes at this time unless someone uses the app. Null while a deployment runs. */
  idle_closes_at: string | null
  close_reason: CloseReason | null
  location: string | null
  /** Set by an admin: open this folder first. */
  default_project_dir: string | null
  default_env_path: string | null
  default_compose_file: string | null
  /** For `docker compose -p`, set by an admin for this server. */
  default_project_name: string | null
}

export interface LabelRequest {
  label: string | null
  environment: Environment
}

export interface KnownInstance {
  host: string
  port: number
  label: string | null
  environment: Environment
  last_username: string | null
  last_connected_at: string | null
  registered: boolean
  location: string | null
  default_username: string | null
}

export interface PublicSettings {
  idle_timeout_minutes: number
  session_grace_minutes: number
  only_registered_instances: boolean
  require_name: boolean
  default_project_name: string
}

// --- projects and services

/** Where a project name comes from, in the order in which they count. */
export type NameSource =
  | 'typed'
  | 'containers'
  | 'file'
  | 'env'
  | 'server_default'
  | 'app_default'
  | 'folder'
  /** Its containers had it, and are gone now. */
  | 'previous'

export interface Project {
  id: string
  name: string
  name_source: NameSource
  working_dir: string
  config_files: string[]
  env_path: string
  status: string | null
  /** The one an admin set for this server. */
  is_default: boolean
}

export interface OpenProjectRequest {
  path: string
  env_path: string | null
  /** Several with commas, in the order of `-f`. Null: docker-compose.yml, or what already runs. */
  compose_file: string | null
  /** For `docker compose -p`. Null: found automatically. */
  project_name: string | null
  /** What Compose uses without `-p`. Ignores containers and an admin's default. */
  no_project_name: boolean
}

export interface ProjectName {
  name: string
  source: NameSource
}

/** What each choice would lead to, before the folder is opened. */
export interface ProjectNames {
  automatic: ProjectName
  without: ProjectName
  /** Names the folder's containers have now. */
  existing: string[]
}

/** The folder has, or had, containers under another name than the open project. */
export interface NameConflict {
  name: string
  /** They exist now: a deploy would start everything again next to them, and needs `second_copy`. */
  second_copy: boolean
  message: string
}

export const PROJECT_NAME_PATTERN = /^[a-z0-9][a-z0-9_-]*$/

export type TagSource = 'env' | 'env_image' | 'fixed' | 'build'

/** Who says which repository a variable belongs to. */
export type MappingSource = 'compose' | 'project' | 'server' | 'everywhere' | 'file'

export interface ContainerSummary {
  id: string
  name: string
  state: string
  health: string | null
  status_text: string
  running_tag: string | null
}

export interface Service {
  name: string
  display_name: string
  repo: string | null
  tag_source: TagSource
  env_var: string | null
  tag: string | null
  running_tag: string | null
  shares_tag_with: string[]
  /** As written in the compose file, variables not filled in. */
  image_line: string | null
  /** The repository in that line. `repo` differs when an own mapping applies. */
  found_repo: string | null
  mapping: MappingSource
  containers: ContainerSummary[]
}

export interface EnvFileInfo {
  path: string
  sha256: string
  exists: boolean
  warnings: string[]
}

export interface UnmappedVar {
  env_var: string
  tag: string
}

export interface ServicesView {
  project: Project
  name_conflict: NameConflict | null
  env: EnvFileInfo
  services: Service[]
  unmapped: UnmappedVar[]
}

export type ServiceStatus =
  | 'up_to_date'
  | 'update_available'
  | 'restart_needed'
  | 'saved_not_deployed'
  | 'not_pulled'
  | 'not_running'
  | 'stopped'
  | 'finished'
  | 'tag_missing'
  | 'login_required'
  | 'registry_unreachable'
  | 'built_locally'
  | 'unknown'

export interface ServiceStatusInfo {
  service: string
  status: ServiceStatus
  remote_digest: string | null
  local_digest: string | null
  message: string | null
  checked_at: string
}

export interface TagList {
  repo: string
  tags: string[]
  total: number
}

export interface TagCheck {
  repo: string
  tag: string
  result: 'exists' | 'not_found' | 'auth_required' | 'unreachable'
  digest: string | null
  message: string | null
}

export interface TagChange {
  env_var: string
  tag: string
}

export interface DiffLine {
  env_var: string
  line: number
  before: string
  after: string
  services: string[]
}

export interface EnvPreview {
  sha256: string
  lines: DiffLine[]
}

export interface EnvBackup {
  name: string
  created_at: string
  changes: { env_var: string; current: string | null; backup: string | null }[]
}

export interface MappingRequest {
  repo: string
  service_name?: string | null
  display_name?: string | null
}

// --- deployments

export type DeployKind = 'deploy' | 'deploy_all' | 'rollback' | 'compose_down' | ServiceAction
export type ServiceAction = 'stop' | 'start' | 'restart'
export type DeployState = 'running' | 'succeeded' | 'failed' | 'unknown'
export type DeployStep = 'save' | 'build' | 'pull' | 'start' | 'health'

export interface DeployRequest {
  kind: 'deploy' | 'deploy_all'
  services: string[]
  changes: TagChange[]
  recreate: boolean
  expected_sha256: string
  /** The user was warned about `NameConflict.second_copy` and wants it. */
  second_copy: boolean
}

export interface ServiceActionRequest {
  action: ServiceAction
  services: string[]
}

export interface DeployChange {
  env_var: string
  from_tag: string | null
  to_tag: string
  services: string[]
}

export interface Deployment {
  id: string
  project: string
  working_dir: string
  kind: DeployKind
  state: DeployState
  step: DeployStep | null
  changes: DeployChange[]
  services: string[]
  recreate: boolean
  nickname: string | null
  ssh_user: string
  error: string | null
  can_roll_back: boolean
  /** Running, and not too far to be stopped. */
  can_cancel: boolean
  rollback_of: string | null
  started_at: string
  finished_at: string | null
}

export interface DeployLog {
  text: string
  offset: number
}

// --- containers and terminals

/** Suggestions for the psql form. Never the password. */
export interface DatabaseInfo {
  engine: 'postgres'
  username: string
  database: string
}

export interface Container {
  id: string
  name: string
  image: string
  state: string
  health: string | null
  status_text: string
  ports: string
  project: string | null
  service: string | null
  /** Set when this looks like a Postgres container. */
  database: DatabaseInfo | null
}

export type ContainerAction = 'start' | 'stop' | 'restart'

export type UnitState =
  | 'running'
  | 'done'
  | 'starting'
  | 'stopping'
  | 'looping'
  | 'failed'
  | 'finished'
  | 'waiting'
  | 'stopped'
export type UnitAction = 'start' | 'stop' | 'restart' | 'reload' | 'enable' | 'disable'

/** One systemctl service. */
export interface Unit {
  /** With .service at the end. */
  name: string
  description: string
  state: UnitState
  /** "exit code 3", for failed and looping. */
  problem: string | null
  /** By systemd itself, since someone last started it. */
  restarts: number
  /** In this state, when the list was read. */
  since_seconds: number | null
  /** fixed: something else decides when it starts. */
  boot: 'on' | 'off' | 'fixed'
  masked: boolean
  /** Not part of the operating system. */
  own: boolean
  protected: 'ssh' | 'docker' | 'system' | null
  /** What cannot be done now, and why. */
  refused: Partial<Record<UnitAction, string>>
  /** Running services that stop or restart together with it. */
  also_stops: string[]
  /** Active timers, sockets and paths that start it. */
  triggered_by: string[]
  needs_daemon_reload: boolean
}

export interface UnitActionResult {
  name: string
  ok: boolean
  /** What is true now, not what was asked for. */
  message: string
  log_tail: string | null
  unit: Unit | null
}

export interface UnitFile {
  name: string
  /** With secrets replaced by dots. */
  text: string
  hidden: number
}

// --- files and git

export type GitAction = 'fetch' | 'pull' | 'switch' | 'go_back' | 'commit' | 'push'

/** One file or folder. A link is described as itself, not as what it points to. */
export interface FileEntry {
  name: string
  path: string
  /** Other: devices, pipes and sockets */
  kind: 'file' | 'folder' | 'link' | 'other'
  /** Bytes, for files */
  size: number | null
  /** "-rw-r--r--" */
  permissions: string
  /** "0644" */
  mode: string
  /** The number if it has no name */
  owner: string
  group: string
  modified_at: string
  /** Of a link, as written in it */
  target: string | null
  target_kind: 'file' | 'folder' | 'other' | 'missing' | null
  /** Why it cannot be renamed, moved or deleted here */
  locked: string | null
  /** Name of the Docker project that lives in this folder */
  project: string | null
  /** False: its name has characters this app cannot send back, so it can only be seen */
  usable: boolean
}

export interface Folder {
  /** Without links */
  path: string
  /** Folders first, then by name */
  entries: FileEntry[]
  /** It has more than the app shows */
  truncated: boolean
  /** Why nothing can be created or changed in here */
  read_only: string | null
  owner: string
  group: string
  /** On its disk */
  free_bytes: number | null
}

export interface FileSearch {
  matches: FileEntry[]
  /** More than the app shows, or it took too long */
  truncated: boolean
  seconds: number
}

/** What the program that uses this file says about it. */
export interface FileCheck {
  /** Null: nothing here can check it */
  tool: 'nginx' | 'sshd' | 'compose' | 'sudoers' | 'docker' | 'json' | null
  ok: boolean
  /** What it printed */
  output: string
}

/** Everyone who logs in may see it in full, also `.env`. Never logged, stored or put into an exception. */
export interface FileContent {
  /** Of the file itself, if `path` was a link */
  entry: FileEntry
  /** Set when this is an older version, see FileVersion.id */
  version: string | null
  /** Null: not text, it can only be downloaded */
  text: string | null
  /** A large file is only shown in part */
  part: 'all' | 'start' | 'end'
  /** Of the whole file, to save it again. Null if it is too large */
  sha256: string | null
  editable: boolean
  /** Why it is not */
  reason: string | null
  /** `text` always has \n */
  eol: 'lf' | 'crlf'
  /** What will check it */
  check: 'nginx' | 'sshd' | 'compose' | 'sudoers' | 'docker' | 'json' | null
  /** Id of the open Docker project that uses it as its compose file or .env */
  project: string | null
}

export interface CheckFileRequest {
  path: string
  text: string
  eol?: 'lf' | 'crlf'
}

export interface SaveFileRequest extends CheckFileRequest {
  /** Null or left out: a new file */
  expected_sha256?: string | null
  /** Save although the program that uses it says it is wrong. Never possible for sudoers */
  ignore_check?: boolean
}

export interface SavedFile {
  /** As it is on the server now */
  content: FileContent
  /** The version before was kept */
  backup: boolean
  check: FileCheck
  /** "nginx uses it after a reload." */
  next_step: string | null
}

/** What a file contained before someone saved it here. */
export interface FileVersion {
  id: string
  /** When it was replaced */
  saved_at: string
  size: number
}

export interface NewFolderRequest {
  path: string
}

export interface RenameFileRequest {
  path: string
  name: string
}

export interface TransferFilesRequest {
  action: 'copy' | 'move'
  paths: string[]
  folder: string
}

export interface FilePathsRequest {
  paths: string[]
}

/** What happened to one of them. The others are independent of it. */
export interface FileResult {
  /** As asked */
  path: string
  ok: boolean
  /** What is true now */
  message: string
  /** Where it is now */
  entry: FileEntry | null
  /** After deleting, to undo it */
  trash_id: string | null
}

export interface TrashItem {
  id: string
  /** Where it was */
  path: string
  kind: 'file' | 'folder' | 'link' | 'other'
  /** In bytes, with everything inside */
  size: number | null
  deleted_at: string
  deleted_by: string
}

export interface TrashRequest {
  ids: string[]
}

export interface FileOwners {
  users: string[]
  groups: string[]
}

export interface FilePermissionsRequest {
  path: string
  mode: string
  owner: string
  group: string
}

export interface GitCommit {
  sha: string
  short: string
  author: string
  at: string
  subject: string
  /** Branches and tags that point at it */
  names: string[]
}

export interface GitProject {
  id: string
  name: string
}

export interface GitRepo {
  /** Its folder */
  path: string
  /** Git runs as this user */
  owner: string
  /** "Mira <mira@example.com>" as set up here for new commits. Null: not set up */
  author: string | null
  /** Null: not on a branch, a tag or commit is checked out */
  branch: string | null
  /** Null: no commit yet */
  head: GitCommit | null
  /** "origin/main" */
  upstream: string | null
  /** Commits that are only here */
  ahead: number | null
  /** As of the last fetch */
  behind: number | null
  /** Null: never, or only when it was cloned */
  fetched_at: string | null
  /** Files that differ from the last commit. Null: it took too long to look */
  changed: number | null
  /** Its address, without a login */
  remote: string | null
  /** "a merge was started and not finished" */
  busy: string | null
  /** It uses them, and this app does not update them */
  submodules: boolean
  /** Docker projects whose folder belongs to this repository */
  projects: GitProject[]
  /** Why it could not be read. Everything else is unknown then */
  problem: string | null
  /** What cannot be done now, and why */
  refused: Partial<Record<GitAction, string>>
}

export interface GitRepos {
  /** Its version. Null: git is not installed on this server */
  git: string | null
  /** With a Docker project first */
  repos: GitRepo[]
  /** Folders that were asked for and are not a repository */
  missing: string[]
  truncated: boolean
}

export interface GitChange {
  path: string
  /** Before it was renamed */
  old_path: string | null
  state: 'changed' | 'added' | 'deleted' | 'renamed' | 'conflict' | 'untracked'
  /** Lines. Null for binary files, and where nobody counted */
  added: number | null
  removed: number | null
  /** Why it probably holds a password or key, for changes and outgoing commits */
  secret: string | null
}

export interface GitBranch {
  name: string
  current: boolean
  /** False: only at origin so far. Switching to it creates it here */
  local: boolean
  upstream: string | null
  ahead: number | null
  behind: number | null
  at: string | null
  subject: string | null
}

/** A commit this server was on before. */
export interface GitEarlier {
  commit: GitCommit
  left_at: string
  /** "Before a pull", "Before switching to main" */
  how: string
  /** Why it is not possible to go back to it */
  refused: string | null
}

export interface GitDetail {
  repo: GitRepo
  changes: GitChange[]
  changes_truncated: boolean
  branches: GitBranch[]
  /** Newest first */
  tags: string[]
  /** Newest first */
  earlier: GitEarlier[]
}

/** What a pull would bring. From the last fetch, so the UI fetches first. */
export interface GitIncoming {
  repo: GitRepo
  /** Sha to pull. Null: nothing to pull */
  to: string | null
  commits: GitCommit[]
  commits_truncated: boolean
  files: GitChange[]
  files_truncated: boolean
  /** Files with changes on this server that the pull would overwrite */
  blocked_by: string[]
}

export interface GitCommitDetail {
  commit: GitCommit
  body: string
  files: GitChange[]
  files_truncated: boolean
}

/** Everyone who logs in may see it in full, like a file. Never logged, stored or put into an exception. */
export interface GitDiff {
  path: string
  /** Unified, only the parts that start with @@ */
  text: string
  binary: boolean
  truncated: boolean
}

export interface GitPathRequest {
  path: string
}

export interface GitPullRequest extends GitPathRequest {
  expected_head: string
  /** Exactly what was shown */
  to: string
}

export interface GitSwitchRequest extends GitPathRequest {
  expected_head: string
  kind: 'branch' | 'tag'
  name: string
}

export interface GitGoBackRequest extends GitPathRequest {
  expected_head: string
  to: string
}

export interface GitCommitRequest extends GitPathRequest {
  /** Null: the first commit of an empty repository */
  expected_head: string | null
  /** As in GitChange.path. For a renamed file the old name goes along by itself */
  files: string[]
  message: string
  /** Only needed when GitRepo.author is null. For this commit only, unless remember_author */
  author_name?: string | null
  author_email?: string | null
  /** Write it into the settings of this repository */
  remember_author?: boolean
  /** Without it a file with GitChange.secret is refused */
  allow_secrets?: boolean
}

/** What a push would send. Compared with the last fetch, so fetch first. */
export interface GitOutgoing {
  repo: GitRepo
  /** The address it goes to, without a login */
  remote: string | null
  /** "origin/main". Null: it cannot be pushed, see repo.refused */
  target: string | null
  /** The branch is not at the remote yet */
  new_branch: boolean
  /** Sha to push. Null: nothing to push */
  to: string | null
  /** What the remote has already, to compare files with. Null: there is no one such commit */
  base: string | null
  commits: GitCommit[]
  commits_truncated: boolean
  files: GitChange[]
  files_truncated: boolean
}

export interface GitPushRequest extends GitPathRequest {
  expected_head: string
  /** Exactly what was shown */
  to: string
  target: string
  allow_secrets?: boolean
}

export interface GitResult {
  ok: boolean
  /** What is true now, not what was asked for */
  message: string
  before: GitCommit | null
  after: GitCommit | null
  /** That changed on the server */
  files: GitChange[]
  /** Files with changes on this server that stopped it. Nothing was changed then */
  blocked_by: string[]
  repo: GitRepo
}

export type TerminalKind = 'server' | 'container' | 'psql'

export interface PsqlLogin {
  username: string
  database: string
  password: string | null
  read_only: boolean
}

export interface TerminalRequest {
  kind?: TerminalKind
  container_id?: string
  psql?: PsqlLogin
  root: boolean
  cols: number
  rows: number
  cwd?: string | null
  prefill?: string | null
}

export interface TerminalInfo {
  id: string
  connection_id: string
  title: string
  root: boolean
  kind: TerminalKind
  container_id: string | null
}

export interface AuditEntry {
  id: number
  at: string
  nickname: string | null
  ssh_user: string | null
  source_ip: string | null
  action: string
  target: string | null
  result: string
  detail: Record<string, unknown>
}

// --- /ws/events

export type ServerEvent =
  | { type: 'hello'; connections: Connection[] }
  | { type: 'connection.updated'; connection: Connection }
  | { type: 'connection.removed'; connection_id: string }
  | { type: 'deploy.updated'; connection_id: string; deployment: Deployment }
  | { type: 'deploy.log'; connection_id: string; deployment_id: string; offset: number; text: string }
  | { type: 'services.changed'; connection_id: string; project_id: string | null }
  | { type: 'units.changed'; connection_id: string }
  | { type: 'files.changed'; connection_id: string; folders: string[] }
  | { type: 'git.changed'; connection_id: string; path: string }
