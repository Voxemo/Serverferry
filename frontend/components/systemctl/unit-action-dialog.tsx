'use client'

import { api } from '@/lib/api'
import { announce } from '@/lib/app'
import { list, plural, serverName } from '@/lib/format'
import type { Connection, Unit, UnitAction, UnitActionResult } from '@/lib/types'
import { UNIT_VERB, unitName } from '@/lib/units'
import { useAction } from '@/hooks/use-action'
import { EnvironmentMark } from '../shell/environment'
import { Button } from '../ui/button'
import { Dialog } from '../ui/dialog'
import { ErrorNote } from '../ui/error-note'
import { Mark } from '../ui/status'

export interface UnitPlan {
  action: UnitAction
  units: Unit[]
  /** Set when it was done and did not work: only show what happened. */
  results?: UnitActionResult[]
}

const short = (name: string) => unitName({ name })

/** Asks before something goes offline, then says what really became of each service. */
export function UnitActionDialog({
  connection,
  plan,
  lock,
  onDone,
  onFailed,
  onLogs,
  onClose,
}: {
  connection: Connection
  plan: UnitPlan
  lock: string | null
  onDone: () => void
  onFailed: (results: UnitActionResult[]) => void
  onLogs: (name: string) => void
  onClose: () => void
}) {
  const request = useAction()
  const { action, units, results } = plan
  const names = units.map(unitName)
  const one = units.length === 1
  const what = one ? names[0]! : plural(units.length, 'service')
  const mark = <EnvironmentMark environment={connection.environment} className="h-6 text-xs" />

  async function run() {
    const wanted = units.map((unit) => unit.name)
    const found = await request.run(action, () => api.unitAction(connection.id, action, wanted))
    if (!found) return
    onDone()
    if (found.every((result) => result.ok)) {
      announce(one ? `${what}: ${found[0]!.message}` : `${UNIT_VERB[action]}: ${what} done.`)
      onClose()
    } else {
      onFailed(found) // Also when this was closed in the meantime.
    }
  }

  if (results) {
    const failed = results.filter((result) => !result.ok).length
    return (
      <Dialog
        wide
        mark={mark}
        title={one ? `${UNIT_VERB[action]} ${what}: it did not work` : `${failed} of ${results.length} did not work`}
        onClose={onClose}
        footer={<Button onClick={onClose}>Close</Button>}
      >
        <ul className="grid grid-cols-[minmax(0,1fr)] gap-3">
          {results.map((result) => (
            <li key={result.name}>
              <div className="flex items-start gap-2">
                <Mark tone={result.ok ? 'ok' : 'bad'} className="mt-1.5" />
                <p className="min-w-0 flex-1 wrap-anywhere">
                  <span className="font-semibold">{short(result.name)}</span>{' '}
                  <span className="text-ink-2">{result.message}</span>
                </p>
                {!result.ok && (
                  <Button size="sm" variant="quiet" className="-my-0.5" onClick={() => onLogs(result.name)}>
                    Logs<span className="sr-only"> of {short(result.name)}</span>
                  </Button>
                )}
              </div>
              {result.log_tail && (
                <pre
                  // The newest lines are at the end.
                  ref={(box) => void box?.scrollTo(0, box.scrollHeight)}
                  tabIndex={0}
                  aria-label={`Last lines of the log of ${short(result.name)}`}
                  className="mt-1.5 max-h-48 overflow-auto rounded border bg-sunken px-3 py-2 font-mono text-xs whitespace-pre-wrap wrap-anywhere"
                >
                  {result.log_tail}
                </pre>
              )}
            </li>
          ))}
        </ul>
      </Dialog>
    )
  }

  const chosen = new Set(units.map((unit) => unit.name))
  const along = [...new Set(units.flatMap((unit) => unit.also_stops))].filter((name) => !chosen.has(name))
  const triggers = [...new Set(units.flatMap((unit) => unit.triggered_by))]
  const back = units.some((unit) => unit.boot === 'on')
  const changed = units.filter((unit) => unit.needs_daemon_reload)
  const docker = units.some((unit) => unit.protected === 'docker')
  const ssh = units.some((unit) => unit.protected === 'ssh')

  return (
    <Dialog
      mark={mark}
      title={`${UNIT_VERB[action]} ${what} on ${serverName(connection)}`}
      onClose={onClose}
      footer={
        <>
          <Button onClick={onClose}>{request.busy ? 'Close' : 'Cancel'}</Button>
          <Button
            variant="primary"
            autoFocus
            busy={Boolean(request.busy)}
            blocked={docker && lock}
            onClick={() => void run()}
          >
            {UNIT_VERB[action]} {what}
          </Button>
        </>
      }
    >
      <div className="grid grid-cols-[minmax(0,1fr)] gap-2 text-ink-2">
        {!one && <p className="font-medium wrap-anywhere text-ink">{list(names)}</p>}
        {action === 'start' && (
          <p>The app then waits a few seconds, to see whether {one ? 'it keeps' : 'they keep'} running.</p>
        )}
        {action === 'stop' && (
          <p>
            {one ? 'It goes' : 'They go'} offline and {one ? 'stays' : 'stay'} off until someone or something
            starts {one ? 'it' : 'them'} again{back && ', or the server itself restarts'}.
          </p>
        )}
        {action === 'restart' && !docker && !ssh && <p>{one ? 'It is' : 'They are'} offline for a moment.</p>}
        {docker && (
          <>
            <p className="font-medium text-ink">All containers on this server stop.</p>
            <p>
              Those with a restart rule come back by themselves, the others stay off. If this app itself runs on this
              server, it goes offline too.
            </p>
          </>
        )}
        {ssh && (
          <p>
            People who are connected stay connected. The app first checks ssh’s settings, and leaves ssh alone if they
            have an error.
          </p>
        )}
        {along.length > 0 && !docker && (
          <p className="wrap-anywhere">
            <span className="font-medium text-ink">
              {action === 'stop' ? 'Also stops: ' : 'Also restarts: '}
              {list(along.map(short))}
            </span>
            , because {along.length === 1 ? 'it needs' : 'they need'} {one ? 'it' : 'them'}.
          </p>
        )}
        {action === 'stop' && triggers.length > 0 && (
          <p className="wrap-anywhere">
            {list(triggers)} can start {one ? 'it' : 'them'} again without anyone asking.
          </p>
        )}
        {action !== 'stop' && changed.length > 0 && (
          <p className="wrap-anywhere text-amber">
            The service file of {list(changed.map(unitName))} was changed, but systemd still uses the old one. For the
            new one, first run <code className="font-mono text-xs">systemctl daemon-reload</code> in the terminal.
          </p>
        )}
        {request.busy && <p aria-live="polite">Waiting for the server. A slow service can take up to a minute, also when you close this.</p>}
        {request.error && <ErrorNote error={request.error} />}
      </div>
    </Dialog>
  )
}
