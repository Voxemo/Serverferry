import { api, ApiError, setAuthHandler, setNotConnectedHandler, toErrorInfo, wsUrl } from './api'
import { watchActivity } from './activity'
import { appendLog, EMPTY_LOG, type LogBuffer } from './log-buffer'
import { forget, invalidate, invalidateExactly, keys } from './resource'
import { createStore } from './store'
import { isCancelled } from './format'
import type { Connection, Deployment, ErrorInfo, ServerEvent, UserSession } from './types'

/** Server state pushed over /ws/events: connections, deployments and their output. */
interface AppState {
  boot: 'starting' | 'ready' | 'failed'
  bootError: ErrorInfo | null
  user: UserSession | null
  hasUsers: boolean
  /** True once a logged-in user's session ended or was revoked. */
  authExpired: boolean
  /** The events socket. "lost" after a drop, while reconnecting. */
  link: 'opening' | 'open' | 'lost'
  connections: Connection[]
  /** Logins that ended while in use: "host:port" -> user name, to prefill the form. */
  ended: Record<string, string>
  /** Connection id -> the deployment in the strip. */
  deployments: Record<string, Deployment>
  /** Deployment id -> output. */
  logs: Record<string, LogBuffer>
  /** Read out by screen readers. */
  announcement: string
}

export const app = createStore<AppState>({
  boot: 'starting',
  bootError: null,
  user: null,
  hasUsers: true,
  authExpired: false,
  link: 'opening',
  connections: [],
  ended: {},
  deployments: {},
  logs: {},
  announcement: '',
})

export const announce = (announcement: string) => app.set({ announcement })

const address = (connection: Connection) => `${connection.host}:${connection.port}`

// --- start and reconnect

let socket: WebSocket | null = null
let retries = 0
let retryTimer: ReturnType<typeof setTimeout> | undefined
let started = false

export async function start() {
  if (started) return
  started = true
  setNotConnectedHandler(markEnded)
  setAuthHandler((code) => {
    if (code === 'password_change_required') {
      const current = app.get().user
      closeSocket()
      if (current) app.set({ user: { ...current, must_change_password: true }, link: 'opening' })
      return
    }
    if (app.get().user) {
      resetSignedOut(true)
    }
  })
  window.addEventListener('online', reconnectNow)
  document.addEventListener('visibilitychange', () => {
    if (!document.hidden && app.get().link === 'lost') reconnectNow()
  })
  watchActivity(() => Boolean(app.get().user && !app.get().user?.must_change_password) && app.get().connections.some((item) => item.state === 'ready'), stayActive)
  await boot()
}

/** Tell the backend that someone is here, and pick up the new closing times. */
export async function stayActive() {
  await api.activity()
  if (app.get().connections.some((item) => item.idle_closes_at)) setConnections(await api.connections())
}

function closeSocket() {
  clearTimeout(retryTimer)
  const current = socket
  socket = null
  if (current) {
    current.onclose = null
    current.onmessage = null
    current.close()
  }
}

function resetSignedOut(expired: boolean) {
  closeSocket()
  forget('')
  app.set({
    user: null,
    authExpired: expired,
    link: 'opening',
    connections: [],
    deployments: {},
    logs: {},
    ended: {},
  })
}

export async function signedIn(user: UserSession) {
  app.set({ user, hasUsers: true, authExpired: false })
  if (user.must_change_password) {
    closeSocket()
    return
  }
  const connections = await api.connections()
  setConnections(connections)
  openSocket()
}

export async function signOut() {
  await api.authLogout()
  resetSignedOut(false)
}

export async function boot() {
  app.set({ boot: 'starting', bootError: null })
  try {
    const status = await api.authSession()
    app.set({ boot: 'ready', user: status.user, hasUsers: status.has_users, authExpired: false })
    if (!status.user || status.user.must_change_password) {
      closeSocket()
      return
    }
    const connections = await api.connections()
    setConnections(connections)
    openSocket()
  } catch (error) {
    app.set({ boot: 'failed', bootError: toErrorInfo(error) })
  }
}

