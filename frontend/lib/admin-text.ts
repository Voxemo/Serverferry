import type { Tone } from '@/components/ui/status'
import type { AdminInstance, CloseReason, SshSessionEntry } from './admin-types'
import type { AuditEntry } from './types'

/** Why a login did not work, short enough for a table. */
const LOGIN_PROBLEM: Record<string, string> = {
  auth_failed: 'wrong password, code or key',
  challenge_timeout: 'the code was not entered in time',
  host_unreachable: 'the server did not answer',
  host_not_allowed: 'server not allowed',
  instance_disabled: 'server is disabled',
  host_key_rejected: 'the server’s key was not accepted',
  login_paused: 'too many failed logins',
  sudo_wrong_password: 'sudo did not accept the password or code',
  sudo_not_permitted: 'user may not run sudo su',
  sudo_unsupported: 'sudo su did not work',
  not_connected: 'connection lost',
  command_timeout: 'the server did not answer in time',
  database_unavailable: 'the app could not reach its database',
}

export const CLOSED: Record<CloseReason, string> = {
  user: 'Disconnected by user',
  idle: 'Closed after being idle',
  tab_closed: 'Closed: last tab closed',
  connection_lost: 'Connection lost',
  admin: 'Closed by admin',
  login_failed: 'Login failed',
  login_cancelled: 'Login cancelled',
  app_stopped: 'App was stopped or restarted',
}

/** How a connection ended. Only endings that point at a problem carry a mark. */
export function ending(entry: SshSessionEntry): { text: string; tone?: Tone } {
  switch (entry.close_reason) {
    case null:
      return entry.connected_at ? { text: 'Open', tone: 'ok' } : { text: 'Logging in', tone: 'idle' }
    case 'idle': {
      if (!entry.closed_at || !entry.last_activity_at) return { text: CLOSED.idle }
      const minutes = Math.round((Date.parse(entry.closed_at) - Date.parse(entry.last_activity_at)) / 60_000)
      return { text: minutes > 0 ? `Closed after ${minutes} min idle` : CLOSED.idle }
    }
    case 'connection_lost':
      return { text: CLOSED.connection_lost, tone: 'action' }
    case 'login_failed': {
      const why = LOGIN_PROBLEM[entry.error_code ?? '']
      return { text: why ? `Login failed: ${why}` : 'Login failed', tone: 'bad' }
    }
    default:
      return { text: CLOSED[entry.close_reason] }
  }
}

