import { createStore } from './store'

export interface DbHistoryItem {
  id: string
  sql: string
  at: string
  durationMs: number
  rowCount: number
  ok: boolean
}

export interface StagedTableEdits {
  /** rowKey -> column -> new value */
  updates: Record<string, { pk: Record<string, unknown>; original: Record<string, unknown>; changes: Record<string, unknown> }>
  inserts: { id: string; values: Record<string, unknown> }[]
  deletes: Record<string, { pk: Record<string, unknown>; original: Record<string, unknown> }>
}

export const EMPTY_EDITS: StagedTableEdits = { updates: {}, inserts: [], deletes: {} }

/** Strictly in-memory store: never writes SQL, query history, or row values to browser storage. */
export const dbDrafts = createStore<{
  history: Record<string, DbHistoryItem[]>
  edits: Record<string, StagedTableEdits>
}>({
  history: {},
  edits: {},
})

export const editKey = (dbId: string, schema: string, table: string) => `${dbId}:${schema}.${table}`

export function countEdits(staged: StagedTableEdits | undefined): number {
  if (!staged) return 0
  return Object.keys(staged.updates).length + staged.inserts.length + Object.keys(staged.deletes).length
}

export function getEdits(key: string): StagedTableEdits {
  return dbDrafts.get().edits[key] ?? EMPTY_EDITS
}

export function stageCellEdit(
  key: string,
  rowKey: string,
  pk: Record<string, unknown>,
  original: Record<string, unknown>,
  column: string,
  value: unknown,
) {
  const current = getEdits(key)
  const existing = current.updates[rowKey] ?? { pk, original, changes: {} }
  const nextChanges = { ...existing.changes }
  const origVal = original[column]
  if (Object.is(value, origVal) || (value === null && origVal === null)) {
    delete nextChanges[column]
  } else {
    nextChanges[column] = value
  }
  const nextUpdates = { ...current.updates }
  if (Object.keys(nextChanges).length) nextUpdates[rowKey] = { ...existing, changes: nextChanges }
  else delete nextUpdates[rowKey]
  dbDrafts.set({ edits: { ...dbDrafts.get().edits, [key]: { ...current, updates: nextUpdates } } })
}

export function stageDeleteRow(
  key: string,
  rowKey: string,
  pk: Record<string, unknown>,
  original: Record<string, unknown>,
) {
  const current = getEdits(key)
  const nextDeletes = { ...current.deletes }
  if (nextDeletes[rowKey]) delete nextDeletes[rowKey]
  else nextDeletes[rowKey] = { pk, original }
  dbDrafts.set({ edits: { ...dbDrafts.get().edits, [key]: { ...current, deletes: nextDeletes } } })
}

export function stageInsertRow(key: string, id: string, values: Record<string, unknown>) {
  const current = getEdits(key)
  dbDrafts.set({
    edits: { ...dbDrafts.get().edits, [key]: { ...current, inserts: [...current.inserts, { id, values }] } },
  })
}

export function updateStagedInsert(key: string, id: string, column: string, value: unknown) {
  const current = getEdits(key)
  const inserts = current.inserts.map((row) =>
    row.id === id ? { ...row, values: { ...row.values, [column]: value } } : row,
  )
  dbDrafts.set({ edits: { ...dbDrafts.get().edits, [key]: { ...current, inserts } } })
}

export function removeStagedInsert(key: string, id: string) {
  const current = getEdits(key)
  dbDrafts.set({
    edits: {
      ...dbDrafts.get().edits,
      [key]: { ...current, inserts: current.inserts.filter((row) => row.id !== id) },
    },
  })
}

export function clearEdits(key: string) {
  const next = { ...dbDrafts.get().edits }
  delete next[key]
  dbDrafts.set({ edits: next })
}

export function pushHistory(dbId: string, item: DbHistoryItem) {
  const prev = dbDrafts.get().history[dbId] ?? []
  dbDrafts.set({ history: { ...dbDrafts.get().history, [dbId]: [item, ...prev].slice(0, 50) } })
}

export function clearDbDrafts(dbId: string) {
  const nextHistory = { ...dbDrafts.get().history }
  delete nextHistory[dbId]
  const nextEdits = { ...dbDrafts.get().edits }
  for (const key of Object.keys(nextEdits)) {
    if (key.startsWith(`${dbId}:`)) delete nextEdits[key]
  }
  dbDrafts.set({ history: nextHistory, edits: nextEdits })
}