function openSocket() {
  closeSocket()
  const current = new WebSocket(wsUrl('/ws/events'))
  socket = current
  current.onmessage = (message) => {
    if (typeof message.data === 'string') handle(JSON.parse(message.data) as ServerEvent)
  }
  current.onclose = (event) => {
    if (socket !== current) return
    socket = null
    if (event.code === 4401) {
      resetSignedOut(true)
      return
    }
    if (event.code === 4403) {
      const user = app.get().user
      if (user) app.set({ user: { ...user, must_change_password: true } })
      return
    }
    app.set({ link: 'lost' })
    const delay = Math.min(15_000, 500 * 2 ** retries++) * (0.75 + Math.random() / 2)
    retryTimer = setTimeout(() => void reopen(), delay)
  }
}

async function reopen() {
  if (!app.get().user || app.get().user?.must_change_password) return
  if (!socket) openSocket()
}

export function reconnectNow() {
  if (socket || app.get().boot !== 'ready' || !app.get().user || app.get().user?.must_change_password) return
  retries = 0
  void reopen()
}

// --- events

function handle(event: ServerEvent) {
  switch (event.type) {
    case 'hello': {
      const missedEvents = app.get().link === 'lost'
      retries = 0
      app.set({ link: 'open' })
      setConnections(event.connections)
      if (missedEvents) invalidate('')
      return
    }
    case 'connection.updated':
      return upsertConnection(event.connection)
    case 'connection.removed':
      return removeConnection(event.connection_id)
    case 'deploy.updated':
      return showDeployment(event.connection_id, event.deployment)
    case 'deploy.log': {
      const { logs } = app.get()
      const next = appendLog(logs[event.deployment_id] ?? EMPTY_LOG, event.offset, event.text)
      if (next) app.set({ logs: { ...logs, [event.deployment_id]: next } })
      else void loadLog(event.connection_id, event.deployment_id)
      return
    }
    case 'services.changed':
      invalidate(`c/${event.connection_id}/services/${event.project_id ?? ''}`)
      invalidate(`c/${event.connection_id}/status/${event.project_id ?? ''}`)
      invalidate(`c/${event.connection_id}/backups/${event.project_id ?? ''}`)
      invalidate(keys.containers(event.connection_id))
      return
    case 'units.changed':
      invalidate(keys.units(event.connection_id))
      return
    case 'files.changed':
      event.folders.forEach((path) => invalidateExactly(keys.folder(event.connection_id, path)))
      invalidate(keys.trash(event.connection_id))
      return
    case 'git.changed':
      invalidate(keys.gitRepos(event.connection_id))
      invalidate(keys.gitRepo(event.connection_id, event.path))
  }
}

function setConnections(connections: Connection[]) {
  const gone = app.get().connections.filter((old) => !connections.some((item) => item.id === old.id))
  gone.forEach((old) => removeConnection(old.id))
  connections.forEach(upsertConnection)
}

export function upsertConnection(connection: Connection) {
  // Disconnected on purpose, here or in another tab: nothing to explain, so it leaves the list.
  if (connection.state === 'closed' && connection.close_reason === 'user') leaving.add(connection.id)
  if (leaving.has(connection.id)) return removeConnection(connection.id)
  const before = app.get().connections.find((item) => item.id === connection.id)
  app.set((state) => ({
    connections: before
      ? state.connections.map((item) => (item.id === connection.id ? connection : item))
      : [...state.connections, connection],
  }))
  if (connection.state === 'ready') {
    if (before?.state !== 'ready') void restoreStrip(connection)
    const active = connection.active_deployment
    if (active) showDeployment(connection.id, active)
  } else if (before?.state === 'ready') {
    markEnded(connection.id)
  }
}

/** Add a connection from a REST answer. Events may already have delivered a newer state. */
export function addConnection(connection: Connection) {
  const known = app.get().connections.some((item) => item.id === connection.id)
  if (!known || app.get().link !== 'open') upsertConnection(connection)
}

