'use client'

import { useState } from 'react'
import { formatBytes } from '@/lib/db-format'
import type { DbTableStructure } from '@/lib/types'
import { Button } from '../ui/button'
import { CopyButton } from '../ui/copy-button'
import { Segmented } from '../ui/segmented'

const VIEWS = [
  { id: 'columns', label: 'Columns' },
  { id: 'indexes', label: 'Indexes' },
  { id: 'keys', label: 'Foreign keys' },
  { id: 'ddl', label: 'DDL' },
] as const

export function StructureView({
  structure,
  onJumpTable,
}: {
  structure: DbTableStructure
  onJumpTable: (schema: string, table: string) => void
}) {
  const [view, setView] = useState<'columns' | 'indexes' | 'keys' | 'ddl'>('columns')

  return (
    <div className="flex min-h-0 flex-1 flex-col overflow-hidden">
      <div className="flex shrink-0 flex-wrap items-center gap-3 border-b px-4 py-2">
        <Segmented label="Structure section" name="struct-view" value={view} options={VIEWS} onChange={setView} />
        <div className="flex-1" />
        {structure.row_estimate !== null && (
          <span className="text-xs text-muted">~{structure.row_estimate.toLocaleString()} rows</span>
        )}
        {structure.total_bytes !== null && (
          <span className="text-xs text-muted">{formatBytes(structure.total_bytes)}</span>
        )}
        <CopyButton text={() => structure.ddl} label="Copy DDL" />
      </div>
      <div className="min-h-0 flex-1 overflow-auto p-4">
        {view === 'columns' && (
          <table className="w-full border-collapse text-left">
            <thead>
              <tr className="border-b border-ink text-xs text-muted">
                <th className="py-1.5 pr-4 font-normal">Column</th>
                <th className="py-1.5 pr-4 font-normal">Type</th>
                <th className="py-1.5 pr-4 font-normal">Null</th>
                <th className="py-1.5 pr-4 font-normal">Default</th>
                <th className="py-1.5 font-normal">Keys</th>
              </tr>
            </thead>
            <tbody>
              {structure.columns.map((col) => (
                <tr key={col.name} className="border-b">
                  <td className="py-2 pr-4 font-mono font-medium">{col.name}</td>
                  <td className="py-2 pr-4 font-mono text-xs text-ink-2">{col.data_type}</td>
                  <td className="py-2 pr-4 text-xs text-muted">{col.nullable ? 'YES' : 'NO'}</td>
                  <td className="py-2 pr-4 font-mono text-xs text-muted">{col.default ?? '—'}</td>
                  <td className="py-2 text-xs">
                    {col.is_pk && <span className="mr-1 rounded bg-accent-wash px-1.5 py-0.5 font-medium">PK</span>}
                    {col.is_unique && <span className="mr-1 rounded bg-hover px-1.5 py-0.5">UNIQUE</span>}
                    {col.is_generated && <span className="rounded bg-hover px-1.5 py-0.5">GEN</span>}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}

        {view === 'indexes' && (
          <div className="grid gap-3">
            {!structure.indexes.length ? (
              <p className="text-muted">No indexes.</p>
            ) : (
              structure.indexes.map((idx) => (
                <div key={idx.name} className="rounded border bg-surface p-3">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="font-mono font-medium">{idx.name}</span>
                    {idx.primary && <span className="rounded bg-accent-wash px-1.5 py-0.5 text-xs">PRIMARY</span>}
                    {idx.unique && !idx.primary && <span className="rounded bg-hover px-1.5 py-0.5 text-xs">UNIQUE</span>}
                    <span className="text-xs text-muted">{idx.method}</span>
                    <span className="flex-1" />
                    <span className="text-xs text-muted">{formatBytes(idx.size_bytes)}</span>
                    {idx.scans !== null && (
                      <span className="text-xs text-muted">{idx.scans.toLocaleString()} scans</span>
                    )}
                  </div>
                  <pre className="mt-2 overflow-x-auto font-mono text-xs text-ink-2">{idx.definition}</pre>
                </div>
              ))
            )}
          </div>
        )}

        {view === 'keys' && (
          <div className="grid gap-5">
            <section>
              <h3 className="mb-2 font-medium">References (outgoing foreign keys)</h3>
              {!structure.foreign_keys.length ? (
                <p className="text-muted">None.</p>
              ) : (
                <ul className="grid gap-2">
                  {structure.foreign_keys.map((fk) => (
                    <li key={`${fk.name}-${fk.column}`} className="flex flex-wrap items-center gap-2 border-b pb-2">
                      <span className="font-mono font-medium">{fk.column}</span>
                      <span className="text-muted">→</span>
                      <Button
                        size="sm"
                        variant="quiet"
                        onClick={() => onJumpTable(fk.ref_schema, fk.ref_table)}
                      >
                        <span className="font-mono">
                          {fk.ref_schema}.{fk.ref_table}.{fk.ref_column}
                        </span>
                      </Button>
                      <span className="text-xs text-muted">
                        ON DELETE {fk.on_delete ?? 'NO ACTION'} · ON UPDATE {fk.on_update ?? 'NO ACTION'}
                      </span>
                    </li>
                  ))}
                </ul>
              )}
            </section>
            <section>
              <h3 className="mb-2 font-medium">Referenced by (incoming foreign keys)</h3>
              {!structure.referenced_by.length ? (
                <p className="text-muted">None.</p>
              ) : (
                <ul className="grid gap-2">
                  {structure.referenced_by.map((fk) => (
                    <li key={`${fk.name}-${fk.ref_table}-${fk.column}`} className="flex flex-wrap items-center gap-2 border-b pb-2">
                      <Button
                        size="sm"
                        variant="quiet"
                        onClick={() => onJumpTable(fk.ref_schema, fk.ref_table)}
                      >
                        <span className="font-mono">
                          {fk.ref_schema}.{fk.ref_table}.{fk.column}
                        </span>
                      </Button>
                      <span className="text-muted">→</span>
                      <span className="font-mono">{fk.ref_column}</span>
                    </li>
                  ))}
                </ul>
              )}
            </section>
            {structure.constraints.length > 0 && (
              <section>
                <h3 className="mb-2 font-medium">All constraints</h3>
                <ul className="grid gap-2">
                  {structure.constraints.map((con) => (
                    <li key={con.name} className="rounded border bg-surface p-2.5">
                      <p className="font-mono text-xs font-medium">
                        {con.name} <span className="text-muted">({con.kind})</span>
                      </p>
                      <p className="mt-1 font-mono text-xs text-ink-2">{con.definition}</p>
                    </li>
                  ))}
                </ul>
              </section>
            )}
          </div>
        )}

        {view === 'ddl' && (
          <pre className="overflow-auto rounded border bg-surface p-4 font-mono text-xs leading-5 whitespace-pre-wrap">
            {structure.ddl}
          </pre>
        )}
      </div>
    </div>
  )
}
