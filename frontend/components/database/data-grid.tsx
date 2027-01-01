'use client'

import { useEffect, useMemo, useRef, useState } from 'react'
import { copyText } from '@/lib/clipboard'
import {
  computeAggregates,
  formatAsciiTable,
  formatDelimited,
  formatDeleteSql,
  formatHtmlTable,
  formatInsertSql,
  formatJson,
  formatMarkdown,
  formatSelectInSql,
  formatUpdateSql,
} from '@/lib/db-format'
import type { StagedTableEdits } from '@/lib/db-drafts'
import { tip } from '@/lib/tip'
import type {
  DbColumnInfo,
  DbEngine,
  DbFilter,
  DbFilterOp,
  DbForeignKey,
  DbQueryResult,
  DbSort,
} from '@/lib/types'
import { Button } from '../ui/button'
import { Checkbox, inputClass, Select } from '../ui/field'
import { RowDrawer } from './row-drawer'

const OPS: { id: DbFilterOp; label: string }[] = [
  { id: '=', label: '=' },
  { id: '!=', label: '!=' },
  { id: 'ilike', label: 'ILIKE' },
  { id: 'like', label: 'LIKE' },
  { id: '>', label: '>' },
  { id: '>=', label: '>=' },
  { id: '<', label: '<' },
  { id: '<=', label: '<=' },
  { id: 'in', label: 'IN' },
  { id: 'not_in', label: 'NOT IN' },
  { id: 'is_null', label: 'IS NULL' },
  { id: 'is_not_null', label: 'IS NOT NULL' },
]

const PAGE_SIZES = [25, 50, 100, 250, 500, 1000]

function rowKeyOf(row: unknown[], colIndex: Map<string, number>, pk: string[], fallbackIdx: number): string {
  if (!pk.length) return `row-${fallbackIdx}`
  return JSON.stringify(pk.map((col) => row[colIndex.get(col) ?? -1] ?? null))
}

function rowObjectOf(columns: string[], row: unknown[]): Record<string, unknown> {
  return Object.fromEntries(columns.map((c, i) => [c, row[i] ?? null]))
}

function pkObjectOf(columns: string[], row: unknown[], pk: string[]): Record<string, unknown> {
  const map = new Map(columns.map((c, i) => [c, i]))
  return Object.fromEntries(pk.map((c) => [c, row[map.get(c) ?? -1] ?? null]))
}

function shortCell(val: unknown): string {
  if (val === null || val === undefined) return 'NULL'
  if (typeof val === 'object') return JSON.stringify(val)
  const text = String(val)
  return text.length > 120 ? `${text.slice(0, 120)}…` : text
}

function parseInlineValue(raw: string, dataType: string): unknown {
  const dt = dataType.toLowerCase()
  if (dt === 'boolean' || dt === 'bool') {
    if (raw === 'true' || raw === 't' || raw === '1') return true
    if (raw === 'false' || raw === 'f' || raw === '0') return false
    return raw
  }
  if (dt.includes('json')) {
    try {
      return JSON.parse(raw)
    } catch {
      return raw
    }
  }
  return raw
}

