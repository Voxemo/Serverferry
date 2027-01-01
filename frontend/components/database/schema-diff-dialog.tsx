'use client'

import { useState, type FormEvent } from 'react'
import { api } from '@/lib/api'
import type { DbConnection, DbSchemaDiffResponse } from '@/lib/types'
import { useAction } from '@/hooks/use-action'
import { Button } from '../ui/button'
import { Dialog } from '../ui/dialog'
import { ErrorNote, Notice } from '../ui/error-note'
import { Field, Select } from '../ui/field'

export function SchemaDiffDialog({
  connectionId,
  activeDb,
  allConns,
  schemas,
  defaultSchema,
  onClose,
}: {
  connectionId: string
  activeDb: DbConnection
  allConns: DbConnection[]
  schemas: string[]
  defaultSchema: string
  onClose: () => void
}) {
  const sqlConns = allConns.filter((c) => c.capabilities.supports_sql)
  const [srcSchema, setSrcSchema] = useState(defaultSchema)
  const [targetDbId, setTargetDbId] = useState(activeDb.id)
  const [dstSchema, setDstSchema] = useState(defaultSchema)
  const [diff, setDiff] = useState<DbSchemaDiffResponse | null>(null)
  const action = useAction()

  async function runCompare(event: FormEvent) {
    event.preventDefault()
    const res = await action.run('diff', () =>
      api.dbSchemaDiff(connectionId, activeDb.id, {
        source_schema: srcSchema,
        target_schema: dstSchema,
        target_db_id: targetDbId !== activeDb.id ? targetDbId : null,
      }),
    )
    if (res) setDiff(res)
  }

  return (
    <Dialog
      wide
      title="Compare schemas"
      onClose={onClose}
      footer={<Button onClick={onClose}>Close</Button>}
    >
      <div className="grid gap-3">
        <form onSubmit={runCompare} className="grid gap-3 sm:grid-cols-3">
          <div>
            <label htmlFor="diff-src" className="mb-1 block text-xs font-medium">
              Source schema
            </label>
            <Select id="diff-src" tall value={srcSchema} onChange={(e) => setSrcSchema(e.target.value)} className="w-full">
              {schemas.map((s) => (
                <option key={s} value={s}>{s}</option>
              ))}
            </Select>
          </div>
          <div>
            <label htmlFor="diff-db" className="mb-1 block text-xs font-medium">
              Target connection
            </label>
            <Select id="diff-db" tall value={targetDbId} onChange={(e) => setTargetDbId(e.target.value)} className="w-full">
              {sqlConns.map((c) => (
                <option key={c.id} value={c.id}>{c.label} ({c.database})</option>
              ))}
            </Select>
          </div>
          <Field
            label="Target schema"
            mono
            value={dstSchema}
            onChange={(e) => setDstSchema(e.target.value)}
          />
          <div className="sm:col-span-3">
            <Button type="submit" variant="primary" busy={Boolean(action.busy)}>
              Compare schemas
            </Button>
          </div>
        </form>

        {action.error && <ErrorNote error={action.error} />}
        {diff && (
          <div className="grid gap-2">
            <Notice>
              <strong>{diff.summary}</strong> ({diff.source_label} → {diff.target_label})
            </Notice>
            {!diff.identical && (
              <ul className="max-h-72 overflow-y-auto grid gap-2">
                {diff.tables.map((tbl) => (
                  <li key={tbl.table} className="rounded border bg-surface p-3 text-xs">
                    <div className="flex items-center gap-2 font-mono font-semibold">
                      <span
                        className={`rounded px-1.5 py-0.5 text-[10px] uppercase ${
                          tbl.status === 'added'
                            ? 'bg-accent-wash'
                            : tbl.status === 'removed'
                              ? 'bg-red/15 text-red'
                              : 'bg-amber-wash'
                        }`}
                      >
                        {tbl.status}
                      </span>
                      <span>{tbl.table}</span>
                    </div>
                    {tbl.columns.length > 0 && (
                      <ul className="mt-2 grid gap-1 border-l pl-3 font-mono text-[11px]">
                        {tbl.columns.map((c) => (
                          <li key={c.name}>
                            <span className={c.status === 'removed' ? 'text-red' : c.status === 'added' ? 'text-link' : 'text-amber'}>
                              {c.status === 'added' ? '+' : c.status === 'removed' ? '−' : '~'} {c.name}
                            </span>{' '}
                            <span className="text-muted">
                              {c.detail ?? c.target_type ?? c.source_type}
                            </span>
                          </li>
                        ))}
                      </ul>
                    )}
                    {(tbl.indexes_added.length > 0 || tbl.indexes_removed.length > 0) && (
                      <p className="mt-1.5 font-mono text-[11px] text-muted">
                        Indexes: {tbl.indexes_added.map((x) => `+${x}`).join(' ')}{' '}
                        {tbl.indexes_removed.map((x) => `−${x}`).join(' ')}
                      </p>
                    )}
                    {(tbl.fks_added.length > 0 || tbl.fks_removed.length > 0) && (
                      <p className="mt-1 font-mono text-[11px] text-muted">
                        FKs: {tbl.fks_added.map((x) => `+${x}`).join(' ')}{' '}
                        {tbl.fks_removed.map((x) => `−${x}`).join(' ')}
                      </p>
                    )}
                  </li>
                ))}
              </ul>
            )}
          </div>
        )}
      </div>
    </Dialog>
  )
}
