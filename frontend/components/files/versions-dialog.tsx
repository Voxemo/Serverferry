'use client'

import { useEffect, useState } from 'react'
import { api, toErrorInfo } from '@/lib/api'
import { fileSize, nameOf } from '@/lib/files'
import { fullTime, when } from '@/lib/format'
import { keys, useResource } from '@/lib/resource'
import { tip } from '@/lib/tip'
import type { Connection, ErrorInfo, FileContent, FileVersion } from '@/lib/types'
import { Button } from '../ui/button'
import { Dialog } from '../ui/dialog'
import { DiffView } from '../ui/diff-view'
import { ErrorNote } from '../ui/error-note'
import { BackIcon } from '../ui/icons'
import { Working } from '../ui/status'

/** What the file contained before it was saved here. One of them can be put into the editor. */
export function VersionsDialog({
  connection,
  path,
  now,
  unsaved,
  readOnly,
  onUse,
  onClose,
}: {
  connection: Connection
  path: string
  /** The text of the file as it was read or saved last. Null: it is not text, or not all of it is here. */
  now: string | null
  /** Something in the editor is not saved. */
  unsaved: boolean
  /** Why the file cannot be edited. */
  readOnly: string | null
  onUse: (text: string, version: FileVersion) => void
  onClose: () => void
}) {
  const cid = connection.id
  const versions = useResource(keys.fileVersions(cid, path), () => api.fileVersions(cid, path))
  const [chosen, setChosen] = useState<FileVersion | null>(null)
  const [answer, setAnswer] = useState<{ id: string; content?: FileContent; error?: ErrorInfo } | null>(null)
  const id = chosen?.id
  const name = nameOf(path)

  useEffect(() => {
    if (!id) return
    let current = true
    api.file(cid, path, { version: id }).then(
      (content) => {
        if (current) setAnswer({ id, content })
      },
      (error: unknown) => {
        if (current) setAnswer({ id, error: toErrorInfo(error) })
      },
    )
    return () => {
      current = false
    }
  }, [cid, path, id])

  const shown = answer?.id === id ? answer : null
  const text = shown?.content?.text ?? null

  return (
    <Dialog
      wide
      title={chosen ? `${name}, in use until ${when(chosen.saved_at)}` : `Older versions of ${name}`}
      onClose={onClose}
      footer={
        <>
          <Button onClick={onClose}>Close</Button>
          {chosen && (
            <Button
              variant="primary"
              disabled={text === null}
              blocked={readOnly}
              onClick={() => {
                if (text !== null) onUse(text, chosen)
              }}
            >
              Use this version
            </Button>
          )}
        </>
      }
    >
      {chosen ? (
        <div className="grid grid-cols-[minmax(0,1fr)] gap-3">
          <Button size="sm" variant="quiet" className="-ml-2 justify-self-start" onClick={() => setChosen(null)}>
            <BackIcon /> All versions
          </Button>
          {!readOnly && (
            <p className="text-ink-2">
              “Use this version” puts its text into the editor. Nothing on the server changes until you save it.
              {unsaved && ' Your text that is not saved is kept aside, so you can bring it back.'}
            </p>
          )}
          {!shown && (
            <p className="flex items-center gap-2 text-muted">
              <Working /> Reading this version
            </p>
          )}
          {shown?.error && <ErrorNote error={shown.error} />}
          {shown?.content && text === null && (
            <p className="text-ink-2">{shown.content.reason ?? 'This version is not text, so it cannot be shown.'}</p>
          )}
          {text !== null && now !== null && (
            <>
              <p className="font-medium">What would change in the file as it is now</p>
              <DiffView
                label="What would change"
                before={now}
                after={text}
                className="[&>[role=region]]:max-h-[45vh]"
              />
            </>
          )}
          {text !== null && now === null && (
            <pre
              tabIndex={0}
              aria-label="Text of this version"
              className="max-h-[45vh] overflow-auto rounded border bg-sunken px-3 py-2 font-mono text-xs leading-5"
            >
              {text}
            </pre>
          )}
        </div>
      ) : (
        <div className="grid grid-cols-[minmax(0,1fr)] gap-3">
          <p className="text-ink-2">
            When someone saves this file here, the text before is kept. Changes made in the terminal or by programs are
            not in this list.
          </p>
          {versions.error && <ErrorNote error={versions.error} onRetry={() => void versions.reload()} />}
          {!versions.data && !versions.error && (
            <p className="flex items-center gap-2 text-muted">
              <Working /> Looking for older versions
            </p>
          )}
          {versions.data && !versions.data.length && <p className="text-muted">There are no older versions yet.</p>}
          {versions.data && versions.data.length > 0 && (
            <ul className="border-t border-ink">
              {versions.data.map((version) => (
                <li key={version.id} className="border-b">
                  <button
                    type="button"
                    onClick={() => setChosen(version)}
                    className="flex min-h-9 w-full items-center gap-4 px-2 py-1 text-left -outline-offset-2 hover:bg-hover"
                  >
                    <span className="min-w-0 flex-1" {...tip(fullTime(version.saved_at))}>
                      In use until <time dateTime={version.saved_at}>{when(version.saved_at)}</time>
                    </span>
                    <span className="text-muted tabular-nums">{fileSize(version.size)}</span>
                    <span className="font-medium text-link">Compare</span>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
    </Dialog>
  )
}
