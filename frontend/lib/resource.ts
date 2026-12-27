import { useCallback, useEffect, useSyncExternalStore } from 'react'
import { toErrorInfo } from './api'
import type { ErrorInfo } from './types'

/**
 * A small cache for GET requests. Data stays visible while it is refreshed and when switching tabs;
 * events call `invalidate` and only what is on screen is fetched again.
 */
export interface Resource<T> {
  data?: T
  error?: ErrorInfo
  loading: boolean
  /** When `data` arrived, in ms. */
  at: number
}

interface Slot {
  value: Resource<unknown>
  stale: boolean
  run: number
  fetcher?: (refresh: boolean) => Promise<unknown>
  listeners: Set<() => void>
}

/** Older data is shown at once and refreshed behind it when a screen opens. */
const FRESH_MS = 15_000

const EMPTY: Resource<never> = { loading: true, at: 0 }
const slots = new Map<string, Slot>()

function slot(key: string): Slot {
  let found = slots.get(key)
  if (!found) {
    found = { value: EMPTY, stale: true, run: 0, listeners: new Set() }
    slots.set(key, found)
  }
  return found
}

function publish(target: Slot, value: Resource<unknown>) {
  target.value = value
  target.listeners.forEach((listener) => listener())
}

async function load(key: string, refresh: boolean) {
  const target = slot(key)
  if (!target.fetcher) return
  const run = ++target.run
  target.stale = false
  if (!target.value.loading) publish(target, { ...target.value, loading: true })
  try {
    const data = await target.fetcher(refresh)
    if (run === target.run) publish(target, { data, loading: false, at: Date.now() })
  } catch (error) {
    if (run !== target.run) return
    target.stale = true
    publish(target, { ...target.value, error: toErrorInfo(error), loading: false })
  }
}

export function useResource<T>(key: string | null, fetcher: (refresh: boolean) => Promise<T>) {
  const subscribe = useCallback(
    (listener: () => void) => {
      if (!key) return () => {}
      const target = slot(key)
      target.listeners.add(listener)
      return () => void target.listeners.delete(listener)
    },
    [key],
  )
  const value = useSyncExternalStore(
    subscribe,
    () => (key ? slot(key).value : EMPTY),
    () => EMPTY,
  ) as Resource<T>

  useEffect(() => {
    if (!key) return
    const target = slot(key)
    target.fetcher = fetcher
    if (target.stale || Date.now() - target.value.at > FRESH_MS) void load(key, false)
    // The key identifies the request; a new fetcher closure for the same key fetches the same thing.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key])

  const reload = useCallback(async (refresh = true) => void (key && (await load(key, refresh))), [key])
  return { ...value, reload }
}

/** Refetch everything under a key prefix that is on screen; the rest is refetched when next shown. */
export function invalidate(prefix: string) {
  for (const [key, target] of slots) {
    if (!key.startsWith(prefix)) continue
    target.stale = true
    if (target.listeners.size) void load(key, false)
  }
}

/** Only this key, not the ones that start with it: a folder without the folders in it. */
export function invalidateExactly(key: string) {
  const target = slots.get(key)
  if (!target) return
  target.stale = true
  if (target.listeners.size) void load(key, false)
}

export function peek<T>(key: string): T | undefined {
  return slots.get(key)?.value.data as T | undefined
}

/** Remove cached data, for example when a connection is gone. */
export function forget(prefix: string) {
  for (const [key, target] of slots) {
    if (!key.startsWith(prefix)) continue
    target.run++
    target.stale = true
    publish(target, EMPTY)
  }
}

export const keys = {
  instances: 'instances',
  settings: 'settings',
  projects: (cid: string) => `c/${cid}/projects`,
  composeFiles: (cid: string, path: string) => `c/${cid}/compose-files/${path}`,
  projectNames: (cid: string, folder: string) => `c/${cid}/project-names/${folder}`,
  services: (cid: string, pid: string) => `c/${cid}/services/${pid}`,
  status: (cid: string, pid: string) => `c/${cid}/status/${pid}`,
  tags: (cid: string, pid: string, repo: string) => `c/${cid}/tags/${pid}/${repo}`,
  backups: (cid: string, pid: string) => `c/${cid}/backups/${pid}`,
  containers: (cid: string) => `c/${cid}/containers`,
  units: (cid: string) => `c/${cid}/units`,
  unitFile: (cid: string, name: string) => `c/${cid}/unit-file/${name}`,
  folder: (cid: string, path: string) => `c/${cid}/folder/${path}`,
  file: (cid: string, path: string) => `c/${cid}/file/${path}`,
  fileVersions: (cid: string, path: string) => `c/${cid}/file-versions/${path}`,
  trash: (cid: string) => `c/${cid}/trash`,
  fileOwners: (cid: string) => `c/${cid}/file-owners`,
  gitRepos: (cid: string) => `c/${cid}/git-repos`,
  /** Everything about one repository starts with this. */
  gitRepo: (cid: string, path: string) => `c/${cid}/git/${path}\n`,
  deployments: (cid: string) => `c/${cid}/deployments`,
  audit: (cid: string) => `c/${cid}/audit`,
  terminals: (cid: string) => `c/${cid}/terminals`,
}
