'use client'

import { useEffect, useMemo, useRef, useState } from 'react'
import { defaultKeymap, history, historyKeymap } from '@codemirror/commands'
import { MySQL, PostgreSQL, sql as sqlLang, SQLite, StandardSQL } from '@codemirror/lang-sql'
import { Compartment, EditorState } from '@codemirror/state'
import { EditorView, highlightActiveLine, keymap, lineNumbers } from '@codemirror/view'
import { api } from '@/lib/api'
import { copyText } from '@/lib/clipboard'
import { dbDrafts, pushHistory, type DbHistoryItem } from '@/lib/db-drafts'
import {
  formatAsciiTable,
  formatDelimited,
  formatHtmlTable,
  formatInsertSql,
  formatJson,
  formatMarkdown,
} from '@/lib/db-format'
import type {
  DbColumnInfo,
  DbEngine,
  DbExplainResult,
  DbObjectSummary,
  DbQueryResponse,
  DbQueryResult,
  DbRiskWarning,
} from '@/lib/types'
import { useAction } from '@/hooks/use-action'
import { Button } from '../ui/button'
import { CopyButton } from '../ui/copy-button'
import { Dialog } from '../ui/dialog'
import { ErrorNote, Notice } from '../ui/error-note'
import { Select } from '../ui/field'

const EMPTY_HISTORY: DbHistoryItem[] = []

function dialectFor(engine: DbEngine) {
  if (engine === 'mysql' || engine === 'mariadb') return MySQL
  if (engine === 'sqlite') return SQLite
  if (engine === 'clickhouse') return StandardSQL
  return PostgreSQL
}

function hasSeqScan(node: unknown): boolean {
  if (!node || typeof node !== 'object') return false
  const rec = node as Record<string, unknown>
  if (rec['Node Type'] === 'Seq Scan' && Number(rec['Plan Rows'] ?? 0) > 100) return true
  if (Array.isArray(rec.Plans)) return rec.Plans.some(hasSeqScan)
  return false
}

export interface ConsoleTab {
  id: string
  title: string
  text: string
}

