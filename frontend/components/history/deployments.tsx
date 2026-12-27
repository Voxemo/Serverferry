'use client'

import { Fragment, useState } from 'react'
import { stripAnsi } from '@/lib/ansi'
import { api } from '@/lib/api'
import { app, loadLog } from '@/lib/app'
import { cx } from '@/lib/cx'
import { duration, fullTime, isCancelled, list, when, who } from '@/lib/format'
import { keys, useResource } from '@/lib/resource'
import { tip } from '@/lib/tip'
import type { Connection, Deployment } from '@/lib/types'
import { useLock } from '@/hooks/use-lock'
import { RollBackDialog } from '../deploy/roll-back-dialog'
import { Button } from '../ui/button'
import { CopyButton } from '../ui/copy-button'
import { ErrorNote } from '../ui/error-note'
import { LogView } from '../ui/log-view'
import { Status, Working, type Tone } from '../ui/status'
import { TagChange } from '../ui/tag-change'

const cols =
  'grid-cols-[116px_minmax(200px,2.4fr)_minmax(120px,1fr)_minmax(80px,0.5fr)_64px_96px_156px] @max-5xl:grid-cols-[108px_minmax(150px,1.8fr)_minmax(80px,1fr)_minmax(60px,0.5fr)_92px_150px] @max-3xl:grid-cols-[minmax(0,1fr)_auto]'

const RESULT: Record<Deployment['state'], [Tone, string]> = {
  running: ['action', 'Running'],
  succeeded: ['ok', 'Succeeded'],
  failed: ['bad', 'Failed'],
  unknown: ['action', 'Unknown'],
}

const CANCELLED: [Tone, string] = ['idle', 'Cancelled']

const WITHOUT_TAGS: Record<Deployment['kind'], string> = {
  deploy: 'Same tags, newest images',
  deploy_all: 'Same tags, newest images',
  rollback: 'Same tags',
  compose_down: 'Took everything down',
  stop: 'Stopped',
  start: 'Started',
  restart: 'Restarted',
}

export function Deployments({ connection }: { connection: Connection }) {
  const cid = connection.id
  const history = useResource(keys.deployments(cid), () => api.deployments(cid))
  const live = app.use((state) => state.deployments[cid])
  const [open, setOpen] = useState<string | null>(null)
  const [rollingBack, setRollingBack] = useState<Deployment | null>(null)
  const lock = useLock(connection)

  // The running one is newer over the socket than in the list.
  const listed = history.data ?? []
  const items = live
    ? listed.some((item) => item.id === live.id)
      ? listed.map((item) => (item.id === live.id && live.state === 'running' ? live : item))
      : live.state === 'running'
        ? [live, ...listed]
        : listed
    : listed

  if (!history.data) {
    return history.error ? (
      <ErrorNote error={history.error} onRetry={() => void history.reload()} className="m-4" />
    ) : (
      <p className="flex items-center gap-2 p-4 text-muted">
        <Working /> Reading the history
      </p>
    )
  }
  if (!items.length) {
    return (
      <p className="p-4 text-muted">
        Nothing has been deployed to this server from here yet. Every deploy, by anyone, will be listed on this page.
      </p>
    )
  }

  return (
    <div role="table" aria-label="Deployments">
      <div
        role="row"
        className={cx(
          'grid h-8 items-center gap-x-4 border-b border-b-ink px-4 text-xs text-muted @max-3xl:sr-only',
          cols,
        )}
      >
        <span role="columnheader">When</span>
        <span role="columnheader">What</span>
        <span role="columnheader">Services</span>
        <span role="columnheader">Who</span>
        <span role="columnheader" className="text-right @max-5xl:hidden">
          Took
        </span>
        <span role="columnheader">Result</span>
        <span role="columnheader" className="sr-only">
          Actions
        </span>
      </div>
      {items.map((item) => (
        <Fragment key={item.id}>
          <DeploymentRow
            connection={connection}
            deployment={item}
            open={open === item.id}
            lock={lock}
            onToggle={() => {
              if (open !== item.id) void loadLog(cid, item.id)
              setOpen(open === item.id ? null : item.id)
            }}
            onRollBack={() => setRollingBack(item)}
          />
          {open === item.id && <Output deployment={item} />}
        </Fragment>
      ))}
      {rollingBack && (
        <RollBackDialog connection={connection} deployment={rollingBack} onClose={() => setRollingBack(null)} />
      )}
    </div>
  )
}

