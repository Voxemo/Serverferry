'use client'

import { useState } from 'react'
import { api } from '@/lib/api'
import { cx } from '@/lib/cx'
import { serverName } from '@/lib/format'
import { invalidate, keys, useResource } from '@/lib/resource'
import { href, type Route } from '@/lib/route'
import { activeTerminal, openTerminal, terminalNote } from '@/lib/terminals'
import { tip } from '@/lib/tip'
import type { Connection, Project, TerminalInfo } from '@/lib/types'
import { useAction } from '@/hooks/use-action'
import { Toolbar } from '../shell/toolbar'
import { Button } from '../ui/button'
import { ErrorNote } from '../ui/error-note'
import { Checkbox } from '../ui/field'
import { HelpLink } from '../ui/help-link'
import { CloseIcon } from '../ui/icons'
import { Working } from '../ui/status'
import { PsqlDialog } from './psql-dialog'
import { KIND, KindIcon } from './terminal-kind'
import { TerminalPane } from './terminal-pane'

export function TerminalTab({
  connection,
  project,
  route,
}: {
  connection: Connection
  project?: Project
  route: Route
}) {
  const cid = connection.id
  const terminals = useResource(keys.terminals(cid), () => api.terminals(cid))
  // The server forgets a shell when it exits. Keep its last output here until the tab is closed.
  const [ended, setEnded] = useState<TerminalInfo[]>([])
  const [root, setRoot] = useState(true)
  const [login, setLogin] = useState<TerminalInfo | null>(null)
  const action = useAction()
  const active = activeTerminal.use((state) => state[cid])

  const live = terminals.data ?? []
  const shown = [...live, ...ended.filter((item) => !live.some((other) => other.id === item.id))]
  const current = shown.find((item) => item.id === active) ?? shown[shown.length - 1]

  const open = (asRoot: boolean) =>
    action.run('open', () => openTerminal(cid, { root: asRoot, cwd: project?.working_dir }))

  /** The same kind of session again. psql needs its password again, which is not kept. */
  async function reopen(terminal: TerminalInfo) {
    if (terminal.kind === 'psql') return setLogin(terminal)
    const { container } = terminalNote(terminal.id)
    const opened =
      terminal.kind === 'container' && terminal.container_id
        ? await action.run('open', () =>
            openTerminal(cid, { kind: 'container', container_id: terminal.container_id! }, container),
          )
        : await open(terminal.root)
    if (opened) setEnded((items) => items.filter((item) => item.id !== terminal.id))
  }

  async function close(terminal: TerminalInfo) {
    const over = ended.some((item) => item.id === terminal.id)
    setEnded((items) => items.filter((item) => item.id !== terminal.id))
    if (!over) await action.run('close', () => api.closeTerminal(cid, terminal.id))
    invalidate(keys.terminals(cid))
  }

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <Toolbar>
        <label className="flex items-center gap-2 px-1">
          <Checkbox checked={root} onChange={(event) => setRoot(event.target.checked)} />
          Open as root
        </label>
        {project && (
          <span className="truncate text-xs text-muted">
            in <span className="font-mono">{project.working_dir}</span>
          </span>
        )}
        <Button size="sm" busy={action.busy === 'open'} onClick={() => void open(root)}>
          New server terminal
        </Button>
      </Toolbar>

      {(action.error || (terminals.error && !terminals.data)) && (
        <div className="grid gap-2 px-4 py-3">
          {action.error && <ErrorNote error={action.error} />}
          {terminals.error && !terminals.data && (
            <ErrorNote error={terminals.error} onRetry={() => void terminals.reload()} />
          )}
        </div>
      )}

      {shown.length > 0 && (
        <div className="flex shrink-0 overflow-x-auto border-b bg-bg px-2" role="group" aria-label="Open terminals">
          {shown.map((terminal, index) => {
            const selected = terminal.id === current?.id
            const over = ended.some((item) => item.id === terminal.id)
            return (
              <div
                key={terminal.id}
                className={cx('flex items-center border-r pr-1 first:border-l', selected && 'bg-sunken')}
              >
                <button
                  type="button"
                  aria-pressed={selected}
                  onClick={() => activeTerminal.set({ [cid]: terminal.id })}
                  className={cx(
                    'flex h-8 max-w-64 items-center gap-1.5 pr-1 pl-3 -outline-offset-2',
                    selected ? 'font-medium' : 'text-muted hover:text-ink',
                  )}
                >
                  <span className="shrink-0">
                    <KindIcon kind={terminal.kind} />
                  </span>
                  <span className="sr-only">{KIND[terminal.kind]}: </span>
                  <span className="truncate">{terminal.title || `Terminal ${index + 1}`}</span>
                  {over && <span className="font-normal text-muted">ended</span>}
                </button>
                <button
                  type="button"
                  aria-label={`Close ${terminal.title || `terminal ${index + 1}`}`}
                  {...tip('Close, and stop what runs in it')}
                  onClick={() => void close(terminal)}
                  className="flex size-6 items-center justify-center rounded text-muted hover:bg-line hover:text-ink [&_svg]:size-3"
                >
                  <CloseIcon />
                </button>
              </div>
            )
          })}
        </div>
      )}

      {shown.map((terminal) => (
        <TerminalPane
          key={terminal.id}
          connection={connection}
          terminal={terminal}
          visible={terminal.id === current?.id}
          onEnded={() => {
            setEnded((items) => (items.some((item) => item.id === terminal.id) ? items : [...items, terminal]))
            invalidate(keys.terminals(cid))
          }}
          onReopen={() => void reopen(terminal)}
          onClose={() => void close(terminal)}
        />
      ))}

      {!shown.length &&
        (terminals.data ? (
          <div className="max-w-md px-4 py-8 md:mx-auto md:py-[14vh]">
            <h2 className="font-display text-xl font-semibold">No terminal is open</h2>
            <p className="mt-1 text-muted">
              Opens a shell on {serverName(connection)}
              {root ? ', switches to root with sudo su' : ` as ${connection.username}`}
              {project && (
                <>
                  {root ? ' and goes to ' : ' in '}
                  <span className="font-mono text-xs wrap-anywhere text-ink-2">{project.working_dir}</span>
                </>
              )}
              . It survives a page reload and ends when you disconnect.{' '}
              <HelpLink to="terminal">More about terminals</HelpLink>
            </p>
            <Button className="mt-4" variant="primary" busy={action.busy === 'open'} onClick={() => void open(root)}>
              {root ? 'Open a root terminal' : 'Open a terminal'}
            </Button>
            <p className="mt-6 text-muted">
              For a shell inside a container, or psql in a database, go to{' '}
              <a
                href={href({ ...route, tab: 'containers', view: null })}
                className="font-medium text-link underline underline-offset-2"
              >
                Containers
              </a>
              . <HelpLink to="container-shell">How that works</HelpLink>
            </p>
          </div>
        ) : (
          !terminals.error && (
            <p className="flex items-center gap-2 p-4 text-muted">
              <Working /> Looking for open terminals
            </p>
          )
        ))}
      {login?.container_id && (
        <PsqlDialog
          connection={connection}
          container={{ id: login.container_id, name: terminalNote(login.id).container ?? login.title }}
          suggested={terminalNote(login.id)}
          route={route}
          onClose={() => setLogin(null)}
          onOpened={() => setEnded((items) => items.filter((item) => item.id !== login.id))}
        />
      )}
    </div>
  )
}
