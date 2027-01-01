'use client'

import { useEffect, useState, type FormEvent } from 'react'
import { api } from '@/lib/api'
import { copyText } from '@/lib/clipboard'
import { formatBytes, formatMongoInsert } from '@/lib/db-format'
import { useSidebarLayout } from '@/lib/db-layout'
import type {
  MongoCollectionInfo,
  MongoFindResult,
  MongoIndexInfo,
} from '@/lib/types'
import { useAction } from '@/hooks/use-action'
import { Button } from '../ui/button'
import { Dialog } from '../ui/dialog'
import { ErrorNote, Notice } from '../ui/error-note'
import { inputClass } from '../ui/field'
import { Segmented } from '../ui/segmented'
import {
  ResizableSidebar,
  SidebarCollapseButton,
  SidebarExpandButton,
  useSidebarToggleShortcut,
} from './resizable-sidebar'

type MongoTab = 'docs' | 'indexes'

const TABS: { id: MongoTab; label: string }[] = [
  { id: 'docs', label: 'Documents' },
  { id: 'indexes', label: 'Indexes' },
]

function docIdKey(doc: Record<string, unknown>): string {
  const id = doc._id
  if (id && typeof id === 'object' && '$oid' in id) return String((id as { $oid: unknown }).$oid)
  return JSON.stringify(id)
}

