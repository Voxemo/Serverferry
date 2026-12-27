import { api } from './api'
import { invalidate, keys } from './resource'
import { navigate, type Route } from './route'
import { createStore } from './store'
import { registryOf } from './format'
import type { Container, TerminalRequest } from './types'

/** Connection id -> the terminal tab in front. */
export const activeTerminal = createStore<Record<string, string>>({})

/** What the server does not say about a shell again. Kept for this browser tab, never with a password. */
export interface TerminalNote {
  container?: string
  cwd?: string
  username?: string
  database?: string
  readOnly?: boolean
}
const noteKey = (tid: string) => `terminal.${tid}`

export function terminalNote(tid: string): TerminalNote {
  try {
    return JSON.parse(sessionStorage.getItem(noteKey(tid)) ?? '{}') as TerminalNote
  } catch {
    return {}
  }
}

type OpenOptions = Omit<TerminalRequest, 'cols' | 'rows' | 'root'> & { root?: boolean }

export async function openTerminal(cid: string, options: OpenOptions, container?: string) {
  const terminal = await api.openTerminal(cid, { cols: 120, rows: 32, root: true, ...options })
  const note: TerminalNote = {
    container,
    cwd: options.cwd ?? undefined,
    username: options.psql?.username,
    database: options.psql?.database,
    readOnly: options.psql?.read_only,
  }
  try {
    sessionStorage.setItem(noteKey(terminal.id), JSON.stringify(note))
  } catch {}
  activeTerminal.set({ [cid]: terminal.id })
  invalidate(keys.terminals(cid))
  return terminal
}

export const toTerminals = (route: Route) => navigate({ ...route, tab: 'terminal', path: null, file: null, view: null, logs: null, log: null })

export async function openContainerShell(cid: string, container: Pick<Container, 'id' | 'name'>, route: Route) {
  const terminal = await openTerminal(cid, { kind: 'container', container_id: container.id }, container.name)
  toTerminals(route)
  return terminal
}

/** Root's Docker login is the one deploys use, so the command is prepared in a root terminal. */
export async function openRegistryLogin(cid: string, repo: string | null, cwd: string, route: Route) {
  const registry = repo ? registryOf(repo) : null
  await openTerminal(cid, { root: true, cwd, prefill: registry ? `docker login ${registry}` : 'docker login' })
  toTerminals(route)
}
