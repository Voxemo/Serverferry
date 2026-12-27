'use client'

import { useState } from 'react'
import { app, dismissDeployment, loadLog } from '@/lib/app'
import { cx } from '@/lib/cx'
import { duration, isCancelled, isServiceAction, list, plural, VERBS, who } from '@/lib/format'
import { stripAnsi } from '@/lib/ansi'
import type { Connection, Deployment } from '@/lib/types'
import { useLock } from '@/hooks/use-lock'
import { useNow } from '@/hooks/use-now'
import { Button } from '../ui/button'
import { CopyButton } from '../ui/copy-button'
import { LogView } from '../ui/log-view'
import { Mark, Working } from '../ui/status'
import { TagChange } from '../ui/tag-change'
import { CancelDialog } from './cancel-dialog'
import { DeploySteps } from './deploy-steps'
import { RollBackDialog } from './roll-back-dialog'

/** The current or last deployment on this server, by anyone. Stays at the bottom of every tab. */
export function DeployStrip({ connection }: { connection: Connection }) {
  const deployment = app.use((state) => state.deployments[connection.id])
  // Kept here, so the dialog stays when someone else starts the next deploy while it is read.
  const [rollingBack, setRollingBack] = useState<Deployment | null>(null)
  return (
    <>
      {deployment && (
        <Strip
          key={deployment.id}
          connection={connection}
          deployment={deployment}
          onRollBack={() => setRollingBack(deployment)}
        />
      )}
      {rollingBack && (
        <RollBackDialog connection={connection} deployment={rollingBack} onClose={() => setRollingBack(null)} />
      )}
    </>
  )
}

function Strip({
  connection,
  deployment,
  onRollBack,
}: {
  connection: Connection
  deployment: Deployment
  onRollBack: () => void
}) {
  const [open, setOpen] = useState(false)
  const [cancelling, setCancelling] = useState(false)
  const lock = useLock(connection)
  const log = app.use((state) => state.logs[deployment.id])
  const { state } = deployment
  const running = state === 'running'
  const cancelled = isCancelled(deployment)
  const now = useNow(1000, running)
  const end = deployment.finished_at ? Date.parse(deployment.finished_at) : now
  const elapsed = duration(end - Date.parse(deployment.started_at))

  return (
    <section
      aria-label="Deployment"
      className={cx(
        'enter-up z-10 shrink-0 border-t bg-surface',
        state === 'failed' && !cancelled ? 'border-red' : 'border-line-strong',
      )}
    >
      {open && (
        <LogView
          text={log?.text ?? ''}
          label="Deployment output"
          empty={running ? 'Waiting for output' : 'No output was recorded.'}
          className="h-[min(320px,45dvh)] border-b"
        />
      )}
      <div className="flex min-h-12 flex-wrap items-center gap-x-5 gap-y-1.5 px-4 py-2">
        <div className="flex min-w-0 flex-1 basis-72 items-center gap-2.5">
          {running ? (
            <Working className="text-link" />
          ) : (
            <Mark tone={state === 'succeeded' ? 'ok' : cancelled ? 'idle' : state === 'failed' ? 'bad' : 'action'} />
          )}
          <Headline connection={connection} deployment={deployment} />
        </div>

        <DeploySteps deployment={deployment} className="max-md:order-3 max-md:basis-full" />
        <span className="font-mono text-xs text-muted tabular-nums">
          <span className="sr-only">{running ? 'Running for ' : 'Took '}</span>
          {elapsed}
        </span>

        <div className="flex items-center gap-1 max-md:order-4 max-md:ml-auto">
          {open && <CopyButton text={() => stripAnsi(log?.text ?? '')} label="Copy output" />}
          <Button
            size="sm"
            variant="quiet"
            aria-expanded={open}
            onClick={() => {
              if (!open) void loadLog(connection.id, deployment.id)
              setOpen(!open)
            }}
          >
            {open ? 'Hide output' : 'View output'}
          </Button>
          {running && deployment.can_cancel && (
            <Button size="sm" onClick={() => setCancelling(true)}>
              Cancel
              <span className="sr-only"> the {VERBS[deployment.kind].noun}</span>
            </Button>
          )}
          {state === 'failed' && deployment.can_roll_back && (
            <Button size="sm" blocked={lock} onClick={onRollBack}>
              Roll back
            </Button>
          )}
          {!running && (
            <Button size="sm" variant="quiet" onClick={() => dismissDeployment(connection.id)}>
              Dismiss
            </Button>
          )}
        </div>

        {state === 'failed' && deployment.error && (
          <p className="basis-full pl-5 text-ink-2 max-md:order-2">{deployment.error}</p>
        )}
        {state === 'unknown' && (
          <p className="basis-full pl-5 text-ink-2 max-md:order-2">
            Contact with the server was lost. The deploy may still be running there. The result appears here after the
            next connection.
          </p>
        )}
      </div>
      {cancelling && running && (
        <CancelDialog connection={connection} deployment={deployment} onClose={() => setCancelling(false)} />
      )}
    </section>
  )
}

function Headline({ connection, deployment }: { connection: Connection; deployment: Deployment }) {
  const verb = VERBS[deployment.kind]
  const name = who(deployment, connection)
  const change = deployment.changes[0]
  const services = change?.services.length ? change.services : deployment.services
  const single = deployment.kind !== 'deploy_all' && deployment.changes.length <= 1 && services.length === 1

  const subject = single
    ? services[0]
    : isServiceAction(deployment.kind) && deployment.services.length <= 3
      ? list(deployment.services)
      : deployment.kind === 'deploy_all' || deployment.kind === 'compose_down' || !deployment.services.length
        ? deployment.project
        : plural(deployment.services.length, 'service')

  const words =
    deployment.state === 'running'
      ? `${name} ${name === 'You' ? 'are' : 'is'} ${verb.now}`
      : deployment.state === 'succeeded'
        ? `${name} ${verb.done}`
        : deployment.state === 'failed'
          ? `${name === 'You' ? 'Your' : `${name}'s`} ${verb.noun} of`
          : `Unknown result: ${name === 'You' ? 'your' : `${name}'s`} ${verb.noun} of`

  return (
    <p className="flex min-w-0 flex-wrap items-baseline gap-x-2">
      <span>
        {words} <span className="font-semibold">{subject}</span>
        {deployment.state === 'failed' && (isCancelled(deployment) ? ' was cancelled' : ' failed')}
      </span>
      {deployment.changes.length === 1 && change && <TagChange from={change.from_tag} to={change.to_tag} />}
      {deployment.changes.length > 1 && (
        <span className="text-muted">{plural(deployment.changes.length, 'tag change')}</span>
      )}
    </p>
  )
}
