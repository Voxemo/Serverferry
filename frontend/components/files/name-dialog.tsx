'use client'

import { useState } from 'react'
import { api } from '@/lib/api'
import { announce } from '@/lib/app'
import { joinPath, nameProblem, parentOf } from '@/lib/files'
import { serverName } from '@/lib/format'
import { invalidateExactly, keys } from '@/lib/resource'
import type { Connection, FileEntry } from '@/lib/types'
import { useAction } from '@/hooks/use-action'
import { Button } from '../ui/button'
import { Dialog } from '../ui/dialog'
import { ErrorNote } from '../ui/error-note'
import { Field } from '../ui/field'
import { ServerMark } from './parts'

export type Naming = { kind: 'folder' | 'file' } | { kind: 'rename'; entry: FileEntry }

/** Asks for one name: of a new folder, of a new file, or a new one for something that is there. */
export function NameDialog({
  connection,
  folder,
  entries,
  naming,
  onFile,
  onDone,
  onClose,
}: {
  connection: Connection
  folder: string
  /** What is in the folder, to say at once that a name is taken. */
  entries: FileEntry[]
  naming: Naming
  /** The new file is not made yet, only its name is known. */
  onFile: (path: string) => void
  onDone: () => void
  onClose: () => void
}) {
  const cid = connection.id
  const old = naming.kind === 'rename' ? naming.entry : null
  const place = old ? parentOf(old.path) : folder
  const [name, setName] = useState(old?.name ?? '')
  const [tried, setTried] = useState(false)
  const request = useAction()
  const problem = nameProblem(name, old ? entries.filter((entry) => entry.path !== old.path) : entries)

  async function submit() {
    setTried(true)
    if (problem || request.busy) return
    if (old?.name === name) return onClose()
    if (naming.kind === 'file') return onFile(joinPath(folder, name))
    const made = await request.run('name', () =>
      old ? api.renameFile(cid, old.path, name) : api.newFolder(cid, joinPath(folder, name)),
    )
    if (!made) return
    invalidateExactly(keys.folder(cid, place))
    announce(old ? `Renamed to ${made.name}.` : `Folder ${made.name} created.`)
    onDone()
    onClose()
  }

  const title = old ? `Rename ${old.name}` : naming.kind === 'folder' ? 'New folder' : 'New file'
  return (
    <Dialog
      mark={<ServerMark connection={connection} />}
      title={`${title} on ${serverName(connection)}`}
      onClose={onClose}
      footer={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button variant="primary" busy={Boolean(request.busy)} onClick={() => void submit()}>
            {old ? 'Rename' : naming.kind === 'folder' ? 'Create folder' : 'Continue'}
          </Button>
        </>
      }
    >
      <form
        noValidate
        className="grid grid-cols-[minmax(0,1fr)] gap-3"
        onSubmit={(event) => {
          event.preventDefault()
          void submit()
        }}
      >
        <Field
          label="Name"
          mono
          autoFocus
          autoComplete="off"
          autoCapitalize="none"
          autoCorrect="off"
          spellCheck={false}
          value={name}
          onChange={(event) => setName(event.target.value)}
          onFocus={(event) => {
            // Usually the ending stays.
            const dot = old && old.kind !== 'folder' ? old.name.lastIndexOf('.') : -1
            event.target.setSelectionRange(0, dot > 0 ? dot : event.target.value.length)
          }}
          error={(tried || name) && name !== old?.name ? problem : null}
          note={
            <>
              In <span className="font-mono wrap-anywhere">{place}</span>
              {naming.kind === 'file' && '. Next you write its text. It is made on the server when you save it.'}
            </>
          }
        />
        {old?.project && (
          <p className="text-amber">
            This folder belongs to the Docker project {old.project}. Under another name, Docker Compose may see it as a
            different project.
          </p>
        )}
        {request.error && <ErrorNote error={request.error} />}
      </form>
    </Dialog>
  )
}