export function DocumentView({
  connectionId,
  dbId,
  readOnly,
}: {
  connectionId: string
  dbId: string
  readOnly: boolean
}) {
  const [collections, setCollections] = useState<MongoCollectionInfo[]>([])
  const [selected, setSelected] = useState<string | null>(null)
  const [tab, setTab] = useState<MongoTab>('docs')
  const [filterText, setFilterText] = useState('{}')
  const [sortText, setSortText] = useState('{}')
  const [skip, setSkip] = useState(0)
  const [limit] = useState(25)
  const [findRes, setFindRes] = useState<MongoFindResult | null>(null)
  const [indexes, setIndexes] = useState<MongoIndexInfo[]>([])
  const [editing, setEditing] = useState<{ doc: Record<string, unknown> | null; text: string } | null>(null)
  const [deleting, setDeleting] = useState<Record<string, unknown> | null>(null)
  const [note, setNote] = useState<string | null>(null)
  const [parseError, setParseError] = useState<string | null>(null)
  const action = useAction()
  const sidebar = useSidebarLayout('mongo')
  useSidebarToggleShortcut(sidebar.toggleCollapsed)

  useEffect(() => {
    let active = true
    api
      .mongoCollections(connectionId, dbId)
      .then((res) => {
        if (!active) return
        setCollections(res.collections)
        setSelected((prev) => prev ?? res.collections[0]?.name ?? null)
      })
      .catch(() => {})
    return () => {
      active = false
    }
  }, [connectionId, dbId])

  async function runFind(coll: string, skipOverride = skip, fText = filterText, sText = sortText) {
    let parsedFilter: Record<string, unknown> = {}
    let parsedSort: Record<string, number> = {}
    try {
      parsedFilter = JSON.parse(fText || '{}') as Record<string, unknown>
      parsedSort = JSON.parse(sText || '{}') as Record<string, number>
      setParseError(null)
    } catch {
      setParseError('Filter and sort must be valid JSON objects.')
      return
    }
    const res = await action.run('find', () =>
      api.mongoFind(connectionId, dbId, {
        collection: coll,
        filter: parsedFilter,
        sort: parsedSort,
        skip: skipOverride,
        limit,
      }),
    )
    if (res) setFindRes(res)
  }

  useEffect(() => {
    if (!selected) return
    let active = true
    if (tab === 'docs') {
      api
        .mongoFind(connectionId, dbId, { collection: selected, filter: {}, sort: {}, skip, limit })
        .then((res) => {
          if (active) setFindRes(res)
        })
        .catch(() => {})
    } else {
      api
        .mongoIndexes(connectionId, dbId, selected)
        .then((res) => {
          if (active) setIndexes(res)
        })
        .catch(() => {})
    }
    return () => {
      active = false
    }
  }, [connectionId, dbId, selected, tab, skip, limit])

  async function saveDoc(event: FormEvent) {
    event.preventDefault()
    if (!editing || !selected) return
    let parsed: Record<string, unknown>
    try {
      parsed = JSON.parse(editing.text) as Record<string, unknown>
    } catch {
      setParseError('Document must be valid JSON.')
      return
    }
    setParseError(null)
    if (editing.doc) {
      const updated = await action.run('save', () =>
        api.mongoUpdate(connectionId, dbId, selected, editing.doc!._id, parsed),
      )
      if (!updated) return
      setNote('Document updated.')
    } else {
      const inserted = await action.run('save', () => api.mongoInsert(connectionId, dbId, selected, parsed))
      if (!inserted) return
      setNote('Document inserted.')
    }
    setEditing(null)
    void runFind(selected, skip)
    void api
      .mongoCollections(connectionId, dbId)
      .then((res) => setCollections(res.collections))
      .catch(() => {})
  }

  async function runDeleteDoc() {
    if (!deleting || !selected) return
    const res = await action.run('del', () => api.mongoDelete(connectionId, dbId, selected, deleting._id))
    if (!res) return
    setDeleting(null)
    setNote('Document deleted.')
    void runFind(selected, skip)
    void api
      .mongoCollections(connectionId, dbId)
      .then((r) => setCollections(r.collections))
      .catch(() => {})
  }

  async function downloadExport(format: 'json' | 'jsonl') {
    if (!selected) return
    let parsedFilter: Record<string, unknown> = {}
    try {
      parsedFilter = JSON.parse(filterText || '{}') as Record<string, unknown>
    } catch {
      setParseError('Fix the filter JSON before exporting.')
      return
    }
    const resp = await fetch(api.mongoExportUrl(connectionId, dbId), {
      method: 'POST',
      credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ collection: selected, filter: parsedFilter, format }),
    })
    if (!resp.ok) {
      setNote('Export failed.')
      return
    }
    const blob = await resp.blob()
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = `${selected}.${format}`
    a.click()
    URL.revokeObjectURL(url)
  }

  return (
    <div className="flex min-h-0 flex-1 overflow-hidden">
      <ResizableSidebar
        label="Collections sidebar"
        width={sidebar.width}
        collapsed={sidebar.collapsed}
        config={sidebar.config}
        mobileClassName="max-md:w-44"
        onWidthChange={sidebar.setWidth}
        onCollapseChange={sidebar.setCollapsed}
        onResetWidth={sidebar.resetWidth}
      >
        <div className="flex items-center justify-between gap-2 border-b px-3 py-1.5">
          <span className="text-xs font-semibold">Collections</span>
          <SidebarCollapseButton label="Collapse collections sidebar" onClick={() => sidebar.setCollapsed(true)} />
        </div>
        <div className="min-h-0 flex-1 overflow-x-hidden overflow-y-auto p-1.5">
          {!collections.length ? (
            <p className="p-2 text-xs text-muted">No collections found.</p>
          ) : (
            <ul className="flex flex-col gap-0.5">
              {collections.map((c) => (
                <li key={c.name} className="min-w-0">
                  <button
                    type="button"
                    onClick={() => {
                      setSelected(c.name)
                      setSkip(0)
                      setFilterText('{}')
                      setSortText('{}')
                    }}
                    className={`flex w-full min-w-0 items-center justify-between gap-2 rounded px-2 py-1 text-left text-xs ${
                      selected === c.name ? 'bg-accent-wash font-semibold' : 'hover:bg-hover'
                    }`}
                  >
                    <span className="min-w-0 truncate font-mono">{c.name}</span>
                    <span className="shrink-0 text-[10px] tabular-nums text-muted">{c.document_count}</span>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </div>
        <div className="border-t p-2">
          <Button
            size="sm"
            variant="quiet"
            className="w-full"
            onClick={() =>
              void api
                .mongoCollections(connectionId, dbId)
                .then((res) => setCollections(res.collections))
                .catch(() => {})
            }
          >
            Refresh
          </Button>
        </div>
      </ResizableSidebar>

      <section className="flex min-w-0 flex-1 flex-col overflow-hidden">
        <div className="flex shrink-0 flex-wrap items-center gap-2 border-b px-3 py-1.5">
          {sidebar.collapsed && (
            <SidebarExpandButton text="Collections" onClick={() => sidebar.setCollapsed(false)} />
          )}
          <Segmented label="MongoDB view" name="mongo-tab" value={tab} options={TABS} onChange={setTab} />
          {selected && <span className="font-mono text-xs text-muted">{selected}</span>}
          <span className="flex-1" />
          {selected && tab === 'docs' && (
            <>
              <Button size="sm" variant="quiet" onClick={() => void downloadExport('jsonl')}>
                Export JSONL
              </Button>
              <Button size="sm" variant="quiet" onClick={() => void downloadExport('json')}>
                Export JSON
              </Button>
              <Button
                size="sm"
                variant="quiet"
                onClick={async () => {
                  const text = formatMongoInsert(selected, findRes?.documents ?? [])
                  const ok = await copyText(text)
                  setNote(ok ? 'Copied insertMany script.' : 'Copy failed.')
                }}
              >
                Copy insertMany
              </Button>
              {!readOnly && (
                <Button size="sm" variant="primary" onClick={() => setEditing({ doc: null, text: '{\n  \n}' })}>
                  + Insert
                </Button>
              )}
            </>
          )}
        </div>

        {action.error && <ErrorNote error={action.error} className="m-3" />}
        {parseError && <Notice tone="action" className="m-3">{parseError}</Notice>}
        {note && <Notice className="m-3">{note}</Notice>}

        {tab === 'docs' && selected && (
          <>
            <form
              onSubmit={(e) => {
                e.preventDefault()
                setSkip(0)
                void runFind(selected, 0)
              }}
              className="flex shrink-0 flex-wrap items-center gap-2 border-b bg-raised px-3 py-2"
            >
              <input
                aria-label="MongoDB JSON filter"
                value={filterText}
                onChange={(e) => setFilterText(e.target.value)}
                placeholder='{"status": "active"}'
                className={`${inputClass} h-7! min-w-48 flex-1 font-mono text-xs`}
              />
              <input
                aria-label="MongoDB JSON sort"
                value={sortText}
                onChange={(e) => setSortText(e.target.value)}
                placeholder='{"_id": -1}'
                className={`${inputClass} h-7! w-44 font-mono text-xs`}
              />
              <Button type="submit" size="sm" variant="primary" busy={action.busy === 'find'}>
                Find
              </Button>
            </form>

            <div className="min-h-0 flex-1 overflow-auto p-3">
              {!findRes?.documents.length ? (
                <p className="text-xs text-muted">No documents matched.</p>
              ) : (
                <ul className="grid gap-2">
                  {findRes.documents.map((doc) => (
                    <li key={docIdKey(doc)} className="rounded border bg-surface p-3">
                      <div className="mb-1.5 flex flex-wrap items-center justify-between gap-2">
                        <span className="font-mono text-[11px] text-muted">_id: {docIdKey(doc)}</span>
                        <div className="flex gap-1.5">
                          <Button
                            size="sm"
                            variant="quiet"
                            onClick={async () => {
                              const ok = await copyText(formatMongoInsert(selected, [doc]))
                              setNote(ok ? 'Copied insertOne.' : 'Copy failed.')
                            }}
                          >
                            Copy insertOne
                          </Button>
                          {!readOnly && (
                            <>
                              <Button
                                size="sm"
                                variant="quiet"
                                onClick={() => setEditing({ doc, text: JSON.stringify(doc, null, 2) })}
                              >
                                Edit
                              </Button>
                              <Button size="sm" variant="danger" onClick={() => setDeleting(doc)}>
                                Delete
                              </Button>
                            </>
                          )}
                        </div>
                      </div>
                      <pre className="max-h-64 overflow-auto whitespace-pre-wrap break-words font-mono text-xs">
                        {JSON.stringify(doc, null, 2)}
                      </pre>
                    </li>
                  ))}
                </ul>
              )}
            </div>

            {findRes && (
              <div className="flex shrink-0 items-center justify-between border-t px-3 py-1.5 text-xs text-muted">
                <span>
                  Showing {findRes.count} of {findRes.total_count.toLocaleString()} ({findRes.duration_ms} ms)
                </span>
                <div className="flex gap-1.5">
                  <Button
                    size="sm"
                    variant="quiet"
                    blocked={skip === 0 ? 'already on first page' : null}
                    onClick={() => setSkip(Math.max(0, skip - limit))}
                  >
                    Prev
                  </Button>
                  <Button
                    size="sm"
                    variant="quiet"
                    blocked={!findRes.has_more ? 'no more documents' : null}
                    onClick={() => setSkip(skip + limit)}
                  >
                    Next
                  </Button>
                </div>
              </div>
            )}
          </>
        )}

        {tab === 'indexes' && (
          <div className="overflow-auto p-4">
            <table className="w-full max-w-2xl border-collapse text-left text-xs">
              <thead>
                <tr className="border-b text-muted">
                  <th className="py-1.5 pr-3 font-medium">Name</th>
                  <th className="py-1.5 pr-3 font-medium">Keys</th>
                  <th className="py-1.5 pr-3 font-medium">Flags</th>
                </tr>
              </thead>
              <tbody>
                {indexes.map((idx) => (
                  <tr key={idx.name} className="border-b">
                    <td className="py-1.5 pr-3 font-mono">{idx.name}</td>
                    <td className="py-1.5 pr-3 font-mono">
                      {idx.keys.map((k) => `${k.field}: ${k.direction}`).join(', ')}
                    </td>
                    <td className="py-1.5 pr-3">
                      {[idx.unique && 'unique', idx.sparse && 'sparse'].filter(Boolean).join(', ') || '—'}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
            {selected && (
              <p className="mt-3 text-xs text-muted">
                Size: {formatBytes(collections.find((c) => c.name === selected)?.size_bytes)}
              </p>
            )}
          </div>
        )}
      </section>

      {editing && selected && (
        <Dialog
          title={editing.doc ? 'Edit document' : `Insert into ${selected}`}
          onClose={() => setEditing(null)}
          footer={
            <>
              <Button onClick={() => setEditing(null)}>Cancel</Button>
              <Button type="submit" form="mongo-edit-form" variant="primary" busy={action.busy === 'save'}>
                {editing.doc ? 'Save document' : 'Insert document'}
              </Button>
            </>
          }
        >
          <form id="mongo-edit-form" onSubmit={saveDoc} className="grid gap-2">
            <textarea
              aria-label="Document JSON"
              rows={14}
              value={editing.text}
              onChange={(e) => setEditing({ ...editing, text: e.target.value })}
              className={`${inputClass} h-auto! w-full py-2 font-mono text-xs`}
            />
          </form>
        </Dialog>
      )}

      {deleting && (
        <Dialog
          title="Delete document?"
          onClose={() => setDeleting(null)}
          footer={
            <>
              <Button onClick={() => setDeleting(null)}>Cancel</Button>
              <Button variant="danger" busy={action.busy === 'del'} onClick={() => void runDeleteDoc()}>
                Delete
              </Button>
            </>
          }
        >
          <p>
            Delete document <strong className="font-mono">{docIdKey(deleting)}</strong>?
          </p>
        </Dialog>
      )}
    </div>
  )
}