function removeConnection(id: string) {
  const connection = app.get().connections.find((item) => item.id === id)
  if (!connection) return
  if (connection.state === 'ready' && !leaving.has(id)) markEnded(id)
  app.set((state) => ({ connections: state.connections.filter((item) => item.id !== id) }))
  forget(`c/${id}/`)
}

function markEnded(id: string) {
  const connection = app.get().connections.find((item) => item.id === id)
  if (!connection) return
  app.set((state) => ({
    ended: { ...state.ended, [address(connection)]: connection.username },
    connections: state.connections.map((item) =>
      item.id === id && item.state === 'ready' ? { ...item, state: 'closed' as const } : item,
    ),
    announcement: `The session on ${connection.label ?? connection.host} ended.`,
  }))
}

export function clearEnded(server: string) {
  app.set((state) => {
    const ended = { ...state.ended }
    delete ended[server]
    return { ended }
  })
}

const leaving = new Set<string>()

/** The user closes a connection on purpose. */
export async function disconnect(connection: Connection) {
  leaving.add(connection.id)
  try {
    await api.disconnect(connection.id)
  } catch (error) {
    if (!(error instanceof ApiError) || error.info.code !== 'not_found') {
      leaving.delete(connection.id)
      throw error
    }
  }
  app.set((state) => ({ connections: state.connections.filter((item) => item.id !== connection.id) }))
  forget(`c/${connection.id}/`)
}

// --- deployments

const stripKey = (connection: Connection) => `strip.${address(connection)}`

function session(key: string, value?: string | null): string | null {
  try {
    if (value === undefined) return sessionStorage.getItem(key)
    if (value === null) sessionStorage.removeItem(key)
    else sessionStorage.setItem(key, value)
  } catch {}
  return null
}

const dismissed = new Set<string>()

export function showDeployment(cid: string, deployment: Deployment) {
  const { deployments, connections, logs } = app.get()
  const shown = deployments[cid]
  if (dismissed.has(deployment.id)) return
  if (shown?.id === deployment.id && shown.finished_at && !deployment.finished_at) return
  if (shown && shown.id !== deployment.id && shown.started_at > deployment.started_at) return

  app.set({ deployments: { ...deployments, [cid]: deployment } })
  const connection = connections.find((item) => item.id === cid)
  if (connection) session(stripKey(connection), deployment.id)
  if (!logs[deployment.id]) void loadLog(cid, deployment.id)
  if (deployment.state !== 'running' && shown?.id === deployment.id && shown.state === 'running') {
    announce(
      deployment.state === 'succeeded'
        ? `${deployment.project}: finished successfully.`
        : `${deployment.project}: ${isCancelled(deployment) ? '' : 'failed. '}${deployment.error ?? ''}`,
    )
    invalidate(`c/${cid}/`)
  }
}

export function dismissDeployment(cid: string) {
  const { deployments, connections } = app.get()
  const shown = deployments[cid]
  if (!shown) return
  dismissed.add(shown.id)
  const rest = { ...deployments }
  delete rest[cid]
  app.set({ deployments: rest })
  const connection = connections.find((item) => item.id === cid)
  if (connection) session(stripKey(connection), null)
}

/** After a page reload, bring back the last result that was not dismissed. */
async function restoreStrip(connection: Connection) {
  const id = session(stripKey(connection))
  if (!id || connection.active_deployment) return
  try {
    showDeployment(connection.id, await api.deployment(connection.id, id))
  } catch {
    session(stripKey(connection), null)
  }
}

const loading = new Set<string>()
const missed = new Set<string>()

export async function loadLog(cid: string, id: string) {
  if (loading.has(id)) return void missed.add(id)
  loading.add(id)
  try {
    do {
      missed.delete(id)
      const from = app.get().logs[id]?.end ?? 0
      const chunk = await api.deployLog(cid, id, from)
      app.set(({ logs }) => ({
        logs: { ...logs, [id]: appendLog(logs[id] ?? EMPTY_LOG, from, chunk.text, chunk.offset) ?? EMPTY_LOG },
      }))
    } while (missed.has(id))
  } catch {
    // The output view shows what it has; the next event or opening it again retries.
  } finally {
    loading.delete(id)
  }
}
