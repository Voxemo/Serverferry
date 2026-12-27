import { remembered } from './store'

/** What part of a container's log is shown. Lives in the URL, so a link shows the same thing. */
export interface LogOptions {
  mode: 'tail' | 'head'
  lines: number
  follow: boolean
  timestamps: boolean
  /** Docker duration such as "15m", or "" for no limit. */
  since: string
  /** Filters the whole log on the server. */
  search: string
}

export const LINE_CHOICES = [100, 200, 500, 1000, 5000]
/** More than this is slow to read in a browser. Export has no such limit. */
export const MAX_LINES = 10_000

export const SINCE_CHOICES = [
  ['', 'Any time'],
  ['15m', 'Last 15 minutes'],
  ['1h', 'Last hour'],
  ['6h', 'Last 6 hours'],
  ['24h', 'Last 24 hours'],
] as const

const DEFAULTS: LogOptions = { mode: 'tail', lines: 200, follow: true, timestamps: false, since: '', search: '' }
const MEMORY = 'log-options'

export function parseLogOptions(query: string | null): LogOptions {
  const params = new URLSearchParams(query ?? remembered.get(MEMORY) ?? '')
  const lines = Number(params.get('lines'))
  const since = params.get('since') ?? ''
  const mode = params.get('mode') === 'head' ? 'head' : 'tail'
  return {
    mode,
    lines: Number.isInteger(lines) && lines > 0 ? Math.min(lines, MAX_LINES) : DEFAULTS.lines,
    follow: mode === 'tail' && params.get('follow') !== 'false',
    timestamps: params.get('timestamps') === 'true',
    since: SINCE_CHOICES.some(([value]) => value === since) ? since : '',
    search: params.get('search') ?? '',
  }
}

export function logQuery(options: LogOptions): URLSearchParams {
  const params = new URLSearchParams({
    mode: options.mode,
    lines: String(options.lines),
    follow: String(options.mode === 'tail' && options.follow),
    timestamps: String(options.timestamps),
  })
  if (options.since) params.set('since', options.since)
  if (options.search) params.set('search', options.search)
  return params
}

/** How someone likes to read logs is kept. What they searched for in one log is not. */
export function rememberLogOptions(options: LogOptions) {
  remembered.set(MEMORY, logQuery({ ...options, since: '', search: '' }).toString())
}
