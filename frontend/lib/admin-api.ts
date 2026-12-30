import { ApiError } from './api'
import type * as A from './admin-types'
import { forget } from './resource'
import { createStore } from './store'
import type { Connection, DeployLog, ErrorInfo } from './types'

type Query = Record<string, string | number | boolean | null | undefined>

interface AdminState {
  status: 'loading' | 'out' | 'in' | 'failed'
  session?: A.AdminSession
  /** Someone was logged in here and is not any more. */
  expired: boolean
  error?: ErrorInfo
}

export const admin = createStore<AdminState>({ status: 'loading', expired: false })

function query(params?: Query) {
  const search = new URLSearchParams()
  for (const [name, value] of Object.entries(params ?? {})) {
    if (value !== undefined && value !== null && value !== '') search.set(name, String(value))
  }
  const text = search.toString()
  return text ? `?${text}` : ''
}

async function send(method: string, path: string, body?: unknown): Promise<Response> {
  let response: Response
  try {
    response = await fetch(`/api/admin${path}`, {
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
  if (response.ok) return response
  const data = (await response.json().catch(() => null)) as { error?: ErrorInfo } | null
  const info = data?.error ?? {
    code: 'internal' as const,
    message: 'Serverferry is not responding properly.',
    hint: 'It may be restarting. Try again in a few seconds.',
    detail: `HTTP ${response.status} for ${method} ${path}`,
  }
  // The session ended somewhere else or ran out: back to the login, which keeps the address.
  if ((info.code as string) === 'admin_login_required' && admin.get().status === 'in') {
    admin.set({ status: 'out', session: undefined, expired: true })
    forget('admin/')
  }
  throw new ApiError(info)
}

async function call<R>(method: string, path: string, body?: unknown): Promise<R> {
  const response = await send(method, path, body)
  return (response.status === 204 ? undefined : await response.json()) as R
}

const e = encodeURIComponent
const at = (host: string, port: number) => `/instances/${e(host)}/${port}`

export const adminApi = {
  login: (username: string, password: string) => call<A.AdminSession>('POST', '/login', { username, password }),
  logout: () => call<void>('POST', '/logout'),
  session: () => call<A.AdminSession>('GET', '/session'),
  changePassword: (current_password: string, new_password: string) =>
    call<void>('POST', '/password', { current_password, new_password }),

  usage: (days: number) => call<A.UsageReport>('GET', `/usage?days=${days}`),
  sessions: (params: Query) => call<A.Page<A.SshSessionEntry>>('GET', `/sessions${query(params)}`),
  closeSession: (id: string) => call<void>('POST', `/sessions/${e(id)}/close`),
  audit: (params: Query) => call<A.Page<A.AdminAuditEntry>>('GET', `/audit${query(params)}`),
  deployments: (params: Query) => call<A.Page<A.AdminDeployment>>('GET', `/deployments${query(params)}`),
  deployLog: (id: string) => call<DeployLog>('GET', `/deployments/${e(id)}/log?offset=0`),

  instances: () => call<A.AdminInstance[]>('GET', '/instances'),
  saveInstance: (host: string, port: number, body: A.AdminInstanceRequest) =>
    call<A.AdminInstance>('PUT', at(host, port), body),
  removeInstance: (host: string, port: number) => call<void>('DELETE', at(host, port)),
  forgetHostKey: (host: string, port: number) => call<void>('DELETE', `${at(host, port)}/host-key`),
  /** The only way to accept a changed key. */
  trustChangedKey: (cid: string, prompt_id: string) =>
    call<Connection>('POST', `/connections/${e(cid)}/host-key`, { prompt_id, accept: true }),

  foundMappings: () => call<A.FoundProject[]>('GET', '/mappings/found'),
  mappings: () => call<A.AdminMapping[]>('GET', '/mappings'),
  addMapping: (body: A.AdminMappingRequest) => call<A.AdminMapping>('POST', '/mappings', body),
  saveMapping: (id: number, body: A.AdminMappingRequest) => call<A.AdminMapping>('PUT', `/mappings/${id}`, body),
  deleteMapping: (id: number) => call<void>('DELETE', `/mappings/${id}`),

  settings: () => call<A.RuntimeSettings>('GET', '/settings'),
  saveSettings: (body: A.RuntimeSettings) => call<A.RuntimeSettings>('PUT', '/settings', body),

  users: () => call<A.AdminUser[]>('GET', '/users'),
  createUser: (body: A.AdminUserCreateRequest) => call<A.AdminUser>('POST', '/users', body),
  updateUser: (userId: string, body: A.AdminUserUpdateRequest) =>
    call<A.AdminUser>('PATCH', `/users/${e(userId)}`, body),
  resetUserPassword: (userId: string, body: A.AdminUserPasswordRequest) =>
    call<A.AdminUser>('POST', `/users/${e(userId)}/password`, body),
  deleteUser: (userId: string) => call<void>('DELETE', `/users/${e(userId)}`),

  /** Fetched rather than linked, so an ended login shows the login page instead of saving an error as a file. */
  async export(kind: 'sessions' | 'audit' | 'deployments', params: Query) {
    const response = await send('GET', `/export/${kind}.csv${query(params)}`)
    const url = URL.createObjectURL(await response.blob())
    const link = document.createElement('a')
    link.href = url
    link.download =
      /filename="?([^";]+)/.exec(response.headers.get('Content-Disposition') ?? '')?.[1] ??
      `${kind}-${new Date().toISOString().slice(0, 10)}.csv`
    link.click()
    setTimeout(() => URL.revokeObjectURL(url), 10_000)
  },
}

export const adminKeys = {
  usage: (days: number) => `admin/usage/${days}`,
  sessions: (params: Query) => `admin/sessions${query(params)}`,
  audit: (params: Query) => `admin/audit${query(params)}`,
  deployments: (params: Query) => `admin/deployments${query(params)}`,
  deployLog: (id: string) => `admin/log/${id}`,
  instances: 'admin/instances',
  mappings: 'admin/mappings',
  foundMappings: 'admin/mappings/found',
  settings: 'admin/settings',
}

export async function openAdmin() {
  admin.set({ status: 'loading', error: undefined })
  try {
    admin.set({ status: 'in', session: await adminApi.session(), expired: false })
  } catch (error) {
    const info = (error as ApiError).info
    if ((info?.code as string) === 'admin_login_required') admin.set({ status: 'out' })
    else admin.set({ status: 'failed', error: info })
  }
}

export async function leaveAdmin() {
  await adminApi.logout()
  admin.set({ status: 'out', session: undefined, expired: false })
  forget('admin/')
}
