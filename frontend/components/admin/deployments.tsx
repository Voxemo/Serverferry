'use client'

import { Fragment, useState } from 'react'
import { adminApi, adminKeys } from '@/lib/admin-api'
import type { AdminRoute } from '@/lib/admin-route'
import type { AdminDeployment } from '@/lib/admin-types'
import { stripAnsi } from '@/lib/ansi'
import { cx } from '@/lib/cx'
import { duration, isCancelled, list, when } from '@/lib/format'
import { useResource } from '@/lib/resource'
import { tip } from '@/lib/tip'
import type { DeployState } from '@/lib/types'
import { Button } from '../ui/button'
import { CopyButton } from '../ui/copy-button'
import { ErrorNote } from '../ui/error-note'
import { LogView } from '../ui/log-view'
import { Status, type Tone } from '../ui/status'
import { TagChange } from '../ui/tag-change'
import { FilterBar, NothingFound, useFilters, useServers } from './filters'
import { PAGE_SIZE, Pager, Person, Scroll, Select, Server, Table, Time, useKept, usePoll, Waiting } from './parts'

const cols =
  'grid-cols-[116px_minmax(150px,1fr)_minmax(260px,1.9fr)_minmax(110px,0.9fr)_minmax(130px,0.9fr)_64px_104px_72px] @max-6xl:grid-cols-[108px_minmax(110px,1fr)_minmax(232px,1.8fr)_minmax(96px,0.9fr)_98px_72px] @max-3xl:grid-cols-[minmax(0,1fr)_auto]'

const RESULT: Record<DeployState, [Tone, string]> = {
  running: ['action', 'Running'],
  succeeded: ['ok', 'Succeeded'],
  failed: ['bad', 'Failed'],
  unknown: ['action', 'Unknown'],
}

const CANCELLED: [Tone, string] = ['idle', 'Cancelled']

/** What was asked for, when no tag changed. */
const WITHOUT_TAGS: Record<string, string> = {
  compose_down: 'Take everything down',
  stop: 'Stop',
  start: 'Start',
  restart: 'Restart',
}

export function Deployments({ route }: { route: AdminRoute }) {
  const { params } = route
  const filters = useFilters('deployments', params)
  const query = { ...filters.query, state: params.state }
  const paged = { ...query, limit: PAGE_SIZE, offset: filters.offset }
  const history = useResource(adminKeys.deployments(paged), () => adminApi.deployments(paged))
  const page = useKept(history.data)
  usePoll(history.reload, 15_000)
  const servers = useServers()

  return (
    <>
      <FilterBar
        params={params}
        filters={filters}
        exportKind="deployments"
        exportQuery={query}
        what="all deploys, without their output,"
      >
        <Select
          label="Result"
          value={params.state ?? ''}
          onChange={(event) => filters.set({ state: event.target.value })}
          className="sm:w-32"
        >
          <option value="">Any result</option>
          {(Object.keys(RESULT) as DeployState[]).map((state) => (
            <option key={state} value={state}>
              {RESULT[state][1]}
            </option>
          ))}
        </Select>
      </FilterBar>
      <Scroll>
        {page ? (
          page.items.length ? (
            <div className="-mt-px">
              <Table
                label="Deployments on all servers"
                cols={cols}
                dim={!history.data}
                heads={[
                  { text: 'When' },
                  { text: 'Server' },
                  { text: 'Change' },
                  { text: 'Services', className: '@max-6xl:hidden' },
                  { text: 'Person' },
                  { text: 'Took', className: 'text-right @max-6xl:hidden' },
                  { text: 'Result' },
                  { text: 'Actions', className: 'sr-only' },
                ]}
              >
                {page.items.map((item) => (
                  <Row key={item.id} item={item} host={servers.find(item.host_key)?.host ?? item.host_key} />
                ))}
              </Table>
            </div>
          ) : (
            <NothingFound active={filters.active} onClear={filters.clear}>
              Nothing has been deployed from here yet.
            </NothingFound>
          )
        ) : (
          <Waiting resource={history}>Reading the deploys</Waiting>
        )}
        {page && <Pager offset={filters.offset} total={page.total} onChange={filters.goTo} />}
        {history.error && page && (
          <ErrorNote error={history.error} onRetry={() => void history.reload()} className="m-4" />
        )}
      </Scroll>
    </>
  )
}

