'use client'

import { useState } from 'react'
import type { DbColumnInfo } from '@/lib/types'
import { Button } from '../ui/button'
import { CopyButton } from '../ui/copy-button'
import { Dialog } from '../ui/dialog'
import { Checkbox } from '../ui/field'

function formatDisplay(val: unknown): string {
  if (val === null || val === undefined) return ''
  if (typeof val === 'object') return JSON.stringify(val, null, 2)
  return String(val)
}

function parseInput(raw: string, isNull: boolean, dataType: string): unknown {
  if (isNull) return null
  const dt = dataType.toLowerCase()
  if (dt.includes('json')) {
    try {
      return JSON.parse(raw)
    } catch {
      return raw
    }
  }
  if (dt === 'boolean' || dt === 'bool') {
    return ['true', 't', '1', 'yes'].includes(raw.trim().toLowerCase())
  }
  return raw
}

export function RowDrawer({
  schema,
  table,
  columns,
  row,
  editable,
  changes,
  onStage,
  onClose,
}: {
  schema: string
  table: string
  columns: DbColumnInfo[]
  row: unknown[]
  editable: boolean
  changes?: Record<string, unknown>
  onStage: (column: string, value: unknown) => void
  onClose: () => void
}) {
  const [editing, setEditing] = useState<string | null>(null)
  const [draftText, setDraftText] = useState('')
  const [draftNull, setDraftNull] = useState(false)

  const rowJson = JSON.stringify(Object.fromEntries(columns.map((c, i) => [c.name, changes && c.name in changes ? changes[c.name] : row[i]])), null, 2)

  return (
    <Dialog
      wide
      title={`Row in ${schema}.${table}`}
      onClose={onClose}
      footer={
        <>
          <CopyButton text={() => rowJson} label="Copy row JSON" />
          <Button variant="primary" onClick={onClose}>
            Done
          </Button>
        </>
      }
    >
      <div className="grid gap-3">
        {columns.map((col, idx) => {
          const isDirty = changes !== undefined && col.name in changes
          const current = isDirty ? changes[col.name] : row[idx]
          const isEditing = editing === col.name
          return (
            <div key={col.name} className={`border-b pb-2.5 ${isDirty ? 'border-amber' : ''}`}>
              <div className="mb-1 flex items-center gap-2">
                <span className="font-mono font-medium">{col.name}</span>
                <span className="font-mono text-xs text-muted">{col.data_type}</span>
                {col.is_pk && <span className="rounded bg-accent-wash px-1.5 py-0.5 text-[11px] font-medium">PK</span>}
                {isDirty && <span className="text-xs text-amber">Modified</span>}
                <span className="flex-1" />
                {editable && !col.is_generated && !isEditing && (
                  <Button
                    size="sm"
                    variant="quiet"
                    onClick={() => {
                      setEditing(col.name)
                      setDraftNull(current === null || current === undefined)
                      setDraftText(formatDisplay(current))
                    }}
                  >
                    Edit
                  </Button>
                )}
              </div>
              {isEditing ? (
                <div className="grid gap-2">
                  <label className="flex items-center gap-2 text-xs text-muted">
                    <Checkbox checked={draftNull} onChange={(e) => setDraftNull(e.target.checked)} />
                    Set to NULL
                  </label>
                  {!draftNull && (
                    <textarea
                      rows={col.data_type.toLowerCase().includes('json') ? 6 : 3}
                      value={draftText}
                      onChange={(e) => setDraftText(e.target.value)}
                      className="w-full rounded border border-control bg-surface p-2 font-mono text-xs text-ink focus:border-link"
                    />
                  )}
                  <div className="flex gap-2">
                    <Button
                      size="sm"
                      variant="primary"
                      onClick={() => {
                        onStage(col.name, parseInput(draftText, draftNull, col.data_type))
                        setEditing(null)
                      }}
                    >
                      Stage edit
                    </Button>
                    <Button size="sm" variant="quiet" onClick={() => setEditing(null)}>
                      Cancel
                    </Button>
                  </div>
                </div>
              ) : current === null || current === undefined ? (
                <span className="rounded bg-hover px-1.5 py-0.5 font-mono text-xs text-muted">NULL</span>
              ) : (
                <pre className="max-h-48 overflow-auto rounded bg-surface p-2 font-mono text-xs whitespace-pre-wrap wrap-anywhere">
                  {formatDisplay(current)}
                </pre>
              )}
            </div>
          )
        })}
      </div>
    </Dialog>
  )
}
