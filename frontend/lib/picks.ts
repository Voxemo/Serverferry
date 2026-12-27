import { createStore } from './store'
import type { Connection, Service, TagChange } from './types'

/** Tags picked but not saved, and ticked rows. Kept per server and project, also across tabs and reloads. */
export interface Picks {
  tags: Record<string, string>
  selected: string[]
}

const NONE: Picks = { tags: {}, selected: [] }
const store = createStore<Record<string, Picks>>({})
const storageKey = (key: string) => `picks.${key}`

export const picksKey = (connection: Connection, projectId: string) =>
  `${connection.host}:${connection.port}/${projectId}`

function read(key: string): Picks {
  const known = store.get()[key]
  if (known) return known
  let picks = NONE
  try {
    const saved = sessionStorage.getItem(storageKey(key))
    if (saved) picks = JSON.parse(saved) as Picks
  } catch {}
  store.get()[key] = picks
  return picks
}

function write(key: string, picks: Picks) {
  store.set({ [key]: picks })
  try {
    if (Object.keys(picks.tags).length || picks.selected.length) {
      sessionStorage.setItem(storageKey(key), JSON.stringify(picks))
    } else {
      sessionStorage.removeItem(storageKey(key))
    }
  } catch {}
}

export const usePicks = (key: string) =>
  store.use((state) => state[key] ?? (typeof window === 'undefined' ? NONE : read(key)))

/** A service and everything driven by the same variable. They always change and deploy together. */
export const tied = (service: Service) => [service.name, ...service.shares_tag_with]

export function pickTag(key: string, service: Service, tag: string) {
  if (!service.env_var) return
  if (tag === service.tag) return unpick(key, [service.env_var])
  const picks = read(key)
  write(key, {
    tags: { ...picks.tags, [service.env_var]: tag },
    selected: [...new Set([...picks.selected, ...tied(service)])],
  })
}

/** Drop picks, for example once they are saved. Rows stay ticked only if `keepSelected`. */
export function unpick(key: string, envVars: string[], services: string[] = []) {
  const picks = read(key)
  const tags = { ...picks.tags }
  envVars.forEach((name) => delete tags[name])
  write(key, { tags, selected: picks.selected.filter((name) => !services.includes(name)) })
}

export function select(key: string, names: string[], on: boolean) {
  const picks = read(key)
  const rest = picks.selected.filter((name) => !names.includes(name))
  write(key, { ...picks, selected: on ? [...rest, ...names] : rest })
}

export const clearPicks = (key: string) => write(key, NONE)

export const toChanges = (tags: Record<string, string>): TagChange[] =>
  Object.entries(tags).map(([env_var, tag]) => ({ env_var, tag }))
