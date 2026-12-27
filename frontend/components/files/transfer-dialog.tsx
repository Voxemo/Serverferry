'use client'

import { useState } from 'react'
import { api } from '@/lib/api'
import { cleanPath, homeOf, inBatches, isInside, nameAll, opensAs, parentOf } from '@/lib/files'
import { serverName } from '@/lib/format'
import { keys, useResource } from '@/lib/resource'
import type { Connection, FileEntry } from '@/lib/types'
import { useAction } from '@/hooks/use-action'
import { Button } from '../ui/button'
import { Dialog } from '../ui/dialog'
import { ErrorNote } from '../ui/error-note'
import { Field } from '../ui/field'
import { UpIcon } from '../ui/icons'
import { Working } from '../ui/status'
import type { Outcome } from './outcome'
import { KindIcon, PathList, ServerMark } from './parts'

/** Copy or move to another folder, which is typed or picked from a list. */
export function TransferDialog({
  connection,
  action,
  entries,
  from,
  onDone,
  onClose,
}: {
  connection: Connection
  action: 'copy' | 'move'
  entries: FileEntry[]
  /** The folder on screen, where choosing starts. */
  from: string
  onDone: (outcome: Outcome) => void
  onClose: () => void
}) {
  const cid = connection.id
  const [typed, setTyped] = useState(from)
  const [shown, setShown] = useState(from)
  const request = useAction()
  const folder = useResource(keys.folder(cid, shown), () => api.folder(cid, shown))

  const paths = entries.map((entry) => entry.path)
  const what = nameAll(paths)
  const target = cleanPath(typed, from, homeOf(connection))
  const verb = action === 'copy' ? 'Copy' : 'Move'
  const known = target === shown ? folder : undefined
  const inside = entries.find((entry) => entry.kind === 'folder' && isInside(target, entry.path))
  const blocked =
    known?.data?.read_only ||
    (known?.error && 'This folder cannot be opened') ||
    (action === 'move' &&
      entries.every((entry) => parentOf(entry.path) === target) &&
      `${entries.length === 1 ? 'It is' : 'They are'} already in this folder`) ||
    (inside && target !== parentOf(inside.path) && `${inside.name} cannot go into itself`)

  function open(path: string) {
    setTyped(path)
    setShown(path)
  }

  async function run() {
    const results = await request.run(action, () =>
      inBatches(paths, (part) => api.transferFiles(cid, { action, paths: part, folder: target })),
    )
    if (!results) return
    // A copy next to the original gets another name.
    const only = results.length === 1 ? results[0]?.entry : null
    const renamed = action === 'copy' && only && only.name !== entries[0]?.name ? ` as ${only.name}` : ''
    onDone({
      results,
      title: `${verb} ${what}`,
      done: `${what} ${entries.length === 1 ? 'is' : 'are'} ${action === 'copy' ? 'copied' : 'moved'} to ${target}${renamed}.`,
    })
    onClose()
  }

  const folders = folder.data?.entries.filter((entry) => opensAs(entry) === 'folder') ?? []
  const rowClass = 'flex min-h-8 w-full items-center gap-2 px-3 py-1 text-left -outline-offset-2 hover:bg-hover'
  return (
    <Dialog
      mark={<ServerMark connection={connection} />}
      title={`${verb} ${what} on ${serverName(connection)}`}
      onClose={onClose}
      footer={
        <>
          <Button onClick={onClose}>{request.busy ? 'Close' : 'Cancel'}</Button>
          <Button variant="primary" busy={Boolean(request.busy)} blocked={blocked} onClick={() => void run()}>
            {verb} here
          </Button>
        </>
      }
    >
      <div className="grid grid-cols-[minmax(0,1fr)] gap-3">
        {entries.length > 1 && <PathList paths={paths} />}
        <form
          noValidate
          onSubmit={(event) => {
            event.preventDefault()
            open(target)
          }}
        >
          <Field
            label="To this folder"
            mono
            autoComplete="off"
            autoCapitalize="none"
            autoCorrect="off"
            spellCheck={false}
            value={typed}
            onChange={(event) => setTyped(event.target.value)}
            note="Type a path and press Enter, or choose below."
          />
        </form>
        <div>
          <p className="mb-1 truncate text-xs text-muted">
            Folders in <span className="font-mono">{shown}</span>
          </p>
          <ul aria-label={`Folders in ${shown}`} className="h-52 overflow-y-auto rounded border bg-surface">
            {shown !== '/' && (
              <li className="border-b">
                <button type="button" className={rowClass} onClick={() => open(parentOf(shown))}>
                  <span className="text-muted">
                    <UpIcon />
                  </span>
                  <span className="min-w-0 truncate">
                    Up to <span className="font-mono text-xs">{parentOf(shown)}</span>
                  </span>
                </button>
              </li>
            )}
            {folders.map((entry) => (
              <li key={entry.path} className="border-b last:border-b-0 [content-visibility:auto] [contain-intrinsic-size:auto_33px]">
                <button type="button" className={rowClass} onClick={() => open(entry.path)}>
                  <KindIcon kind={entry.kind} />
                  <span className="min-w-0 truncate">{entry.name}</span>
                </button>
              </li>
            ))}
            {!folder.data && !folder.error && (
              <li className="flex items-center gap-2 px-3 py-2 text-muted">
                <Working /> Reading the folder
              </li>
            )}
            {folder.data && !folders.length && <li className="px-3 py-2 text-muted">There are no folders in here.</li>}
          </ul>
        </div>
        {folder.error && <ErrorNote error={folder.error} onRetry={() => void folder.reload()} />}
        <p className="text-ink-2">
          Nothing is replaced.{' '}
          {action === 'copy'
            ? 'If the name is already taken there, that one is not copied. In the same folder, the copy gets a new name.'
            : 'If the name is already taken there, that one stays where it is.'}
        </p>
        {request.busy && (
          <p aria-live="polite" className="text-ink-2">
            Waiting for the server. A large folder takes a while, also when you close this.
          </p>
        )}
        {request.error && <ErrorNote error={request.error} />}
      </div>
    </Dialog>
  )
}
