import { useMemo, useSyncExternalStore } from 'react'
import type { Connection } from './types'

/**
 * The place in the app lives in the URL hash: #/10.0.0.10:22/history?project=abc&view=backups
 * It names the server, not this browser's connection id, so a link also works for a teammate.
 */
export type Tab = 'services' | 'containers' | 'systemctl' | 'files' | 'git' | 'database' | 'terminal' | 'history'
export const TABS: { id: Tab; label: string }[] = [
  { id: 'services', label: 'Services' },
  { id: 'containers', label: 'Containers' },
  { id: 'systemctl', label: 'Systemctl' },
  { id: 'files', label: 'Files' },
  { id: 'git', label: 'Git' },
  { id: 'database', label: 'Database' },
  { id: 'terminal', label: 'Terminal' },
  { id: 'history', label: 'History' },
]

export interface Route {
  /** "host:port", or null on the connect page. */
  server: string | null
  tab: Tab
  project: string | null
  /** Folder of the Files tab, or repository of the Git tab. */
  path: string | null
  /** Open file of the Files tab. */
  file: string | null
  /** History section, or part of a repository. */
  view: string | null
  /** Container, or systemctl service, whose logs are open. */
  logs: string | null
  /** How much of that log is shown, see log-options.ts. */
  log: string | null
}

const HOME: Route = { server: null, tab: 'services', project: null, path: null, file: null, view: null, logs: null, log: null }

const OWN = ['project', 'path', 'file', 'view', 'logs'] as const

export function parseRoute(hash: string): Route {
  const [path = '', query = ''] = hash.replace(/^#\/?/, '').split('?')
  const [server, tab] = path.split('/').map(safeDecode)
  if (!server || server === 'connect') return HOME
  const params = new URLSearchParams(query)
  const rest = new URLSearchParams(query)
  OWN.forEach((name) => rest.delete(name))
  return {
    server,
    tab: TABS.find((item) => item.id === tab)?.id ?? 'services',
    project: params.get('project'),
    path: params.get('path'),
    file: params.get('file'),
    view: params.get('view'),
    logs: params.get('logs'),
    log: (params.get('logs') && rest.toString()) || null,
  }
}

function safeDecode(text: string) {
  try {
    return decodeURIComponent(text)
  } catch {
    return text
  }
}

export function href(route: Partial<Route>): string {
  if (!route.server) return '#/connect'
  const params = new URLSearchParams()
  for (const name of OWN) {
    if (route[name]) params.set(name, route[name])
  }
  const query = [params.toString(), route.logs && route.log].filter(Boolean).join('&')
  const server = encodeURIComponent(route.server).replaceAll('%3A', ':').replaceAll('%40', '@')
  return `#/${server}/${route.tab ?? 'services'}${query ? `?${query}` : ''}`
}

export function navigate(route: Partial<Route>, options: { replace?: boolean } = {}) {
  const target = href(route)
  if (location.hash === target) return
  if (options.replace) {
    history.replaceState(null, '', target)
    window.dispatchEvent(new HashChangeEvent('hashchange'))
  } else {
    location.hash = target
  }
}

function subscribe(listener: () => void) {
  window.addEventListener('hashchange', listener)
  return () => window.removeEventListener('hashchange', listener)
}

export function useRoute(): Route {
  const hash = useSyncExternalStore(
    subscribe,
    () => location.hash,
    () => '',
  )
  return useMemo(() => parseRoute(hash), [hash])
}

/** "host:port", with the user name only when two logins to one server are open. */
export function serverKey(connection: Connection, all: Connection[]): string {
  const address = `${connection.host}:${connection.port}`
  const shared = all.some((other) => other.id !== connection.id && `${other.host}:${other.port}` === address)
  return shared ? `${connection.username}@${address}` : address
}

export function parseServer(server: string): { host: string; port: number; username: string | null } {
  const at = server.lastIndexOf('@')
  const address = server.slice(at + 1)
  const colon = address.lastIndexOf(':')
  const port = Number(address.slice(colon + 1))
  return colon > 0 && port > 0
    ? { host: address.slice(0, colon), port, username: at > 0 ? server.slice(0, at) : null }
    : { host: address, port: 22, username: at > 0 ? server.slice(0, at) : null }
}

export function findConnection(server: string | null, all: Connection[]): Connection | undefined {
  if (!server) return undefined
  const { host, port, username } = parseServer(server)
  const matches = all.filter((item) => item.host === host && item.port === port)
  return matches.find((item) => item.username === username) ?? matches[0]
}
