'use client'

import { useEffect, useState } from 'react'
import { api, toErrorInfo } from '@/lib/api'
import type { Base } from '@/lib/file-drafts'
import { nameOf, parentOf } from '@/lib/files'
import { plural, serverName } from '@/lib/format'
import type { Connection, ErrorInfo, FileCheck } from '@/lib/types'
import { Button } from '../ui/button'
import { CopyButton } from '../ui/copy-button'
import { Dialog } from '../ui/dialog'
import { DiffView } from '../ui/diff-view'
import { ErrorNote, Notice } from '../ui/error-note'
import { Status, Working } from '../ui/status'
import { ServerMark } from './parts'

export const TOOL: Record<NonNullable<FileCheck['tool']>, string> = {
  nginx: 'nginx',
  sshd: 'The SSH server',
  compose: 'Docker Compose',
  sudoers: 'sudo',
  docker: 'Docker',
  json: 'The JSON check',
}

/** What changes, what the program that uses the file says about it, and then the button that writes it. */
export function SaveDialog({
  connection,
  path,
  base,
  text,
  overtaken,
  lock,
  busy,
  error,
  onSave,
  onCompare,
  onLoad,
  onCreate,
  onClose,
}: {
  connection: Connection
  path: string
  base: Base
  text: string
  /** `base` is what someone else saved in the meantime. */
  overtaken: boolean
  /** Why it cannot be saved now. */
  lock: string | null
  busy: string | null
  error: ErrorInfo | null
  onSave: (ignoreCheck: boolean) => void
  onCompare: () => void
  onLoad: () => void
  onCreate: () => void
  onClose: () => void
}) {
  const cid = connection.id
  const { content, eol } = base
  const isNew = content === null
  const name = nameOf(path)
  // Nothing on the server can check it, so there is nothing to wait for.
  const unchecked = content !== null && content.check === null
  const [answer, setAnswer] = useState<{ check?: FileCheck; error?: ErrorInfo } | null>(null)
  const [round, setRound] = useState(0)

  useEffect(() => {
    if (unchecked) return
    let current = true
    api.checkFile(cid, { path, text, eol }).then(
      (check) => {
        if (current) setAnswer({ check })
      },
      (failed: unknown) => {
        if (current) setAnswer({ error: toErrorInfo(failed) })
      },
    )
    return () => {
      current = false
    }
  }, [unchecked, cid, path, text, eol, round])

  // Saving checks once more, and can find something that was not wrong a moment ago.
  const late = error?.code === 'file_check_failed' ? error : null
  const check = answer?.check
  const tool = check?.tool ?? content?.check ?? null
  const wrong = Boolean(late || (check && !check.ok))
  const output = late?.detail ?? check?.output ?? ''
  const checking = !unchecked && !answer
  const strict = tool === 'sudoers'
  const changed = error?.code === 'file_changed' || error?.code === 'file_exists'
  const gone = error?.code === 'not_found' && !isNew

  return (
    <Dialog
      wide
      mark={<ServerMark connection={connection} />}
      title={`Save ${name} on ${serverName(connection)}`}
      onClose={onClose}
      footer={
        changed || gone ? (
          <Button onClick={onClose}>Back to the text</Button>
        ) : (
          <>
            <Button onClick={onClose}>{busy ? 'Close' : 'Cancel'}</Button>
            {wrong ? (
              !strict && (
                <Button variant="danger" busy={busy === 'save'} blocked={lock} onClick={() => onSave(true)}>
                  Save anyway
                </Button>
              )
            ) : (
              <Button
                variant="primary"
                autoFocus
                busy={busy === 'save'}
                blocked={lock ?? (checking && 'The text is still being checked')}
                onClick={() => onSave(false)}
              >
                {isNew ? 'Create and save' : 'Save'}
              </Button>
            )}
          </>
        )
      }
    >
      <div className="grid grid-cols-[minmax(0,1fr)] gap-3">
        {overtaken && !changed && !gone && (
          <Notice tone="action">
            Someone else changed this file while you were writing. Below, your text is compared with the file as it is
            on the server now. If you save, your text replaces it, so look at the removed lines: they can be from the
            other person.
          </Notice>
        )}

        {changed && (
          <Notice tone="action">
            <p className="font-medium text-ink">
              {isNew
                ? 'There is already a file with this name on the server. Nothing was saved.'
                : 'Someone changed this file on the server while you were writing. Nothing was saved.'}
            </p>
            <p>Your text is still in the editor. Compare it with the file as it is now, or load that one.</p>
            <div className="mt-2 flex flex-wrap gap-2">
              <Button size="sm" busy={busy === 'compare'} onClick={onCompare}>
                Compare with the server
              </Button>
              <Button size="sm" busy={busy === 'load'} onClick={onLoad}>
                Load the one from the server
              </Button>
              <CopyButton text={() => text} label="Copy my text" />
            </div>
          </Notice>
        )}

        {gone && (
          <Notice tone="action">
            <p className="font-medium text-ink">This file is not on the server any more. Nothing was saved.</p>
            <p>Your text is still in the editor. You can make the file again with it.</p>
            <div className="mt-2 flex flex-wrap gap-2">
              <Button size="sm" onClick={onCreate}>
                Make it again
              </Button>
              <CopyButton text={() => text} label="Copy my text" />
            </div>
          </Notice>
        )}

        {error && !late && !changed && !gone && <ErrorNote error={error} />}

        {!changed && !gone && (
          <>
            <div aria-live="polite" className="empty:hidden">
              {checking && (
                <p className="flex items-center gap-2 text-ink-2">
                  <Working /> Checking the text on the server. Nothing is written yet.
                </p>
              )}
              {check?.tool && !wrong && <Status tone="ok">{TOOL[check.tool]} found no mistakes</Status>}
            </div>
            {answer?.error && !late && (
              <ErrorNote
                error={answer.error}
                onRetry={() => {
                  setAnswer(null)
                  setRound(round + 1)
                }}
                retryLabel="Check again"
              />
            )}
            {wrong && (
              <div role="alert" className="grid grid-cols-[minmax(0,1fr)] gap-2">
                <Status tone="bad">{tool ? `${TOOL[tool]} found a mistake` : 'The check found a mistake'}</Status>
                {output && (
                  <pre
                    tabIndex={0}
                    aria-label="What the check printed"
                    className="max-h-48 overflow-auto rounded border bg-sunken px-3 py-2 font-mono text-xs whitespace-pre-wrap wrap-anywhere"
                  >
                    {output}
                  </pre>
                )}
                <p className="text-ink-2">
                  Nothing was saved.{' '}
                  {strict
                    ? 'It cannot be saved like this, because a mistake in this file would lock everyone out of sudo su.'
                    : 'Go back and correct it. If you save it anyway, the program that uses it may not start any more.'}
                </p>
              </div>
            )}
            {isNew ? (
              <p className="text-ink-2">
                A new file with {text ? plural(text.replace(/\n$/, '').split('\n').length, 'line') : 'nothing in it'}, in{' '}
                <span className="font-mono text-xs wrap-anywhere">{parentOf(path)}</span>
              </p>
            ) : (
              <DiffView
                label={`Changes in ${name}`}
                before={base.text}
                after={text}
                className="[&>[role=region]]:max-h-[45vh]"
              />
            )}
          </>
        )}
      </div>
    </Dialog>
  )
}
