'use client'

import { Fragment, useState } from 'react'
import { adminApi, adminKeys } from '@/lib/admin-api'
import { adminHref, type AdminRoute } from '@/lib/admin-route'
import { browserName, CLOSED, ending } from '@/lib/admin-text'
import type { CloseReason, SshSessionEntry } from '@/lib/admin-types'
import { cx } from '@/lib/cx'
import { duration, fullTime, plural, serverName, when } from '@/lib/format'
import { invalidate, useResource } from '@/lib/resource'
import { tip } from '@/lib/tip'
import { useNow } from '@/hooks/use-now'
import { Button } from '../ui/button'
import { ErrorNote } from '../ui/error-note'
import { FilterBar, NothingFound, useFilters } from './filters'
import {
  Confirm,
  Detail,
  Marked,
  PAGE_SIZE,
  Pager,
  Person,
  rowClass,
  Scroll,
  Select,
  Server,
  Table,
  Time,
  useKept,
  usePoll,
  Waiting,
} from './parts'

const cols =
  'grid-cols-[minmax(130px,1.1fr)_minmax(170px,1.3fr)_104px_124px_76px_minmax(190px,1.5fr)_60px_96px] @max-6xl:grid-cols-[minmax(110px,1fr)_minmax(136px,1.1fr)_112px_70px_minmax(140px,1.5fr)_100px] @max-3xl:grid-cols-[minmax(0,1fr)_auto]'

const heads = [
  { text: 'Person' },
  { text: 'Server' },
  { text: 'From IP', className: '@max-6xl:hidden' },
  { text: 'Opened' },
  { text: 'Duration', className: 'text-right' },
  { text: 'How it closed', className: 'pl-[18px]' },
  { text: 'Deploys', className: 'text-right @max-6xl:hidden' },
  { text: 'Actions', className: 'sr-only' },
]

const openHeads = heads.map((head) => (head.text === 'How it closed' ? { ...head, text: 'State' } : head))

export function Access({ route }: { route: AdminRoute }) {
  const { params } = route
  const filters = useFilters('access', params)
  const [closing, setClosing] = useState<SshSessionEntry | null>(null)

  const openQuery = { ...filters.query, open: 'true', limit: '200' }
  const past = {
    ...filters.query,
    open: 'false',
    reason: params.closed,
    limit: PAGE_SIZE,
    offset: filters.offset,
  }
  // An open connection has no ending yet, so asking for one leaves the first table out.
  const open = useResource(params.closed ? null : adminKeys.sessions(openQuery), () => adminApi.sessions(openQuery))
  const history = useResource(adminKeys.sessions(past), () => adminApi.sessions(past))
  usePoll(open.reload, 10_000)
  usePoll(history.reload, 30_000)

  const openNow = useKept(open.data)
  const page = useKept(history.data)

  return (
    <>
      <FilterBar
        params={params}
        filters={filters}
        exportKind="sessions"
        exportQuery={{ ...filters.query, reason: params.closed }}
        what="all connections"
      >
        <Select
          label="How it closed"
          value={params.closed ?? ''}
          onChange={(event) => filters.set({ closed: event.target.value })}
          className="sm:w-44"
        >
          <option value="">Closed in any way</option>
          {(Object.keys(CLOSED) as CloseReason[]).map((reason) => (
            <option key={reason} value={reason}>
              {CLOSED[reason]}
            </option>
          ))}
        </Select>
      </FilterBar>
      <Scroll>
        <p className="px-4 pt-3 text-muted">
          Names come from the signed-in user account (older entries from before user accounts were self-reported).
          The SSH user next to a name and the IP address are verified.
        </p>
        {!params.closed && (
          <section aria-labelledby="open-now">
            <h2 id="open-now" className="px-4 pt-4 pb-2 font-semibold">
              Open now
              {openNow && openNow.total > 0 && (
                <span className="ml-2 font-normal text-muted">{plural(openNow.total, 'connection')}</span>
              )}
            </h2>
            {openNow ? (
              openNow.items.length ? (
                <Table label="Open connections" cols={cols} heads={openHeads}>
                  {openNow.items.map((entry) => (
                    <Row key={entry.id} entry={entry} onDisconnect={() => setClosing(entry)} />
                  ))}
                </Table>
              ) : (
                <p className="border-t border-ink px-4 py-3 text-muted">
                  {filters.active ? 'No open connection matches these filters.' : 'Nobody is connected right now.'}
                </p>
              )
            ) : (
              <Waiting resource={open}>Looking for open connections</Waiting>
            )}
            {open.error && openNow && <ErrorNote error={open.error} className="m-4" />}
          </section>
        )}
        <section aria-labelledby="closed">
          <h2 id="closed" className="px-4 pt-7 pb-2 font-semibold">
            {CLOSED[params.closed as CloseReason] ?? 'Closed'}
            {page && <span className="ml-2 font-normal text-muted">{plural(page.total, 'connection')}</span>}
          </h2>
          {page ? (
            page.items.length ? (
              <Table label="Closed connections" cols={cols} heads={heads} dim={!history.data}>
                {page.items.map((entry) => (
                  <Row key={entry.id} entry={entry} />
                ))}
              </Table>
            ) : (
              <NothingFound active={filters.active} onClear={filters.clear}>
                Nobody has connected to a server from here yet. Every login attempt will be listed, also the failed ones.
              </NothingFound>
            )
          ) : (
            <Waiting resource={history}>Reading the history</Waiting>
          )}
          {page && <Pager offset={filters.offset} total={page.total} onChange={filters.goTo} />}
          {history.error && page && (
            <ErrorNote error={history.error} onRetry={() => void history.reload()} className="m-4" />
          )}
        </section>
      </Scroll>
      {closing && (
        <Confirm
          title={`Disconnect ${closing.nickname ?? closing.ssh_user} from ${serverName(closing)}`}
          action="Disconnect"
          onClose={() => setClosing(null)}
          onConfirm={async () => {
            await adminApi.closeSession(closing.id)
            invalidate('admin/sessions')
            invalidate(adminKeys.instances)
          }}
        >
          <p>
            This closes their SSH connection{closing.terminals_opened > 0 && ' and every terminal in it'}. They see that
            an administrator closed it, and can connect again.
          </p>
          <p>A deploy that is running continues on the server.</p>
        </Confirm>
      )}
    </>
  )
}

