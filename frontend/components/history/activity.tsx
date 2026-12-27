'use client'

import { actionText } from '@/lib/admin-text'
import { api } from '@/lib/api'
import { cx } from '@/lib/cx'
import { capital, fullTime, when } from '@/lib/format'
import { keys, useResource } from '@/lib/resource'
import { tip } from '@/lib/tip'
import type { Connection } from '@/lib/types'
import { ErrorNote } from '../ui/error-note'
import { Status, Working } from '../ui/status'

const cols =
  'grid-cols-[116px_minmax(120px,1fr)_minmax(160px,1.2fr)_minmax(120px,1.4fr)_minmax(100px,1fr)_120px] @max-3xl:grid-cols-[minmax(0,1fr)_auto]'

/** Everything done through Serverferry on this server, newest first. */
export function Activity({ connection }: { connection: Connection }) {
  const audit = useResource(keys.audit(connection.id), () => api.audit(connection.id))
  if (!audit.data) {
    return audit.error ? (
      <ErrorNote error={audit.error} onRetry={() => void audit.reload()} className="m-4" />
    ) : (
      <p className="flex items-center gap-2 p-4 text-muted">
        <Working /> Reading the activity
      </p>
    )
  }
  if (!audit.data.length) return <p className="p-4 text-muted">Nothing has been done on this server from here yet.</p>

  return (
    <div role="table" aria-label="Activity">
      <div
        role="row"
        className={cx(
          'grid h-8 items-center gap-x-4 border-b border-b-ink px-4 text-xs text-muted @max-3xl:sr-only',
          cols,
        )}
      >
        {['When', 'Who', 'Action', 'Target', 'From', 'Result'].map((heading) => (
          <span key={heading} role="columnheader">
            {heading}
          </span>
        ))}
      </div>
      {audit.data.map((entry) => {
        const ok = entry.result === 'ok' || entry.result === 'succeeded'
        return (
          <div
            key={entry.id}
            role="row"
            className={cx('grid min-h-9 items-center gap-x-4 border-b px-4 hover:bg-hover @max-3xl:py-2', cols)}
          >
            <time
              role="cell"
              dateTime={entry.at}
              {...tip(fullTime(entry.at))}
              className="text-muted tabular-nums @max-3xl:order-2 @max-3xl:text-right"
            >
              {when(entry.at)}
            </time>
            <span role="cell" className="truncate @max-3xl:order-3" {...tip(entry.ssh_user)}>
              {entry.nickname || entry.ssh_user || 'Unknown'}
            </span>
            <span role="cell" className="truncate font-medium @max-3xl:order-1">
              {actionText(entry)}
            </span>
            <span
              role="cell"
              className="truncate font-mono text-xs text-ink-2 @max-3xl:order-5 @max-3xl:col-span-2"
              {...tip(entry.target)}
            >
              {entry.target}
            </span>
            <span role="cell" className="truncate font-mono text-xs text-muted @max-3xl:hidden">
              {entry.source_ip}
            </span>
            <span role="cell" className="min-w-0 @max-3xl:order-4 @max-3xl:justify-self-end">
              <Status tone={ok ? 'ok' : 'bad'}>{ok ? 'Done' : capital(entry.result)}</Status>
            </span>
          </div>
        )
      })}
    </div>
  )
}