function Row({ item, host }: { item: AdminDeployment; host: string }) {
  const [open, setOpen] = useState(false)
  const [tone, result] = isCancelled(item) ? CANCELLED : RESULT[item.state]
  const services =
    item.kind === 'deploy_all' || item.kind === 'compose_down' ? `All of ${item.project}` : list(item.services)
  return (
    <Fragment>
      <div
        role="row"
        className={cx(
          'grid min-h-9 items-start gap-x-4 border-b px-4 py-1 *:min-h-7 *:py-1 hover:bg-hover @max-3xl:py-2 @max-3xl:*:min-h-0 @max-3xl:*:py-0.5',
          cols,
          open && 'bg-hover',
        )}
      >
        <Time at={item.started_at} className="@max-3xl:order-3" />
        <Server label={item.label} host={host} className="@max-3xl:order-1" />
        <div role="cell" className="grid min-w-0 gap-0.5 @max-3xl:order-5 @max-3xl:col-span-2">
          {item.changes.map((change) => (
            <TagChange key={change.env_var} from={change.from_tag} to={change.to_tag} size="sm" wrap />
          ))}
          {!item.changes.length && <span>{WITHOUT_TAGS[item.kind] ?? 'Same tags, newest images'}</span>}
          {item.kind === 'rollback' && <span className="text-xs text-muted">Rollback</span>}
          {item.recreate && <span className="text-xs text-muted">Recreated everything</span>}
          {item.error && <span className="text-xs text-ink-2">{item.error}</span>}
          <span className="hidden truncate text-xs text-muted @max-6xl:block">{services}</span>
        </div>
        <span role="cell" className="min-w-0 truncate @max-6xl:hidden" {...tip(`${services}, in ${item.working_dir}`)}>
          {services}
        </span>
        <Person nickname={item.nickname} user={item.ssh_user} className="@max-3xl:order-4 @max-3xl:justify-end" />
        <span role="cell" className="text-right font-mono text-xs leading-5 text-muted tabular-nums @max-6xl:hidden">
          {item.finished_at && duration(Date.parse(item.finished_at) - Date.parse(item.started_at))}
        </span>
        <span role="cell" className="@max-3xl:order-2 @max-3xl:justify-self-end">
          <Status tone={tone}>{result}</Status>
        </span>
        <span
          role="cell"
          className="flex justify-end py-0! @max-3xl:order-6 @max-3xl:col-span-2 @max-3xl:-ml-2.5 @max-3xl:justify-start"
        >
          <Button size="sm" variant="quiet" aria-expanded={open} onClick={() => setOpen(!open)}>
            Output<span className="sr-only"> of the deploy of {when(item.started_at)}</span>
          </Button>
        </span>
      </div>
      {open && <Output id={item.id} running={item.state === 'running'} />}
    </Fragment>
  )
}

function Output({ id, running }: { id: string; running: boolean }) {
  const log = useResource(adminKeys.deployLog(id), () => adminApi.deployLog(id))
  if (log.error?.code === 'not_found' && !log.data) {
    return (
      <p className="border-b bg-surface px-4 py-3 text-ink-2">
        The output cannot be read from here. Connect to the server and open History to see it.
      </p>
    )
  }
  if (log.error && !log.data) {
    return (
      <div className="border-b p-4">
        <ErrorNote error={log.error} onRetry={() => void log.reload()} />
      </div>
    )
  }
  const text = log.data?.text ?? ''
  const empty = !log.data
    ? 'Reading the output'
    : running
      ? 'Nothing printed yet. Open it again in a moment.'
      : 'No output was recorded.'
  return (
    <div className="relative border-b">
      <LogView text={text} label="Deployment output" empty={empty} className="h-72" />
      {text && (
        <div className="absolute top-2 right-5 rounded bg-surface">
          <CopyButton text={() => stripAnsi(text)} />
        </div>
      )}
    </div>
  )
}