const ACTIONS: Record<string, string> = {
  connect: 'Connected',
  disconnect: 'Disconnected',
  'host_key.accepted': 'Trusted a new server key',
  'host_key.changed': 'Trusted a changed server key',
  'terminal.opened': 'Opened a terminal',
  'terminal.container': 'Opened a container shell',
  'terminal.psql': 'Opened psql',
  'crane.install': 'Installed crane',
  'env.save': 'Saved tags',
  'env.restore': 'Restored a .env backup',
  'deploy.started': 'Started a deploy',
  'deploy.finished': 'Deploy finished',
  'deploy_all.started': 'Started Deploy all',
  'deploy_all.finished': 'Deploy all finished',
  'rollback.started': 'Started a rollback',
  'rollback.finished': 'Rollback finished',
  'stop.started': 'Stopping services',
  'stop.finished': 'Services stopped',
  'start.started': 'Starting services',
  'start.finished': 'Services started',
  'restart.started': 'Restarting services',
  'restart.finished': 'Services restarted',
  'compose_down.started': 'Started taking a project down',
  'compose_down.finished': 'Project taken down',
  'container.start': 'Started a container',
  'container.stop': 'Stopped a container',
  'container.restart': 'Restarted a container',
  'unit.start': 'Started with systemctl',
  'unit.stop': 'Stopped with systemctl',
  'unit.restart': 'Restarted with systemctl',
  'unit.reload': 'Reloaded with systemctl',
  'unit.enable': 'Turned start on boot on',
  'unit.disable': 'Turned start on boot off',
  'file.save': 'Saved a file',
  'file.create': 'Created a file',
  'file.folder': 'Created a folder',
  'file.rename': 'Renamed a file or folder',
  'file.move': 'Moved a file or folder',
  'file.copy': 'Copied a file or folder',
  'file.delete': 'Moved to the trash',
  'file.restore': 'Restored from the trash',
  'file.purge': 'Deleted for good',
  'file.permissions': 'Changed permissions',
  'file.upload': 'Uploaded a file',
  'file.download': 'Downloaded',
  'git.fetch': 'Fetched with git',
  'git.pull': 'Pulled with git',
  'git.switch': 'Switched the git version',
  'git.go_back': 'Went back with git',
  'git.commit': 'Made a commit',
  'git.push': 'Pushed with git',
  'mapping.set': 'Set an own mapping',
  'mapping.deleted': 'Went back to the compose file’s mapping',
  'admin.login': 'Admin login',
  'admin.logout': 'Admin logged out',
  'admin.password.changed': 'Changed the admin password',
  'admin.reset': 'Reset the admin password on the server',
  'admin.session.closed': 'Closed someone’s connection',
  'admin.exported': 'Exported records',
  'admin.instance.added': 'Added a server',
  'admin.instance.saved': 'Changed a server',
  'admin.instance.deleted': 'Removed a server',
  'admin.host_key.deleted': 'Forgot a server key',
  'admin.mapping.added': 'Added a mapping',
  'admin.mapping.saved': 'Changed a mapping',
  'admin.mapping.deleted': 'Deleted a mapping',
  'admin.settings.saved': 'Changed the settings',
  'user.login': 'User login',
  'user.logout': 'User logged out',
  'user.password.changed': 'Changed own password',
  'admin.user.created': 'Created a user',
  'admin.user.updated': 'Updated a user',
  'admin.user.password_reset': 'Reset a user’s password',
  'admin.user.deleted': 'Deleted a user',
  'db.connect': 'Connected to a database',
  'db.disconnect': 'Disconnected from a database',
  'db.mode': 'Switched database mode',
  'db.commit': 'Committed database edits',
  'db.query': 'Ran a write query',
  'db.export': 'Exported database data',
  'db.dump': 'Downloaded a database dump',
  'db.import': 'Imported rows into a database',
  'db.cancel': 'Cancelled a database query',
  'db.terminate': 'Terminated a database session',
  'db.redis.set': 'Saved a Redis key',
  'db.redis.ttl': 'Updated a Redis key TTL',
  'db.redis.delete': 'Deleted a Redis key',
  'db.redis.command': 'Ran a Redis command',
  'db.mongo.insert': 'Inserted a MongoDB document',
  'db.mongo.update': 'Updated a MongoDB document',
  'db.mongo.delete': 'Deleted a MongoDB document',
  'db.switch': 'Switched database',
  'db.ddl': 'Ran a schema or table action',
  'db.search': 'Searched data across tables',
}

/** The endings that did not work read wrong as "finished" or "connected". */
const FAILED: Record<string, string> = {
  connect: 'Tried to connect',
  'deploy.finished': 'Deploy ended',
  'deploy_all.finished': 'Deploy all ended',
  'rollback.finished': 'Rollback ended',
  'stop.finished': 'Stopping services ended',
  'start.finished': 'Starting services ended',
  'restart.finished': 'Restarting services ended',
  'compose_down.finished': 'Taking a project down ended',
  'deploy.cancelled': 'Tried to cancel a deploy',
  'deploy_all.cancelled': 'Tried to cancel Deploy all',
  'rollback.cancelled': 'Tried to cancel a rollback',
  'stop.cancelled': 'Tried to cancel stopping services',
  'start.cancelled': 'Tried to cancel starting services',
  'restart.cancelled': 'Tried to cancel restarting services',
  'compose_down.cancelled': 'Tried to cancel taking a project down',
  'crane.install': 'Tried to install crane',
  'env.save': 'Tried to save tags',
  'env.restore': 'Tried to restore a .env backup',
  'container.start': 'Tried to start a container',
  'container.stop': 'Tried to stop a container',
  'container.restart': 'Tried to restart a container',
  'unit.start': 'Tried to start',
  'unit.stop': 'Tried to stop',
  'unit.restart': 'Tried to restart',
  'unit.reload': 'Tried to reload',
  'unit.enable': 'Start on boot not turned on',
  'unit.disable': 'Start on boot not turned off',
  'file.save': 'Tried to save a file',
  'file.create': 'Tried to create a file',
  'file.folder': 'Tried to create a folder',
  'file.rename': 'Tried to rename',
  'file.move': 'Tried to move',
  'file.copy': 'Tried to copy',
  'file.delete': 'Tried to delete',
  'file.restore': 'Tried to restore',
  'file.purge': 'Tried to delete for good',
  'file.permissions': 'Tried to change permissions',
  'file.upload': 'Tried to upload a file',
  'git.fetch': 'Tried to fetch with git',
  'git.pull': 'Tried to pull with git',
  'git.switch': 'Tried to switch with git',
  'git.go_back': 'Tried to go back with git',
  'git.commit': 'Tried to make a commit',
  'git.push': 'Tried to push with git',
  'host_key.accepted': 'Did not trust a new server key',
  'host_key.changed': 'Did not trust a changed server key',
}

