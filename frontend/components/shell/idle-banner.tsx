'use client'

import { app, stayActive } from '@/lib/app'
import { duration, list, serverName } from '@/lib/format'
import { useAction } from '@/hooks/use-action'
import { useNow } from '@/hooks/use-now'
import { Button } from '../ui/button'
import { Mark } from '../ui/status'

const WARN_MS = 2 * 60_000

/** Two minutes before unused connections are closed. Any use of the page keeps them open as well. */
export function IdleBanner() {
  const connections = app.use((state) => state.connections)
  const now = useNow(1000)
  const action = useAction()
  const closing = connections.filter(
    (item) => item.state === 'ready' && item.idle_closes_at && Date.parse(item.idle_closes_at) - now < WARN_MS,
  )
  if (!closing.length) return null
  const left = Math.min(...closing.map((item) => Date.parse(item.idle_closes_at!))) - now

  return (
    <div role="alert" className="flex flex-wrap items-center gap-x-3 gap-y-1 border-b bg-amber-wash px-4 py-1.5">
      <Mark tone="action" />
      <p className="flex-1">
        <span className="font-medium">Still there?</span>{' '}
        <span className="text-ink-2">
          {list(closing.map(serverName))} {closing.length === 1 ? 'disconnects' : 'disconnect'} in{' '}
          <span aria-hidden className="font-mono text-xs tabular-nums">
            {duration(left)}
          </span>
          <span className="sr-only">less than two minutes</span>, because nobody used Serverferry.
        </span>
      </p>
      <Button size="sm" busy={Boolean(action.busy)} onClick={() => void action.run('stay', stayActive)}>
        Stay connected
      </Button>
    </div>
  )
}
