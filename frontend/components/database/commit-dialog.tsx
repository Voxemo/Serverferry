'use client'

import { useEffect, useState } from 'react'
import { api } from '@/lib/api'
import type { DbEditsRequest, DbEditsResult } from '@/lib/types'
import { useAction } from '@/hooks/use-action'
import { Button } from '../ui/button'
import { CopyButton } from '../ui/copy-button'
import { Dialog } from '../ui/dialog'
import { ErrorNote, Notice } from '../ui/error-note'

export function CommitDialog({
  connectionId,
  dbId,
  request,
  readOnly,
  onClose,
  onCommitted,
}: {
  connectionId: string
  dbId: string
  request: DbEditsRequest
  readOnly: boolean
  onClose: () => void
  onCommitted: (result: DbEditsResult) => void
}) {
  const [statements, setStatements] = useState<string[] | null>(null)
  const [previewError, setPreviewError] = useState<string | null>(null)
  const action = useAction()

  useEffect(() => {
    let active = true
    api
      .dbPreviewEdits(connectionId, dbId, request)
      .then((res) => {
        if (active) setStatements(res.statements)
      })
      .catch((err) => {
        if (active) setPreviewError(err instanceof Error ? err.message : String(err))
      })
    return () => {
      active = false
    }
  }, [connectionId, dbId, request])

  async function commit() {
    const res = await action.run('commit', () => api.dbCommitEdits(connectionId, dbId, request))
    if (!res) return
    onCommitted(res)
    onClose()
  }

  return (
    <Dialog
      wide
      title={`Review ${request.ops.length} staged change${request.ops.length === 1 ? '' : 's'}`}
      onClose={onClose}
      footer={
        <>
          {statements && <CopyButton text={() => statements.join('\n')} label="Copy SQL" />}
          <span className="flex-1" />
          <Button onClick={onClose}>Cancel</Button>
          <Button
            variant="primary"
            busy={Boolean(action.busy)}
            blocked={readOnly ? 'switch to Read/Write mode first' : !statements ? 'preparing SQL' : null}
            onClick={() => void commit()}
          >
            Commit transaction
          </Button>
        </>
      }
    >
      <div className="grid gap-3">
        <p className="text-ink-2">
          Runs inside a single transaction. Each update and delete verifies the original row values first — if someone
          changed a row meanwhile, everything rolls back.
        </p>
        {readOnly && (
          <Notice tone="action">
            This connection is currently read only. Switch to Read/Write mode before committing.
          </Notice>
        )}
        {previewError && <Notice tone="action">{previewError}</Notice>}
        {statements ? (
          <pre className="max-h-72 overflow-auto rounded border bg-surface p-3 font-mono text-xs leading-5 whitespace-pre-wrap wrap-anywhere">
            {['BEGIN;', ...statements, 'COMMIT;'].join('\n')}
          </pre>
        ) : (
          !previewError && <p className="text-muted">Generating SQL preview…</p>
        )}
        {action.error && <ErrorNote error={action.error} />}
      </div>
    </Dialog>
  )
}
