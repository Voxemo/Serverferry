'use client'

import { useState } from 'react'
import { api } from '@/lib/api'
import { app } from '@/lib/app'
import { cx } from '@/lib/cx'
import { ago, serverName } from '@/lib/format'
import { keys, useResource } from '@/lib/resource'
import { parseServer } from '@/lib/route'
import type { KnownInstance } from '@/lib/types'
import { useNow } from '@/hooks/use-now'
import { IconButton } from '../ui/button'
import { CloseIcon } from '../ui/icons'
import { ConnectForm, type Prefill } from './connect-form'

/** The connect form. With `server`, someone opened a link to it or their session ended. */
export function ConnectPage({ server }: { server: string | null }) {
  const instances = useResource(keys.instances, api.instances)
  const target = server ? parseServer(server) : null
  const endedUser = app.use((state) => (target ? state.ended[`${target.host}:${target.port}`] : undefined))
  const [picked, setPicked] = useState<KnownInstance | null>(null)

  const settings = useResource(keys.settings, api.settings)
  const listOnly = settings.data?.only_registered_instances ?? false
  const known = (instances.data ?? []).filter((item) => item.registered || !listOnly)
  const linked = target && known.find((item) => item.host === target.host && item.port === target.port)
  const chosen = picked ?? linked
  const empty = Boolean(instances.data) && !known.length
  const prefill: Prefill = chosen
    ? {
        host: chosen.host,
        port: chosen.port,
        username: (!picked && (target?.username ?? endedUser)) || chosen.default_username || chosen.last_username || '',
      }
    : { host: target?.host ?? '', port: target?.port ?? 22, username: target?.username ?? endedUser ?? '' }

  return (
    <main className="min-h-0 flex-1 overflow-y-auto">
      <div
        className={cx(
          'mx-auto grid gap-x-16 gap-y-10 px-4 py-8 sm:px-8 md:py-[9vh]',
          // Nothing to choose from yet: the form is the whole page.
          empty ? 'max-w-[404px]' : 'max-w-[880px] md:grid-cols-[minmax(0,1fr)_minmax(0,340px)]',
        )}
      >
        <section className="md:order-2">
          <h1 className="font-display text-xl font-semibold">
            {endedUser
              ? 'Your session ended, log in again'
              : chosen
                ? `Connect to ${serverName(chosen)}`
                : 'Connect to a server'}
          </h1>
          <p className="mt-1 mb-5 text-muted">
            {endedUser
              ? 'The SSH connection was closed. Anything already deploying continues on the server.'
              : `Deploy new versions, manage services and containers, read logs and open a terminal. Use the same login as for SSH.${empty ? ' The server is listed here afterwards, so next time you only type your password.' : ''}`}
          </p>
          <ConnectForm key={`${prefill.host}:${prefill.port}:${prefill.username}`} prefill={prefill} />
        </section>
        {!empty && (
          <KnownServers
            instances={known}
            loading={instances.loading && !instances.data}
            failed={Boolean(instances.error) && !instances.data}
            selected={chosen ?? null}
            onPick={setPicked}
            onForget={async (item) => {
              await api.forgetInstance(item.host, item.port)
              if (picked === item) setPicked(null)
              await instances.reload()
            }}
          />
        )}
      </div>
    </main>
  )
}

function KnownServers({
  instances,
  loading,
  failed,
  selected,
  onPick,
  onForget,
}: {
  instances: KnownInstance[]
  loading: boolean
  failed: boolean
  selected: KnownInstance | null
  onPick: (instance: KnownInstance) => void
  onForget: (instance: KnownInstance) => Promise<void>
}) {
  const now = useNow(60_000)
  return (
    <section aria-labelledby="known" className="min-w-0">
      <h2 id="known" className="flex h-7 items-center font-semibold">
        Servers your team has used
      </h2>
      <div className="mt-1 border-t border-ink">
        {instances.map((item) => (
          <div key={`${item.host}:${item.port}`} className="group relative flex items-center border-b">
            <button
              type="button"
              aria-pressed={selected === item}
              onClick={() => onPick(item)}
              className="grid min-w-0 flex-1 grid-cols-[minmax(0,1fr)_auto] gap-x-4 py-2 pr-2 pl-2 pointer-coarse:group-has-[[data-forget]]:pr-10 text-left hover:bg-hover aria-pressed:bg-accent-wash"
            >
              <span className="truncate">
                <span className="font-medium">{serverName(item)}</span>
                {item.location && <span className="text-muted">, {item.location}</span>}
              </span>
              <span className="text-right text-xs leading-5 text-ink-2">
                {item.environment === 'production' ? 'Production' : item.environment === 'staging' ? 'Staging' : ''}
              </span>
              <span className="truncate font-mono text-xs text-muted">
                {item.label ? item.host : item.last_username ? `as ${item.last_username}` : ''}
                {item.port === 22 ? '' : `:${item.port}`}
              </span>
              <span
                className={cx(
                  'text-right text-xs text-muted',
                  !item.registered && 'pointer-fine:group-focus-within:invisible pointer-fine:group-hover:invisible',
                )}
              >
                {item.last_connected_at ? ago(Date.parse(item.last_connected_at), now) : 'Never used'}
              </span>
            </button>
            {!item.registered && (
              <IconButton
                label={`Forget ${serverName(item)}`}
                onClick={() => void onForget(item).catch(() => {})}
                data-forget
                className="absolute right-1 size-7! opacity-0 group-hover:opacity-100 focus-visible:opacity-100 pointer-coarse:opacity-100"
              >
                <CloseIcon />
              </IconButton>
            )}
          </div>
        ))}
        {!instances.length && (
          <p className="max-w-prose py-3 text-muted">
            {loading
              ? 'Loading the list'
              : failed
                ? 'The list could not be loaded. You can still connect by typing an address.'
                : ''}
          </p>
        )}
      </div>
    </section>
  )
}