function DeploymentRow({
  connection,
  deployment,
  open,
  lock,
  onToggle,
  onRollBack,
}: {
  connection: Connection
  deployment: Deployment
  open: boolean
  lock: string | null
  onToggle: () => void
  onRollBack: () => void
}) {
  const [tone, result] = isCancelled(deployment) ? CANCELLED : RESULT[deployment.state]
  const took = deployment.finished_at
    ? duration(Date.parse(deployment.finished_at) - Date.parse(deployment.started_at))
    : ''
  const services =
    deployment.kind === 'deploy_all' || deployment.kind === 'compose_down'
      ? `All of ${deployment.project}`
      : list(deployment.services)

  return (
    <div
      role="row"
      className={cx(
        'grid min-h-9 items-start gap-x-4 border-b px-4 py-1 *:min-h-7 *:py-1 hover:bg-hover @max-3xl:*:min-h-0 @max-3xl:*:py-0.5 @max-3xl:py-2',
        cols,
        open && 'bg-hover',
      )}
    >
      <time
        role="cell"
        dateTime={deployment.started_at}
        {...tip(fullTime(deployment.started_at))}
        className="text-muted tabular-nums @max-3xl:order-1"
      >
        {when(deployment.started_at)}
      </time>
      <div role="cell" className="grid min-w-0 gap-0.5 @max-3xl:order-3 @max-3xl:col-span-2">
        {deployment.changes.map((change) => (
          <TagChange key={change.env_var} from={change.from_tag} to={change.to_tag} wrap />
        ))}
        {!deployment.changes.length && <span>{WITHOUT_TAGS[deployment.kind]}</span>}
        {deployment.kind === 'rollback' && <span className="text-xs text-muted">Rollback</span>}
        {deployment.recreate && <span className="text-xs text-muted">Recreated everything</span>}
        {deployment.error && <span className="text-xs text-ink-2">{deployment.error}</span>}
      </div>
      <div role="cell" className="min-w-0 truncate @max-3xl:order-4 @max-3xl:col-span-2" {...tip(services)}>
        {services}
      </div>
      <div role="cell" className="min-w-0 truncate @max-3xl:order-5" {...tip(`Logged in as ${deployment.ssh_user}`)}>
        {who(deployment, connection)}
      </div>
      <div role="cell" className="text-right font-mono text-xs leading-5 text-muted tabular-nums @max-5xl:hidden">
        {took}
      </div>
      <div role="cell" className="@max-3xl:order-2 @max-3xl:justify-self-end">
        <Status tone={tone}>{result}</Status>
      </div>
      <div role="cell" className="flex justify-end gap-1 py-0! @max-3xl:order-6 @max-3xl:-mr-2.5">
        {deployment.can_roll_back && deployment.state !== 'running' && (
          <Button size="sm" variant="quiet" blocked={lock} onClick={onRollBack}>
            Roll back
            <span className="sr-only"> the deploy of {when(deployment.started_at)}</span>
          </Button>
        )}
        <Button size="sm" variant="quiet" aria-expanded={open} onClick={onToggle}>
          Output
          <span className="sr-only"> of the deploy of {when(deployment.started_at)}</span>
        </Button>
      </div>
    </div>
  )
}

function Output({ deployment }: { deployment: Deployment }) {
  const log = app.use((state) => state.logs[deployment.id])
  return (
    <div role="row" className="border-b">
      <div role="cell" className="relative">
        <LogView
          text={log?.text ?? ''}
          label="Deployment output"
          empty={log ? 'No output was recorded.' : 'Reading the output'}
          className="h-72"
        />
        {log?.text && (
          <div className="absolute top-2 right-5 rounded bg-surface">
            <CopyButton text={() => stripAnsi(log.text)} />
          </div>
        )}
      </div>
    </div>
  )
}
