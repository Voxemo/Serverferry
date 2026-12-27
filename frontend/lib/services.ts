import type { Tone } from '@/components/ui/status'
import { containerTrouble } from './format'
import type { MappingSource, Service, ServiceStatus, ServiceStatusInfo } from './types'

interface StatusText {
  label: string
  tone: Tone
  /** Lower comes first in the table. 9 = healthy. */
  rank: number
  /** One sentence for the side panel: what it means and what to do. */
  help?: string
}

export const STATUS: Record<ServiceStatus, StatusText> = {
  tag_missing: {
    label: 'Tag not in registry',
    tone: 'bad',
    rank: 1,
    help: 'The tag in .env does not exist, so a deploy would fail. Pick another one.',
  },
  not_running: {
    label: 'Not running',
    tone: 'bad',
    rank: 1,
    help: 'It has no running container and nobody stopped it on purpose. Look at its logs, or deploy to start it.',
  },
  login_required: {
    label: 'Registry login needed',
    tone: 'action',
    rank: 2,
    help: 'Root on this server is not logged in to the registry, so images cannot be checked or pulled.',
  },
  saved_not_deployed: {
    label: 'Saved, not deployed',
    tone: 'action',
    rank: 3,
    help: '.env has the new tag, the container still runs the old one. Deploy to switch.',
  },
  restart_needed: {
    label: 'Pulled, not deployed',
    tone: 'action',
    rank: 4,
    help: 'The newer image is on the server, but the container still runs the old one. Deploy to switch.',
  },
  not_pulled: {
    label: 'Not pulled yet',
    tone: 'action',
    rank: 4,
    help: 'The image is not on the server yet. Deploy pulls it.',
  },
  update_available: {
    label: 'Update available',
    tone: 'action',
    rank: 5,
    help: 'The registry has a newer image under the same tag. Pull latest to use it.',
  },
  registry_unreachable: {
    label: 'Registry unreachable',
    tone: 'action',
    rank: 6,
    help: 'The server could not ask the registry, so updates may be missed.',
  },
  unknown: {
    label: 'Not known',
    tone: 'idle',
    rank: 7,
    help: 'The state could not be worked out. Check again, or look at the container logs.',
  },
  stopped: {
    label: 'Stopped',
    tone: 'idle',
    rank: 8,
    help: 'Someone stopped it on purpose. It stays off until it is started or deployed.',
  },
  finished: {
    label: 'Finished, not running',
    tone: 'idle',
    rank: 7,
    help: 'It ended without an error and Docker does not restart it. Normal for a one-time job. If it should run all the time, start it.',
  },
  up_to_date: { label: 'Up to date', tone: 'ok', rank: 9 },
  built_locally: { label: 'Built on this server', tone: 'idle', rank: 9 },
}

/** Where the app learned which repository a tag belongs to. */
export const MAPPING_SOURCE: Record<MappingSource, string> = {
  compose: 'From the compose file',
  project: 'Your own, for this project',
  server: 'Your own, for this server',
  everywhere: 'Your own, for every server',
  file: 'From service_mapping.json',
}

const CHECKING: StatusText = { label: 'Checking', tone: 'idle', rank: 8 }

/** What the containers say wins over "up to date": a crash loop on the right image is still a problem. */
export function statusOf(service: Service, info: ServiceStatusInfo | undefined): StatusText {
  if (!info) {
    if (service.running_tag && service.tag && service.running_tag !== service.tag) return STATUS.saved_not_deployed
    return service.containers.length ? CHECKING : STATUS.not_running
  }
  if (info.status === 'stopped' || info.status === 'finished') return STATUS[info.status]
  // Right after a save the last status is still from before it.
  if (info.status === 'up_to_date' && service.running_tag && service.tag && service.running_tag !== service.tag)
    return STATUS.saved_not_deployed
  const broken = service.containers.find(containerTrouble)
  if (broken && STATUS[info.status].rank > 2) {
    const label =
      broken.health === 'unhealthy' ? 'Unhealthy' : broken.state === 'restarting' ? 'Keeps restarting' : 'Exited'
    return { label, tone: 'bad', rank: 0 }
  }
  return STATUS[info.status]
}

