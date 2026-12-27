'use client'

import { useState } from 'react'
import { api } from '@/lib/api'
import { announce } from '@/lib/app'
import { fullTime, serverName, when } from '@/lib/format'
import { invalidate, keys, useResource } from '@/lib/resource'
import { tip } from '@/lib/tip'
import type { Connection, EnvBackup, Project } from '@/lib/types'
import { useEnvWrite } from '@/hooks/use-env-write'
import { useLock } from '@/hooks/use-lock'
import { EnvironmentMark } from '../shell/environment'
import { Button } from '../ui/button'
import { Dialog } from '../ui/dialog'
import { ErrorNote, Notice } from '../ui/error-note'
import { Working } from '../ui/status'
import { TagChange } from '../ui/tag-change'

export function Backups({ connection, project }: { connection: Connection; project?: Project }) {
  if (!project) {
    return <p className="p-4 text-muted">Choose a project in the header to see the backups of its .env file.</p>
  }
  return <BackupList connection={connection} project={project} />
}

function BackupList({ connection, project }: { connection: Connection; project: Project }) {
  const cid = connection.id
  const backups = useResource(keys.backups(cid, project.id), () => api.backups(cid, project.id))
  const [restoring, setRestoring] = useState<EnvBackup | null>(null)
  const lock = useLock(connection)

  if (!backups.data) {
    return backups.error ? (
      <ErrorNote error={backups.error} onRetry={() => void backups.reload()} className="m-4" />
    ) : (
      <p className="flex items-center gap-2 p-4 text-muted">
        <Working /> Reading the backups
      </p>
    )
  }
  return (
    <>
      <p className="px-4 py-2 text-muted">
        A copy of .env is made before every change. Each row shows what would change if you restored it. The newest 20
        are kept.
      </p>
      <ul className="border-t border-ink" aria-label="Backups">
        {backups.data.map((backup) => (
          <li
            key={backup.name}
            className="grid grid-cols-[116px_minmax(0,1fr)_minmax(0,1fr)_auto] items-start gap-x-4 border-b px-4 py-1 *:py-1 hover:bg-hover @max-3xl:grid-cols-[minmax(0,1fr)_auto]"
          >
            <time dateTime={backup.created_at} {...tip(fullTime(backup.created_at))} className="text-muted tabular-nums">
              {when(backup.created_at)}
            </time>
            <Differences backup={backup} />
            <span className="truncate font-mono text-xs leading-5 text-muted @max-3xl:hidden" {...tip(backup.name)}>
              {backup.name}
            </span>
            <span className="py-0! @max-3xl:order-1">
              <Button size="sm" variant="quiet" blocked={lock} onClick={() => setRestoring(backup)}>
                Restore
                <span className="sr-only"> the backup of {when(backup.created_at)}</span>
              </Button>
            </span>
          </li>
        ))}
        {!backups.data.length && (
          <li className="px-4 py-3 text-muted">
            No backups yet. The first one is made when a tag is saved or deployed.
          </li>
        )}
      </ul>
      {restoring && (
        <RestoreDialog
          connection={connection}
          project={project}
          backup={restoring}
          onClose={() => setRestoring(null)}
        />
      )}
    </>
  )
}

function Differences({ backup }: { backup: EnvBackup }) {
  if (!backup.changes.length) return <span className="text-muted @max-3xl:order-2">Same tags as now</span>
  return (
    <ul className="grid gap-1 @max-3xl:order-2 @max-3xl:col-span-2">
      {backup.changes.map((change) => (
        <li key={change.env_var} className="flex min-w-0 flex-wrap items-baseline gap-x-3">
          <TagChange from={change.current} to={change.backup} wrap />
          <span className="font-mono text-xs text-muted">{change.env_var}</span>
        </li>
      ))}
    </ul>
  )
}

function RestoreDialog({
  connection,
  project,
  backup,
  onClose,
}: {
  connection: Connection
  project: Project
  backup: EnvBackup
  onClose: () => void
}) {
  const cid = connection.id
  const view = useResource(keys.services(cid, project.id), () => api.services(cid, project.id))
  const write = useEnvWrite(cid, project.id)
  const sha = view.data?.env.sha256

  async function restore() {
    const done = await write.run('restore', () => api.restoreBackup(cid, project.id, backup.name, sha!))
    if (!done) {
      invalidate(keys.backups(cid, project.id))
      return
    }
    ;[keys.services, keys.status, keys.backups].forEach((key) => invalidate(key(cid, project.id)))
    announce('Backup restored. Nothing was restarted.')
    onClose()
  }

  return (
    <Dialog
      wide
      mark={<EnvironmentMark environment={connection.environment} className="h-6 text-xs" />}
      title={`Restore .env of ${project.name} on ${serverName(connection)}`}
      onClose={onClose}
      footer={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button
            variant="primary"
            autoFocus
            busy={write.busy === 'restore'}
            disabled={!sha}
            onClick={() => void restore()}
          >
            Restore this backup
          </Button>
        </>
      }
    >
      <div className="grid gap-4">
        {write.moved && (
          <Notice tone="action">
            Someone edited .env on the server while you were here, so nothing was restored. The page is up to date
            again. Check the list below, then restore.
          </Notice>
        )}
        <p className="text-ink-2">
          Replaces the whole file with the copy of {when(backup.created_at)}, including settings that are not tags. The
          current file is backed up first. Nothing restarts until you deploy.
        </p>
        <div className="border-y border-t-ink py-2">
          <Differences backup={backup} />
        </div>
        {view.error && !sha && <ErrorNote error={view.error} onRetry={() => void view.reload()} />}
        {write.error && <ErrorNote error={write.error} />}
      </div>
    </Dialog>
  )
}