export function QueryConsole({
  connectionId,
  dbId,
  engine = 'postgres',
  readOnly,
  objects,
  schemaColumns = {},
  tabs,
  activeId,
  onChangeTabs,
  onChangeActiveId,
}: {
  connectionId: string
  dbId: string
  engine?: DbEngine
  readOnly: boolean
  objects: DbObjectSummary[]
  schemaColumns?: Record<string, DbColumnInfo[]>
  tabs: ConsoleTab[]
  activeId: string
  onChangeTabs: React.Dispatch<React.SetStateAction<ConsoleTab[]>>
  onChangeActiveId: (id: string) => void
}) {
  const setTabs = onChangeTabs
  const setActiveId = onChangeActiveId
  const [renamingTabId, setRenamingTabId] = useState<string | null>(null)
  const [renameDraft, setRenameDraft] = useState('')
  const [response, setResponse] = useState<DbQueryResponse | null>(null)
  const [activeResultIdx, setActiveResultIdx] = useState(0)
  const [resultView, setResultView] = useState<'table' | 'chart'>('table')
  const [chartLabelCol, setChartLabelCol] = useState('')
  const [chartValueCol, setChartValueCol] = useState('')
  const [explainRes, setExplainRes] = useState<DbExplainResult | null>(null)
  const [pendingRisk, setPendingRisk] = useState<DbRiskWarning[] | null>(null)
  const [pendingExplainWrite, setPendingExplainWrite] = useState(false)
  const [runningId, setRunningId] = useState<string | null>(null)
  const [copyNote, setCopyNote] = useState<string | null>(null)
  const [showHistory, setShowHistory] = useState(false)
  const historyItems = dbDrafts.use((state) => state.history[dbId] ?? EMPTY_HISTORY)
  const action = useAction()
  const editorHost = useRef<HTMLDivElement>(null)
  const viewRef = useRef<EditorView | null>(null)
  const langComp = useRef(new Compartment())
  const activeTab = tabs.find((t) => t.id === activeId) ?? tabs[0]!

  useEffect(() => {
    if (!editorHost.current) return
    const state = EditorState.create({
      doc: activeTab.text,
      extensions: [
        lineNumbers(),
        highlightActiveLine(),
        history(),
        keymap.of([...defaultKeymap, ...historyKeymap]),
        langComp.current.of(sqlLang({ dialect: dialectFor(engine) })),
        EditorView.updateListener.of((update) => {
          if (update.docChanged) {
            const doc = update.state.doc.toString()
            setTabs((prev) => prev.map((t) => (t.id === activeId ? { ...t, text: doc } : t)))
          }
        }),
        EditorView.theme({
          '&': { fontSize: '13px', fontFamily: 'var(--font-mono)', height: '100%' },
          '.cm-scroller': { overflow: 'auto' },
        }),
      ],
    })
    const view = new EditorView({ state, parent: editorHost.current })
    viewRef.current = view
    return () => {
      view.destroy()
      viewRef.current = null
    }
    // Recreate editor when switching console tabs.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeId])

  // Column-aware schema autocomplete.
  useEffect(() => {
    const view = viewRef.current
    if (!view) return
    const schemaMap: Record<string, string[]> = {}
    for (const obj of objects) {
      if (obj.kind === 'table' || obj.kind === 'view' || obj.kind === 'materialized_view') {
        const cols = (schemaColumns[obj.name] ?? []).map((c) => c.name)
        schemaMap[`${obj.schema_name}.${obj.name}`] = cols
        schemaMap[obj.name] = cols
      }
    }
    view.dispatch({
      effects: langComp.current.reconfigure(sqlLang({ dialect: dialectFor(engine), schema: schemaMap })),
    })
  }, [objects, schemaColumns, engine, activeId])

  function getSelectedOrAll(): string {
    const view = viewRef.current
    if (!view) return activeTab.text
    const sel = view.state.selection.main
    return sel.empty ? view.state.doc.toString() : view.state.sliceDoc(sel.from, sel.to)
  }

  async function formatSql() {
    const sqlText = activeTab.text.trim()
    if (!sqlText) return
    const res = await action.run('format', () => api.dbFormatSql(connectionId, dbId, sqlText))
    if (!res) return
    setTabs((prev) => prev.map((t) => (t.id === activeId ? { ...t, text: res.sql } : t)))
    viewRef.current?.dispatch({
      changes: { from: 0, to: viewRef.current.state.doc.length, insert: res.sql },
    })
  }

  async function run(confirmRisk = false) {
    const sqlText = getSelectedOrAll().trim()
    if (!sqlText) return
    const qid = `q-${Date.now().toString(36)}`
    setRunningId(qid)
    setExplainRes(null)
    setPendingRisk(null)
    setResultView('table')
    try {
      const res = await action.run('query', () =>
        api.dbQuery(connectionId, dbId, {
          sql: sqlText,
          query_id: qid,
          confirm_risk: confirmRisk,
          dry_run_count: !confirmRisk,
        }),
      )
      if (!res) {
        pushHistory(dbId, { id: qid, sql: sqlText, at: new Date().toISOString(), durationMs: 0, rowCount: 0, ok: false })
        return
      }
      if (res.blocked) {
        setPendingRisk(res.warnings)
        return
      }
      setResponse(res)
      setActiveResultIdx(0)
      const first = res.results[0]
      pushHistory(dbId, {
        id: qid,
        sql: sqlText,
        at: new Date().toISOString(),
        durationMs: first?.duration_ms ?? 0,
        rowCount: first?.row_count ?? 0,
        ok: true,
      })
    } finally {
      setRunningId(null)
    }
  }

  async function cancel() {
    if (!runningId) return
    await api.dbCancelQuery(connectionId, dbId, `${runningId}-0`).catch(() => {})
  }

  async function runExplain(analyze: boolean, confirmWrite = false) {
    const sqlText = getSelectedOrAll().trim()
    if (!sqlText) return
    setResponse(null)
    setPendingExplainWrite(false)
    const res = await action.run('explain', () =>
      api.dbExplain(connectionId, dbId, { sql: sqlText, analyze, confirm_write: confirmWrite }),
    )
    if (!res) return
    if (res.warnings.length && !confirmWrite) {
      setPendingExplainWrite(true)
      return
    }
    setExplainRes(res)
  }

  const currentResult: DbQueryResult | undefined = response?.results[activeResultIdx] ?? response?.results[0]

  const numericCols = useMemo(() => {
    if (!currentResult || !currentResult.rows.length) return []
    return currentResult.columns.filter((c, idx) => {
      const sample = currentResult.rows.find((r) => r[idx] !== null && r[idx] !== undefined)?.[idx]
      return typeof sample === 'number' || (typeof sample === 'string' && /^-?\d+(?:\.\d+)?$/.test(sample.trim()))
    })
  }, [currentResult])

  const effectiveLabelCol = chartLabelCol && currentResult?.columns.some((c) => c.name === chartLabelCol)
    ? chartLabelCol
    : currentResult?.columns[0]?.name ?? ''
  const effectiveValueCol = chartValueCol && numericCols.some((c) => c.name === chartValueCol)
    ? chartValueCol
    : numericCols[0]?.name ?? ''

  async function copyResult(kind: string) {
    if (!currentResult) return
    const cols = currentResult.columns.map((c) => c.name)
    let text = ''
    if (kind === 'insert') text = formatInsertSql('public', 'table_name', cols, currentResult.rows, { engine, batchSize: 1 })
    else if (kind === 'insert-batch') text = formatInsertSql('public', 'table_name', cols, currentResult.rows, { engine, batchSize: 100 })
    else if (kind === 'csv') text = formatDelimited(cols, currentResult.rows, { neutralizeFormulas: true })
    else if (kind === 'tsv') text = formatDelimited(cols, currentResult.rows, { delimiter: '\t', neutralizeFormulas: true })
    else if (kind === 'md') text = formatMarkdown(cols, currentResult.rows)
    else if (kind === 'html') text = formatHtmlTable(cols, currentResult.rows)
    else if (kind === 'ascii') text = formatAsciiTable(cols, currentResult.rows)
    else if (kind === 'json') text = formatJson(cols, currentResult.rows, false)
    if (!text) return
    setCopyNote((await copyText(text)) ? `Copied as ${kind}` : 'Copy failed')
    setTimeout(() => setCopyNote(null), 1600)
  }

  return (
    <div className="flex min-h-0 flex-1 flex-col overflow-hidden">
      {/* Console tab strip */}
      <div className="flex shrink-0 flex-wrap items-center gap-1.5 border-b bg-raised px-3 py-1.5">
        {tabs.map((tab) => (
          <span key={tab.id} className={`inline-flex items-center rounded ${tab.id === activeId ? 'bg-accent-wash font-semibold' : 'text-muted hover:bg-hover'}`}>
            {renamingTabId === tab.id ? (
              <input
                aria-label="Console tab name"
                autoFocus
                value={renameDraft}
                onChange={(e) => setRenameDraft(e.target.value)}
                onBlur={() => {
                  const clean = renameDraft.trim().slice(0, 32)
                  if (clean) setTabs((prev) => prev.map((t) => (t.id === tab.id ? { ...t, title: clean } : t)))
                  setRenamingTabId(null)
                }}
                onKeyDown={(e) => {
                  if (e.key === 'Enter') {
                    const clean = renameDraft.trim().slice(0, 32)
                    if (clean) setTabs((prev) => prev.map((t) => (t.id === tab.id ? { ...t, title: clean } : t)))
                    setRenamingTabId(null)
                  } else if (e.key === 'Escape') {
                    setRenamingTabId(null)
                  }
                }}
                className="w-24 rounded border border-link bg-surface px-1.5 py-0.5 text-xs font-normal text-ink outline-none"
              />
            ) : (
              <button
                type="button"
                onClick={() => setActiveId(tab.id)}
                onDoubleClick={() => {
                  setRenameDraft(tab.title)
                  setRenamingTabId(tab.id)
                }}
                className="px-2 py-1 text-xs"
              >
                {tab.title}
              </button>
            )}
            {tabs.length > 1 && (
              <button
                type="button"
                aria-label={`Close ${tab.title}`}
                onClick={() => {
                  const next = tabs.filter((t) => t.id !== tab.id)
                  setTabs(next)
                  if (activeId === tab.id && next[0]) setActiveId(next[0].id)
                }}
                className="pr-1.5 text-[11px] text-muted hover:text-ink"
              >
                ×
              </button>
            )}
          </span>
        ))}
        <Button
          size="sm"
          variant="quiet"
          onClick={() => {
            const nextId = `q-${Date.now().toString(36)}`
            setTabs((prev) => [...prev, { id: nextId, title: `Query ${prev.length + 1}`, text: '' }])
            setActiveId(nextId)
          }}
        >
          + Tab
        </Button>
        <Button
          size="sm"
          variant="quiet"
          onClick={() => {
            const nextId = `q-${Date.now().toString(36)}`
            setTabs((prev) => [...prev, { id: nextId, title: `${activeTab.title} copy`, text: activeTab.text }])
            setActiveId(nextId)
          }}
        >
          Dup
        </Button>
        <span className="flex-1" />
        <Button size="sm" variant="quiet" busy={action.busy === 'format'} onClick={() => void formatSql()}>
          Format
        </Button>
        <Button size="sm" variant="quiet" onClick={() => setShowHistory((v) => !v)}>
          History ({historyItems.length})
        </Button>
        <Button size="sm" variant="quiet" onClick={() => void runExplain(false)}>
          EXPLAIN
        </Button>
        <Button size="sm" variant="quiet" onClick={() => void runExplain(true)}>
          ANALYZE
        </Button>
        {runningId && (
          <Button size="sm" variant="danger" onClick={() => void cancel()}>
            Cancel
          </Button>
        )}
        <Button size="sm" variant="primary" busy={action.busy === 'query'} onClick={() => void run(false)}>
          Run
        </Button>
      </div>

      {/* Editor */}
      <div className="flex h-[34%] min-h-[150px] shrink-0 border-b">
        <div ref={editorHost} className="min-w-0 flex-1 overflow-hidden bg-surface" />
        {showHistory && (
          <aside className="w-72 shrink-0 overflow-y-auto border-l bg-raised p-2">
            <p className="mb-2 text-xs font-medium text-muted">Session history (memory only)</p>
            {!historyItems.length ? (
              <p className="text-xs text-muted">No queries run yet.</p>
            ) : (
              <ul className="grid gap-1.5">
                {historyItems.map((item) => (
                  <li key={item.id}>
                    <button
                      type="button"
                      onClick={() => {
                        setTabs((prev) => prev.map((t) => (t.id === activeId ? { ...t, text: item.sql } : t)))
                        viewRef.current?.dispatch({
                          changes: { from: 0, to: viewRef.current.state.doc.length, insert: item.sql },
                        })
                      }}
                      className="w-full rounded border bg-surface p-2 text-left font-mono text-[11px] hover:bg-hover"
                    >
                      <span className="line-clamp-2 break-all">{item.sql}</span>
                      <span className={`mt-1 block ${item.ok ? 'text-muted' : 'text-red'}`}>
                        {item.ok ? `${item.rowCount} rows · ${item.durationMs} ms` : 'Failed'}
                      </span>
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </aside>
        )}
      </div>

      {/* Results / Multi-tabs / Chart / Explain */}
      <div className="min-h-0 flex-1 overflow-auto p-3">
        {action.error && <ErrorNote error={action.error} className="mb-3" />}
        {explainRes && (
          <div className="grid gap-3">
            <div className="flex flex-wrap items-center gap-3">
              <h3 className="font-medium">Execution plan</h3>
              {explainRes.planning_ms !== null && (
                <span className="text-xs text-muted">Planning: {explainRes.planning_ms} ms</span>
              )}
              {explainRes.execution_ms !== null && (
                <span className="text-xs text-muted">Execution: {explainRes.execution_ms} ms</span>
              )}
              <span className="flex-1" />
              <CopyButton text={() => explainRes.raw} label={explainRes.plan ? 'Copy JSON plan' : 'Copy plan'} />
            </div>
            {Boolean(explainRes.plan && hasSeqScan(explainRes.plan)) && (
              <Notice>
                <strong>Index hint:</strong> A sequential scan with &gt;100 estimated rows was detected. Consider an index on the filtered or joined column.
              </Notice>
            )}
            {explainRes.plan ? (
              <div className="grid gap-3 lg:grid-cols-2">
                <div className="overflow-auto rounded border bg-surface p-2">
                  <ExplainTree node={explainRes.plan} depth={0} />
                </div>
                <pre className="max-h-96 overflow-auto whitespace-pre-wrap rounded border bg-surface p-3 font-mono text-[11px]">
                  {explainRes.raw}
                </pre>
              </div>
            ) : (
              <pre className="overflow-auto whitespace-pre-wrap rounded border bg-surface p-3 font-mono text-xs">
                {explainRes.raw || 'No plan returned.'}
              </pre>
            )}
          </div>
        )}

        {response && response.results.length > 0 && currentResult && (
          <div className="grid gap-2">
            {/* Multi-statement result tabs */}
            <div className="flex flex-wrap items-center gap-2 text-xs text-muted">
              {response.results.length > 1 && (
                <div className="flex gap-1">
                  {response.results.map((r, idx) => (
                    <button
                      key={idx}
                      type="button"
                      onClick={() => setActiveResultIdx(idx)}
                      className={`rounded px-2 py-0.5 font-mono text-[11px] ${
                        idx === activeResultIdx ? 'bg-accent-wash font-semibold text-ink' : 'hover:bg-hover'
                      }`}
                    >
                      Result {idx + 1} ({r.row_count})
                    </button>
                  ))}
                </div>
              )}
              <span>
                {currentResult.command_tag || `${currentResult.row_count} rows`} · {currentResult.duration_ms} ms
              </span>
              {currentResult.truncated && <span className="text-amber">Truncated at row limit</span>}
              {copyNote && <span className="text-link">{copyNote}</span>}
              <span className="flex-1" />
              {numericCols.length > 0 && (
                <Button
                  size="sm"
                  variant={resultView === 'chart' ? 'primary' : 'quiet'}
                  onClick={() => setResultView((v) => (v === 'chart' ? 'table' : 'chart'))}
                >
                  {resultView === 'chart' ? 'Table' : 'Chart'}
                </Button>
              )}
              {currentResult.columns.length > 0 && (
                <Select
                  aria-label="Copy query result as"
                  value=""
                  onChange={(e) => {
                    if (e.target.value) void copyResult(e.target.value)
                    e.target.value = ''
                  }}
                  className="h-7! w-40"
                >
                  <option value="">Copy result as…</option>
                  <option value="insert">INSERT (1/row)</option>
                  <option value="insert-batch">INSERT (batched)</option>
                  <option value="csv">CSV (safe)</option>
                  <option value="tsv">TSV (Excel)</option>
                  <option value="md">Markdown table</option>
                  <option value="html">HTML table</option>
                  <option value="ascii">Pretty ASCII</option>
                  <option value="json">JSON</option>
                </Select>
              )}
            </div>

            {resultView === 'chart' && numericCols.length > 0 ? (
              <QuickPlot
                result={currentResult}
                labelCol={effectiveLabelCol}
                valueCol={effectiveValueCol}
                numericCols={numericCols.map((c) => c.name)}
                onChangeLabel={setChartLabelCol}
                onChangeValue={setChartValueCol}
              />
            ) : currentResult.columns.length > 0 ? (
              <div className="overflow-auto rounded border">
                <table className="w-full min-w-max border-collapse text-left text-xs">
                  <thead className="border-b border-ink bg-raised">
                    <tr>
                      {currentResult.columns.map((c) => (
                        <th key={c.name} className="border-l px-2.5 py-1.5 font-mono font-semibold first:border-l-0">
                          {c.name} <span className="font-normal text-muted">{c.data_type}</span>
                        </th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {currentResult.rows.map((row, rIdx) => (
                      <tr key={rIdx} className="border-b hover:bg-hover/60">
                        {row.map((cell, cIdx) => (
                          <td key={cIdx} className="max-w-[300px] truncate border-l px-2.5 py-1.5 font-mono first:border-l-0">
                            {cell === null ? (
                              <span className="rounded bg-hover px-1 text-[10px] text-muted">NULL</span>
                            ) : typeof cell === 'object' ? (
                              JSON.stringify(cell)
                            ) : (
                              String(cell)
                            )}
                          </td>
                        ))}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ) : (
              <Notice>{currentResult.command_tag ?? 'Statement finished.'}</Notice>
            )}
          </div>
        )}
        {!action.error && !explainRes && !currentResult && (
          <p className="text-muted">
            {readOnly ? 'Read-only mode is active.' : 'Read/Write mode is active.'} Select SQL text or press Run to
            execute. Table and column autocomplete is active.
          </p>
        )}
      </div>

      {pendingRisk && (
        <Dialog
          title="Confirm risky SQL statement"
          onClose={() => setPendingRisk(null)}
          footer={
            <>
              <Button onClick={() => setPendingRisk(null)}>Cancel</Button>
              <Button variant="danger" onClick={() => void run(true)}>
                Run anyway
              </Button>
            </>
          }
        >
          <div className="grid gap-3">
            {pendingRisk.map((w, i) => (
              <div key={i} className="rounded border border-amber bg-amber-wash p-3">
                <p className="font-medium">{w.message}</p>
                {w.affected_estimate !== null && (
                  <p className="mt-1 text-xs text-ink-2">
                    Estimated matching rows: <strong className="tabular-nums">{w.affected_estimate.toLocaleString()}</strong>
                  </p>
                )}
                <pre className="mt-2 overflow-auto font-mono text-xs">{w.statement}</pre>
              </div>
            ))}
          </div>
        </Dialog>
      )}

      {pendingExplainWrite && (
        <Dialog
          title="EXPLAIN ANALYZE executes writes"
          onClose={() => setPendingExplainWrite(false)}
          footer={
            <>
              <Button onClick={() => setPendingExplainWrite(false)}>Cancel</Button>
              <Button variant="danger" onClick={() => void runExplain(true, true)}>
                Execute and explain
              </Button>
            </>
          }
        >
          <p className="text-ink-2">
            The database actually runs this mutating statement during EXPLAIN ANALYZE. Continue only if you mean to run
            it.
          </p>
        </Dialog>
      )}
    </div>
  )
}

function QuickPlot({
  result,
  labelCol,
  valueCol,
  numericCols,
  onChangeLabel,
  onChangeValue,
}: {
  result: DbQueryResult
  labelCol: string
  valueCol: string
  numericCols: string[]
  onChangeLabel: (v: string) => void
  onChangeValue: (v: string) => void
}) {
  const lIdx = result.columns.findIndex((c) => c.name === labelCol)
  const vIdx = result.columns.findIndex((c) => c.name === valueCol)
  const points = result.rows.slice(0, 40).map((row, idx) => ({
    label: String(lIdx >= 0 ? row[lIdx] ?? idx : idx),
    value: Number(vIdx >= 0 ? row[vIdx] ?? 0 : 0) || 0,
  }))
  const maxVal = Math.max(1, ...points.map((p) => Math.abs(p.value)))

  return (
    <div className="grid gap-3 rounded border bg-surface p-3">
      <div className="flex flex-wrap items-center gap-3 text-xs">
        <label className="inline-flex items-center gap-1.5">
          <span>Label</span>
          <Select value={labelCol} onChange={(e) => onChangeLabel(e.target.value)} className="h-7! w-36">
            {result.columns.map((c) => (
              <option key={c.name} value={c.name}>{c.name}</option>
            ))}
          </Select>
        </label>
        <label className="inline-flex items-center gap-1.5">
          <span>Value</span>
          <Select value={valueCol} onChange={(e) => onChangeValue(e.target.value)} className="h-7! w-36">
            {numericCols.map((name) => (
              <option key={name} value={name}>{name}</option>
            ))}
          </Select>
        </label>
        <span className="text-muted">Showing first {points.length} row(s)</span>
      </div>
      <div className="grid gap-1.5">
        {points.map((pt, i) => (
          <div key={i} className="grid grid-cols-[120px_1fr_72px] items-center gap-2 text-xs">
            <span className="truncate font-mono text-ink-2">{pt.label}</span>
            <div className="h-4 overflow-hidden rounded bg-hover">
              <div
                className="h-full rounded bg-accent"
                style={{ width: `${Math.max(1, (Math.abs(pt.value) / maxVal) * 100)}%` }}
              />
            </div>
            <span className="text-right font-mono tabular-nums">{pt.value.toLocaleString()}</span>
          </div>
        ))}
      </div>
    </div>
  )
}

function ExplainTree({ node, depth }: { node: unknown; depth: number }) {
  if (!node || typeof node !== 'object') return null
  const plan = node as Record<string, unknown>
  const type = String(plan['Node Type'] ?? 'Node')
  const rel = plan['Relation Name'] ? ` on ${String(plan['Relation Name'])}` : ''
  const seq = type === 'Seq Scan'
  const children = Array.isArray(plan.Plans) ? plan.Plans : []
  return (
    <div style={{ marginLeft: depth * 18 }} className="border-l pl-3">
      <div className={`mb-1 rounded border p-2 font-mono text-xs ${seq ? 'border-amber bg-amber-wash' : 'bg-surface'}`}>
        <span className="font-semibold">
          {type}
          {rel}
        </span>
        {plan['Plan Rows'] !== undefined && (
          <span className="ml-2 text-muted">est {String(plan['Plan Rows'])} rows</span>
        )}
        {plan['Actual Rows'] !== undefined && (
          <span className="ml-2 text-ink-2">actual {String(plan['Actual Rows'])}</span>
        )}
        {plan['Actual Total Time'] !== undefined && (
          <span className="ml-2 text-ink-2">{String(plan['Actual Total Time'])} ms</span>
        )}
      </div>
      {children.map((child, idx) => (
        <ExplainTree key={idx} node={child} depth={depth + 1} />
      ))}
    </div>
  )
}