export function actionText(entry: Pick<AuditEntry, 'action' | 'result' | 'detail'>): string {
  const { action, result, detail } = entry
  if (action === 'terminal.opened' && detail?.root) return 'Opened a terminal as root'
  const known = (result !== 'ok' && FAILED[action]) || ACTIONS[action]
  if (known) return known
  const text = action.replace(/[._]+/g, ' ')
  return text.charAt(0).toUpperCase() + text.slice(1)
}

/** For the filter. The API also finds everything below a name: "deploy" finds "deploy.started". */
export const ACTION_GROUPS: { label: string; actions: [string, string][] }[] = [
  {
    label: 'Connections',
    actions: [
      ['connect', 'Connecting'],
      ['disconnect', 'Disconnecting'],
      ['host_key', 'Trusting a server key'],
      ['terminal.opened', 'Server terminals'],
      ['terminal.container', 'Container shells'],
      ['terminal.psql', 'psql sessions'],
    ],
  },
  {
    label: 'Services',
    actions: [
      ['env.save', 'Saving tags'],
      ['deploy', 'Deploy'],
      ['deploy_all', 'Deploy all'],
      ['rollback', 'Rollback'],
      ['stop', 'Stopping services'],
      ['start', 'Starting services'],
      ['restart', 'Restarting services'],
      ['compose_down', 'Taking a project down'],
      ['container', 'Single containers'],
      ['unit', 'Systemctl services'],
      ['env.restore', 'Restoring a .env backup'],
      ['mapping', 'Assigning a repository'],
      ['crane', 'Installing crane'],
    ],
  },
  {
    label: 'Files and git',
    actions: [
      ['file', 'Anything with files'],
      ['file.save', 'Saving files'],
      ['file.delete', 'Deleting files'],
      ['file.upload', 'Uploads'],
      ['file.download', 'Downloads'],
      ['git', 'Anything with git'],
      ['git.pull', 'Pulls'],
      ['git.commit', 'Commits'],
      ['git.push', 'Pushes'],
    ],
  },
  {
    label: 'Admin panel',
    actions: [
      ['admin', 'Anything in the admin panel'],
      ['admin.login', 'Admin logins'],
      ['admin.session', 'Closing connections'],
      ['admin.instance', 'Servers'],
      ['admin.host_key', 'Forgetting server keys'],
      ['admin.mapping', 'Mappings'],
      ['admin.settings', 'Settings'],
      ['admin.password', 'Password changes'],
      ['admin.exported', 'Exports'],
    ],
  },
]

const FIELDS: Record<string, string> = {
  to: 'To',
  size: 'Bytes',
  mode: 'Permissions',
  before: 'Commit before',
  after: 'Commit after',
  ignored_check: 'Saved although the check failed',
  reason: 'Reason',
  services: 'Services',
  backup: 'Backup',
  source: 'Installed from',
  fingerprint: 'Fingerprint',
  root: 'As root',
  user: 'Database user',
  read_only: 'Read only',
  previous: 'Key before',
  admin: 'Approved by',
  database: 'Database',
  repo: 'Repository',
  nickname: 'Whose',
  ssh_user: 'SSH user',
  label: 'Label',
  environment: 'Environment',
  location: 'Location',
  notes: 'Notes',
  default_username: 'SSH user to suggest',
  project_dir: 'Project folder',
  env_path: '.env location',
  compose_file: 'Compose file',
  project_name: 'Project name',
  default_project_name: 'Default project name',
  enabled: 'Enabled',
  idle_timeout_minutes: 'Close after inactivity (min)',
  session_grace_minutes: 'Close after the last tab (min)',
  login_failure_limit: 'Failed logins allowed',
  login_failure_window_minutes: 'Failed logins counted for (min)',
  only_registered_instances: 'Only registered servers',
  require_name: 'Name required',
  retention_days: 'History kept (days)',
}
// Ids that mean nothing to a reader.
const HIDDEN = new Set(['deployment', 'session', 'changes'])