function Row({ entry, onDisconnect }: { entry: SshSessionEntry; onDisconnect?: () => void }) {
  const [open, setOpen] = useState(false)
  const live = !entry.closed_at
  const { text, tone } = ending(entry)
  const name = entry.nickname ?? entry.ssh_user

  return (
    <Fragment>
      <div role="row" className={cx(rowClass, cols, open && 'bg-hover')}>
        <Person nickname={entry.nickname} user={entry.ssh_user} className="@max-3xl:order-1" />
        <Server label={entry.label} host={entry.host} className="@max-3xl:order-3" />
        <span role="cell" className="truncate font-mono text-xs text-ink-2 @max-6xl:hidden">
          {entry.source_ip}
        </span>
        <Time at={entry.opened_at} className="@max-3xl:order-2 @max-3xl:text-right" />
        <span role="cell" className="text-right font-mono text-xs text-ink-2 tabular-nums @max-3xl:order-4">
          {live ? (
            <Elapsed since={entry.connected_at ?? entry.opened_at} />
          ) : (
            entry.connected_at && duration(Date.parse(entry.closed_at!) - Date.parse(entry.connected_at))
          )}
        </span>
        <span role="cell" className="min-w-0 @max-3xl:order-5">
          <Marked wrap tone={tone} title={entry.closed_at ? `Closed ${fullTime(entry.closed_at)}` : undefined}>
            {text}
          </Marked>
        </span>
        <span role="cell" className="text-right tabular-nums @max-6xl:hidden">
          {entry.deployments > 0 && (
            <a
              href={adminHref('deployments', { server: entry.host_key, person: name })}
              className="font-medium text-link underline underline-offset-2"
              {...tip(`Deploys by ${name} on this server`)}
            >
              {entry.deployments}
            </a>
          )}
        </span>
        <span role="cell" className="flex justify-end @max-3xl:order-6">
          {onDisconnect ? (
            <Button size="sm" onClick={onDisconnect}>
              Disconnect<span className="sr-only"> {name}</span>
            </Button>
          ) : (
            <Button
              size="sm"
              variant="quiet"
              className="@max-3xl:-mr-2.5"
              aria-expanded={open}
              onClick={() => setOpen(!open)}
            >
              Details<span className="sr-only"> of the connection of {name}</span>
            </Button>
          )}
        </span>
      </div>
      {open && (
        <dl className="grid grid-cols-[repeat(auto-fit,minmax(170px,1fr))] gap-x-6 gap-y-3 border-b bg-surface px-4 py-3">
          <Detail name="Login attempt">{when(entry.opened_at)}</Detail>
          <Detail name="Logged in">{entry.connected_at ? when(entry.connected_at) : 'Never'}</Detail>
          <Detail name="Last used">{entry.last_activity_at ? when(entry.last_activity_at) : 'Not recorded'}</Detail>
          <Detail name="Closed">{entry.closed_at ? when(entry.closed_at) : 'Open'}</Detail>
          <Detail name="From IP" mono>
            {entry.source_ip ?? 'Not recorded'}
          </Detail>
          <Detail name="Server address" mono>
            {entry.host_key}
          </Detail>
          <Detail name="Browser">
            <span {...tip(entry.user_agent)}>{browserName(entry.user_agent)}</span>
          </Detail>
          <Detail name="Done in this time">
            {plural(entry.deployments, 'deploy')}, {plural(entry.terminals_opened, 'terminal')}
          </Detail>
        </dl>
      )}
    </Fragment>
  )
}

function Elapsed({ since }: { since: string }) {
  const now = useNow(1000)
  return duration(now - Date.parse(since))
}