export function DataGrid({
  engine,
  schema,
  table,
  columns,
  pk,
  foreignKeys,
  rowEstimate,
  result,
  staged,
  readOnly,
  canEdit,
  filters,
  sorts,
  whereSql,
  offset,
  limit,
  loading,
  exactCount,
  counting,
  onApplyQuery,
  onPage,
  onPageSize,
  onRequestCount,
  onStageCell,
  onToggleDelete,
  onAddRow,
  onUpdateInsert,
  onRemoveInsert,
  onOpenExport,
  onOpenImport,
  onJumpFk,
}: {
  engine: DbEngine
  schema: string
  table: string
  columns: DbColumnInfo[]
  pk: string[]
  foreignKeys: DbForeignKey[]
  rowEstimate: number | null
  result: DbQueryResult
  staged: StagedTableEdits
  readOnly: boolean
  canEdit: boolean
  filters: DbFilter[]
  sorts: DbSort[]
  whereSql: string
  offset: number
  limit: number
  loading: boolean
  exactCount: number | null
  counting: boolean
  onApplyQuery: (next: { filters: DbFilter[]; sorts: DbSort[]; whereSql: string }) => void
  onPage: (nextOffset: number) => void
  onPageSize: (nextSize: number) => void
  onRequestCount: () => void
  onStageCell: (rowKey: string, pkObj: Record<string, unknown>, orig: Record<string, unknown>, col: string, val: unknown) => void
  onToggleDelete: (rowKey: string, pkObj: Record<string, unknown>, orig: Record<string, unknown>) => void
  onAddRow: (values: Record<string, unknown>) => void
  onUpdateInsert: (id: string, col: string, val: unknown) => void
  onRemoveInsert: (id: string) => void
  onOpenExport: () => void
  onOpenImport: () => void
  onJumpFk: (fk: DbForeignKey, value: unknown) => void
}) {
  const colNames = result.columns.map((c) => c.name)
  const colIndex = new Map(colNames.map((c, i) => [c, i]))
  const fkByCol = new Map(foreignKeys.map((fk) => [fk.column, fk]))
  const [selected, setSelected] = useState<Set<number>>(new Set())
  const [copyMsg, setCopyMsg] = useState<string | null>(null)
  const [drawerIdx, setDrawerIdx] = useState<number | null>(null)
  const [filterCol, setFilterCol] = useState(colNames[0] ?? '')
  const [filterOp, setFilterOp] = useState<DbFilterOp>('=')
  const [filterVal, setFilterVal] = useState('')
  const [rawWhere, setRawWhere] = useState(whereSql)
  const [showRawWhere, setShowRawWhere] = useState(Boolean(whereSql))
  const [hiddenCols, setHiddenCols] = useState<Set<string>>(new Set())
  const [pinnedCols, setPinnedCols] = useState<Set<string>>(new Set())
  const [colWidths, setColWidths] = useState<Record<string, number>>({})
  const [showColPicker, setShowColPicker] = useState(false)
  const [transposed, setTransposed] = useState(false)
  const [pageJump, setPageJump] = useState('')
  const [activeCell, setActiveCell] = useState<{ row: number; col: number } | null>(null)
  const [rangeAnchor, setRangeAnchor] = useState<{ row: number; col: number } | null>(null)
  const [editingCell, setEditingCell] = useState<{ row: number; col: number; text: string } | null>(null)
  const [ctxMenu, setCtxMenu] = useState<{ x: number; y: number; rowIdx: number; colIdx: number } | null>(null)
  const editInputRef = useRef<HTMLInputElement>(null)

  useEffect(() => {
    if (editingCell && editInputRef.current) {
      editInputRef.current.focus()
      editInputRef.current.select()
    }
  }, [editingCell])

  useEffect(() => {
    if (!ctxMenu) return
    const close = () => setCtxMenu(null)
    window.addEventListener('click', close)
    window.addEventListener('scroll', close, true)
    return () => {
      window.removeEventListener('click', close)
      window.removeEventListener('scroll', close, true)
    }
  }, [ctxMenu])

  const visibleCols = useMemo(() => {
    const kept = result.columns
      .map((col, idx) => ({ col, idx }))
      .filter(({ col }) => !hiddenCols.has(col.name))
    return [
      ...kept.filter(({ col }) => pinnedCols.has(col.name)),
      ...kept.filter(({ col }) => !pinnedCols.has(col.name)),
    ]
  }, [result.columns, hiddenCols, pinnedCols])

  const targetRows = selected.size ? result.rows.filter((_, idx) => selected.has(idx)) : result.rows
  const editable = !readOnly && canEdit && pk.length > 0

  const effectiveTotal = exactCount ?? result.total_count
  const currentPage = Math.floor(offset / limit) + 1
  const totalPages = effectiveTotal !== null ? Math.max(1, Math.ceil(effectiveTotal / limit)) : null

  const aggregateValues = useMemo(() => {
    if (rangeAnchor && activeCell) {
      const r0 = Math.min(rangeAnchor.row, activeCell.row)
      const r1 = Math.max(rangeAnchor.row, activeCell.row)
      const c0 = Math.min(rangeAnchor.col, activeCell.col)
      const c1 = Math.max(rangeAnchor.col, activeCell.col)
      if (r1 > r0 || c1 > c0) {
        const vals: unknown[] = []
        for (let r = r0; r <= r1; r++) {
          const row = result.rows[r]
          if (!row) continue
          for (let c = c0; c <= c1; c++) {
            const vCol = visibleCols[c]
            if (vCol) vals.push(row[vCol.idx])
          }
        }
        return vals
      }
    }
    return []
  }, [rangeAnchor, activeCell, result.rows, visibleCols])

  const aggregates = useMemo(
    () => (aggregateValues.length > 1 ? computeAggregates(aggregateValues) : null),
    [aggregateValues],
  )

  function flash(msg: string) {
    setCopyMsg(msg)
    setTimeout(() => setCopyMsg(null), 2000)
  }

  function effectiveValue(row: unknown[], rowIdx: number, colName: string, colIdx: number): unknown {
    const rk = rowKeyOf(row, colIndex, pk, rowIdx)
    const upd = staged.updates[rk]
    return upd && colName in upd.changes ? upd.changes[colName] : row[colIdx]
  }

  function beginInlineEdit(rowIdx: number, visColIdx: number) {
    if (!editable) {
      setDrawerIdx(rowIdx)
      return
    }
    const vCol = visibleCols[visColIdx]
    const row = result.rows[rowIdx]
    if (!vCol || !row) return
    const meta = columns.find((c) => c.name === vCol.col.name)
    if (meta?.is_generated) {
      flash('Generated column cannot be edited')
      return
    }
    const val = effectiveValue(row, rowIdx, vCol.col.name, vCol.idx)
    if (val !== null && typeof val === 'object') {
      // Open Value Editor drawer for JSON/objects.
      setDrawerIdx(rowIdx)
      return
    }
    setActiveCell({ row: rowIdx, col: visColIdx })
    setEditingCell({ row: rowIdx, col: visColIdx, text: val === null || val === undefined ? '' : String(val) })
  }

  function commitInlineEdit(overrideVal?: unknown, moveCol?: number) {
    if (!editingCell) return
    const vCol = visibleCols[editingCell.col]
    const row = result.rows[editingCell.row]
    if (vCol && row) {
      const rk = rowKeyOf(row, colIndex, pk, editingCell.row)
      const orig = rowObjectOf(colNames, row)
      const pkObj = pkObjectOf(colNames, row, pk)
      const val =
        overrideVal !== undefined ? overrideVal : parseInlineValue(editingCell.text, vCol.col.data_type)
      onStageCell(rk, pkObj, orig, vCol.col.name, val)
    }
    const { row: r, col: c } = editingCell
    setEditingCell(null)
    if (moveCol !== undefined) {
      const nextCol = c + moveCol
      if (nextCol >= 0 && nextCol < visibleCols.length) {
        setActiveCell({ row: r, col: nextCol })
      }
    }
  }

  function startResize(colName: string, startX: number, initialWidth: number) {
    const onMove = (ev: MouseEvent) => {
      const width = Math.max(72, Math.min(600, initialWidth + (ev.clientX - startX)))
      setColWidths((prev) => ({ ...prev, [colName]: width }))
    }
    const onUp = () => {
      window.removeEventListener('mousemove', onMove)
      window.removeEventListener('mouseup', onUp)
    }
    window.addEventListener('mousemove', onMove)
    window.addEventListener('mouseup', onUp)
  }

  function cloneRow(rowIdx: number) {
    const row = result.rows[rowIdx]
    if (!row) return
    const values: Record<string, unknown> = {}
    for (const c of result.columns) {
      const meta = columns.find((m) => m.name === c.name)
      if (meta?.is_generated || meta?.default?.includes('nextval(')) continue
      values[c.name] = row[colIndex.get(c.name) ?? -1] ?? null
    }
    onAddRow(values)
    flash('Row duplicated into pending inserts')
  }

  async function doCopy(kind: string) {
    let text = ''
    const meta = columns.length
      ? columns
      : result.columns.map((c) => ({ ...c, nullable: true, is_pk: false, is_unique: false, is_generated: false, default: null, comment: null }))
    const genCols = meta.filter((c) => c.is_generated).map((c) => c.name)
    switch (kind) {
      case 'insert':
        text = formatInsertSql(schema, table, colNames, targetRows, { engine, excludeColumns: genCols })
        break
      case 'insert-batch':
        text = formatInsertSql(schema, table, colNames, targetRows, { engine, batchSize: 100, excludeColumns: genCols })
        break
      case 'insert-conflict':
        text = formatInsertSql(schema, table, colNames, targetRows, { engine, batchSize: 50, onConflictNothing: true, excludeColumns: genCols })
        break
      case 'update':
        text = formatUpdateSql(schema, table, colNames, pk, targetRows, engine)
        break
      case 'delete':
        text = formatDeleteSql(schema, table, colNames, pk, targetRows, engine)
        break
      case 'select-in': {
        const keyCol = pk[0] ?? colNames[0] ?? ''
        const idx = colIndex.get(keyCol) ?? 0
        text = formatSelectInSql(schema, table, keyCol, targetRows.map((r) => r[idx]), engine)
        break
      }
      case 'csv':
        text = formatDelimited(colNames, targetRows, { delimiter: ',', neutralizeFormulas: true })
        break
      case 'csv-raw':
        text = formatDelimited(colNames, targetRows, { delimiter: ',', neutralizeFormulas: false })
        break
      case 'tsv':
        text = formatDelimited(colNames, targetRows, { delimiter: '\t', neutralizeFormulas: true })
        break
      case 'md':
        text = formatMarkdown(colNames, targetRows)
        break
      case 'html':
        text = formatHtmlTable(colNames, targetRows)
        break
      case 'ascii':
        text = formatAsciiTable(colNames, targetRows)
        break
      case 'json':
        text = formatJson(colNames, targetRows, false)
        break
      case 'jsonl':
        text = formatJson(colNames, targetRows, true)
        break
    }
    if (!text) return flash('Nothing to copy')
    const ok = await copyText(text)
    flash(ok ? `Copied ${targetRows.length} row${targetRows.length === 1 ? '' : 's'} as ${kind}` : 'Copy failed')
  }

  function toggleSort(col: string, multi: boolean) {
    const existing = sorts.find((s) => s.column === col)
    let next: DbSort[]
    if (!existing) next = multi ? [...sorts, { column: col, direction: 'asc' }] : [{ column: col, direction: 'asc' }]
    else if (existing.direction === 'asc') next = sorts.map((s) => (s.column === col ? { ...s, direction: 'desc' } : s))
    else next = sorts.filter((s) => s.column !== col)
    onApplyQuery({ filters, sorts: next, whereSql: rawWhere })
  }

  function addFilter() {
    if (!filterCol) return
    const nextFilter: DbFilter =
      filterOp === 'is_null' || filterOp === 'is_not_null'
        ? { column: filterCol, op: filterOp }
        : { column: filterCol, op: filterOp, value: filterVal }
    setFilterVal('')
    onApplyQuery({ filters: [...filters, nextFilter], sorts, whereSql: rawWhere })
  }

  function handleGridKeyDown(event: React.KeyboardEvent) {
    if (editingCell || !activeCell) return
    const { row, col } = activeCell
    if (event.key === 'Enter' || event.key === 'F2') {
      event.preventDefault()
      beginInlineEdit(row, col)
    } else if (event.key === 'ArrowDown' && row + 1 < result.rows.length) {
      event.preventDefault()
      setActiveCell({ row: row + 1, col })
      if (!event.shiftKey) setRangeAnchor({ row: row + 1, col })
    } else if (event.key === 'ArrowUp' && row > 0) {
      event.preventDefault()
      setActiveCell({ row: row - 1, col })
      if (!event.shiftKey) setRangeAnchor({ row: row - 1, col })
    } else if (event.key === 'ArrowRight' && col + 1 < visibleCols.length) {
      event.preventDefault()
      setActiveCell({ row, col: col + 1 })
      if (!event.shiftKey) setRangeAnchor({ row, col: col + 1 })
    } else if (event.key === 'ArrowLeft' && col > 0) {
      event.preventDefault()
      setActiveCell({ row, col: col - 1 })
      if (!event.shiftKey) setRangeAnchor({ row, col: col - 1 })
    } else if (event.key === 'Tab') {
      event.preventDefault()
      const next = event.shiftKey ? col - 1 : col + 1
      if (next >= 0 && next < visibleCols.length) {
        setActiveCell({ row, col: next })
        setRangeAnchor({ row, col: next })
      }
    }
  }

  function jumpToPage(event: React.FormEvent) {
    event.preventDefault()
    const num = Number(pageJump)
    if (!Number.isInteger(num) || num < 1) return
    if (totalPages !== null && num > totalPages) return
    onPage((num - 1) * limit)
    setPageJump('')
  }

  return (
    <div className="flex min-h-0 flex-1 flex-col overflow-hidden">
      {/* Responsive filter & action toolbar */}
      <div className="flex shrink-0 flex-wrap items-center gap-1.5 border-b px-3 py-2">
        <div className="flex flex-wrap items-center gap-1.5">
          <Select
            aria-label="Filter column"
            value={filterCol}
            onChange={(e) => setFilterCol(e.target.value)}
            className="h-7! w-32"
          >
            {colNames.map((name) => (
              <option key={name} value={name}>
                {name}
              </option>
            ))}
          </Select>
          <Select
            aria-label="Filter operator"
            value={filterOp}
            onChange={(e) => setFilterOp(e.target.value as DbFilterOp)}
            className="h-7! w-24"
          >
            {OPS.map((op) => (
              <option key={op.id} value={op.id}>
                {op.label}
              </option>
            ))}
          </Select>
          {filterOp !== 'is_null' && filterOp !== 'is_not_null' && (
            <input
              aria-label="Filter value"
              value={filterVal}
              onChange={(e) => setFilterVal(e.target.value)}
              onKeyDown={(e) => e.key === 'Enter' && addFilter()}
              placeholder={filterOp === 'in' ? 'a, b, c' : filterOp === 'ilike' ? '%text%' : 'Value'}
              className={`${inputClass} h-7! w-36 font-mono`}
            />
          )}
          <Button size="sm" onClick={addFilter}>
            Filter
          </Button>
          <Button size="sm" variant="quiet" onClick={() => setShowRawWhere((v) => !v)}>
            WHERE
          </Button>
        </div>
        <span className="flex-1" />
        <div className="flex flex-wrap items-center gap-1.5">
          <Button
            size="sm"
            variant={transposed ? 'primary' : 'quiet'}
            {...tip('Toggle transposed / record view')}
            onClick={() => setTransposed((v) => !v)}
          >
            {transposed ? 'Grid' : 'Transpose'}
          </Button>
          <Button size="sm" variant="quiet" onClick={() => setShowColPicker((v) => !v)}>
            Columns
          </Button>
          <Select
            aria-label="Copy rows as"
            value=""
            onChange={(e) => {
              if (e.target.value) void doCopy(e.target.value)
              e.target.value = ''
            }}
            className="h-7! w-36"
          >
            <option value="">Copy {selected.size ? `${selected.size}` : 'page'} as…</option>
            <option value="insert">INSERT (1/row)</option>
            <option value="insert-batch">INSERT (batched)</option>
            <option value="insert-conflict">INSERT ON CONFLICT</option>
            {pk.length > 0 && <option value="update">UPDATE</option>}
            {pk.length > 0 && <option value="delete">DELETE</option>}
            <option value="select-in">SELECT … WHERE IN</option>
            <option value="csv">CSV (safe)</option>
            <option value="csv-raw">CSV (raw)</option>
            <option value="tsv">TSV (Excel)</option>
            <option value="md">Markdown table</option>
            <option value="html">HTML table</option>
            <option value="ascii">Pretty ASCII</option>
            <option value="json">JSON</option>
            <option value="jsonl">JSON Lines</option>
          </Select>
          <Button size="sm" onClick={onOpenExport}>
            Export
          </Button>
          <Button size="sm" variant="quiet" blocked={readOnly ? 'switch to Read/Write first' : null} onClick={onOpenImport}>
            Import
          </Button>
          {editable && (
            <Button
              size="sm"
              onClick={() => {
                const defaults: Record<string, unknown> = {}
                for (const col of columns) {
                  if (col.is_generated || col.default?.includes('nextval(')) continue
                  defaults[col.name] = col.nullable ? null : ''
                }
                onAddRow(defaults)
              }}
            >
              + Row
            </Button>
          )}
        </div>
      </div>

      {/* Active filter chips, WHERE, column picker */}
      {(filters.length > 0 || showRawWhere || showColPicker || copyMsg) && (
        <div className="flex shrink-0 flex-wrap items-center gap-2 border-b bg-raised px-3 py-1.5 text-xs">
          {filters.map((f, i) => (
            <span key={`${f.column}-${i}`} className="inline-flex items-center gap-1 rounded bg-hover px-2 py-0.5 font-mono">
              {f.column} {f.op} {f.value !== undefined ? String(f.value) : ''}
              <button
                type="button"
                aria-label="Remove filter"
                onClick={() => onApplyQuery({ filters: filters.filter((_, idx) => idx !== i), sorts, whereSql: rawWhere })}
                className="ml-1 text-muted hover:text-ink"
              >
                ×
              </button>
            </span>
          ))}
          {showRawWhere && (
            <div className="flex flex-wrap items-center gap-1.5">
              <span className="font-mono text-muted">WHERE</span>
              <input
                value={rawWhere}
                onChange={(e) => setRawWhere(e.target.value)}
                onKeyDown={(e) => e.key === 'Enter' && onApplyQuery({ filters, sorts, whereSql: rawWhere })}
                placeholder="status = 'paid'"
                className={`${inputClass} h-6! w-60 font-mono text-xs`}
              />
              <Button size="sm" onClick={() => onApplyQuery({ filters, sorts, whereSql: rawWhere })}>
                Apply
              </Button>
            </div>
          )}
          {showColPicker && (
            <div className="flex flex-wrap items-center gap-3">
              {colNames.map((name) => (
                <span key={name} className="inline-flex items-center gap-1 font-mono">
                  <label className="inline-flex items-center gap-1">
                    <Checkbox
                      checked={!hiddenCols.has(name)}
                      onChange={() => {
                        const next = new Set(hiddenCols)
                        if (next.has(name)) next.delete(name)
                        else next.add(name)
                        setHiddenCols(next)
                      }}
                    />
                    {name}
                  </label>
                  <button
                    type="button"
                    {...tip(pinnedCols.has(name) ? 'Unpin column' : 'Pin column left')}
                    onClick={() => {
                      const next = new Set(pinnedCols)
                      if (next.has(name)) next.delete(name)
                      else next.add(name)
                      setPinnedCols(next)
                    }}
                    className={`rounded px-1 text-[9px] ${pinnedCols.has(name) ? 'bg-accent-wash font-semibold' : 'text-muted hover:bg-hover'}`}
                  >
                    {pinnedCols.has(name) ? 'Pinned' : 'Pin'}
                  </button>
                </span>
              ))}
            </div>
          )}
          {copyMsg && <span className="ml-auto font-medium text-link">{copyMsg}</span>}
        </div>
      )}

      {/* Grid OR Transposed View */}
      {transposed ? (
        <div className={`min-h-0 flex-1 overflow-auto ${loading ? 'opacity-60' : ''}`}>
          <table className="w-full min-w-max border-collapse text-left text-xs">
            <thead className="sticky top-0 z-10 border-b border-ink bg-raised">
              <tr>
                <th className="w-44 px-3 py-1.5 font-semibold">Column</th>
                {result.rows.map((_, rIdx) => (
                  <th key={rIdx} className="border-l px-3 py-1.5 font-mono text-muted">
                    Row #{offset + rIdx + 1}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {visibleCols.map(({ col, idx }) => (
                <tr key={col.name} className="border-b hover:bg-hover/60">
                  <th className="sticky left-0 bg-raised px-3 py-1.5 font-mono font-semibold">
                    {col.name} <span className="font-normal text-[10px] text-muted">{col.data_type}</span>
                  </th>
                  {result.rows.map((row, rIdx) => {
                    const val = effectiveValue(row, rIdx, col.name, idx)
                    return (
                      <td key={rIdx} className="max-w-[260px] truncate border-l px-3 py-1.5 font-mono">
                        {val === null || val === undefined ? (
                          <span className="rounded bg-hover px-1 text-[10px] text-muted">NULL</span>
                        ) : (
                          shortCell(val)
                        )}
                      </td>
                    )
                  })}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <div
          tabIndex={0}
          onKeyDown={handleGridKeyDown}
          className={`min-h-0 flex-1 overflow-auto outline-none ${loading ? 'opacity-60' : ''}`}
        >
          <table className="w-full min-w-max border-collapse text-left text-xs">
            <thead className="sticky top-0 z-10 border-b border-ink bg-raised">
              <tr>
                <th className="w-9 px-2 py-1.5">
                  <Checkbox
                    aria-label="Select all rows"
                    checked={result.rows.length > 0 && selected.size === result.rows.length}
                    indeterminate={selected.size > 0 && selected.size < result.rows.length}
                    onChange={(e) =>
                      setSelected(e.target.checked ? new Set(result.rows.map((_, i) => i)) : new Set())
                    }
                  />
                </th>
                <th className="w-20 px-2 py-1.5 font-normal text-muted">Row</th>
                {visibleCols.map(({ col }) => {
                  const sort = sorts.find((s) => s.column === col.name)
                  const isPk = pk.includes(col.name)
                  const isPinned = pinnedCols.has(col.name)
                  const width = colWidths[col.name]
                  return (
                    <th
                      key={col.name}
                      style={width ? { width, minWidth: width, maxWidth: width } : undefined}
                      className={`relative border-l px-2.5 py-1.5 font-normal ${isPinned ? 'sticky left-0 z-20 bg-raised' : ''}`}
                    >
                      <button
                        type="button"
                        onClick={(e) => toggleSort(col.name, e.shiftKey)}
                        {...tip(`${col.data_type} — click to sort (Shift+Click multi-sort)`)}
                        className="flex w-full items-center gap-1.5 pr-2 text-left hover:text-ink"
                      >
                        <span className="truncate font-mono font-semibold text-ink">{col.name}</span>
                        {isPk && <span className="shrink-0 rounded bg-accent-wash px-1 text-[9px]">PK</span>}
                        {isPinned && <span className="shrink-0 text-[9px] text-link">📌</span>}
                        <span className="shrink-0 font-mono text-[10px] text-muted">{col.data_type}</span>
                        {sort && <span className="shrink-0 text-link">{sort.direction === 'asc' ? '↑' : '↓'}</span>}
                      </button>
                      <span
                        role="separator"
                        aria-orientation="vertical"
                        onMouseDown={(e) => {
                          e.preventDefault()
                          startResize(col.name, e.clientX, (e.currentTarget.parentElement?.offsetWidth ?? 140))
                        }}
                        className="absolute inset-y-0 right-0 w-1.5 cursor-col-resize hover:bg-link/40"
                      />
                    </th>
                  )
                })}
              </tr>
            </thead>
            <tbody>
              {staged.inserts.map((ins) => (
                <tr key={ins.id} className="border-b bg-accent-wash/40">
                  <td className="px-2 py-1.5 text-[10px] font-semibold">NEW</td>
                  <td className="px-2 py-1.5">
                    <button type="button" onClick={() => onRemoveInsert(ins.id)} className="text-red hover:underline">
                      Remove
                    </button>
                  </td>
                  {visibleCols.map(({ col }) => {
                    const val = ins.values[col.name]
                    const meta = columns.find((c) => c.name === col.name)
                    const auto = Boolean(meta?.is_generated || meta?.default?.includes('nextval('))
                    return (
                      <td key={col.name} className="border-l px-1.5 py-1 font-mono">
                        {auto ? (
                          <span className="px-1 text-[10px] text-muted">auto</span>
                        ) : (
                          <input
                            aria-label={`New row ${col.name}`}
                            value={val === null || val === undefined ? '' : String(val)}
                            placeholder={meta?.nullable ? 'NULL' : col.name}
                            onChange={(e) => {
                              const next = e.target.value
                              onUpdateInsert(ins.id, col.name, next === '' && meta?.nullable ? null : next)
                            }}
                            className={`${inputClass} h-6! min-w-20 px-1.5 font-mono text-xs`}
                          />
                        )}
                      </td>
                    )
                  })}
                </tr>
              ))}
              {result.rows.map((row, rowIdx) => {
                const rk = rowKeyOf(row, colIndex, pk, rowIdx)
                const orig = rowObjectOf(colNames, row)
                const pkObj = pkObjectOf(colNames, row, pk)
                const upd = staged.updates[rk]
                const isDeleted = Boolean(staged.deletes[rk])
                return (
                  <tr
                    key={rk}
                    className={`border-b hover:bg-hover/60 ${isDeleted ? 'bg-red/10 line-through opacity-75' : ''}`}
                  >
                    <td className="px-2 py-1">
                      <Checkbox
                        aria-label={`Select row ${rowIdx + 1}`}
                        checked={selected.has(rowIdx)}
                        onChange={(e) => {
                          const next = new Set(selected)
                          if (e.target.checked) next.add(rowIdx)
                          else next.delete(rowIdx)
                          setSelected(next)
                        }}
                      />
                    </td>
                    <td className="whitespace-nowrap px-2 py-1">
                      <button
                        type="button"
                        onClick={() => setDrawerIdx(rowIdx)}
                        className="mr-1.5 text-link hover:underline"
                      >
                        Edit
                      </button>
                      {editable && (
                        <button
                          type="button"
                          onClick={() => onToggleDelete(rk, pkObj, orig)}
                          className="text-red hover:underline"
                        >
                          {isDeleted ? 'Undo' : 'Del'}
                        </button>
                      )}
                    </td>
                    {visibleCols.map(({ col, idx }, visColIdx) => {
                      const dirty = upd && col.name in upd.changes
                      const val = dirty ? upd.changes[col.name] : row[idx]
                      const fk = fkByCol.get(col.name)
                      const isEditing = editingCell?.row === rowIdx && editingCell?.col === visColIdx
                      const isActive = activeCell?.row === rowIdx && activeCell?.col === visColIdx
                      const inRange = Boolean(
                        rangeAnchor &&
                          activeCell &&
                          rowIdx >= Math.min(rangeAnchor.row, activeCell.row) &&
                          rowIdx <= Math.max(rangeAnchor.row, activeCell.row) &&
                          visColIdx >= Math.min(rangeAnchor.col, activeCell.col) &&
                          visColIdx <= Math.max(rangeAnchor.col, activeCell.col) &&
                          (rangeAnchor.row !== activeCell.row || rangeAnchor.col !== activeCell.col),
                      )
                      const isPinned = pinnedCols.has(col.name)
                      const width = colWidths[col.name]
                      return (
                        <td
                          key={col.name}
                          style={width ? { width, minWidth: width, maxWidth: width } : undefined}
                          onClick={(e) => {
                            setActiveCell({ row: rowIdx, col: visColIdx })
                            if (!e.shiftKey) setRangeAnchor({ row: rowIdx, col: visColIdx })
                          }}
                          onDoubleClick={() => beginInlineEdit(rowIdx, visColIdx)}
                          onContextMenu={(e) => {
                            e.preventDefault()
                            setActiveCell({ row: rowIdx, col: visColIdx })
                            setCtxMenu({
                              x: Math.min(e.clientX, window.innerWidth - 220),
                              y: Math.min(e.clientY, window.innerHeight - 320),
                              rowIdx,
                              colIdx: visColIdx,
                            })
                          }}
                          className={`max-w-[320px] truncate border-l px-2.5 py-1.5 font-mono ${
                            dirty ? 'bg-amber-wash' : inRange ? 'bg-accent-wash/40' : isPinned ? 'bg-surface' : ''
                          } ${isActive ? 'outline outline-1 outline-offset-[-1px] outline-link' : ''} ${
                            isPinned ? 'sticky left-0 z-10' : ''
                          }`}
                        >
                          {isEditing ? (
                            <div className="flex items-center gap-1">
                              {col.data_type.toLowerCase() === 'boolean' || col.data_type.toLowerCase() === 'bool' ? (
                                <select
                                  aria-label={`Edit ${col.name}`}
                                  autoFocus
                                  value={editingCell.text}
                                  onChange={(e) => {
                                    const next = e.target.value
                                    commitInlineEdit(next === '__NULL__' ? null : next === 'true')
                                  }}
                                  onBlur={() => setEditingCell(null)}
                                  className={`${inputClass} h-6! px-1 font-mono text-xs`}
                                >
                                  <option value="true">true</option>
                                  <option value="false">false</option>
                                  <option value="__NULL__">NULL</option>
                                </select>
                              ) : (
                                <>
                                  <input
                                    ref={editInputRef}
                                    aria-label={`Edit ${col.name}`}
                                    value={editingCell.text}
                                    onChange={(e) => setEditingCell({ ...editingCell, text: e.target.value })}
                                    onKeyDown={(e) => {
                                      if (e.key === 'Enter') {
                                        e.preventDefault()
                                        commitInlineEdit()
                                      } else if (e.key === 'Escape') {
                                        e.preventDefault()
                                        setEditingCell(null)
                                      } else if (e.key === 'Tab') {
                                        e.preventDefault()
                                        commitInlineEdit(undefined, e.shiftKey ? -1 : 1)
                                      }
                                    }}
                                    onBlur={() => commitInlineEdit()}
                                    className={`${inputClass} h-6! min-w-20 flex-1 px-1.5 font-mono text-xs`}
                                  />
                                  <button
                                    type="button"
                                    onMouseDown={(e) => {
                                      e.preventDefault()
                                      commitInlineEdit(null)
                                    }}
                                    {...tip('Set cell to NULL')}
                                    className="rounded border px-1 text-[9px] text-muted hover:bg-hover hover:text-ink"
                                  >
                                    NULL
                                  </button>
                                </>
                              )}
                            </div>
                          ) : val === null || val === undefined ? (
                            <span className="rounded bg-hover px-1 text-[10px] text-muted">NULL</span>
                          ) : val === '' ? (
                            <span className="italic text-muted">(empty)</span>
                          ) : (
                            <span>
                              {shortCell(val)}
                              {fk && (
                                <button
                                  type="button"
                                  {...tip(`Jump to ${fk.ref_schema}.${fk.ref_table}.${fk.ref_column}`)}
                                  onClick={(e) => {
                                    e.stopPropagation()
                                    onJumpFk(fk, val)
                                  }}
                                  className="ml-1.5 text-[10px] text-link hover:underline"
                                >
                                  ↗
                                </button>
                              )}
                            </span>
                          )}
                        </td>
                      )
                    })}
                  </tr>
                )
              })}
              {!result.rows.length && !staged.inserts.length && (
                <tr>
                  <td colSpan={visibleCols.length + 2} className="px-4 py-8 text-center text-muted">
                    No rows match this view.
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      )}

      {/* Quick aggregates bar (when multiple cells selected via Shift+Click) */}
      {aggregates && (
        <div className="flex shrink-0 flex-wrap items-center gap-3 border-t bg-accent-wash/30 px-3 py-1 font-mono text-[11px]">
          <span><strong>{aggregates.count}</strong> cells</span>
          <span>Non-null: {aggregates.nonNull}</span>
          <span>Distinct: {aggregates.distinct}</span>
          {aggregates.sum !== null && (
            <>
              <span>Sum: <strong>{aggregates.sum.toLocaleString()}</strong></span>
              <span>Avg: <strong>{aggregates.avg?.toLocaleString()}</strong></span>
              <span>Min: {aggregates.min?.toLocaleString()}</span>
              <span>Max: {aggregates.max?.toLocaleString()}</span>
            </>
          )}
        </div>
      )}

      {/* DataGrip-style Pagination & Smart Count bar */}
      <div className="flex shrink-0 flex-wrap items-center gap-2 border-t bg-raised px-3 py-1.5 text-xs text-muted">
        <span className="tabular-nums">
          {result.row_count} row{result.row_count === 1 ? '' : 's'}
          {effectiveTotal !== null
            ? ` of ${effectiveTotal.toLocaleString()}`
            : rowEstimate !== null
              ? ` (~${rowEstimate.toLocaleString()} est.)`
              : ''}
          {' · '}
          {result.duration_ms} ms
        </span>
        <Button
          size="sm"
          variant="quiet"
          busy={counting}
          onClick={onRequestCount}
          {...tip('Run SELECT COUNT(*) for the exact total matching rows')}
        >
          {effectiveTotal !== null ? 'Recount' : 'Count rows'}
        </Button>
        {!pk.length && canEdit && <span className="text-amber">No primary key — read only</span>}
        <span className="flex-1" />
        <label className="inline-flex items-center gap-1">
          <span>Page size</span>
          <Select
            aria-label="Page size"
            value={String(limit)}
            onChange={(e) => onPageSize(Number(e.target.value))}
            className="h-6! w-20"
          >
            {PAGE_SIZES.map((sz) => (
              <option key={sz} value={String(sz)}>
                {sz}
              </option>
            ))}
          </Select>
        </label>
        <form onSubmit={jumpToPage} className="inline-flex items-center gap-1">
          <span>Page</span>
          <input
            aria-label="Jump to page"
            value={pageJump}
            onChange={(e) => setPageJump(e.target.value)}
            placeholder={String(currentPage)}
            className={`${inputClass} h-6! w-12 px-1 text-center font-mono text-xs`}
          />
          {totalPages !== null && <span>/ {totalPages.toLocaleString()}</span>}
        </form>
        <Button size="sm" variant="quiet" disabled={offset === 0} onClick={() => onPage(0)}>
          «
        </Button>
        <Button size="sm" variant="quiet" disabled={offset === 0} onClick={() => onPage(Math.max(0, offset - limit))}>
          Prev
        </Button>
        <Button size="sm" variant="quiet" disabled={!result.has_more} onClick={() => onPage(offset + limit)}>
          Next
        </Button>
      </div>

      {/* Right-click context menu */}
      {ctxMenu && (() => {
        const row = result.rows[ctxMenu.rowIdx]
        const vCol = visibleCols[ctxMenu.colIdx]
        if (!row || !vCol) return null
        const colName = vCol.col.name
        const val = effectiveValue(row, ctxMenu.rowIdx, colName, vCol.idx)
        const rk = rowKeyOf(row, colIndex, pk, ctxMenu.rowIdx)
        const orig = rowObjectOf(colNames, row)
        const pkObj = pkObjectOf(colNames, row, pk)
        const fk = fkByCol.get(colName)
        const itemCls = 'flex w-full items-center justify-between px-3 py-1.5 text-left text-xs hover:bg-hover'
        return (
          <div
            style={{ left: ctxMenu.x, top: ctxMenu.y }}
            onClick={(e) => e.stopPropagation()}
            className="fixed z-50 w-52 rounded border bg-surface py-1 shadow-lg"
          >
            <button
              type="button"
              className={itemCls}
              onClick={async () => {
                await copyText(val === null || val === undefined ? 'NULL' : typeof val === 'object' ? JSON.stringify(val) : String(val))
                flash('Copied cell value')
                setCtxMenu(null)
              }}
            >
              Copy cell
            </button>
            <button
              type="button"
              className={itemCls}
              onClick={() => {
                onApplyQuery({
                  filters: [...filters, val === null ? { column: colName, op: 'is_null' } : { column: colName, op: '=', value: val }],
                  sorts,
                  whereSql: rawWhere,
                })
                setCtxMenu(null)
              }}
            >
              Filter by {val === null ? 'IS NULL' : 'this value (=)'}
            </button>
            <button
              type="button"
              className={itemCls}
              onClick={() => {
                onApplyQuery({
                  filters: [...filters, val === null ? { column: colName, op: 'is_not_null' } : { column: colName, op: '!=', value: val }],
                  sorts,
                  whereSql: rawWhere,
                })
                setCtxMenu(null)
              }}
            >
              Exclude {val === null ? 'NULL' : 'this value (!=)'}
            </button>
            {fk && val !== null && (
              <button
                type="button"
                className={itemCls}
                onClick={() => {
                  onJumpFk(fk, val)
                  setCtxMenu(null)
                }}
              >
                Jump to {fk.ref_table} ↗
              </button>
            )}
            <div className="my-1 border-t" />
            <button
              type="button"
              className={itemCls}
              onClick={() => {
                setDrawerIdx(ctxMenu.rowIdx)
                setCtxMenu(null)
              }}
            >
              Open Value Editor…
            </button>
            {editable && (
              <>
                <button
                  type="button"
                  className={itemCls}
                  onClick={() => {
                    onStageCell(rk, pkObj, orig, colName, null)
                    setCtxMenu(null)
                  }}
                >
                  Set cell to NULL
                </button>
                <button
                  type="button"
                  className={itemCls}
                  onClick={() => {
                    cloneRow(ctxMenu.rowIdx)
                    setCtxMenu(null)
                  }}
                >
                  Duplicate row
                </button>
              </>
            )}
            <div className="my-1 border-t" />
            <button
              type="button"
              className={itemCls}
              onClick={async () => {
                await copyText(formatInsertSql(schema, table, colNames, [row], { engine }))
                flash('Copied row INSERT')
                setCtxMenu(null)
              }}
            >
              Copy row as INSERT
            </button>
            <button
              type="button"
              className={itemCls}
              onClick={async () => {
                await copyText(formatSelectInSql(schema, table, colName, [val], engine))
                flash('Copied SELECT IN')
                setCtxMenu(null)
              }}
            >
              Copy SELECT … IN
            </button>
          </div>
        )
      })()}

      {drawerIdx !== null && result.rows[drawerIdx] && (() => {
        const row = result.rows[drawerIdx]
        const rk = rowKeyOf(row, colIndex, pk, drawerIdx)
        const orig = rowObjectOf(colNames, row)
        const pkObj = pkObjectOf(colNames, row, pk)
        const metaCols = columns.length
          ? columns
          : result.columns.map((c) => ({
              ...c, nullable: true, default: null, is_pk: pk.includes(c.name),
              is_unique: false, is_generated: false, comment: null,
            }))
        return (
          <RowDrawer
            schema={schema}
            table={table}
            columns={metaCols}
            row={row}
            editable={editable}
            changes={staged.updates[rk]?.changes}
            onStage={(col, val) => onStageCell(rk, pkObj, orig, col, val)}
            onClose={() => setDrawerIdx(null)}
          />
        )
      })()}
    </div>
  )
}
