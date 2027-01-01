'use client'

import { useEffect, useState, type FormEvent } from 'react'
import { api } from '@/lib/api'
import { copyText } from '@/lib/clipboard'
import { formatBytes } from '@/lib/db-format'
import { useSidebarLayout } from '@/lib/db-layout'
import type {
  RedisCommandResult,
  RedisInfoSummary,
  RedisKeyDetail,
  RedisKeySummary,
} from '@/lib/types'
import { useAction } from '@/hooks/use-action'
import { Button } from '../ui/button'
import { Dialog } from '../ui/dialog'
import { ErrorNote, Notice } from '../ui/error-note'
import { Field, inputClass, Select } from '../ui/field'
import { Segmented } from '../ui/segmented'
import {
  ResizableSidebar,
  SidebarCollapseButton,
  SidebarExpandButton,
  useSidebarToggleShortcut,
} from './resizable-sidebar'

type RedisTab = 'keys' | 'command' | 'info'

const TABS: { id: RedisTab; label: string }[] = [
  { id: 'keys', label: 'Keys' },
  { id: 'command', label: 'Command runner' },
  { id: 'info', label: 'Server info' },
]

function formatTtl(ttl: number): string {
  if (ttl === -1) return 'never'
  if (ttl === -2) return 'expired'
  if (ttl < 60) return `${ttl}s`
  if (ttl < 3600) return `${Math.floor(ttl / 60)}m ${ttl % 60}s`
  return `${Math.floor(ttl / 3600)}h ${Math.floor((ttl % 3600) / 60)}m`
}

function formatDuration(seconds: number): string {
  const d = Math.floor(seconds / 86400)
  const h = Math.floor((seconds % 86400) / 3600)
  const m = Math.floor((seconds % 3600) / 60)
  if (d > 0) return `${d}d ${h}h`
  if (h > 0) return `${h}h ${m}m`
  return `${m}m`
}

