'use client'

import { useCallback, type ReactNode } from 'react'
import { adminApi, adminKeys } from '@/lib/admin-api'
import { PERIODS, periodOf, setParams, type Params, type Section } from '@/lib/admin-route'
import { hostKeyOf } from '@/lib/admin-text'
import type { AdminInstance } from '@/lib/admin-types'
import { serverName } from '@/lib/format'
import { useResource } from '@/lib/resource'
import { useAction } from '@/hooks/use-action'
import { Button } from '../ui/button'
import { DateInput } from '../ui/date-input'
import { ErrorNote } from '../ui/error-note'
import { FilterText, PAGE_SIZE, Select, TextButton } from './parts'

const DAY = 'h-7! w-[136px]! max-sm:flex-1'

export function useServers() {
  const servers = useResource(adminKeys.instances, adminApi.instances)
  const find = (hostKey: string | null): AdminInstance | undefined =>
    hostKey ? servers.data?.find((item) => hostKeyOf(item) === hostKey) : undefined
  return { ...servers, find }
}

/** Filters live in the address. Changing one goes back to the first page. */
export function useFilters(section: Section, params: Params) {
  const set = useCallback(
    (change: Params) => setParams(section, { ...params, page: undefined, ...change }),
    [section, params],
  )
  return {
    set,
    query: { host_key: params.server, person: params.person, ...periodOf(params) },
    offset: Math.max(0, (Number(params.page) || 1) - 1) * PAGE_SIZE,
    active: Object.entries(params).some(([name, value]) => value && name !== 'page'),
    clear: () => setParams(section, {}),
    goTo: (next: number) => set({ page: next ? String(next / PAGE_SIZE + 1) : undefined }),
  }
}

/** Server, person and period, which every history has, then what is special to this one. */
export function FilterBar({
  params,
  filters,
  children,
  exportKind,
  exportQuery,
  what,
}: {
  params: Params
  filters: ReturnType<typeof useFilters>
  children?: ReactNode
  exportKind: 'sessions' | 'audit' | 'deployments'
  exportQuery: Params
  /** What the file holds, for the tooltip. */
  what: string
}) {
  const servers = useServers()
  const download = useAction()
  const { set, active, clear } = filters
  const setPerson = useCallback((person: string) => set({ person }), [set])
  const options = (servers.data ?? []).filter(hostKeyOf)

  return (
    <div className="shrink-0 border-b">
      <div
        role="group"
        aria-label="Filters"
        className="flex min-h-10 flex-wrap items-center gap-2 px-4 py-1.5 max-sm:grid max-sm:grid-cols-2"
      >
        <Select
          label="Server"
          value={params.server ?? ''}
          onChange={(event) => set({ server: event.target.value })}
          className="sm:w-40"
        >
          <option value="">All servers</option>
          {options.map((item) => (
            <option key={`${item.host}:${item.port}`} value={hostKeyOf(item)!}>
              {serverName(item)}
            </option>
          ))}
          {params.server && !options.some((item) => hostKeyOf(item) === params.server) && (
            <option value={params.server}>{params.server}</option>
          )}
        </Select>
        <FilterText
          label="Person"
          placeholder="Name or SSH user"
          value={params.person ?? ''}
          onChange={setPerson}
          className="sm:w-40"
        />
        {children}
        <Select
          label="Period"
          value={params.period ?? ''}
          onChange={(event) => set({ period: event.target.value, from: undefined, to: undefined })}
          className="sm:w-32"
        >
          <option value="">Any time</option>
          {PERIODS.map((item) => (
            <option key={item.id} value={item.id}>
              {item.label}
            </option>
          ))}
          <option value="custom">Choose dates</option>
        </Select>
        {params.period === 'custom' && (
          <span className="flex items-center gap-2 max-sm:order-1 max-sm:col-span-2">
            <DateInput className={DAY} label="From" value={params.from} max={params.to} onChange={(from) => set({ from })} />
            <span className="text-muted">to</span>
            <DateInput className={DAY} label="To" value={params.to} min={params.from} onChange={(to) => set({ to })} />
          </span>
        )}
        {active && (
          <Button size="sm" variant="quiet" className="max-sm:order-2" onClick={clear}>
            Clear filters
          </Button>
        )}
        <Button
          size="sm"
          className="max-sm:order-2 sm:ml-auto"
          busy={Boolean(download.busy)}
          title={`Saves ${what} that match these filters as a CSV file`}
          onClick={() => void download.run('export', () => adminApi.export(exportKind, exportQuery))}
        >
          Export CSV
        </Button>
      </div>
      {download.error && <ErrorNote error={download.error} className="mx-4 mb-3" />}
    </div>
  )
}

export function NothingFound({
  active,
  onClear,
  children,
}: {
  active: boolean
  onClear: () => void
  children: string
}) {
  return (
    <p className="border-t border-ink px-4 py-6 text-muted">
      {active ? (
        <>
          Nothing matches these filters. <TextButton onClick={onClear}>Clear the filters</TextButton>
        </>
      ) : (
        children
      )}
    </p>
  )
}
