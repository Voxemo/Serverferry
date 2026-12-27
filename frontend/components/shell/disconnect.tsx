'use client'

import { useState } from 'react'
import { api } from '@/lib/api'
import { app, disconnect } from '@/lib/app'
import { cx } from '@/lib/cx'
import { drafts, serverOf } from '@/lib/file-drafts'
import { isRunning, list, plural, serverName, who } from '@/lib/format'
import { findConnection, navigate, parseRoute, serverKey } from '@/lib/route'
import type { Connection } from '@/lib/types'
import { useAction } from '@/hooks/use-action'
import { Button, IconButton } from '../ui/button'
import { Dialog } from '../ui/dialog'
import { ErrorNote } from '../ui/error-note'
import { HelpLink } from '../ui/help-link'
import { CloseIcon } from '../ui/icons'

const MEANING = 'Closes the SSH connection and forgets your password'

/** Disconnects at once, unless a terminal or this person's deployment is still running, or typed text is not saved. */
function useDisconnect(connection: Connection) {
  const action = useAction()
  const [running, setRunning] = useState<{ terminals: number; deploying: boolean; unsaved: string[] } | null>(null)

  async function leave() {
    const { connections } = app.get()
    const shown = findConnection(parseRoute(location.hash).server, connections)?.id === connection.id
    await action.run('leave', async () => {
      await disconnect(connection)
      if (!shown) return
      const rest = app.get().connections
      const next = rest.find((item) => item.state === 'ready')
      navigate(next ? { server: serverKey(next, rest) } : {})
    })
  }

  async function ask() {
    if (connection.state !== 'ready') return leave()
    const deployment = app.get().deployments[connection.id]
    const deploying = Boolean(deployment && isRunning(deployment) && who(deployment, connection) === 'You')
    const terminals = (await action.run('look', () => api.terminals(connection.id)))?.length ?? 0
    const unsaved = drafts
      .get()
      .all.filter((draft) => draft.server === serverOf(connection))
      .map((draft) => draft.path)
    if (terminals || deploying || unsaved.length) setRunning({ terminals, deploying, unsaved })
    else await leave()
  }

  const dialog = running && (
    <Dialog
      title={`Disconnect from ${serverName(connection)}`}
      onClose={() => setRunning(null)}
      footer={
        <>
          <Button onClick={() => setRunning(null)}>Stay connected</Button>
          <Button variant="primary" autoFocus busy={action.busy === 'leave'} onClick={() => void leave()}>
            Disconnect
          </Button>
        </>
      }
    >
      <ul className="grid gap-2 text-ink-2">
        {running.terminals > 0 && (
          <li>
            {plural(running.terminals, 'terminal')} {running.terminals === 1 ? 'is' : 'are'} open. Whatever runs in{' '}
            {running.terminals === 1 ? 'it' : 'them'} is stopped.
          </li>
        )}
        {running.deploying && (
          <li>Your deployment is still running. It continues on the server, and its result is in History later.</li>
        )}
        {running.unsaved.length > 0 && (
          <li className="wrap-anywhere">
            What you typed in {list(running.unsaved)} is not saved. It stays in this page until you close or reload it.
          </li>
        )}
        <li>
          {MEANING}. <HelpLink to="disconnect">More about disconnecting</HelpLink>
        </li>
      </ul>
      {action.error && <ErrorNote error={action.error} className="mt-3" />}
    </Dialog>
  )
  return { ask: () => void ask(), busy: action.busy !== null, dialog }
}

export function DisconnectButton({
  connection,
  size = 'sm',
  className,
}: {
  connection: Connection
  size?: 'sm' | 'md'
  className?: string
}) {
  const { ask, busy, dialog } = useDisconnect(connection)
  return (
    <>
      <Button size={size} className={className} busy={busy} title={MEANING} onClick={ask}>
        Disconnect
      </Button>
      {dialog}
    </>
  )
}

/** The same for a row in the rail. For a connection that is already over, it only clears the row. */
export function DisconnectIcon({ connection }: { connection: Connection }) {
  const { ask, busy, dialog } = useDisconnect(connection)
  const over = connection.state === 'failed' || connection.state === 'closed'
  return (
    <>
      <IconButton
        label={
          over ? `Remove ${serverName(connection)} from this list` : `Disconnect ${serverName(connection)}. ${MEANING}.`
        }
        aria-busy={busy || undefined}
        onClick={ask}
        className={cx(
          'absolute top-1/2 right-1.5 size-6! -translate-y-1/2 hover:bg-line!',
          'opacity-0 group-hover:opacity-100 focus-visible:opacity-100 pointer-coarse:opacity-100 max-lg:opacity-100 [&_svg]:size-3.5',
        )}
      >
        <CloseIcon />
      </IconButton>
      {dialog}
    </>
  )
}
