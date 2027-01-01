'use client'

import { useCallback, useEffect, useState } from 'react'
import { api, toErrorInfo } from '@/lib/api'
import { announce } from '@/lib/app'
import {
  clearDbDrafts,
  clearEdits,
  countEdits,
  dbDrafts,
  editKey,
  EMPTY_EDITS,
  removeStagedInsert,
  stageCellEdit,
  stageDeleteRow,
  stageInsertRow,
  updateStagedInsert,
} from '@/lib/db-drafts'
import { quoteTable } from '@/lib/db-format'
import { useSidebarLayout } from '@/lib/db-layout'
import type {
  Connection,
  DbColumnInfo,
  DbConnection,
  DbDiscovered,
  DbEditOp,
  DbErGraph,
  DbFilter,
  DbForeignKey,
  DbObjectKind,
  DbObjectSummary,
  DbQueryResult,
  DbSchemaObjects,
  DbSort,
  DbTableStructure,
} from '@/lib/types'
import { useAction } from '@/hooks/use-action'
import { Button } from '../ui/button'
import { ErrorNote, Notice } from '../ui/error-note'
import { Segmented } from '../ui/segmented'
import { Working } from '../ui/status'
import { ActivityView } from './activity-view'
import { CommitDialog } from './commit-dialog'
import { DataGrid } from './data-grid'
import { DbConnectDialog } from './db-connect-dialog'
import { DocumentView } from './document-view'
import { ErDiagramView } from './er-diagram'
import { ExportDialog, ImportDialog } from './export-import-dialogs'
import { ObjectExplorer } from './object-explorer'
import { QueryConsole, type ConsoleTab } from './query-console'
import { QuickJumpDialog } from './quick-jump-dialog'
import { RedisView } from './redis-view'
import { ResizableSidebar, SidebarExpandButton, useSidebarToggleShortcut } from './resizable-sidebar'
import { RoutineView } from './routine-view'
import { SchemaDiffDialog } from './schema-diff-dialog'
import { SearchDataDialog } from './search-data-dialog'
import { StructureView } from './structure-view'
import { TableDesignerDialog } from './table-designer-dialog'

type WorkspaceTab = 'data' | 'structure' | 'er' | 'sql' | 'activity' | 'source'

const WORKSPACE_TABS: { id: WorkspaceTab; label: string }[] = [
  { id: 'data', label: 'Data' },
  { id: 'structure', label: 'Structure' },
  { id: 'er', label: 'ER diagram' },
  { id: 'sql', label: 'SQL console' },
  { id: 'activity', label: 'Activity' },
]

