'use client'

import { api } from '@/lib/api'
import { inBatches, nameAll } from '@/lib/files'
import { list, serverName } from '@/lib/format'
import type { Connection, FileEntry } from '@/lib/types'
import { useAction } from '@/hooks/use-action'
import { Button } from '../ui/button'
import { Dialog } from '../ui/dialog'
import { ErrorNote, Notice } from '../ui/error-note'
import type { Outcome } from './outcome'
import { PathList, ServerMark } from './parts'

/** Into the trash of the server, after a question. */
export function DeleteDialog({
  connection,
  entries,
  onDone,
  onClose,
}: {
  connection: Connection
  entries: FileEntry[]
  onDone: (outcome: Outcome) => void
  onClose: () => void
}) {
  const request = useAction()
  const paths = entries.map((entry) => entry.path)
  const one = entries.length === 1
  const what = nameAll(paths)
  const projects = [...new Set(entries.flatMap((entry) => entry.project ?? []))]

  async function run() {
    const results = await request.run('delete', () => inBatches(paths, (part) => api.deleteFiles(connection.id, part)))
    if (!results) return
    onDone({
      results,
      title: `Delete ${what}`,
      done: `${what} ${one ? 'is' : 'are'} in the trash.`,
      undo: true,
    })
    onClose()
  }

  return (
    <Dialog
      mark={<ServerMark connection={connection} />}
      title={`Delete ${what} on ${serverName(connection)}`}
      onClose={onClose}
      footer={
        <>
          <Button onClick={onClose}>{request.busy ? 'Close' : 'Cancel'}</Button>
          <Button variant="danger" autoFocus busy={Boolean(request.busy)} onClick={() => void run()}>
            Delete {what}
          </Button>
        </>
      }
    >
      <div className="grid grid-cols-[minmax(0,1fr)] gap-3 text-ink-2">
        <PathList paths={paths} />
        {projects.length > 0 && (
          <Notice tone="action">
            {one ? 'This folder belongs' : 'It includes a folder that belongs'} to the Docker project{' '}
            <span className="font-medium text-ink">{list(projects)}</span>. Without it, the project cannot be deployed
            any more, and containers that use files in it can stop working.
          </Notice>
        )}
        <p>
          {one ? 'It goes' : 'They go'} to the trash of this server
          {entries.some((entry) => entry.kind === 'folder') && ', with everything inside'}, and {one ? 'stays' : 'stay'}{' '}
          there until someone empties it. Until then {one ? 'it' : 'they'} can be put back, and the space on the disk
          stays in use.
        </p>
        {entries.some((entry) => entry.kind === 'link') && (
          <p>Of a link, only the link itself goes. What it points to stays where it is.</p>
        )}
        {request.busy && <p aria-live="polite">Waiting for the server.</p>}
        {request.error && <ErrorNote error={request.error} />}
      </div>
    </Dialog>
  )
}
