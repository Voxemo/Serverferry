import type { Connection, Container, Deployment, ErrorInfo, KnownInstance } from './types'

export const capital = (text: string) => text.charAt(0).toUpperCase() + text.slice(1)

export const plural = (count: number, one: string, many = `${one}s`) => `${count} ${count === 1 ? one : many}`

export function list(items: string[]): string {
  if (items.length < 2) return items[0] ?? ''
  return `${items.slice(0, -1).join(', ')} and ${items[items.length - 1]}`
}

/** Its name, or its address. The port tells apart servers behind one address. */
export const serverName = (item: Pick<Connection | KnownInstance, 'label' | 'host'> & { port?: number }) =>
  item.label || (item.port && item.port !== 22 ? `${item.host}:${item.port}` : item.host)

export function duration(ms: number): string {
  const seconds = Math.max(0, Math.round(ms / 1000))
  if (seconds < 60) return `${seconds}s`
  const minutes = Math.floor(seconds / 60)
  if (minutes < 60) return `${minutes}m ${String(seconds % 60).padStart(2, '0')}s`
  return `${Math.floor(minutes / 60)}h ${String(minutes % 60).padStart(2, '0')}m`
}

export function ago(from: number, now: number): string {
  const seconds = Math.round((now - from) / 1000)
  if (seconds < 10) return 'just now'
  if (seconds < 60) return `${seconds}s ago`
  if (seconds < 3600) return `${Math.floor(seconds / 60)} min ago`
  if (seconds < 86400) return `${Math.floor(seconds / 3600)} h ago`
  return plural(Math.floor(seconds / 86400), 'day') + ' ago'
}

const time = new Intl.DateTimeFormat(undefined, { hour: '2-digit', minute: '2-digit', hour12: false })
const day = new Intl.DateTimeFormat(undefined, { day: 'numeric', month: 'short' })
const dayWithYear = new Intl.DateTimeFormat(undefined, { day: 'numeric', month: 'short', year: 'numeric' })
const full = new Intl.DateTimeFormat(undefined, { dateStyle: 'full', timeStyle: 'medium' })

/** "Today 14:05", "Yesterday 09:12", "3 Dec 18:40" */
export function when(iso: string, now = Date.now()): string {
  const date = new Date(iso)
  const today = new Date(now)
  const midnight = new Date(today.getFullYear(), today.getMonth(), today.getDate()).getTime()
  const clock = time.format(date)
  if (date.getTime() >= midnight) return `Today ${clock}`
  if (date.getTime() >= midnight - 86_400_000) return `Yesterday ${clock}`
  return `${(date.getFullYear() === today.getFullYear() ? day : dayWithYear).format(date)} ${clock}`
}

export const fullTime = (iso: string) => full.format(new Date(iso))

/** Split "registry/team/app:v1" into repo and tag. Digest references have no tag. */
export function splitImage(image: string): { repo: string; tag: string | null } {
  // Docker names a container's image by its id once a newer image has taken over the tag.
  const id = /^(?:sha256:)?([0-9a-f]{12})(?:[0-9a-f]{52})?$/.exec(image)?.[1]
  if (id) return { repo: `untagged ${id}`, tag: null }
  const at = image.indexOf('@')
  const name = at > 0 ? image.slice(0, at) : image
  const colon = name.lastIndexOf(':')
  return colon > name.lastIndexOf('/')
    ? { repo: name.slice(0, colon), tag: name.slice(colon + 1) }
    : { repo: name, tag: null }
}

/** The repository without its registry, which is the same for most rows. */
export const shortRepo = (repo: string) => repo.slice((registryOf(repo)?.length ?? -1) + 1)

/** "20261223_104500", for file names. */
export function stamp(date = new Date()): string {
  const two = (value: number) => String(value).padStart(2, '0')
  const day = `${date.getFullYear()}${two(date.getMonth() + 1)}${two(date.getDate())}`
  return `${day}_${two(date.getHours())}${two(date.getMinutes())}${two(date.getSeconds())}`
}

/** The registry `docker login` needs, or null for Docker Hub. */
export function registryOf(repo: string): string | null {
  const first = repo.split('/')[0] ?? ''
  return repo.includes('/') && (first.includes('.') || first.includes(':') || first === 'localhost') ? first : null
}

/** The same verb in the strip, the rail and the reason a button is blocked. */
export const VERBS: Record<Deployment['kind'], { now: string; done: string; noun: string }> = {
  deploy: { now: 'deploying', done: 'deployed', noun: 'deploy' },
  deploy_all: { now: 'deploying', done: 'deployed', noun: 'deploy' },
  rollback: { now: 'rolling back', done: 'rolled back', noun: 'rollback' },
  stop: { now: 'stopping', done: 'stopped', noun: 'stop' },
  start: { now: 'starting', done: 'started', noun: 'start' },
  restart: { now: 'restarting', done: 'restarted', noun: 'restart' },
  compose_down: { now: 'taking down', done: 'took down', noun: 'take down' },
}

export const isServiceAction = (kind: Deployment['kind']) => kind === 'stop' || kind === 'start' || kind === 'restart'

export const isRunning = (deployment: Deployment | undefined) => deployment?.state === 'running'

/** A cancelled deploy ends as failed; only its error, "Cancelled by Asha.", tells them apart. */
export const isCancelled = (deployment: Pick<Deployment, 'state' | 'error'>) =>
  deployment.state === 'failed' && /^cancelled by /i.test(deployment.error ?? '')

export function who(deployment: Deployment, connection: Connection): string {
  const mine = deployment.ssh_user === connection.username && deployment.nickname === connection.nickname
  return mine ? 'You' : deployment.nickname || deployment.ssh_user
}

export const containerTrouble = (item: Pick<Container, 'state' | 'health'>) =>
  item.health === 'unhealthy' || ['exited', 'dead', 'restarting'].includes(item.state)

export const errorText = (error: ErrorInfo) => [error.message, error.hint].filter(Boolean).join(' ')
