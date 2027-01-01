'use client'

import { useMemo, useState } from 'react'
import type { DbColumnInfo, DbObjectSummary } from '@/lib/types'
import { Button } from '../ui/button'
import { Dialog } from '../ui/dialog'
import { inputClass } from '../ui/field'

export interface QuickJumpTarget {
  key: string
  label: string
  subtitle: string
  badge: string
  obj: DbObjectSummary
}

export function QuickJumpDialog({
  objects,
  schemaColumns,
  onSelect,
  onClose,
}: {
  objects: DbObjectSummary[]
  schemaColumns: Record<string, DbColumnInfo[]>
  onSelect: (obj: DbObjectSummary) => void
  onClose: () => void
}) {
  const [query, setQuery] = useState('')

  const items = useMemo<QuickJumpTarget[]>(() => {
    const out: QuickJumpTarget[] = objects.map((obj) => ({
      key: `${obj.schema_name}.${obj.name}.${obj.kind}.${obj.signature ?? ''}`,
      label: obj.name,
      subtitle: obj.table_name ? `${obj.schema_name} · on ${obj.table_name}` : obj.schema_name,
      badge: obj.kind === 'materialized_view' ? 'MV' : obj.kind === 'function' ? 'fn' : obj.kind.slice(0, 3),
      obj,
    }))
    // Also index columns so searching a column name jumps straight to its table!
    for (const [tableName, cols] of Object.entries(schemaColumns)) {
      const parent = objects.find((o) => o.name === tableName && (o.kind === 'table' || o.kind === 'view'))
      if (!parent) continue
      for (const col of cols) {
        out.push({
          key: `col:${parent.schema_name}.${tableName}.${col.name}`,
          label: `${tableName}.${col.name}`,
          subtitle: `Column · ${col.data_type}`,
          badge: 'col',
          obj: parent,
        })
      }
    }
    return out
  }, [objects, schemaColumns])

  const q = query.trim().toLowerCase()
  const matches = q
    ? items.filter((item) => item.label.toLowerCase().includes(q) || item.subtitle.toLowerCase().includes(q)).slice(0, 40)
    : items.slice(0, 30)

  return (
    <Dialog
      title="Search everywhere"
      onClose={onClose}
      footer={<Button onClick={onClose}>Close</Button>}
    >
      <div className="grid gap-3">
        <input
          autoFocus
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter' && matches[0]) {
              onSelect(matches[0].obj)
              onClose()
            }
          }}
          placeholder="Search tables, columns, views, functions, triggers…"
          className={`${inputClass} h-9 font-mono text-xs`}
        />
        <ul className="max-h-72 overflow-y-auto rounded border bg-surface">
          {!matches.length ? (
            <li className="p-3 text-xs text-muted">No matching objects.</li>
          ) : (
            matches.map((item) => (
              <li key={item.key} className="border-b last:border-b-0">
                <button
                  type="button"
                  onClick={() => {
                    onSelect(item.obj)
                    onClose()
                  }}
                  className="flex w-full items-center gap-2 px-3 py-2 text-left text-xs hover:bg-hover"
                >
                  <span className="shrink-0 rounded bg-hover px-1.5 py-0.5 font-mono text-[9px] uppercase text-muted">
                    {item.badge}
                  </span>
                  <span className="min-w-0 flex-1 truncate font-mono font-medium">{item.label}</span>
                  <span className="shrink-0 text-[11px] text-muted">{item.subtitle}</span>
                </button>
              </li>
            ))
          )}
        </ul>
      </div>
    </Dialog>
  )
}
