'use client'

import { useState } from 'react'
import { api } from '@/lib/api'
import { announce } from '@/lib/app'
import { plural, serverName } from '@/lib/format'
import { picksKey, toChanges, unpick, type Picks } from '@/lib/picks'
import { invalidate, keys } from '@/lib/resource'
import type { Connection, Project, Service, ServiceAction } from '@/lib/types'
import { useEnvPreview, useEnvWrite } from '@/hooks/use-env-write'
import { Button } from '../ui/button'
import { Dialog } from '../ui/dialog'
import { ErrorNote, Notice } from '../ui/error-note'
import { EnvDiff, SharedLines } from './env-diff'
import { VERB } from './service-action-dialog'

/** Collects picked tags and ticked rows, and what can be done with them. */
export function PendingBar({
  connection,
  project,
  services,
  picks,
  up,
  lock,
  onAction,
  onDeploy,
  onDiscard,
}: {
  connection: Connection
  project: Project
  services: Service[]
  picks: Picks
  /** How many of the selected services are running. */
  up: number
  lock: string | null
  onAction: (action: ServiceAction) => void
  onDeploy: () => void
  onDiscard: () => void
}) {
  const [saving, setSaving] = useState(false)
  const changes = Object.keys(picks.tags).length
  const selected = picks.selected.length
  if (!changes && !selected) return null

  // The number shows when it is not for all that are ticked: only what runs can stop.
  const action = (name: ServiceAction, count: number) => (
    <Button blocked={lock} onClick={() => onAction(name)}>
      {VERB[name]}
      {count < selected && ` ${count}`}
      <span className="sr-only"> of the selected services</span>
    </Button>
  )

  return (
    <div
      role="region"
      aria-label="Pending changes"
      className="enter-up z-10 flex shrink-0 flex-wrap items-center gap-x-2 gap-y-2 border-t border-ink bg-surface px-4 py-2"
    >
      <p className="min-w-0 flex-1 max-sm:basis-full">
        {changes > 0 && <span className="font-semibold">{plural(changes, 'change')}</span>}
        <span className={changes ? 'text-muted' : 'font-semibold'}>
          {changes > 0 && selected > 0 && ', '}
          {selected > 0 && `${plural(selected, 'service')} selected`}
        </span>
        {lock && <span className="block text-xs text-amber first-letter:uppercase">{lock}</span>}
      </p>
      <Button variant="quiet" onClick={onDiscard}>
        {changes ? 'Discard' : 'Clear'}
      </Button>
      {selected > up && action('start', selected - up)}
      {up > 0 && action('restart', up)}
      {up > 0 && action('stop', up)}
      {changes > 0 && (
        <Button blocked={lock} onClick={() => setSaving(true)}>
          Save {plural(changes, 'tag')}
        </Button>
      )}
      <Button
        variant="primary"
        className="max-sm:flex-1"
        blocked={lock || (!selected && 'tick at least one service')}
        onClick={onDeploy}
      >
        <span>
          Deploy selected<span className="max-sm:hidden"> to {serverName(connection)}</span>
        </span>
      </Button>
      {saving && (
        <SaveDialog {...{ connection, project, services, picks }} onClose={() => setSaving(false)} />
      )}
    </div>
  )
}

function SaveDialog({
  connection,
  project,
  services,
  picks,
  onClose,
}: {
  connection: Connection
  project: Project
  services: Service[]
  picks: Picks
  onClose: () => void
}) {
  const changes = toChanges(picks.tags)
  const preview = useEnvPreview(connection.id, project.id, changes)
  const write = useEnvWrite(connection.id, project.id)

  async function save() {
    const saved = await write.run('save', () => api.saveTags(connection.id, project.id, changes, preview.data!.sha256))
    if (!saved) return
    invalidate(keys.services(connection.id, project.id))
    invalidate(keys.status(connection.id, project.id))
    announce(`${plural(changes.length, 'tag')} saved. Nothing was restarted.`)
    onClose()
    unpick(
      picksKey(connection, project.id),
      changes.map((change) => change.env_var),
      picks.selected,
    )
  }

  return (
    <Dialog
      wide
      title={`Save ${plural(changes.length, 'tag')} on ${serverName(connection)}`}
      onClose={onClose}
      footer={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button
            variant="primary"
            autoFocus
            busy={write.busy === 'save'}
            disabled={!preview.data}
            onClick={() => void save()}
          >
            Save {plural(changes.length, 'tag')}
          </Button>
        </>
      }
    >
      <div className="grid grid-cols-[minmax(0,1fr)] gap-3">
        <p className="text-ink-2">This only edits .env. Running services keep their current image until you deploy.</p>
        {write.moved && (
          <Notice tone="action">
            Someone edited .env on the server while you were here, so nothing was saved. The lines below are up to date
            again and your picks are kept. Check them, then save.
          </Notice>
        )}
        {preview.data ? (
          <div>
            <EnvDiff lines={preview.data.lines} />
            <SharedLines changes={changes} services={services} />
          </div>
        ) : preview.error ? (
          <ErrorNote error={preview.error} onRetry={() => void preview.reload()} />
        ) : (
          <p className="text-muted">Reading the file</p>
        )}
        {write.error && <ErrorNote error={write.error} />}
      </div>
    </Dialog>
  )
}