export function RedisView({
  connectionId,
  dbId,
  readOnly,
}: {
  connectionId: string
  dbId: string
  readOnly: boolean
}) {
  const [tab, setTab] = useState<RedisTab>('keys')
  const [pattern, setPattern] = useState('*')
  const [keyType, setKeyType] = useState('')
  const [keys, setKeys] = useState<RedisKeySummary[]>([])
  const [cursor, setCursor] = useState(0)
  const [done, setDone] = useState(true)
  const [dbsize, setDbsize] = useState<number | null>(null)
  const [selectedKey, setSelectedKey] = useState<string | null>(null)
  const [detail, setDetail] = useState<RedisKeyDetail | null>(null)
  const [editValue, setEditValue] = useState('')
  const [editTtl, setEditTtl] = useState('')
  const [showNew, setShowNew] = useState(false)
  const [newKey, setNewKey] = useState('')
  const [newType, setNewType] = useState<'string' | 'hash' | 'list' | 'set' | 'zset'>('string')
  const [newValue, setNewValue] = useState('')
  const [newTtl, setNewTtl] = useState('')
  const [confirmDelete, setConfirmDelete] = useState<string | null>(null)
  const [command, setCommand] = useState('INFO server')
  const [cmdResult, setCmdResult] = useState<RedisCommandResult | null>(null)
  const [info, setInfo] = useState<RedisInfoSummary | null>(null)
  const [note, setNote] = useState<string | null>(null)
  const action = useAction()
  const keyAction = useAction()
  const sidebar = useSidebarLayout('redis')
  useSidebarToggleShortcut(sidebar.toggleCollapsed, tab === 'keys')

  async function scan(reset: boolean, matchOverride?: string, typeOverride?: string) {
    const matchVal = matchOverride ?? pattern
    const typeVal = typeOverride ?? keyType
    const res = await action.run('scan', () =>
      api.redisScan(connectionId, dbId, {
        cursor: reset ? 0 : cursor,
        match: matchVal || '*',
        count: 100,
        key_type: typeVal || undefined,
      }),
    )
    if (!res) return
    setKeys((prev) => (reset ? res.keys : [...prev, ...res.keys]))
    setCursor(res.cursor)
    setDone(res.done)
    setDbsize(res.dbsize)
  }

  useEffect(() => {
    let active = true
    api
      .redisScan(connectionId, dbId, { cursor: 0, match: '*', count: 100 })
      .then((res) => {
        if (!active) return
        setKeys(res.keys)
        setCursor(res.cursor)
        setDone(res.done)
        setDbsize(res.dbsize)
      })
      .catch(() => {})
    return () => {
      active = false
    }
  }, [connectionId, dbId])

  useEffect(() => {
    if (tab !== 'info') return
    let active = true
    api
      .redisInfo(connectionId, dbId)
      .then((res) => {
        if (active) setInfo(res)
      })
      .catch(() => {})
    return () => {
      active = false
    }
  }, [tab, connectionId, dbId])

  async function inspect(key: string) {
    setSelectedKey(key)
    setNote(null)
    const res = await keyAction.run('get', () => api.redisGetKey(connectionId, dbId, key))
    if (!res) return
    setDetail(res)
    setEditValue(typeof res.value === 'string' ? res.value : JSON.stringify(res.value, null, 2))
    setEditTtl(res.ttl >= 0 ? String(res.ttl) : '')
  }

  async function saveValue() {
    if (!detail) return
    let parsed: unknown = editValue
    if (detail.type !== 'string') {
      try {
        parsed = JSON.parse(editValue)
      } catch {
        setNote('Invalid JSON for this Redis key type.')
        return
      }
    }
    const ttlNum = editTtl.trim() === '' ? null : Number(editTtl)
    if (ttlNum !== null && (!Number.isInteger(ttlNum) || ttlNum < -1)) {
      setNote('TTL must be a whole number of seconds, or blank for no expiry.')
      return
    }
    const updated = await keyAction.run('save', () =>
      api.redisSetKey(connectionId, dbId, {
        key: detail.key,
        type: detail.type as 'string' | 'hash' | 'list' | 'set' | 'zset',
        value: parsed,
        ttl: ttlNum,
      }),
    )
    if (!updated) return
    setDetail(updated)
    setKeys((prev) => prev.map((k) => (k.key === updated.key ? { ...k, ttl: updated.ttl, type: updated.type } : k)))
    setNote('Saved.')
  }

  async function saveTtlOnly() {
    if (!detail) return
    const ttlNum = editTtl.trim() === '' ? -1 : Number(editTtl)
    if (!Number.isInteger(ttlNum) || ttlNum < -1) {
      setNote('TTL must be seconds (>= 0) or blank to remove expiry.')
      return
    }
    const res = await keyAction.run('ttl', () => api.redisSetTtl(connectionId, dbId, detail.key, ttlNum))
    if (!res) return
    setDetail({ ...detail, ttl: res.ttl })
    setKeys((prev) => prev.map((k) => (k.key === detail.key ? { ...k, ttl: res.ttl } : k)))
    setNote('TTL updated.')
  }

  async function createKey(event: FormEvent) {
    event.preventDefault()
    if (!newKey.trim()) return
    let parsed: unknown = newValue
    if (newType !== 'string') {
      try {
        parsed = JSON.parse(newValue)
      } catch {
        setNote('Invalid JSON value.')
        return
      }
    }
    const ttlNum = newTtl.trim() === '' ? null : Number(newTtl)
    const created = await keyAction.run('create', () =>
      api.redisSetKey(connectionId, dbId, {
        key: newKey.trim(),
        type: newType,
        value: parsed,
        ttl: ttlNum,
      }),
    )
    if (!created) return
    setShowNew(false)
    setNewKey('')
    setNewValue('')
    setNewTtl('')
    setDetail(created)
    setSelectedKey(created.key)
    setEditValue(typeof created.value === 'string' ? created.value : JSON.stringify(created.value, null, 2))
    setEditTtl(created.ttl >= 0 ? String(created.ttl) : '')
    void scan(true)
  }

  async function runDelete(key: string) {
    const res = await keyAction.run('del', () => api.redisDeleteKey(connectionId, dbId, key))
    if (!res) return
    setConfirmDelete(null)
    setKeys((prev) => prev.filter((k) => k.key !== key))
    if (res.deleted) setDbsize((prev) => (prev === null ? null : Math.max(0, prev - 1)))
    if (selectedKey === key) {
      setSelectedKey(null)
      setDetail(null)
    }
    setNote('Key deleted.')
  }

  async function execCommand(event: FormEvent) {
    event.preventDefault()
    if (!command.trim()) return
    const res = await action.run('cmd', () => api.redisCommand(connectionId, dbId, command))
    if (res) setCmdResult(res)
  }

  return (
    <div className="flex min-h-0 flex-1 flex-col overflow-hidden">
      <div className="flex shrink-0 flex-wrap items-center gap-2 border-b px-3 py-1.5">
        {tab === 'keys' && sidebar.collapsed && (
          <SidebarExpandButton text="Keys" onClick={() => sidebar.setCollapsed(false)} />
        )}
        <Segmented
          label="Redis view"
          name="redis-tab"
          value={tab}
          options={TABS}
          onChange={(next) => {
            setTab(next)
            action.clear()
            keyAction.clear()
            setNote(null)
          }}
        />
        {dbsize !== null && (
          <span className="font-mono text-xs text-muted">{dbsize.toLocaleString()} keys in DB</span>
        )}
        <span className="flex-1" />
        {!readOnly && tab === 'keys' && (
          <Button size="sm" variant="primary" onClick={() => setShowNew(true)}>
            + New key
          </Button>
        )}
      </div>

      {action.error && <ErrorNote error={action.error} className="m-3" />}

      {tab === 'keys' && (
        <div className="flex min-h-0 flex-1 overflow-hidden">
          <ResizableSidebar
            label="Keys sidebar"
            width={sidebar.width}
            collapsed={sidebar.collapsed}
            config={sidebar.config}
            mobileClassName="max-md:w-56"
            onWidthChange={sidebar.setWidth}
            onCollapseChange={sidebar.setCollapsed}
            onResetWidth={sidebar.resetWidth}
          >
            <div className="flex items-center justify-between gap-2 border-b px-2.5 py-1.5">
              <span className="text-xs font-semibold">Keys</span>
              <SidebarCollapseButton label="Collapse keys sidebar" onClick={() => sidebar.setCollapsed(true)} />
            </div>
            <form
              onSubmit={(e) => {
                e.preventDefault()
                void scan(true)
              }}
              className="grid gap-1.5 border-b p-2"
            >
              <div className="flex gap-1.5">
                <input
                  aria-label="Key scan pattern"
                  value={pattern}
                  onChange={(e) => setPattern(e.target.value)}
                  placeholder="user:*"
                  className={`${inputClass} h-7! min-w-0 flex-1 font-mono text-xs`}
                />
                <Button type="submit" size="sm" busy={action.busy === 'scan'}>
                  SCAN
                </Button>
              </div>
              <Select
                aria-label="Filter by type"
                value={keyType}
                onChange={(e) => {
                  setKeyType(e.target.value)
                  void scan(true, pattern, e.target.value)
                }}
                className="h-7 text-xs"
              >
                <option value="">All types</option>
                <option value="string">string</option>
                <option value="hash">hash</option>
                <option value="list">list</option>
                <option value="set">set</option>
                <option value="zset">zset</option>
                <option value="stream">stream</option>
              </Select>
            </form>
            <div className="min-h-0 flex-1 overflow-x-hidden overflow-y-auto p-1.5">
              {!keys.length ? (
                <p className="p-2 text-xs text-muted">No matching keys returned in this SCAN batch.</p>
              ) : (
                <ul className="flex flex-col gap-0.5">
                  {keys.map((item) => (
                    <li key={item.key} className="min-w-0">
                      <button
                        type="button"
                        onClick={() => void inspect(item.key)}
                        className={`flex w-full min-w-0 items-center justify-between gap-2 rounded px-2 py-1 text-left text-xs ${
                          selectedKey === item.key ? 'bg-accent-wash font-semibold' : 'hover:bg-hover'
                        }`}
                      >
                        <span className="min-w-0 truncate font-mono">{item.key}</span>
                        <span className="shrink-0 font-mono text-[10px] text-muted">{item.type}</span>
                      </button>
                    </li>
                  ))}
                </ul>
              )}
              {!done && (
                <Button size="sm" variant="quiet" className="mt-2 w-full" onClick={() => void scan(false)}>
                  Load more (SCAN)
                </Button>
              )}
            </div>
            <p className="border-t px-2 py-1 text-[11px] text-muted">
              Uses non-blocking SCAN — never KEYS *.
            </p>
          </ResizableSidebar>

          <section className="flex min-w-0 flex-1 flex-col overflow-auto p-4">
            {keyAction.error && <ErrorNote error={keyAction.error} className="mb-3" />}
            {note && <Notice className="mb-3">{note}</Notice>}
            {!detail ? (
              <p className="text-muted">Select a key from the left to inspect its value, type, and TTL.</p>
            ) : (
              <div className="grid max-w-3xl gap-4">
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div className="min-w-0">
                    <h3 className="break-all font-mono text-sm font-semibold">{detail.key}</h3>
                    <p className="text-xs text-muted">
                      Type: <strong>{detail.type}</strong> · Size: {detail.size} · TTL: {formatTtl(detail.ttl)}
                      {detail.memory_bytes !== null ? ` · Memory: ${formatBytes(detail.memory_bytes)}` : ''}
                    </p>
                  </div>
                  <div className="flex flex-wrap gap-1.5">
                    <Button
                      size="sm"
                      variant="quiet"
                      onClick={async () => {
                        const text = typeof detail.value === 'string' ? detail.value : JSON.stringify(detail.value, null, 2)
                        const ok = await copyText(text)
                        setNote(ok ? 'Copied value.' : 'Copy failed.')
                      }}
                    >
                      Copy value
                    </Button>
                    <Button size="sm" variant="quiet" onClick={() => void inspect(detail.key)}>
                      Reload
                    </Button>
                    {!readOnly && (
                      <Button size="sm" variant="danger" onClick={() => setConfirmDelete(detail.key)}>
                        Delete key
                      </Button>
                    )}
                  </div>
                </div>

                {detail.truncated && (
                  <Notice>Value is truncated to keep this tab fast. Use the command runner for specific ranges.</Notice>
                )}

                <div className="flex flex-wrap items-end gap-2">
                  <Field
                    label="TTL (seconds, blank = no expiry)"
                    mono
                    value={editTtl}
                    disabled={readOnly}
                    onChange={(e) => setEditTtl(e.target.value)}
                    placeholder="never"
                    className="w-56"
                  />
                  {!readOnly && (
                    <Button size="sm" onClick={() => void saveTtlOnly()}>
                      Update TTL
                    </Button>
                  )}
                </div>

                <div>
                  <label htmlFor="redis-val" className="mb-1 block text-xs font-medium">
                    Value {detail.type !== 'string' ? '(JSON)' : ''}
                  </label>
                  <textarea
                    id="redis-val"
                    value={editValue}
                    readOnly={readOnly || detail.type === 'stream'}
                    onChange={(e) => setEditValue(e.target.value)}
                    rows={14}
                    className={`${inputClass} h-auto! w-full py-2 font-mono text-xs`}
                  />
                </div>

                {!readOnly && detail.type !== 'stream' && (
                  <div>
                    <Button variant="primary" busy={keyAction.busy === 'save'} onClick={() => void saveValue()}>
                      Save key value
                    </Button>
                  </div>
                )}
              </div>
            )}
          </section>
        </div>
      )}

      {tab === 'command' && (
        <div className="grid min-h-0 flex-1 grid-rows-[auto_1fr] gap-3 overflow-auto p-4">
          <form onSubmit={execCommand} className="grid max-w-3xl gap-2">
            <label htmlFor="redis-cmd" className="text-xs font-medium">
              Redis command {readOnly ? '(read-only allowlist active)' : '(FLUSHALL / FLUSHDB / SCRIPT always blocked)'}
            </label>
            <div className="flex gap-2">
              <input
                id="redis-cmd"
                value={command}
                onChange={(e) => setCommand(e.target.value)}
                placeholder="GET mykey"
                className={`${inputClass} flex-1 font-mono text-xs`}
              />
              <Button type="submit" variant="primary" busy={action.busy === 'cmd'}>
                Run
              </Button>
            </div>
          </form>
          {cmdResult && (
            <div className="max-w-3xl overflow-auto rounded border bg-surface p-3">
              <p className="mb-2 text-xs text-muted">
                <strong>{cmdResult.command}</strong> · {cmdResult.duration_ms} ms
              </p>
              <pre className="whitespace-pre-wrap break-words font-mono text-xs">
                {typeof cmdResult.result === 'string'
                  ? cmdResult.result
                  : JSON.stringify(cmdResult.result, null, 2)}
              </pre>
            </div>
          )}
        </div>
      )}

      {tab === 'info' && (
        <div className="overflow-auto p-4">
          {!info ? (
            <p className="text-muted">Loading Redis server info…</p>
          ) : (
            <dl className="grid max-w-2xl grid-cols-2 gap-3 sm:grid-cols-3">
              {[
                ['Version', info.version],
                ['Role / Mode', `${info.role} (${info.mode})`],
                ['Uptime', formatDuration(info.uptime_seconds)],
                ['Keys', info.dbsize.toLocaleString()],
                ['Clients', String(info.connected_clients)],
                ['Memory', `${info.used_memory_human} / ${info.maxmemory_human || 'unlimited'}`],
                ['Ops / sec', String(info.ops_per_sec)],
                ['Hit rate', info.hit_rate_pct !== null ? `${info.hit_rate_pct}%` : '—'],
              ].map(([k, v]) => (
                <div key={k} className="rounded border bg-surface p-3">
                  <dt className="text-xs text-muted">{k}</dt>
                  <dd className="mt-0.5 font-mono text-sm font-semibold">{v}</dd>
                </div>
              ))}
            </dl>
          )}
        </div>
      )}

      {showNew && (
        <Dialog
          title="New Redis key"
          onClose={() => setShowNew(false)}
          footer={
            <>
              <Button onClick={() => setShowNew(false)}>Cancel</Button>
              <Button type="submit" form="redis-new-form" variant="primary" busy={keyAction.busy === 'create'}>
                Create key
              </Button>
            </>
          }
        >
          <form id="redis-new-form" onSubmit={createKey} className="grid gap-3">
            <Field label="Key name" mono value={newKey} onChange={(e) => setNewKey(e.target.value)} required />
            <div className="grid grid-cols-2 gap-3">
              <div>
                <label htmlFor="redis-new-type" className="mb-1 block font-medium">
                  Type
                </label>
                <Select
                  id="redis-new-type"
                  tall
                  value={newType}
                  onChange={(e) => setNewType(e.target.value as typeof newType)}
                  className="w-full"
                >
                  <option value="string">string</option>
                  <option value="hash">hash (JSON object)</option>
                  <option value="list">list (JSON array)</option>
                  <option value="set">set (JSON array)</option>
                  <option value="zset">zset ([&#123;member, score&#125;])</option>
                </Select>
              </div>
              <Field
                label="TTL (seconds, optional)"
                mono
                value={newTtl}
                onChange={(e) => setNewTtl(e.target.value)}
                placeholder="never"
              />
            </div>
            <div>
              <label htmlFor="redis-new-val" className="mb-1 block font-medium">
                Value
              </label>
              <textarea
                id="redis-new-val"
                rows={6}
                value={newValue}
                onChange={(e) => setNewValue(e.target.value)}
                className={`${inputClass} h-auto! w-full py-2 font-mono text-xs`}
              />
            </div>
          </form>
        </Dialog>
      )}

      {confirmDelete && (
        <Dialog
          title="Delete Redis key?"
          onClose={() => setConfirmDelete(null)}
          footer={
            <>
              <Button onClick={() => setConfirmDelete(null)}>Cancel</Button>
              <Button variant="danger" busy={keyAction.busy === 'del'} onClick={() => void runDelete(confirmDelete)}>
                Delete key
              </Button>
            </>
          }
        >
          <p>
            Permanently delete <strong className="font-mono">{confirmDelete}</strong>?
          </p>
        </Dialog>
      )}
    </div>
  )
}
