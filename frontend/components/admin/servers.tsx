'use client'

import { useState } from 'react'
import { adminHref, setParams, type AdminRoute } from '@/lib/admin-route'
import { address, resolvePath } from '@/lib/admin-text'
import type { AdminInstance } from '@/lib/admin-types'
import { cx } from '@/lib/cx'
import { plural, when } from '@/lib/format'
import { tip } from '@/lib/tip'
import { EnvironmentMark } from '../shell/environment'
import { Button } from '../ui/button'
import { ErrorNote } from '../ui/error-note'
import { useServers } from './filters'
import { Confirm, FilterText, Marked, rowClass, Scroll, Table, TextButton, usePoll, Waiting } from './parts'
import { ServerPanel } from './server-panel'

const cols =
  'grid-cols-[minmax(180px,1.4fr)_88px_minmax(110px,0.9fr)_minmax(190px,1.6fr)_124px_132px_72px] @max-5xl:grid-cols-[minmax(170px,1.4fr)_88px_minmax(180px,1.4fr)_132px_72px] @max-3xl:grid-cols-[minmax(0,1fr)_auto]'

const NEW = 'new'
export const editKey = (server: Pick<AdminInstance, 'host' | 'port'>) => `${server.host}:${server.port}`

export function Servers({ route }: { route: AdminRoute }) {
  const servers = useServers()
  usePoll(servers.reload, 30_000)
  const [changed, setChanged] = useState(false)
  // Where to go once the changes in the panel are given up. null = close it.
  const [leaving, setLeaving] = useState<{ to?: string } | null>(null)
  const { edit, find } = route.params
  const data = servers.data
  const chosen = data?.find((item) => editKey(item) === edit)

  const go = (to?: string) => {
    setChanged(false)
    setLeaving(null)
    setParams('servers', { find, edit: to })
  }
  const open = (to?: string) => (changed && to !== edit ? setLeaving({ to }) : go(to))

  const wanted = find?.toLowerCase()
  const shown = data?.filter(
    (item) =>
      !wanted || [item.host, item.label, item.location, item.ip].some((text) => text?.toLowerCase().includes(wanted)),
  )
  const added = shown?.filter((item) => item.registered) ?? []
  const others = shown?.filter((item) => !item.registered) ?? []
  const row = (item: AdminInstance) => (
    <Row key={editKey(item)} item={item} current={editKey(item) === edit} onOpen={() => open(editKey(item))} />
  )

  return (
    <>
      <div className="flex min-h-10 shrink-0 items-center gap-2 border-b px-4 py-1.5">
        <FilterText
          label="Find a server"
          placeholder="Find a server"
          value={find ?? ''}
          onChange={(text) => setParams('servers', { edit, find: text })}
          className="w-48!"
        />
        <Button
          size="sm"
          variant="primary"
          className="ml-auto"
          data-opens-panel
          aria-expanded={edit === NEW}
          onClick={() => open(NEW)}
        >
          Add server
        </Button>
      </div>
      <div className="relative flex min-h-0 flex-1">
        <Scroll>
          {!data ? (
            <Waiting resource={servers}>Reading the servers</Waiting>
          ) : !data.length ? (
            <div className="max-w-xl px-4 py-6">
              <p className="font-medium">No servers yet</p>
              <p className="mt-1 text-ink-2">
                Add a server to give it a name, say where it is, and set the folder the app works in. Servers that people
                connect to on their own also appear here.
              </p>
              <Button className="mt-3" onClick={() => open(NEW)}>
                Add server
              </Button>
            </div>
          ) : !shown?.length ? (
            <p className="px-4 py-6 text-muted">
              No server matches “{find}”.{' '}
              <TextButton onClick={() => setParams('servers', { edit })}>Show all servers</TextButton>
            </p>
          ) : (
            <>
              {added.length > 0 && (
                <div className="-mt-px">
                  <Table label="Registered servers" cols={cols} heads={heads}>
                    {added.map(row)}
                  </Table>
                </div>
              )}
              {others.length > 0 && (
                <section aria-labelledby="others">
                  <h2 id="others" className="px-4 pt-7 font-semibold">
                    Used, but not registered
                  </h2>
                  <p className="max-w-3xl px-4 pt-0.5 pb-2 text-muted">
                    People typed these addresses themselves. Register one to name it, mark it as production, or set its
                    folder.
                  </p>
                  <Table label="Servers that are not registered" cols={cols} heads={heads}>
                    {others.map(row)}
                  </Table>
                </section>
              )}
            </>
          )}
          {servers.error && data && (
            <ErrorNote error={servers.error} onRetry={() => void servers.reload()} className="m-4" />
          )}
        </Scroll>
        {(edit === NEW || chosen) && data && (
          <ServerPanel
            key={edit}
            server={chosen}
            servers={data}
            onChanged={setChanged}
            onClose={() => open()}
            onDone={(server) => go(server && editKey(server))}
          />
        )}
      </div>
      {leaving && (
        <Confirm
          title="Discard the changes to this server"
          action="Discard changes"
          onClose={() => setLeaving(null)}
          onConfirm={async () => go(leaving.to)}
        >
          <p>You changed something in the panel and did not save it.</p>
        </Confirm>
      )}
    </>
  )
}

