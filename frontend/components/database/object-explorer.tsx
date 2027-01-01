'use client'

import { useState } from 'react'
import { formatBytes } from '@/lib/db-format'
import { tip } from '@/lib/tip'
import type {
  DbColumnInfo,
  DbObjectKind,
  DbObjectSummary,
  DbSchemaObjects,
} from '@/lib/types'
import { Button } from '../ui/button'
import { inputClass, Select } from '../ui/field'
import { SidebarCollapseButton } from './resizable-sidebar'

const KIND_GROUPS: { kind: DbObjectKind; label: string; short: string }[] = [
  { kind: 'table', label: 'Tables', short: 'T' },
  { kind: 'view', label: 'Views', short: 'V' },
  { kind: 'materialized_view', label: 'Materialized views', short: 'MV' },
  { kind: 'sequence', label: 'Sequences', short: 'SQ' },
  { kind: 'function', label: 'Functions & routines', short: 'fn' },
  { kind: 'trigger', label: 'Triggers', short: 'TR' },
]

export function ObjectExplorer({
  engine,
  objects,
  schemaColumns,
  selectedObject,
  canSwitchDb,
  onSwitchDb,
  onRefresh,
  onOpenObject,
  onOpenQuickJump,
  onOpenSearchData,
  onOpenSchemaDiff,
  onOpenDesigner,
  onOpenTableAction,
  onGenerateSql,
  onCollapse,
}: {
  engine: string
  objects: DbSchemaObjects | null
  schemaColumns: Record<string, DbColumnInfo[]>
  selectedObject: { schema: string; name: string; kind: DbObjectKind; signature?: string | null } | null
  canSwitchDb: boolean
  onSwitchDb: (db: string) => void
  onRefresh: () => void
  onOpenObject: (obj: DbObjectSummary) => void
  onOpenQuickJump: () => void
  onOpenSearchData: () => void
  onOpenSchemaDiff: () => void
  onOpenDesigner: (schema: string, table: string) => void
  onOpenTableAction: (schema: string, name: string, kind: DbObjectKind) => void
  onGenerateSql: (schema: string, table: string, template: 'select' | 'insert' | 'update' | 'delete') => void
  onCollapse: () => void
}) {
  const [filter, setFilter] = useState('')
  const [openSchemas, setOpenSchemas] = useState<Record<string, boolean>>({})
  const [openGroups, setOpenGroups] = useState<Record<string, boolean>>({})
  const [openTables, setOpenTables] = useState<Record<string, boolean>>({})

  const wanted = filter.trim().toLowerCase()
  const schemas = objects?.schemas ?? []
  const allItems = objects?.objects ?? []

  function isSchemaOpen(schema: string, idx: number): boolean {
    if (wanted) return true
    if (schema in openSchemas) return Boolean(openSchemas[schema])
    return schema === 'public' || schema === objects?.database || idx === 0
  }

  function isGroupOpen(key: string, kind: DbObjectKind): boolean {
    if (wanted) return true
    if (key in openGroups) return Boolean(openGroups[key])
    return kind === 'table' || kind === 'view' || kind === 'materialized_view'
  }

  function toggleMap(setter: React.Dispatch<React.SetStateAction<Record<string, boolean>>>, key: string, cur: boolean) {
    setter((prev) => ({ ...prev, [key]: !cur }))
  }

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      {/* Database switcher + Quick Jump */}
      <div className="grid gap-1.5 border-b p-2">
        <div className="flex items-center justify-between gap-1.5">
          <span className="text-[11px] font-semibold text-muted">Schema</span>
          <SidebarCollapseButton label="Collapse schema sidebar" onClick={onCollapse} />
        </div>
        {objects && objects.databases.length > 1 && canSwitchDb && (
          <Select
            aria-label="Switch database"
            value={objects.database}
            onChange={(e) => onSwitchDb(e.target.value)}
            className="h-7! w-full font-mono text-xs"
          >
            {objects.databases.map((db) => (
              <option key={db} value={db}>
                {db}
              </option>
            ))}
          </Select>
        )}
        <div className="flex gap-1">
          <input
            aria-label="Filter schema objects"
            value={filter}
            onChange={(e) => setFilter(e.target.value)}
            placeholder="Filter…"
            className={`${inputClass} h-7! min-w-0 flex-1 font-mono text-xs`}
          />
          <Button
            size="sm"
            variant="quiet"
            {...tip('Search everywhere (Ctrl+K)')}
            onClick={onOpenQuickJump}
            className="shrink-0 px-1.5 font-mono text-[10px]"
          >
            ⌘K
          </Button>
        </div>
        <div className="flex gap-1">
          <Button size="sm" variant="quiet" onClick={onOpenSearchData} className="flex-1 text-[11px]">
            Find data
          </Button>
          <Button size="sm" variant="quiet" onClick={onOpenSchemaDiff} className="flex-1 text-[11px]">
            Schema diff
          </Button>
        </div>
      </div>

      {/* Collapsible DataGrip-style tree */}
      <div className="min-h-0 flex-1 overflow-x-hidden overflow-y-auto p-1.5 text-xs">
        {!schemas.length ? (
          <p className="p-2 text-muted">No schemas found.</p>
        ) : (
          <ul className="flex flex-col gap-0.5">
            {schemas.map((schema, sIdx) => {
              const sOpen = isSchemaOpen(schema, sIdx)
              const schemaItems = allItems.filter(
                (o) =>
                  o.schema_name === schema &&
                  (!wanted ||
                    o.name.toLowerCase().includes(wanted) ||
                    (o.table_name ?? '').toLowerCase().includes(wanted) ||
                    (schemaColumns[o.name] ?? []).some((c) => c.name.toLowerCase().includes(wanted))),
              )
              if (wanted && !schemaItems.length) return null
              return (
                <li key={schema} className="min-w-0">
                  <button
                    type="button"
                    onClick={() => toggleMap(setOpenSchemas, schema, sOpen)}
                    className="flex w-full min-w-0 items-center gap-1.5 rounded px-1.5 py-1 text-left font-medium hover:bg-hover"
                  >
                    <span className="w-3 shrink-0 text-center text-[10px] text-muted">{sOpen ? '▾' : '▸'}</span>
                    <span className="shrink-0 rounded bg-hover px-1 font-mono text-[9px] text-muted">S</span>
                    <span className="min-w-0 truncate font-mono">{schema}</span>
                    <span className="ml-auto shrink-0 text-[10px] tabular-nums text-muted">{schemaItems.length}</span>
                  </button>
                  {sOpen && (
                    <ul className="ml-3 mt-0.5 flex flex-col gap-0.5 border-l pl-1.5">
                      {KIND_GROUPS.map((grp) => {
                        const groupItems = schemaItems.filter((o) => o.kind === grp.kind)
                        if (!groupItems.length) return null
                        const gKey = `${schema}:${grp.kind}`
                        const gOpen = isGroupOpen(gKey, grp.kind)
                        return (
                          <li key={gKey} className="min-w-0">
                            <button
                              type="button"
                              onClick={() => toggleMap(setOpenGroups, gKey, gOpen)}
                              className="flex w-full min-w-0 items-center gap-1.5 rounded px-1.5 py-0.5 text-left text-[11px] text-ink-2 hover:bg-hover"
                            >
                              <span className="w-3 shrink-0 text-center text-[10px] text-muted">{gOpen ? '▾' : '▸'}</span>
                              <span className="min-w-0 truncate">{grp.label}</span>
                              <span className="ml-auto shrink-0 tabular-nums text-[10px] text-muted">{groupItems.length}</span>
                            </button>
                            {gOpen && (
                              <ul className="ml-3 mt-0.5 flex flex-col gap-0.5 border-l pl-1">
                                {groupItems.map((obj) => {
                                  const objKey = `${obj.schema_name}.${obj.name}.${obj.kind}.${obj.signature ?? ''}`
                                  const isSel =
                                    selectedObject?.schema === obj.schema_name &&
                                    selectedObject?.name === obj.name &&
                                    selectedObject?.kind === obj.kind &&
                                    (obj.kind !== 'function' || selectedObject?.signature === obj.signature)
                                  const isExpandable =
                                    obj.kind === 'table' || obj.kind === 'view' || obj.kind === 'materialized_view'
                                  const cols = isExpandable ? schemaColumns[obj.name] ?? [] : []
                                  const tOpen = Boolean(openTables[objKey])
                                  return (
                                    <li key={objKey} className="min-w-0">
                                      <div
                                        className={`group flex min-w-0 items-center gap-1 rounded px-1 py-0.5 ${
                                          isSel ? 'bg-accent-wash font-semibold' : 'hover:bg-hover'
                                        }`}
                                      >
                                        {isExpandable ? (
                                          <button
                                            type="button"
                                            aria-label={`Expand ${obj.name}`}
                                            onClick={() => toggleMap(setOpenTables, objKey, tOpen)}
                                            className="w-3 shrink-0 text-center text-[10px] text-muted hover:text-ink"
                                          >
                                            {tOpen ? '▾' : '▸'}
                                          </button>
                                        ) : (
                                          <span className="w-3 shrink-0" />
                                        )}
                                        <button
                                          type="button"
                                          onClick={() => onOpenObject(obj)}
                                          className="flex min-w-0 flex-1 items-center gap-1.5 text-left"
                                          {...tip(
                                            obj.kind === 'trigger' && obj.table_name
                                              ? `Trigger on ${obj.table_name}`
                                              : obj.kind === 'function' && obj.signature !== undefined
                                                ? `${obj.name}(${obj.signature ?? ''}) [${obj.language ?? 'sql'}]`
                                                : obj.row_estimate !== null
                                                  ? `~${obj.row_estimate.toLocaleString()} rows · ${formatBytes(obj.total_bytes)}`
                                                  : obj.name,
                                          )}
                                        >
                                          <span className="shrink-0 rounded bg-hover px-1 font-mono text-[9px] text-muted">
                                            {grp.short}
                                          </span>
                                          <span className="truncate font-mono">{obj.name}</span>
                                        </button>
                                        {obj.kind === 'table' && (
                                          <span className="shrink-0 text-[10px] tabular-nums text-muted group-hover:hidden">
                                            {obj.row_estimate !== null ? `~${obj.row_estimate}` : formatBytes(obj.total_bytes)}
                                          </span>
                                        )}
                                        {isExpandable && (
                                          <div className="hidden shrink-0 items-center gap-0.5 group-hover:flex">
                                            <button
                                              type="button"
                                              {...tip('Generate SELECT into console')}
                                              onClick={() => onGenerateSql(obj.schema_name, obj.name, 'select')}
                                              className="rounded px-1 text-[9px] text-link hover:bg-surface"
                                            >
                                              SQL
                                            </button>
                                            {obj.kind === 'table' && engine !== 'clickhouse' && (
                                              <button
                                                type="button"
                                                {...tip('Modify table (add/rename/drop column or index)')}
                                                onClick={() => onOpenDesigner(obj.schema_name, obj.name)}
                                                className="rounded px-1 text-[9px] text-link hover:bg-surface"
                                              >
                                                DDL
                                              </button>
                                            )}
                                            <button
                                              type="button"
                                              {...tip('Maintenance / actions')}
                                              onClick={() => onOpenTableAction(obj.schema_name, obj.name, obj.kind)}
                                              className="rounded px-1 text-[9px] text-muted hover:bg-surface hover:text-ink"
                                            >
                                              ⋯
                                            </button>
                                          </div>
                                        )}
                                        {obj.kind === 'sequence' && (
                                          <button
                                            type="button"
                                            {...tip('Reset sequence value')}
                                            onClick={() => onOpenTableAction(obj.schema_name, obj.name, obj.kind)}
                                            className="hidden shrink-0 rounded px-1 text-[9px] text-muted hover:bg-surface hover:text-ink group-hover:inline"
                                          >
                                            ⋯
                                          </button>
                                        )}
                                      </div>
                                      {tOpen && (
                                        <ul className="ml-4 mt-0.5 flex flex-col gap-0.5 border-l pl-2 text-[11px] text-muted">
                                          {!cols.length ? (
                                            <li className="py-0.5 italic">Open table to inspect columns</li>
                                          ) : (
                                            cols.map((col) => (
                                              <li key={col.name} className="flex min-w-0 items-center justify-between gap-1 py-0.5 font-mono">
                                                <span className="min-w-0 truncate text-ink-2">
                                                  {col.is_pk ? '🔑 ' : ''}
                                                  {col.name}
                                                </span>
                                                <span className="shrink-0 text-[9px]">{col.data_type}</span>
                                              </li>
                                            ))
                                          )}
                                        </ul>
                                      )}
                                    </li>
                                  )
                                })}
                              </ul>
                            )}
                          </li>
                        )
                      })}
                    </ul>
                  )}
                </li>
              )
            })}
          </ul>
        )}
      </div>

      <div className="border-t p-2">
        <Button size="sm" variant="quiet" className="w-full" onClick={onRefresh}>
          Refresh schema
        </Button>
      </div>
    </div>
  )
}
