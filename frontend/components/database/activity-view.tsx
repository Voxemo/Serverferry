'use client'

import { useCallback, useEffect, useState } from 'react'
import { api } from '@/lib/api'
import type { DbActiveQuery } from '@/lib/types'
import { useAction } from '@/hooks/use-action'
import { Button } from '../ui/button'
import { ErrorNote } from '../ui/error-note'

export function ActivityView({ connectionId, dbId }: { connectionId: string; dbId: string }) {
  const [rows, setRows] = useState<DbActiveQuery[] | null>(null)
  const action = useAction()

  const load = useCallback(async () => {
    const res = await action.run('load', () => api.dbActivity(connectionId, dbId))
    if (res) setRows(res)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [connectionId, dbId])

  useEffect(() => {
    let active = true
    api
      .dbActivity(connectionId, dbId)
      .then((res) => {
        if (active) setRows(res)
      })
      .catch(() => {})
    return () => {
      active = false
    }
  }, [connectionId, dbId])

  async function stop(pid: string, terminate: boolean) {
    await action.run(`stop-${pid}`, () => api.dbStopActivity(connectionId, dbId, pid, terminate))
    await load()
  }

  return (
    <div className="flex min-h-0 flex-1 flex-col overflow-hidden">
      <div className="flex shrink-0 items-center gap-2 border-b px-4 py-2">
        <h3 className="font-medium">Active queries &amp; locks</h3>
        <span className="flex-1" />
        <Button size="sm" onClick={() => void load()}>
          Refresh
        </Button>
      </div>
      <div className="min-h-0 flex-1 overflow-auto p-4">
        {action.error && <ErrorNote error={action.error} className="mb-3" />}
        {!rows ? (
          <p className="text-muted">Loading active queries…</p>
        ) : (
          <div className="grid gap-2">
            {rows.some((r) => r.blocked_by.length > 0) && (
              <div className="rounded border border-red bg-amber-wash p-3 text-xs">
                <strong>Blocking locks detected:</strong>{' '}
                {rows
                  .filter((r) => r.blocked_by.length > 0)
                  .map((r) => `PID ${r.pid} ← ${r.blocked_by.join(', ')}`)
                  .join(' · ')}
              </div>
            )}
            {rows.map((item) => (
              <div key={item.pid} className="rounded border bg-surface p-3">
                <div className="flex flex-wrap items-center gap-2 text-xs">
                  <span className="font-mono font-semibold">PID {item.pid}</span>
                  <span className="rounded bg-hover px-1.5 py-0.5">{item.state ?? 'unknown'}</span>
                  {item.username && <span className="font-mono text-muted">{item.username}</span>}
                  {item.duration_seconds !== null && (
                    <span className="text-muted">{item.duration_seconds}s</span>
                  )}
                  {item.wait_event && <span className="text-amber">{item.wait_event}</span>}
                  {item.blocked_by.length > 0 && (
                    <span className="text-red">Blocked by {item.blocked_by.join(', ')}</span>
                  )}
                  {item.is_self && <span className="text-muted">(this session)</span>}
                  <span className="flex-1" />
                  {!item.is_self && item.state === 'active' && (
                    <>
                      <Button size="sm" variant="quiet" onClick={() => void stop(item.pid, false)}>
                        Cancel
                      </Button>
                      <Button size="sm" variant="danger" onClick={() => void stop(item.pid, true)}>
                        Terminate
                      </Button>
                    </>
                  )}
                </div>
                <pre className="mt-2 overflow-x-auto font-mono text-xs text-ink-2 whitespace-pre-wrap">
                  {item.query || '(idle)'}
                </pre>
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  )
}
