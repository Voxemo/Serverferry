import type { Tone } from '@/components/ui/status'
import { plural } from './format'
import type { Unit, UnitAction } from './types'

/** Without the ".service" that all of them end in. */
export const unitName = (unit: Pick<Unit, 'name'>) => unit.name.replace(/\.service$/, '')

export const isUnitUp = (unit: Unit) => ['running', 'done', 'starting', 'looping'].includes(unit.state)
export const needsAttention = (unit: Unit) => unit.state === 'failed' || unit.state === 'looping'
/** On its way to another state, so worth reading again soon. */
export const isMoving = (unit: Unit) => unit.state === 'starting' || unit.state === 'stopping'

function span(seconds: number): string {
  if (seconds < 60) return `${Math.floor(seconds)}s`
  if (seconds < 3600) return `${Math.floor(seconds / 60)} min`
  if (seconds < 86400) return `${Math.floor(seconds / 3600)} h`
  return plural(Math.floor(seconds / 86400), 'day')
}

/** Why this is not possible, for a place that already says which service it is about. */
export function whyNot(unit: Unit, action: UnitAction): string | undefined {
  const reason = unit.refused[action]
  return reason?.startsWith(`${unit.name} `) ? `It${reason.slice(unit.name.length)}` : reason
}

/** `passed`: seconds since the list was read. */
export function describeUnit(unit: Unit, passed: number): { tone: Tone; text: string; more?: string } {
  const time = unit.since_seconds === null ? null : span(unit.since_seconds + Math.max(0, passed))
  const before = time && (/^\ds$/.test(time) ? 'just now' : `${time} ago`)
  const problem = unit.problem ? `, ${unit.problem}` : ''
  switch (unit.state) {
    case 'running':
      return {
        tone: 'ok',
        text: time ? `Running for ${time}` : 'Running',
        more: unit.restarts > 0 ? `systemd restarted it ${plural(unit.restarts, 'time')} because it ended` : undefined,
      }
    case 'done':
      return { tone: 'ok', text: before ? `Done ${before}` : 'Done', more: 'It did its work and counts as active' }
    case 'finished':
      return { tone: 'idle', text: before ? `Finished ${before}` : 'Finished', more: 'A job that ran and ended well' }
    case 'waiting':
      return { tone: 'idle', text: waitsFor(unit), more: `${unit.triggered_by.join(', ')} starts it` }
    case 'starting':
      return { tone: 'action', text: 'Starting' }
    case 'stopping':
      return { tone: 'action', text: 'Stopping' }
    case 'looping':
      return {
        tone: 'bad',
        text: `Keeps restarting${problem}`,
        more: `It ends and systemd starts it again, ${plural(unit.restarts, 'time')} so far`,
      }
    case 'failed':
      return { tone: 'bad', text: `Failed${problem}`, more: before ?? undefined }
    case 'stopped':
      return unit.masked
        ? { tone: 'idle', text: 'Blocked', more: 'An administrator masked it, so nothing can start it' }
        : { tone: 'idle', text: before ? `Stopped ${before}` : 'Stopped' }
  }
}

function waitsFor(unit: Unit): string {
  if (unit.triggered_by.some((name) => name.endsWith('.timer'))) return 'Waits for its timer'
  if (unit.triggered_by.some((name) => name.endsWith('.socket'))) return 'Starts when needed'
  return 'Waits for a file'
}

export const UNIT_VERB: Record<UnitAction, string> = {
  start: 'Start',
  stop: 'Stop',
  restart: 'Restart',
  reload: 'Reload settings',
  enable: 'Start on boot',
  disable: 'Do not start on boot',
}