/** Services that share one variable, and so one tag, are one group. The rest are groups of one. */
export function groupServices(services: Service[]): Service[][] {
  const groups = new Map<string, Service[]>()
  for (const service of services) {
    const id = service.shares_tag_with.length && service.env_var ? `var ${service.env_var}` : `service ${service.name}`
    groups.set(id, [...(groups.get(id) ?? []), service])
  }
  return [...groups.values()]
}

/** Attention first. Services tied to one variable stay next to each other. */
export function sortServices(services: Service[], statuses: ServiceStatusInfo[] | undefined): Service[] {
  const rank = new Map(
    services.map((service) => [
      service.name,
      statusOf(
        service,
        statuses?.find((info) => info.service === service.name),
      ).rank,
    ]),
  )
  const best = (group: Service[]) => Math.min(...group.map((service) => rank.get(service.name) ?? 9))
  return groupServices(services)
    .sort((a, b) => best(a) - best(b))
    .flat()
}

/** The tag before and after, as one line of the ledger. `from` is undefined when nothing changes. */
export function tagLine(service: Service, pick: string | undefined): { from?: string | null; to: string | null } {
  const { tag, running_tag: running } = service
  if (pick && pick !== tag) return { from: running && running !== pick ? running : tag, to: pick }
  if (running && tag && running !== tag) return { from: running, to: tag }
  return { to: tag ?? running }
}

/**
 * The one tag of a group. Its services can still run different tags, for example when one could not start: then the
 * line only says what .env has, and `same` is false so that every service shows its own.
 */
export function groupTagLine(group: Service[], pick: string | undefined) {
  const lines = group.map((service) => tagLine(service, pick))
  const first = lines[0]!
  if (lines.every((line) => line.from === first.from && line.to === first.to)) return { line: first, same: true }
  const tag = group[0]!.tag
  return { line: pick && pick !== tag ? { from: tag, to: pick } : { to: tag }, same: false }
}

/** The container to open a shell in or read logs from: a running one if there is one. */
export const mainContainer = (service: Service) =>
  service.containers.find((item) => item.state === 'running') ?? service.containers[0]

export const isUp = (service: Service) =>
  service.containers.some((item) => ['running', 'restarting', 'paused'].includes(item.state))

export const canChangeTag = (service: Service) =>
  Boolean(service.env_var) && (service.tag_source === 'env' || service.tag_source === 'env_image')

/** The one thing a row suggests doing next, if any. */
export function suggestion(service: Service, info: ServiceStatusInfo | undefined, picked: boolean): RowAction | null {
  if (picked) return 'deploy'
  switch (info?.status) {
    case 'update_available':
      return 'pull'
    case 'stopped':
    case 'finished':
      return 'start'
    case 'restart_needed':
    case 'saved_not_deployed':
    case 'not_pulled':
    case 'not_running':
      return 'deploy'
    case 'login_required':
      return 'login'
    case 'built_locally':
      return 'rebuild'
    case undefined:
      return service.running_tag && service.tag && service.running_tag !== service.tag ? 'deploy' : null
    default:
      return null
  }
}

/** What changes a tag or an image is done for the whole group. Starting one that was stopped is not. */
export function groupSuggestion(
  group: Service[],
  infoOf: (service: Service) => ServiceStatusInfo | undefined,
  picked: boolean,
): { service: Service; action: RowAction } | null {
  const found = group.map((service) => ({ service, action: suggestion(service, infoOf(service), picked) }))
  for (const action of ['login', 'deploy', 'pull', 'rebuild'] as const) {
    const match = found.find((item) => item.action === action)
    if (match) return { service: match.service, action }
  }
  return null
}

export type RowAction = 'deploy' | 'pull' | 'rebuild' | 'start' | 'login'

export const ACTION_LABEL: Record<RowAction, string> = {
  deploy: 'Deploy',
  pull: 'Pull latest',
  start: 'Start',
  rebuild: 'Rebuild',
  login: 'Log in to registry',
}
