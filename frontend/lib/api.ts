import type * as T from './types'

/** Every failed call throws this, so screens can always show what happened and what to do next. */
export class ApiError extends Error {
  constructor(readonly info: T.ErrorInfo) {
    super(info.message)
  }
}

export function toErrorInfo(error: unknown): T.ErrorInfo {
  if (error instanceof ApiError) return error.info
  return {
    code: 'internal',
    message: 'Something went wrong in this page.',
    hint: 'Reload the page and try again.',
    detail: error instanceof Error ? error.message : String(error),
  }
}

let onNotConnected: (connectionId: string) => void = () => {}
let onAuthError: (code: 'login_required' | 'password_change_required') => void = () => {}
export function setNotConnectedHandler(handler: (connectionId: string) => void) {
  onNotConnected = handler
}
export function setAuthHandler(handler: (code: 'login_required' | 'password_change_required') => void) {
  onAuthError = handler
}

async function request<R>(method: string, path: string, body?: unknown): Promise<R> {
  let response: Response
  try {
    response = await fetch(`/api${path}`, {
      method,
      credentials: 'same-origin',
      headers: body === undefined ? undefined : { 'Content-Type': 'application/json' },
      body: body === undefined ? undefined : JSON.stringify(body),
    })
  } catch {
    throw new ApiError({
      code: 'internal',
      message: 'Serverferry could not be reached.',
      hint: 'Check that your VPN is connected, then try again.',
    })
  }
  if (response.status === 204) return undefined as R
  const data: unknown = await response.json().catch(() => null)
  if (response.ok) return data as R

  const info = (data as { error?: T.ErrorInfo } | null)?.error
  if (!info) {
    throw new ApiError({
      code: 'internal',
      message: 'Serverferry is not responding properly.',
      hint: 'It may be restarting. Try again in a few seconds.',
      detail: `HTTP ${response.status} for ${method} ${path}`,
    })
  }
  const connectionId = /^\/connections\/([^/?]+)/.exec(path)?.[1]
  if (info.code === 'not_connected' && connectionId) onNotConnected(decodeURIComponent(connectionId))
  if (!path.startsWith('/auth/') && (info.code === 'login_required' || info.code === 'password_change_required')) {
    onAuthError(info.code)
  }
  throw new ApiError(info)
}

const get = <R>(path: string) => request<R>('GET', path)
const post = <R>(path: string, body?: unknown) => request<R>('POST', path, body)

const e = encodeURIComponent
const conn = (cid: string) => `/connections/${e(cid)}`
const proj = (cid: string, pid: string) => `${conn(cid)}/projects/${e(pid)}`

