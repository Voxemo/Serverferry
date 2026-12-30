import { useMemo, useSyncExternalStore } from 'react'

/**
 * The place in the admin panel lives in the URL hash: #/access?person=asha&closed=idle
 * so a refresh, the back button and a shared link all keep the section and its filters.
 */
export type Section = 'access' | 'usage' | 'deployments' | 'activity' | 'users' | 'servers' | 'mapping' | 'settings'

export const SECTIONS: { id: Section; label: string; group: 'records' | 'setup' }[] = [
  { id: 'access', label: 'Access', group: 'records' },
  { id: 'usage', label: 'Usage', group: 'records' },
  { id: 'deployments', label: 'Deployments', group: 'records' },
  { id: 'activity', label: 'Activity', group: 'records' },
  { id: 'users', label: 'Users', group: 'setup' },
  { id: 'servers', label: 'Servers', group: 'setup' },
  { id: 'mapping', label: 'Mapping', group: 'setup' },
  { id: 'settings', label: 'Settings', group: 'setup' },
]

export type Params = Record<string, string | undefined>

export interface AdminRoute {
  section: Section
  params: Params
}

function parse(hash: string): AdminRoute {
  const [path = '', search = ''] = hash.replace(/^#\/?/, '').split('?')
  return {
    section: SECTIONS.find((item) => item.id === path)?.id ?? 'access',
    params: Object.fromEntries(new URLSearchParams(search)),
  }
}

export function adminHref(section: Section, params: Params = {}): string {
  const search = new URLSearchParams()
  for (const [name, value] of Object.entries(params)) if (value) search.set(name, value)
  const text = search.toString()
  return `#/${section}${text ? `?${text}` : ''}`
}

/** Filters replace the address, so Back leaves the section instead of undoing one filter at a time. */
export function setParams(section: Section, params: Params) {
  history.replaceState(history.state, '', adminHref(section, params))
  window.dispatchEvent(new HashChangeEvent('hashchange'))
}

function subscribe(listener: () => void) {
  window.addEventListener('hashchange', listener)
  return () => window.removeEventListener('hashchange', listener)
}

export function useAdminRoute(): AdminRoute {
  const hash = useSyncExternalStore(
    subscribe,
    () => location.hash,
    () => '',
  )
  return useMemo(() => parse(hash), [hash])
}

// --- periods ---

export const PERIODS = [
  { id: 'today', label: 'Today', days: 1 },
  { id: '7d', label: 'Last 7 days', days: 7 },
  { id: '30d', label: 'Last 30 days', days: 30 },
  { id: '90d', label: 'Last 90 days', days: 90 },
] as const

const midnight = (offset: number) => {
  const now = new Date()
  return new Date(now.getFullYear(), now.getMonth(), now.getDate() + offset)
}

const localDay = (text: string | undefined, offset: number) => {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(text ?? '')
  return match ? new Date(+match[1]!, +match[2]! - 1, +match[3]! + offset).toISOString() : undefined
}

/** The chosen period as moments, by the reader's own calendar days. `to` is the end of the last day. */
export function periodOf(params: Params): { from?: string; to?: string } {
  const preset = PERIODS.find((item) => item.id === params.period)
  if (preset) return { from: midnight(1 - preset.days).toISOString() }
  if (params.period !== 'custom') return {}
  return { from: localDay(params.from, 0), to: localDay(params.to, 1) }
}