const fieldName = (name: string) => FIELDS[name] ?? name.charAt(0).toUpperCase() + name.slice(1).replace(/_/g, ' ')

function valueText(name: string, value: unknown): string | null {
  if (value === null || value === undefined || value === '') return null
  if (Array.isArray(value)) return value.length ? value.map(String).join(', ') : null
  if (typeof value === 'boolean') return value ? 'Yes' : 'No'
  if (typeof value === 'object') {
    const parts = Object.entries(value).map(([key, item]) => `${key}: ${valueText(key, item) ?? 'empty'}`)
    return parts.length ? parts.join(', ') : null
  }
  if (name === 'reason') {
    const text = LOGIN_PROBLEM[String(value)] ?? CLOSED[value as CloseReason]
    if (text) return text.charAt(0).toUpperCase() + text.slice(1)
  }
  return String(value)
}

export interface DetailLine {
  name: string
  /** Set when this was a change. */
  from?: string | null
  to: string
}

/** The recorded detail of an event as readable lines. */
export function detailsOf(detail: Record<string, unknown> | null | undefined): DetailLine[] {
  const lines: DetailLine[] = []
  for (const [name, value] of Object.entries((detail?.changes as object | undefined) ?? {})) {
    if (typeof value === 'string') {
      const [from, to] = value.split(' -> ')
      lines.push({ name, from: from === 'None' ? null : from, to: to ?? value })
    } else if (value && typeof value === 'object') {
      const change = value as { old?: unknown; new?: unknown }
      lines.push({
        name: fieldName(name),
        from: valueText(name, change.old),
        to: valueText(name, change.new) ?? 'Empty',
      })
    }
  }
  for (const [name, value] of Object.entries(detail ?? {})) {
    const to = HIDDEN.has(name) ? null : valueText(name, value)
    if (to) lines.push({ name: fieldName(name), to })
  }
  return lines
}

/** "Chrome on Windows". The full text stays available as a tooltip. */
export function browserName(agent: string | null): string {
  if (!agent) return 'Unknown browser'
  const browser =
    /Edg\//.test(agent) ? 'Edge' : /OPR\//.test(agent) ? 'Opera' : /Firefox\//.test(agent) ? 'Firefox'
    : /Chrome\//.test(agent) ? 'Chrome' : /Safari\//.test(agent) ? 'Safari' : null
  const system =
    /iPhone|iPad/.test(agent) ? 'iOS' : /Android/.test(agent) ? 'Android' : /Windows/.test(agent) ? 'Windows'
    : /Mac OS X/.test(agent) ? 'macOS' : /Linux/.test(agent) ? 'Linux' : null
  if (!browser) return agent.slice(0, 40)
  return system ? `${browser} on ${system}` : browser
}

/** "ip:port" as history and mappings know a server; null until its address was resolved once. */
export function hostKeyOf(server: Pick<AdminInstance, 'host' | 'port' | 'ip'>): string | null {
  const ip = server.ip ?? (/^[\d.]+$|:/.test(server.host) ? server.host : null)
  return ip && `${ip}:${server.port}`
}

export const address = (server: Pick<AdminInstance, 'host' | 'port'>) =>
  server.port === 22 ? server.host : `${server.host}:${server.port}`

export const ENVIRONMENTS = { production: 'Production', staging: 'Staging', other: 'Other' } as const

/** The absolute path a relative or absolute .env setting ends up at. Null when it cannot be known. */
export function resolvePath(folder: string, file: string): string | null {
  const path = !file ? (folder ? `${folder}/.env` : null) : file.startsWith('/') ? file : folder && `${folder}/${file}`
  if (!path || !path.startsWith('/')) return null
  const parts: string[] = []
  for (const part of path.split('/')) {
    if (part === '..') parts.pop()
    else if (part && part !== '.') parts.push(part)
  }
  return `/${parts.join('/')}`
}