export function DatabaseTab({ connection }: { connection: Connection }) {
  const cid = connection.id
  const [discovered, setDiscovered] = useState<DbDiscovered[]>([])
  const [conns, setConns] = useState<DbConnection[]>([])
  const [loadingInit, setLoadingInit] = useState(true)
  const [activeDbId, setActiveDbId] = useState<string | null>(null)
  const [connectModal, setConnectModal] = useState<{ open: boolean; initial?: DbDiscovered }>({ open: false })
  const [objects, setObjects] = useState<DbSchemaObjects | null>(null)
  const [schemaColumns, setSchemaColumns] = useState<Record<string, DbColumnInfo[]>>({})
  const [selectedTable, setSelectedTable] = useState<{ schema: string; table: string } | null>(null)
  const [selectedRoutine, setSelectedRoutine] = useState<{
    schema: string
    name: string
    kind: DbObjectKind
    signature?: string | null
  } | null>(null)
  const [tableHistory, setTableHistory] = useState<{ schema: string; table: string }[]>([])
  const [structure, setStructure] = useState<DbTableStructure | null>(null)
  const [browseRes, setBrowseRes] = useState<DbQueryResult | null>(null)
  const [erData, setErData] = useState<DbErGraph | null>(null)
  const [browseError, setBrowseError] = useState<ReturnType<typeof toErrorInfo> | null>(null)
  const [structError, setStructError] = useState<ReturnType<typeof toErrorInfo> | null>(null)
  const [tab, setTab] = useState<WorkspaceTab>('data')
  const [filters, setFilters] = useState<DbFilter[]>([])
  const [sorts, setSorts] = useState<DbSort[]>([])
  const [whereSql, setWhereSql] = useState('')
  const [offset, setOffset] = useState(0)
  const [limit, setLimit] = useState(100)
  const [exactCount, setExactCount] = useState<number | null>(null)
  const [counting, setCounting] = useState(false)
  const [showCommit, setShowCommit] = useState(false)
  const [showExport, setShowExport] = useState(false)
  const [showImport, setShowImport] = useState(false)
  const [showQuickJump, setShowQuickJump] = useState(false)
  const [showSearchData, setShowSearchData] = useState(false)
  const [showSchemaDiff, setShowSchemaDiff] = useState(false)
  const [designerTarget, setDesignerTarget] = useState<{
    schema: string
    name: string
    kind: DbObjectKind
    mode: 'designer' | 'action'
  } | null>(null)
  const [consoleTabs, setConsoleTabs] = useState<ConsoleTab[]>([
    { id: 'q1', title: 'Query 1', text: 'SELECT 1 AS hello;\n' },
  ])
  const [activeConsoleId, setActiveConsoleId] = useState('q1')
  const action = useAction()
  const browseAction = useAction()
  const sqlSidebar = useSidebarLayout('sql')

  const activeDb = conns.find((c) => c.id === activeDbId) ?? null
  const isSqlEngine = activeDb ? activeDb.capabilities.supports_sql : true
  useSidebarToggleShortcut(sqlSidebar.toggleCollapsed, Boolean(activeDb && isSqlEngine))
  const currentEditKey =
    activeDb && isSqlEngine && selectedTable ? editKey(activeDb.id, selectedTable.schema, selectedTable.table) : ''
  const staged = dbDrafts.use((state) => (currentEditKey ? state.edits[currentEditKey] ?? EMPTY_EDITS : EMPTY_EDITS))
  const stagedCount = countEdits(staged)

  // Ctrl+K / Cmd+K opens DataGrip Search Everywhere palette.
  useEffect(() => {
    if (!activeDb || !isSqlEngine) return
    const onKey = (ev: KeyboardEvent) => {
      if ((ev.ctrlKey || ev.metaKey) && ev.key.toLowerCase() === 'k') {
        ev.preventDefault()
        setShowQuickJump((v) => !v)
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [activeDb, isSqlEngine])

  const refreshInit = useCallback(async () => {
    setLoadingInit(true)
    try {
      const [found, open] = await Promise.all([api.dbDiscover(cid), api.dbConnections(cid)])
      setDiscovered(found)
      setConns(open)
      if (!activeDbId && open[0]) setActiveDbId(open[0].id)
    } finally {
      setLoadingInit(false)
    }
  }, [cid, activeDbId])

  useEffect(() => {
    let active = true
    Promise.all([api.dbDiscover(cid), api.dbConnections(cid)])
      .then(([found, open]) => {
        if (!active) return
        setDiscovered(found)
        setConns(open)
        setActiveDbId((prev) => prev ?? open[0]?.id ?? null)
      })
      .finally(() => {
        if (active) setLoadingInit(false)
      })
    return () => {
      active = false
    }
  }, [cid])

  const loadObjects = useCallback(
    async (dbId: string) => {
      const res = await action.run('objects', () => api.dbObjects(cid, dbId))
      if (!res) return
      setObjects(res)
      const defaultSchema = res.schemas.includes('public') ? 'public' : res.schemas[0]
      if (defaultSchema) {
        api
          .dbSchemaColumns(cid, dbId, defaultSchema)
          .then((colRes) => setSchemaColumns(colRes.columns))
          .catch(() => {})
      }
      const firstTable = res.objects.find((o) => o.kind === 'table' || o.kind === 'view')
      if (firstTable) {
        setSelectedTable((prev) => prev ?? { schema: firstTable.schema_name, table: firstTable.name })
      }
    },
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [cid],
  )

  useEffect(() => {
    if (!activeDbId || !isSqlEngine) return
    let active = true
    api
      .dbObjects(cid, activeDbId)
      .then((res) => {
        if (!active) return
        setObjects(res)
        const defaultSchema = res.schemas.includes('public') ? 'public' : res.schemas[0]
        if (defaultSchema) {
          api
            .dbSchemaColumns(cid, activeDbId, defaultSchema)
            .then((colRes) => {
              if (active) setSchemaColumns(colRes.columns)
            })
            .catch(() => {})
        }
        const firstTable = res.objects.find((o) => o.kind === 'table' || o.kind === 'view')
        if (firstTable) {
          setSelectedTable((prev) => prev ?? { schema: firstTable.schema_name, table: firstTable.name })
        }
      })
      .catch(() => {})
    return () => {
      active = false
    }
  }, [activeDbId, cid, isSqlEngine])

  const loadTable = useCallback(
    async (
      dbId: string,
      schema: string,
      table: string,
      opts: { filters: DbFilter[]; sorts: DbSort[]; whereSql: string; offset: number; limit?: number },
    ) => {
      const [struct, rows] = await Promise.all([
        api.dbStructure(cid, dbId, schema, table).catch(() => null),
        browseAction.run('browse', () =>
          api.dbBrowse(cid, dbId, {
            schema_name: schema,
            table,
            filters: opts.filters,
            sorts: opts.sorts,
            where_sql: opts.whereSql || null,
            limit: opts.limit ?? limit,
            offset: opts.offset,
          }),
        ),
      ])
      if (struct) setStructure(struct)
      if (rows) setBrowseRes(rows)
    },
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [cid, limit],
  )

  useEffect(() => {
    if (!activeDbId || !selectedTable || !isSqlEngine) return
    let active = true
    Promise.all([
      api
        .dbStructure(cid, activeDbId, selectedTable.schema, selectedTable.table)
        .then((res) => ({ ok: true as const, res }))
        .catch((err: unknown) => ({ ok: false as const, err })),
      api
        .dbBrowse(cid, activeDbId, {
          schema_name: selectedTable.schema,
          table: selectedTable.table,
          filters,
          sorts,
          where_sql: whereSql || null,
          limit,
          offset,
        })
        .then((res) => ({ ok: true as const, res }))
        .catch((err: unknown) => ({ ok: false as const, err })),
    ]).then(([structRes, rowsRes]) => {
      if (!active) return
      if (structRes.ok) {
        setStructure(structRes.res)
        setStructError(null)
      } else {
        setStructError(toErrorInfo(structRes.err))
      }
      if (rowsRes.ok) {
        setBrowseRes(rowsRes.res)
        setBrowseError(null)
      } else {
        setBrowseError(toErrorInfo(rowsRes.err))
      }
    })
    return () => {
      active = false
    }
  }, [activeDbId, selectedTable, filters, sorts, whereSql, offset, cid, limit, isSqlEngine])

  useEffect(() => {
    if (tab === 'er' && activeDbId && objects && isSqlEngine) {
      const schema = selectedTable?.schema ?? objects.schemas[0] ?? 'public'
      void api.dbEr(cid, activeDbId, schema).then(setErData).catch(() => {})
    }
  }, [tab, activeDbId, objects, selectedTable, cid, isSqlEngine])

  async function requestExactCount() {
    if (!activeDbId || !selectedTable) return
    setCounting(true)
    try {
      const res = await api.dbBrowse(cid, activeDbId, {
        schema_name: selectedTable.schema,
        table: selectedTable.table,
        filters,
        sorts,
        where_sql: whereSql || null,
        limit: 1,
        offset: 0,
        count_exact: true,
      })
      setExactCount(res.total_count)
    } catch (err) {
      setBrowseError(toErrorInfo(err))
    } finally {
      setCounting(false)
    }
  }

  function openTable(schema: string, table: string, initialFilters: DbFilter[] = []) {
    if (selectedTable) setTableHistory((prev) => [...prev.slice(-19), selectedTable])
    setSelectedRoutine(null)
    setSelectedTable({ schema, table })
    setFilters(initialFilters)
    setSorts([])
    setWhereSql('')
    setOffset(0)
    setExactCount(null)
    setTab('data')
  }

  function openObject(obj: DbObjectSummary) {
    if (obj.kind === 'function' || obj.kind === 'trigger' || obj.kind === 'sequence') {
      setSelectedRoutine({ schema: obj.schema_name, name: obj.name, kind: obj.kind, signature: obj.signature })
      setTab('source')
      return
    }
    openTable(obj.schema_name, obj.name)
  }

  function generateSql(schema: string, table: string, template: 'select' | 'insert' | 'update' | 'delete') {
    if (!activeDb) return
    const target = quoteTable(schema, table, activeDb.engine)
    const cols = (schemaColumns[table] ?? []).map((c) => c.name)
    const colList = cols.length ? cols.join(', ') : '*'
    const sql =
      template === 'select'
        ? `SELECT ${colList}\nFROM ${target}\nLIMIT 100;\n`
        : template === 'insert'
          ? `INSERT INTO ${target} (${cols.join(', ')})\nVALUES (${cols.map(() => 'NULL').join(', ')});\n`
          : template === 'update'
            ? `UPDATE ${target}\nSET ${cols[0] ?? 'col'} = NULL\nWHERE id = 1;\n`
            : `DELETE FROM ${target}\nWHERE id = 1;\n`
    const nextId = `gen-${Date.now().toString(36)}`
    setConsoleTabs((prev) => [...prev, { id: nextId, title: table, text: sql }])
    setActiveConsoleId(nextId)
    setTab('sql')
  }

  async function switchDatabase(nextDb: string) {
    if (!activeDb) return
    const updated = await action.run('switch', () => api.dbSwitchDatabase(cid, activeDb.id, nextDb))
    if (!updated) return
    clearDbDrafts(activeDb.id)
    setConns((prev) => prev.map((c) => (c.id === updated.id ? updated : c)))
    setObjects(null)
    setSchemaColumns({})
    setSelectedTable(null)
    setSelectedRoutine(null)
    setStructure(null)
    setBrowseRes(null)
    setExactCount(null)
    setTab('data')
    announce(`Switched to database ${nextDb}.`)
    await loadObjects(updated.id)
  }

  function jumpFk(fk: DbForeignKey, value: unknown) {
    openTable(fk.ref_schema, fk.ref_table, [{ column: fk.ref_column, op: '=', value }])
  }

  async function toggleMode() {
    if (!activeDb) return
    const next = !activeDb.read_only
    const updated = await action.run('mode', () => api.dbSetMode(cid, activeDb.id, next))
    if (!updated) return
    setConns((prev) => prev.map((item) => (item.id === updated.id ? updated : item)))
    announce(next ? 'Database switched to read only.' : 'Database switched to read and write.')
  }

  async function disconnect(dbId: string) {
    await action.run('disconnect', () => api.dbDisconnect(cid, dbId))
    clearDbDrafts(dbId)
    const remaining = conns.filter((c) => c.id !== dbId)
    setConns(remaining)
    if (activeDbId === dbId) {
      setActiveDbId(remaining[0]?.id ?? null)
      setObjects(null)
      setSchemaColumns({})
      setSelectedTable(null)
      setSelectedRoutine(null)
      setStructure(null)
      setBrowseRes(null)
      setExactCount(null)
      setTab('data')
    }
  }

  function buildEditOps(): DbEditOp[] {
    const ops: DbEditOp[] = []
    for (const ins of staged.inserts) ops.push({ kind: 'insert', values: ins.values })
    for (const upd of Object.values(staged.updates)) {
      ops.push({ kind: 'update', pk: upd.pk, original: upd.original, changes: upd.changes })
    }
    for (const del of Object.values(staged.deletes)) {
      ops.push({ kind: 'delete', pk: del.pk, original: del.original })
    }
    return ops
  }

  const currentRowEstimate = selectedTable
    ? objects?.objects.find((o) => o.schema_name === selectedTable.schema && o.name === selectedTable.table)?.row_estimate ?? null
    : null

  const defaultSchema = selectedTable?.schema ?? (objects?.schemas.includes('public') ? 'public' : objects?.schemas[0]) ?? 'public'

  // --- Not connected to a database yet ---
  if (!activeDb) {
    return (
      <div className="min-h-0 flex-1 overflow-auto p-6">
        <div className="mx-auto max-w-2xl">
          <div className="flex flex-wrap items-center gap-3">
            <h2 className="font-display text-xl font-semibold">Databases</h2>
            <span className="flex-1" />
            <Button onClick={() => void refreshInit()}>Refresh</Button>
            <Button variant="primary" onClick={() => setConnectModal({ open: true })}>
              Connect manually
            </Button>
          </div>
          <p className="mt-1 mb-5 text-muted">
            Browse schemas, inline-edit tables with SQL previews, inspect routines/triggers &amp; ER diagrams, run
            multi-tab queries with charts &amp; EXPLAIN, diff schemas, and stream exports over SSH — no agent, no
            telemetry, passwords in memory only.
          </p>
          {loadingInit ? (
            <p className="flex items-center gap-2 text-muted">
              <Working /> Looking for database containers…
            </p>
          ) : !discovered.length ? (
            <Notice>
              No database containers were found on this server. Use <strong>Connect manually</strong> to reach a local
              or private database through this server.
            </Notice>
          ) : (
            <ul className="grid gap-2">
              {discovered.map((item) => {
                const supported = item.state === 'running'
                return (
                  <li key={item.container_id} className="flex flex-wrap items-center gap-3 rounded border bg-surface p-3">
                    <div className="min-w-0 flex-1">
                      <p className="truncate font-mono font-medium">{item.container_name}</p>
                      <p className="truncate text-xs text-muted">
                        {item.engine} · {item.image} · {item.state}
                      </p>
                    </div>
                    <Button
                      variant={supported ? 'primary' : 'quiet'}
                      blocked={item.state !== 'running' ? 'container is not running' : null}
                      onClick={() => setConnectModal({ open: true, initial: item })}
                    >
                      Connect
                    </Button>
                  </li>
                )
              })}
            </ul>
          )}
        </div>
        {connectModal.open && (
          <DbConnectDialog
            connection={connection}
            discovered={discovered}
            initial={connectModal.initial}
            onClose={() => setConnectModal({ open: false })}
            onConnected={(db) => {
              setConns((prev) => [...prev, db])
              setActiveDbId(db.id)
              setObjects(null)
              setSchemaColumns({})
              setSelectedTable(null)
              setSelectedRoutine(null)
              setStructure(null)
              setBrowseRes(null)
              setExactCount(null)
              setTab('data')
            }}
          />
        )}
      </div>
    )
  }

  return (
    <div className="flex min-h-0 flex-1 flex-col overflow-hidden">
      {/* Database header bar */}
      <div className="flex shrink-0 flex-wrap items-center gap-2 border-b bg-raised px-3 py-1.5">
        <span className="rounded border px-1.5 py-0.5 font-mono text-[10px] uppercase text-muted">
          {activeDb.engine}
        </span>
        <span className="font-mono text-xs font-semibold">{activeDb.label}</span>
        <span className="font-mono text-xs text-muted">
          {activeDb.username ? `${activeDb.username}@` : ''}
          {activeDb.database}
        </span>
        {activeDb.server_version && (
          <span className="text-xs text-muted max-md:hidden">· {activeDb.server_version}</span>
        )}
        <span className="flex-1" />
        <Button size="sm" variant={activeDb.read_only ? 'quiet' : 'danger'} onClick={() => void toggleMode()}>
          {activeDb.read_only ? 'Read only (unlock edits)' : 'Read / Write (lock)'}
        </Button>
        <Button size="sm" variant="quiet" onClick={() => setConnectModal({ open: true })}>
          + Connection
        </Button>
        <Button size="sm" variant="quiet" onClick={() => void disconnect(activeDb.id)}>
          Disconnect
        </Button>
      </div>

      {!activeDb.read_only && connection.environment === 'production' && (
        <div className="shrink-0 border-b bg-amber-wash px-3 py-1 text-xs">
          <strong>Production Read/Write mode is ON.</strong> Changes committed here affect live data immediately.
        </div>
      )}

      {activeDb.engine === 'redis' ? (
        <RedisView connectionId={cid} dbId={activeDb.id} readOnly={activeDb.read_only} />
      ) : activeDb.engine === 'mongodb' ? (
        <DocumentView connectionId={cid} dbId={activeDb.id} readOnly={activeDb.read_only} />
      ) : (
        <div className="flex min-h-0 flex-1 overflow-hidden">
          <ResizableSidebar
            label="Schema sidebar"
            width={sqlSidebar.width}
            collapsed={sqlSidebar.collapsed}
            config={sqlSidebar.config}
            onWidthChange={sqlSidebar.setWidth}
            onCollapseChange={sqlSidebar.setCollapsed}
            onResetWidth={sqlSidebar.resetWidth}
          >
            <ObjectExplorer
              engine={activeDb.engine}
              objects={objects}
              schemaColumns={schemaColumns}
              selectedObject={
                tab === 'source' && selectedRoutine
                  ? selectedRoutine
                  : selectedTable
                    ? { schema: selectedTable.schema, name: selectedTable.table, kind: 'table' }
                    : null
              }
              canSwitchDb={activeDb.engine !== 'sqlite'}
              onSwitchDb={(db) => void switchDatabase(db)}
              onRefresh={() => void loadObjects(activeDb.id)}
              onOpenObject={openObject}
              onOpenQuickJump={() => setShowQuickJump(true)}
              onOpenSearchData={() => setShowSearchData(true)}
              onOpenSchemaDiff={() => setShowSchemaDiff(true)}
              onOpenDesigner={(schema, table) =>
                setDesignerTarget({ schema, name: table, kind: 'table', mode: 'designer' })
              }
              onOpenTableAction={(schema, name, kind) =>
                setDesignerTarget({ schema, name, kind, mode: 'action' })
              }
              onGenerateSql={generateSql}
              onCollapse={() => sqlSidebar.setCollapsed(true)}
            />
          </ResizableSidebar>

          {/* Main workspace */}
          <section className="flex min-w-0 flex-1 flex-col overflow-hidden">
            <div className="flex shrink-0 flex-wrap items-center gap-2 border-b px-3 py-1.5">
              {sqlSidebar.collapsed && (
                <SidebarExpandButton text="Schema" onClick={() => sqlSidebar.setCollapsed(false)} />
              )}
              <Segmented
                label="Database view"
                name="db-tab"
                value={tab === 'source' ? 'structure' : tab}
                options={WORKSPACE_TABS.filter((item) => {
                  if (item.id === 'er') return activeDb.capabilities.supports_fk
                  if (item.id === 'activity') return activeDb.engine !== 'sqlite'
                  return true
                })}
                onChange={(next) => {
                  setSelectedRoutine(null)
                  setTab(next)
                }}
              />
              {selectedTable && tab === 'data' && (
                <span className="font-mono text-xs text-muted">
                  {selectedTable.schema}.{selectedTable.table}
                </span>
              )}
              {tableHistory.length > 0 && (
                <Button
                  size="sm"
                  variant="quiet"
                  onClick={() => {
                    const prev = tableHistory.at(-1)
                    if (!prev) return
                    setTableHistory((list) => list.slice(0, -1))
                    setSelectedTable(prev)
                    setFilters([])
                    setExactCount(null)
                    setOffset(0)
                  }}
                >
                  ← Back
                </Button>
              )}
              <span className="flex-1" />
              {stagedCount > 0 && (
                <div className="flex items-center gap-2">
                  <Button size="sm" variant="quiet" onClick={() => clearEdits(currentEditKey)}>
                    Discard ({stagedCount})
                  </Button>
                  <Button size="sm" variant="primary" onClick={() => setShowCommit(true)}>
                    Review &amp; commit ({stagedCount})
                  </Button>
                </div>
              )}
            </div>

            {action.error && <ErrorNote error={action.error} className="m-3" />}
            {(browseAction.error || browseError) && tab === 'data' && (
              <ErrorNote error={browseAction.error ?? browseError!} className="m-3" />
            )}
            {structError && tab === 'structure' && <ErrorNote error={structError} className="m-3" />}

            {tab === 'source' && selectedRoutine && (
              <RoutineView
                connectionId={cid}
                dbId={activeDb.id}
                schema={selectedRoutine.schema}
                name={selectedRoutine.name}
                kind={selectedRoutine.kind}
                signature={selectedRoutine.signature}
              />
            )}

            {tab === 'data' && selectedTable && browseRes && (
              <DataGrid
                engine={activeDb.engine}
                schema={selectedTable.schema}
                table={selectedTable.table}
                columns={structure?.columns ?? []}
                pk={structure?.primary_key ?? []}
                foreignKeys={structure?.foreign_keys ?? []}
                rowEstimate={currentRowEstimate}
                result={browseRes}
                staged={staged}
                readOnly={activeDb.read_only}
                canEdit={activeDb.capabilities.supports_edit}
                filters={filters}
                sorts={sorts}
                whereSql={whereSql}
                offset={offset}
                limit={limit}
                loading={Boolean(browseAction.busy)}
                exactCount={exactCount}
                counting={counting}
                onApplyQuery={(next) => {
                  setFilters(next.filters)
                  setSorts(next.sorts)
                  setWhereSql(next.whereSql)
                  setExactCount(null)
                  setOffset(0)
                }}
                onPage={setOffset}
                onPageSize={(nextSize) => {
                  setLimit(nextSize)
                  setOffset(0)
                }}
                onRequestCount={() => void requestExactCount()}
                onStageCell={(rk, pkObj, orig, col, val) =>
                  stageCellEdit(currentEditKey, rk, pkObj, orig, col, val)
                }
                onToggleDelete={(rk, pkObj, orig) => stageDeleteRow(currentEditKey, rk, pkObj, orig)}
                onAddRow={(values) => stageInsertRow(currentEditKey, `new-${Date.now().toString(36)}`, values)}
                onUpdateInsert={(id, col, val) => updateStagedInsert(currentEditKey, id, col, val)}
                onRemoveInsert={(id) => removeStagedInsert(currentEditKey, id)}
                onOpenExport={() => setShowExport(true)}
                onOpenImport={() => setShowImport(true)}
                onJumpFk={jumpFk}
              />
            )}
            {tab === 'data' && !selectedTable && (
              <p className="p-6 text-muted">Choose a table from the schema tree, or press Ctrl+K to jump.</p>
            )}
            {tab === 'structure' && structure && (
              <StructureView structure={structure} onJumpTable={(s, t) => openTable(s, t)} />
            )}
            {tab === 'er' && erData && (
              <ErDiagramView graph={erData} onJumpTable={(s, t) => openTable(s, t)} />
            )}
            {tab === 'sql' && (
              <QueryConsole
                connectionId={cid}
                dbId={activeDb.id}
                engine={activeDb.engine}
                readOnly={activeDb.read_only}
                objects={objects?.objects ?? []}
                schemaColumns={schemaColumns}
                tabs={consoleTabs}
                activeId={activeConsoleId}
                onChangeTabs={setConsoleTabs}
                onChangeActiveId={setActiveConsoleId}
              />
            )}
            {tab === 'activity' && <ActivityView connectionId={cid} dbId={activeDb.id} />}
          </section>
        </div>
      )}

      {connectModal.open && (
        <DbConnectDialog
          connection={connection}
          discovered={discovered}
          initial={connectModal.initial}
          onClose={() => setConnectModal({ open: false })}
          onConnected={(db) => {
            setConns((prev) => [...prev, db])
            setActiveDbId(db.id)
            setObjects(null)
            setSchemaColumns({})
            setSelectedTable(null)
            setSelectedRoutine(null)
            setStructure(null)
            setBrowseRes(null)
            setExactCount(null)
            setTab('data')
          }}
        />
      )}

      {showQuickJump && objects && (
        <QuickJumpDialog
          objects={objects.objects}
          schemaColumns={schemaColumns}
          onSelect={openObject}
          onClose={() => setShowQuickJump(false)}
        />
      )}

      {showSearchData && objects && (
        <SearchDataDialog
          connectionId={cid}
          dbId={activeDb.id}
          schemas={objects.schemas}
          defaultSchema={defaultSchema}
          onJumpHit={(schema, table, col, pkObj) => {
            const pkFilters: DbFilter[] = Object.entries(pkObj).map(([k, v]) => ({
              column: k, op: '=', value: v,
            }))
            openTable(schema, table, pkFilters)
            announce(`Jumped to ${schema}.${table}.${col}.`)
          }}
          onClose={() => setShowSearchData(false)}
        />
      )}

      {showSchemaDiff && objects && (
        <SchemaDiffDialog
          connectionId={cid}
          activeDb={activeDb}
          allConns={conns}
          schemas={objects.schemas}
          defaultSchema={defaultSchema}
          onClose={() => setShowSchemaDiff(false)}
        />
      )}

      {designerTarget && (
        <TableDesignerDialog
          connectionId={cid}
          dbId={activeDb.id}
          engine={activeDb.engine}
          schema={designerTarget.schema}
          name={designerTarget.name}
          kind={designerTarget.kind}
          structure={
            selectedTable?.schema === designerTarget.schema && selectedTable?.table === designerTarget.name
              ? structure
              : null
          }
          readOnly={activeDb.read_only}
          initialMode={designerTarget.mode}
          onClose={() => setDesignerTarget(null)}
          onDone={(msg) => {
            announce(msg)
            void loadObjects(activeDb.id)
            if (selectedTable?.schema === designerTarget.schema && selectedTable?.table === designerTarget.name) {
              void loadTable(activeDb.id, selectedTable.schema, selectedTable.table, {
                filters, sorts, whereSql, offset,
              })
            }
          }}
        />
      )}

      {showCommit && selectedTable && (
        <CommitDialog
          connectionId={cid}
          dbId={activeDb.id}
          request={{ schema_name: selectedTable.schema, table: selectedTable.table, ops: buildEditOps() }}
          readOnly={activeDb.read_only}
          onClose={() => setShowCommit(false)}
          onCommitted={(res) => {
            clearEdits(currentEditKey)
            announce(`Committed ${res.affected} row change(s).`)
            void loadTable(activeDb.id, selectedTable.schema, selectedTable.table, {
              filters, sorts, whereSql, offset,
            })
          }}
        />
      )}

      {showExport && selectedTable && (
        <ExportDialog
          connectionId={cid}
          dbId={activeDb.id}
          schema={selectedTable.schema}
          table={selectedTable.table}
          filters={filters}
          sorts={sorts}
          whereSql={whereSql}
          canDump={Boolean(activeDb.container_id && activeDb.capabilities.supports_dump)}
          onClose={() => setShowExport(false)}
        />
      )}

      {showImport && selectedTable && (
        <ImportDialog
          connectionId={cid}
          dbId={activeDb.id}
          schema={selectedTable.schema}
          table={selectedTable.table}
          onClose={() => setShowImport(false)}
          onImported={() =>
            void loadTable(activeDb.id, selectedTable.schema, selectedTable.table, {
              filters, sorts, whereSql, offset,
            })
          }
        />
      )}
    </div>
  )
}