const heads = [
  { text: 'Server' },
  { text: 'Environment' },
  { text: 'Location', className: '@max-5xl:hidden' },
  { text: 'Where the app works' },
  { text: 'Last used', className: '@max-5xl:hidden' },
  { text: 'Connections', className: 'pl-[18px]' },
  { text: 'Actions', className: 'sr-only' },
]

function Row({ item, current, onOpen }: { item: AdminInstance; current: boolean; onOpen: () => void }) {
  const env = item.project_dir && item.env_path ? resolvePath(item.project_dir, item.env_path) : null
  return (
    <div
      role="row"
      className={cx(rowClass, cols, 'min-h-12! py-1', current && 'bg-sunken hover:bg-sunken', !item.enabled && 'text-muted')}
    >
      <span role="cell" className="min-w-0 @max-3xl:order-1">
        <span className="block truncate font-medium">{item.label ?? item.host}</span>
        {item.label && <span className="block truncate font-mono text-xs text-muted">{address(item)}</span>}
      </span>
      <span role="cell" className="text-xs @max-3xl:order-2">
        {item.environment === 'other' ? (
          <span className="text-muted @max-3xl:hidden">Other</span>
        ) : (
          <EnvironmentMark environment={item.environment} className="h-5" />
        )}
      </span>
      <span role="cell" className="truncate @max-5xl:hidden" {...tip(item.location)}>
        {item.location ?? <span className="text-muted">Not set</span>}
      </span>
      <span role="cell" className="min-w-0 @max-3xl:order-3 @max-3xl:col-span-2">
        {item.project_dir ? (
          <>
            <span className="block truncate font-mono text-xs leading-5" {...tip(item.project_dir)}>
              {item.project_dir}
            </span>
            {env && (
              <span className="block truncate font-mono text-xs text-muted" {...tip(env)}>
                {env}
              </span>
            )}
          </>
        ) : (
          <span className="text-muted">Found after login</span>
        )}
      </span>
      <span role="cell" className="truncate text-muted @max-5xl:hidden">
        {item.last_connected_at ? when(item.last_connected_at) : 'Never'}
      </span>
      <span role="cell" className="min-w-0 @max-3xl:order-4">
        {!item.enabled ? (
          <Marked tone="action">{item.open_now ? `Off, ${item.open_now} still open` : 'Turned off'}</Marked>
        ) : item.open_now ? (
          <Marked tone="ok">
            <a
              href={adminHref('access', { server: item.ip ? `${item.ip}:${item.port}` : undefined })}
              className="underline underline-offset-2"
              {...tip(`${plural(item.open_now, 'open connection')}, show who`)}
            >
              {item.open_now} open
            </a>
          </Marked>
        ) : (
          <Marked>
            <span className="text-muted">None open</span>
          </Marked>
        )}
      </span>
      <span role="cell" className="flex justify-end @max-3xl:order-5">
        <Button size="sm" data-opens-panel aria-expanded={current} onClick={onOpen}>
          {item.registered ? 'Edit' : 'Register'}
          <span className="sr-only"> {item.label ?? item.host}</span>
        </Button>
      </span>
    </div>
  )
}
