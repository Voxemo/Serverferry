'use client'

import { Fragment, useState } from 'react'
import { adminApi, adminKeys } from '@/lib/admin-api'
import type { AdminRoute } from '@/lib/admin-route'
import { ACTION_GROUPS, actionText, detailsOf } from '@/lib/admin-text'
import type { AdminAuditEntry } from '@/lib/admin-types'
import { cx } from '@/lib/cx'
import { useResource } from '@/lib/resource'
import { tip } from '@/lib/tip'
import { Button } from '../ui/button'
import { ErrorNote } from '../ui/error-note'
import type { Tone } from '../ui/status'
import { TagChange } from '../ui/tag-change'
import { FilterBar, NothingFound, useFilters, useServers } from './filters'
import {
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
  Waiting,
} from './parts'

const cols =
  'grid-cols-[116px_minmax(140px,1fr)_minmax(180px,1.2fr)_minmax(130px,1.2fr)_minmax(150px,1.1fr)_104px_84px_76px] @max-6xl:grid-cols-[116px_minmax(130px,1fr)_minmax(170px,1.2fr)_minmax(130px,1.1fr)_84px_76px] @max-3xl:grid-cols-[minmax(0,1fr)_auto]'

const RESULT: Record<string, [Tone | undefined, string]> = {
  ok: [undefined, 'Done'],
  failed: ['bad', 'Failed'],
  denied: ['action', 'Refused'],
}

export function Activity({ route }: { route: AdminRoute }) {
  const { params } = route
  const filters = useFilters('activity', params)
  const query = { ...filters.query, action: params.action, result: params.result }
  const paged = { ...query, limit: PAGE_SIZE, offset: filters.offset }
  const audit = useResource(adminKeys.audit(paged), () => adminApi.audit(paged))
  const page = useKept(audit.data)
  const servers = useServers()

  return (
    <>
      <FilterBar params={params} filters={filters} exportKind="audit" exportQuery={query} what="all events">
        <Select
          label="Action"
          value={params.action ?? ''}
          onChange={(event) => filters.set({ action: event.target.value })}
          className="sm:w-48"
        >
          <option value="">Any action</option>
          {ACTION_GROUPS.map((group) => (
            <optgroup key={group.label} label={group.label}>
              {group.actions.map(([action, label]) => (
                <option key={action} value={action}>
                  {label}
                </option>
              ))}
            </optgroup>
          ))}
        </Select>
        <Select
          label="Result"
          value={params.result ?? ''}
          onChange={(event) => filters.set({ result: event.target.value })}
          className="sm:w-28"
        >
          <option value="">Any result</option>
          {Object.entries(RESULT).map(([id, [, label]]) => (
            <option key={id} value={id}>
              {label}
            </option>
          ))}
        </Select>
      </FilterBar>
      <Scroll>
        {page ? (
          page.items.length ? (
            <div className="-mt-px">
              <Table
                label="Everything done through the app"
                cols={cols}
                dim={!audit.data}
                heads={[
                  { text: 'When' },
                  { text: 'Person' },
                  { text: 'Action' },
                  { text: 'On what' },
                  { text: 'Server', className: '@max-6xl:hidden' },
                  { text: 'From IP', className: '@max-6xl:hidden' },
                  { text: 'Result', className: 'pl-[18px]' },
                  { text: 'Actions', className: 'sr-only' },
                ]}
              >
                {page.items.map((entry) => {
                  const server = servers.find(entry.host_key)
                  return (
                    <Row
                      key={entry.id}
                      entry={entry}
                      label={server?.label ?? null}
                      host={server?.host ?? entry.host_key}
                    />
                  )
                })}
              </Table>
            </div>
          ) : (
            <NothingFound active={filters.active} onClear={filters.clear}>
              Nothing has been recorded yet.
            </NothingFound>
          )
        ) : (
          <Waiting resource={audit}>Reading the activity</Waiting>
        )}
        {page && <Pager offset={filters.offset} total={page.total} onChange={filters.goTo} />}
        {audit.error && page && <ErrorNote error={audit.error} onRetry={() => void audit.reload()} className="m-4" />}
      </Scroll>
    </>
  )
}

function Row({ entry, label, host }: { entry: AdminAuditEntry; label: string | null; host: string | null }) {
  const [open, setOpen] = useState(false)
  const [tone, result] = RESULT[entry.result] ?? [undefined, entry.result]
  const action = actionText(entry)
  return (
    <Fragment>
      <div role="row" className={cx(rowClass, cols, open && 'bg-hover')}>
        <Time at={entry.at} className="@max-3xl:order-2 @max-3xl:text-right" />
        <Person nickname={entry.nickname} user={entry.ssh_user} className="@max-3xl:order-3" />
        <span role="cell" className="truncate @max-3xl:order-1 @max-3xl:font-medium" {...tip(action)}>
          {action}
        </span>
        <span
          role="cell"
          className="truncate font-mono text-xs text-ink-2 @max-3xl:order-5"
          {...tip(entry.target)}
        >
          {entry.target}
        </span>
        {host ? (
          <Server label={label} host={host} className="@max-6xl:hidden" />
        ) : (
          <span role="cell" className="@max-6xl:hidden" />
        )}
        <span role="cell" className="truncate font-mono text-xs text-muted @max-6xl:hidden">
          {entry.source_ip}
        </span>
        <span role="cell" className="min-w-0 @max-3xl:order-4 @max-3xl:justify-self-end">
          <Marked tone={tone}>{result}</Marked>
        </span>
        <span role="cell" className="flex justify-end @max-3xl:order-6 @max-3xl:-mr-2.5">
          <Button size="sm" variant="quiet" aria-expanded={open} onClick={() => setOpen(!open)}>
            Details<span className="sr-only"> of {action}</span>
          </Button>
        </span>
      </div>
      {open && (
        <dl className="grid grid-cols-[repeat(auto-fit,minmax(180px,1fr))] gap-x-6 gap-y-3 border-b bg-surface px-4 py-3">
          <Detail name="Server" mono={Boolean(host)}>
            {host ?? 'Not about one server'}
          </Detail>
          <Detail name="From IP" mono={Boolean(entry.source_ip)}>
            {entry.source_ip ?? 'Not recorded'}
          </Detail>
          {detailsOf(entry.detail).map((item) => (
            <Detail key={item.name} name={item.name} mono>
              {item.from !== undefined ? <TagChange from={item.from} to={item.to} size="sm" wrap /> : item.to}
            </Detail>
          ))}
        </dl>
      )}
    </Fragment>
  )
}