export const api = {
  authSession: () => get<T.UserSessionStatus>('/auth/session'),
  authLogin: (user_id: string, password: string) => post<T.UserSession>('/auth/login', { user_id, password }),
  authLogout: () => post<void>('/auth/logout'),
  authChangePassword: (current_password: string, new_password: string) =>
    post<T.UserSession>('/auth/password', { current_password, new_password }),
  session: () => get<void>('/session'),

  dbDiscover: (cid: string) => get<T.DbDiscovered[]>(`${conn(cid)}/db/discover`),
  dbConnections: (cid: string) => get<T.DbConnection[]>(`${conn(cid)}/db/connections`),
  dbConnect: (cid: string, body: T.DbConnectRequest) => post<T.DbConnection>(`${conn(cid)}/db/connections`, body),
  dbDisconnect: (cid: string, dbId: string) => request<void>('DELETE', `${conn(cid)}/db/connections/${e(dbId)}`),
  dbSetMode: (cid: string, dbId: string, read_only: boolean) =>
    request<T.DbConnection>('PATCH', `${conn(cid)}/db/connections/${e(dbId)}/mode`, { read_only }),
  dbObjects: (cid: string, dbId: string) =>
    get<T.DbSchemaObjects>(`${conn(cid)}/db/connections/${e(dbId)}/objects`),
  dbStructure: (cid: string, dbId: string, schema_name: string, table: string) =>
    get<T.DbTableStructure>(
      `${conn(cid)}/db/connections/${e(dbId)}/structure?schema_name=${e(schema_name)}&table=${e(table)}`,
    ),
  dbEr: (cid: string, dbId: string, schema_name: string) =>
    get<T.DbErGraph>(`${conn(cid)}/db/connections/${e(dbId)}/er?schema_name=${e(schema_name)}`),
  dbBrowse: (cid: string, dbId: string, body: T.DbBrowseRequest) =>
    post<T.DbQueryResult>(`${conn(cid)}/db/connections/${e(dbId)}/browse`, body),
  dbPreviewEdits: (cid: string, dbId: string, body: T.DbEditsRequest) =>
    post<T.DbEditsPreview>(`${conn(cid)}/db/connections/${e(dbId)}/edits/preview`, body),
  dbCommitEdits: (cid: string, dbId: string, body: T.DbEditsRequest) =>
    post<T.DbEditsResult>(`${conn(cid)}/db/connections/${e(dbId)}/edits/commit`, body),
  dbQuery: (
    cid: string,
    dbId: string,
    body: { sql: string; query_id?: string; limit?: number; confirm_risk?: boolean; dry_run_count?: boolean },
  ) => post<T.DbQueryResponse>(`${conn(cid)}/db/connections/${e(dbId)}/query`, body),
  dbCancelQuery: (cid: string, dbId: string, queryId: string) =>
    post<{ cancelled: boolean }>(`${conn(cid)}/db/connections/${e(dbId)}/query/${e(queryId)}/cancel`),
  dbExplain: (cid: string, dbId: string, body: { sql: string; analyze?: boolean; confirm_write?: boolean }) =>
    post<T.DbExplainResult>(`${conn(cid)}/db/connections/${e(dbId)}/explain`, body),
  dbActivity: (cid: string, dbId: string) =>
    get<T.DbActiveQuery[]>(`${conn(cid)}/db/connections/${e(dbId)}/activity`),
  dbStopActivity: (cid: string, dbId: string, pid: string, terminate = false) =>
    post<{ stopped: boolean }>(
      `${conn(cid)}/db/connections/${e(dbId)}/activity/${e(pid)}/cancel?terminate=${terminate}`,
    ),
  dbImport: (cid: string, dbId: string, body: T.DbImportRequest) =>
    post<T.DbImportResult>(`${conn(cid)}/db/connections/${e(dbId)}/import`, body),
  dbRoutine: (cid: string, dbId: string, schema_name: string, name: string, kind: T.DbObjectKind, signature?: string | null) =>
    get<T.DbRoutineDetail>(
      `${conn(cid)}/db/connections/${e(dbId)}/routine?schema_name=${e(schema_name)}&name=${e(name)}&kind=${e(kind)}${signature !== undefined && signature !== null ? `&signature=${e(signature)}` : ''}`,
    ),
  dbSchemaColumns: (cid: string, dbId: string, schema_name: string) =>
    get<T.DbSchemaColumnsResponse>(`${conn(cid)}/db/connections/${e(dbId)}/schema-columns?schema_name=${e(schema_name)}`),
  dbFormatSql: (cid: string, dbId: string, sql: string) =>
    post<T.DbFormatResponse>(`${conn(cid)}/db/connections/${e(dbId)}/format`, { sql }),
  dbSwitchDatabase: (cid: string, dbId: string, database: string) =>
    post<T.DbConnection>(`${conn(cid)}/db/connections/${e(dbId)}/switch-database`, { database }),
  dbTableAction: (cid: string, dbId: string, body: T.DbTableActionRequest) =>
    post<T.DbTableActionResult>(`${conn(cid)}/db/connections/${e(dbId)}/table-action`, body),
  dbSearchData: (cid: string, dbId: string, body: T.DbSearchDataRequest) =>
    post<T.DbSearchDataResponse>(`${conn(cid)}/db/connections/${e(dbId)}/search-data`, body),
  dbSchemaDiff: (cid: string, dbId: string, body: T.DbSchemaDiffRequest) =>
    post<T.DbSchemaDiffResponse>(`${conn(cid)}/db/connections/${e(dbId)}/schema-diff`, body),
  dbExportUrl: (cid: string, dbId: string) => `/api${conn(cid)}/db/connections/${e(dbId)}/export`,
  dbDumpUrl: (cid: string, dbId: string, schema?: string) =>
    `/api${conn(cid)}/db/connections/${e(dbId)}/dump${schema ? `?schema_name=${e(schema)}` : ''}`,

  redisScan: (cid: string, dbId: string, opts: { cursor?: number; match?: string; count?: number; key_type?: string } = {}) => {
    const params = new URLSearchParams()
    if (opts.cursor !== undefined) params.set('cursor', String(opts.cursor))
    if (opts.match) params.set('match', opts.match)
    if (opts.count !== undefined) params.set('count', String(opts.count))
    if (opts.key_type) params.set('key_type', opts.key_type)
    const qs = params.toString()
    return get<T.RedisScanResult>(`${conn(cid)}/db/connections/${e(dbId)}/redis/scan${qs ? `?${qs}` : ''}`)
  },
  redisGetKey: (cid: string, dbId: string, key: string) =>
    get<T.RedisKeyDetail>(`${conn(cid)}/db/connections/${e(dbId)}/redis/key?key=${e(key)}`),
  redisSetKey: (cid: string, dbId: string, body: T.RedisSetKeyRequest) =>
    request<T.RedisKeyDetail>('PUT', `${conn(cid)}/db/connections/${e(dbId)}/redis/key`, body),
  redisSetTtl: (cid: string, dbId: string, key: string, ttl: number | null) =>
    request<{ ttl: number }>('PATCH', `${conn(cid)}/db/connections/${e(dbId)}/redis/ttl`, { key, ttl }),
  redisDeleteKey: (cid: string, dbId: string, key: string) =>
    request<{ deleted: boolean }>('DELETE', `${conn(cid)}/db/connections/${e(dbId)}/redis/key?key=${e(key)}`),
  redisInfo: (cid: string, dbId: string) =>
    get<T.RedisInfoSummary>(`${conn(cid)}/db/connections/${e(dbId)}/redis/info`),
  redisCommand: (cid: string, dbId: string, command: string) =>
    post<T.RedisCommandResult>(`${conn(cid)}/db/connections/${e(dbId)}/redis/command`, { command }),

  mongoCollections: (cid: string, dbId: string) =>
    get<T.MongoCollectionsResponse>(`${conn(cid)}/db/connections/${e(dbId)}/mongo/collections`),
  mongoFind: (cid: string, dbId: string, body: T.MongoFindRequest) =>
    post<T.MongoFindResult>(`${conn(cid)}/db/connections/${e(dbId)}/mongo/find`, body),
  mongoIndexes: (cid: string, dbId: string, collection: string) =>
    get<T.MongoIndexInfo[]>(`${conn(cid)}/db/connections/${e(dbId)}/mongo/indexes?collection=${e(collection)}`),
  mongoInsert: (cid: string, dbId: string, collection: string, document: Record<string, unknown>) =>
    post<Record<string, unknown>>(`${conn(cid)}/db/connections/${e(dbId)}/mongo/insert`, { collection, document }),
  mongoUpdate: (cid: string, dbId: string, collection: string, doc_id: unknown, document: Record<string, unknown>) =>
    request<Record<string, unknown>>('PUT', `${conn(cid)}/db/connections/${e(dbId)}/mongo/update`, {
      collection,
      doc_id,
      document,
    }),
  mongoDelete: (cid: string, dbId: string, collection: string, doc_id: unknown) =>
    post<{ deleted: boolean }>(`${conn(cid)}/db/connections/${e(dbId)}/mongo/delete`, { collection, doc_id }),
  mongoExportUrl: (cid: string, dbId: string) => `/api${conn(cid)}/db/connections/${e(dbId)}/mongo/export`,
  settings: () => get<T.PublicSettings>('/settings'),
  /** Someone is using the app: restarts the idle timer of every connection. */
  activity: () => post<void>('/activity'),
  instances: () => get<T.KnownInstance[]>('/instances'),
  forgetInstance: (host: string, port: number) => request<void>('DELETE', `/instances/${e(host)}/${port}`),

  connections: () => get<T.Connection[]>('/connections'),
  connect: (body: T.ConnectRequest) => post<T.Connection>('/connections', body),
  disconnect: (cid: string) => request<void>('DELETE', conn(cid)),
  answerChallenge: (cid: string, prompt_id: string, answers: string[]) =>
    post<T.Connection>(`${conn(cid)}/challenge`, { prompt_id, answers }),
  answerHostKey: (cid: string, prompt_id: string, accept: boolean) =>
    post<T.Connection>(`${conn(cid)}/host-key`, { prompt_id, accept }),
  setLabel: (cid: string, body: T.LabelRequest) => request<T.Connection>('PATCH', `${conn(cid)}/label`, body),
  installCrane: (cid: string) => post<T.Capabilities>(`${conn(cid)}/crane`),

  projects: (cid: string) => get<T.Project[]>(`${conn(cid)}/projects`),
  openProject: (cid: string, body: T.OpenProjectRequest) => post<T.Project>(`${conn(cid)}/projects`, body),
  composeFiles: (cid: string, path: string) =>
    get<{ files: string[] }>(`${conn(cid)}/compose-files?path=${e(path)}`),
  projectNames: (cid: string, path: string, env: string, files: string) =>
    get<T.ProjectNames>(
      `${conn(cid)}/project-names?path=${e(path)}${env && `&env_path=${e(env)}`}${files && `&compose_file=${e(files)}`}`,
    ),
  services: (cid: string, pid: string) => get<T.ServicesView>(`${proj(cid, pid)}/services`),
  status: (cid: string, pid: string, refresh: boolean) =>
    get<T.ServiceStatusInfo[]>(`${proj(cid, pid)}/status?refresh=${refresh}`),
  tags: (cid: string, pid: string, repo: string, refresh: boolean) =>
    get<T.TagList>(`${proj(cid, pid)}/tags?repo=${e(repo)}&refresh=${refresh}`),
  checkTag: (cid: string, pid: string, repo: string, tag: string) =>
    get<T.TagCheck>(`${proj(cid, pid)}/tags/check?repo=${e(repo)}&tag=${e(tag)}`),
  previewEnv: (cid: string, pid: string, changes: T.TagChange[]) =>
    post<T.EnvPreview>(`${proj(cid, pid)}/env/preview`, { changes }),
  saveTags: (cid: string, pid: string, changes: T.TagChange[], expected_sha256: string) =>
    post<T.EnvFileInfo>(`${proj(cid, pid)}/env`, { changes, expected_sha256 }),
  backups: (cid: string, pid: string) => get<T.EnvBackup[]>(`${proj(cid, pid)}/env/backups`),
  restoreBackup: (cid: string, pid: string, name: string, expected_sha256: string) =>
    post<T.EnvFileInfo>(`${proj(cid, pid)}/env/restore`, { name, expected_sha256 }),
  setMapping: (cid: string, pid: string, envVar: string, body: T.MappingRequest) =>
    request<void>('PUT', `${proj(cid, pid)}/mapping/${e(envVar)}`, body),
  deleteMapping: (cid: string, pid: string, envVar: string) =>
    request<void>('DELETE', `${proj(cid, pid)}/mapping/${e(envVar)}`),

  deploy: (cid: string, pid: string, body: T.DeployRequest) =>
    post<T.Deployment>(`${proj(cid, pid)}/deployments`, body),
  serviceAction: (cid: string, pid: string, body: T.ServiceActionRequest) =>
    post<T.Deployment>(`${proj(cid, pid)}/services/action`, body),
  composeDown: (cid: string, pid: string, confirm: string) => post<T.Deployment>(`${proj(cid, pid)}/down`, { confirm }),
  deployments: (cid: string) => get<T.Deployment[]>(`${conn(cid)}/deployments?limit=50`),
  deployment: (cid: string, id: string) => get<T.Deployment>(`${conn(cid)}/deployments/${e(id)}`),
  deployLog: (cid: string, id: string, offset: number) =>
    get<T.DeployLog>(`${conn(cid)}/deployments/${e(id)}/log?offset=${offset}`),
  cancelDeployment: (cid: string, id: string) => post<T.Deployment>(`${conn(cid)}/deployments/${e(id)}/cancel`),
  rollBack: (cid: string, id: string) => post<T.Deployment>(`${conn(cid)}/deployments/${e(id)}/rollback`),

  containers: (cid: string) => get<T.Container[]>(`${conn(cid)}/containers`),
  containerAction: (cid: string, id: string, action: T.ContainerAction) =>
    post<T.Container>(`${conn(cid)}/containers/${e(id)}/${action}`),
  audit: (cid: string) => get<T.AuditEntry[]>(`${conn(cid)}/audit?limit=100`),

  units: (cid: string) => get<T.Unit[]>(`${conn(cid)}/units`),
  unitAction: (cid: string, action: T.UnitAction, names: string[]) =>
    post<T.UnitActionResult[]>(`${conn(cid)}/units/actions`, { action, names }),
  unitFile: (cid: string, name: string) => get<T.UnitFile>(`${conn(cid)}/units/${e(name)}/file`),

  folder: (cid: string, path: string) => get<T.Folder>(`${conn(cid)}/files?path=${e(path)}`),
  searchFiles: (cid: string, path: string, name: string) =>
    get<T.FileSearch>(`${conn(cid)}/files/search?path=${e(path)}&name=${e(name)}`),
  file: (cid: string, path: string, options: { part?: 'start' | 'end'; version?: string } = {}) =>
    get<T.FileContent>(
      `${conn(cid)}/files/content?path=${e(path)}&part=${options.part ?? 'start'}${options.version ? `&version=${e(options.version)}` : ''}`,
    ),
  checkFile: (cid: string, body: T.CheckFileRequest) => post<T.FileCheck>(`${conn(cid)}/files/check`, body),
  saveFile: (cid: string, body: T.SaveFileRequest) => post<T.SavedFile>(`${conn(cid)}/files/content`, body),
  fileVersions: (cid: string, path: string) => get<T.FileVersion[]>(`${conn(cid)}/files/versions?path=${e(path)}`),
  newFolder: (cid: string, path: string) => post<T.FileEntry>(`${conn(cid)}/files/folder`, { path }),
  renameFile: (cid: string, path: string, name: string) =>
    post<T.FileEntry>(`${conn(cid)}/files/rename`, { path, name }),
  transferFiles: (cid: string, body: T.TransferFilesRequest) =>
    post<T.FileResult[]>(`${conn(cid)}/files/transfer`, body),
  deleteFiles: (cid: string, paths: string[]) => post<T.FileResult[]>(`${conn(cid)}/files/delete`, { paths }),
  trash: (cid: string) => get<T.TrashItem[]>(`${conn(cid)}/files/trash`),
  restoreFromTrash: (cid: string, ids: string[]) =>
    post<T.FileResult[]>(`${conn(cid)}/files/trash/restore`, { ids }),
  /** For good. */
  emptyTrash: (cid: string, ids: string[]) => post<T.FileResult[]>(`${conn(cid)}/files/trash/empty`, { ids }),
  fileOwners: (cid: string) => get<T.FileOwners>(`${conn(cid)}/files/owners`),
  setFilePermissions: (cid: string, body: T.FilePermissionsRequest) =>
    post<T.FileEntry>(`${conn(cid)}/files/permissions`, body),

  gitRepos: (cid: string, also: string[]) =>
    get<T.GitRepos>(`${conn(cid)}/git/repos${also.length ? `?${also.map((path) => `also=${e(path)}`).join('&')}` : ''}`),
  gitRepo: (cid: string, path: string) => get<T.GitDetail>(`${conn(cid)}/git/repo?path=${e(path)}`),
  gitFetch: (cid: string, path: string) => post<T.GitRepo>(`${conn(cid)}/git/fetch`, { path }),
  gitIncoming: (cid: string, path: string) => get<T.GitIncoming>(`${conn(cid)}/git/incoming?path=${e(path)}`),
  gitPull: (cid: string, body: T.GitPullRequest) => post<T.GitResult>(`${conn(cid)}/git/pull`, body),
  gitSwitch: (cid: string, body: T.GitSwitchRequest) => post<T.GitResult>(`${conn(cid)}/git/switch`, body),
  gitGoBack: (cid: string, body: T.GitGoBackRequest) => post<T.GitResult>(`${conn(cid)}/git/go-back`, body),
  gitCommitFiles: (cid: string, body: T.GitCommitRequest) => post<T.GitResult>(`${conn(cid)}/git/commit`, body),
  gitOutgoing: (cid: string, path: string) => get<T.GitOutgoing>(`${conn(cid)}/git/outgoing?path=${e(path)}`),
  gitPush: (cid: string, body: T.GitPushRequest) => post<T.GitResult>(`${conn(cid)}/git/push`, body),
  /** 50 at a time, newest first. */
  gitHistory: (cid: string, path: string, skip: number) =>
    get<T.GitCommit[]>(`${conn(cid)}/git/history?path=${e(path)}&skip=${skip}`),
  gitCommit: (cid: string, path: string, sha: string) =>
    get<T.GitCommitDetail>(`${conn(cid)}/git/commit?path=${e(path)}&sha=${e(sha)}`),
  /** Of one file: what `sha` changed in it, or without one, how it differs from the last commit. */
  gitDiff: (cid: string, path: string, file: string, range: { sha?: string; from?: string } = {}) =>
    get<T.GitDiff>(
      `${conn(cid)}/git/diff?path=${e(path)}&file=${e(file)}${range.sha ? `&sha=${e(range.sha)}` : ''}${range.from ? `&from=${e(range.from)}` : ''}`,
    ),

  terminals: (cid: string) => get<T.TerminalInfo[]>(`${conn(cid)}/terminals`),
  openTerminal: (cid: string, body: T.TerminalRequest) => post<T.TerminalInfo>(`${conn(cid)}/terminals`, body),
  closeTerminal: (cid: string, tid: string) => request<void>('DELETE', `${conn(cid)}/terminals/${e(tid)}`),
}

/** Where a log is read: live over a WebSocket, and as a link the browser downloads, because a whole log can be large. */
export interface LogSource {
  live: string
  file: string
}

export const containerLog = (cid: string, id: string): LogSource => ({
  live: `/ws/logs/${e(cid)}/${e(id)}`,
  file: `/api${conn(cid)}/containers/${e(id)}/logs.txt`,
})

export const unitLog = (cid: string, name: string): LogSource => ({
  live: `/ws/unit-logs/${e(cid)}/${e(name)}`,
  file: `/api${conn(cid)}/units/${e(name)}/logs.txt`,
})

/** A file as it is, a folder as .tar.gz. A link, so the browser saves it without holding it in memory. */
export const fileDownload = (cid: string, path: string) => `/api${conn(cid)}/files/download?path=${e(path)}`

/** For an upload with progress, see lib/upload.ts. `path` includes the name. */
export const fileUpload = (cid: string, path: string, overwrite: boolean) =>
  `/api${conn(cid)}/files/upload?path=${e(path)}&overwrite=${overwrite}`

export function wsUrl(path: string) {
  return `${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}${path}`
}
