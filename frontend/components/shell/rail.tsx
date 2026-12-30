'use client'

import { useEffect, useRef, useState } from 'react'
import { app } from '@/lib/app'
import { pressedOutside } from '@/lib/backdrop'
import { cx } from '@/lib/cx'
import { capital, isRunning, serverName, VERBS } from '@/lib/format'
import { href, serverKey, useRoute } from '@/lib/route'
import type { Connection } from '@/lib/types'
import { ProfileDialog } from '../auth/profile-dialog'
import { IconButton } from '../ui/button'
import { CloseIcon, MenuIcon } from '../ui/icons'
import { Mark, Working, type Tone } from '../ui/status'
import { DisconnectIcon } from './disconnect'
import { ShellLinks } from './shell-links'
import { ThemeSwitch } from './theme-switch'

const environments = { production: 'Production', staging: 'Staging', other: '' } as const

function describe(connection: Connection): { tone: Tone; text: string } {
  switch (connection.state) {
    case 'ready':
      return { tone: 'ok', text: 'Connected' }
    case 'failed':
      return { tone: 'bad', text: 'Login failed' }
    case 'closed':
      return { tone: 'idle', text: 'Disconnected' }
    case 'awaiting_challenge':
      return { tone: 'action', text: 'Needs your answer' }
    case 'awaiting_host_key':
      return { tone: 'action', text: 'Check its key' }
    default:
      return { tone: 'idle', text: 'Connecting' }
  }
}

export function Rail({
  current,
  className,
  onNavigate,
}: {
  current?: string
  className?: string
  onNavigate?: () => void
}) {
  const connections = app.use((state) => state.connections)
  const deployments = app.use((state) => state.deployments)
  const user = app.use((state) => state.user)
  const connecting = useRoute().server === null
  const [profile, setProfile] = useState(false)

  return (
    <nav aria-label="Servers" className={cx('side flex shrink-0 flex-col', className)}>
      <p className="flex h-12 shrink-0 items-center px-4 font-display text-lg font-semibold">Serverferry</p>
      <ul className="min-h-0 overflow-y-auto px-2">
        {connections.map((item) => {
          const { tone, text } = describe(item)
          const deploying = item.state === 'ready' && isRunning(deployments[item.id])
          const detail = deploying
            ? capital(VERBS[deployments[item.id]!.kind].now)
            : item.state === 'ready'
              ? environments[item.environment]
              : text
          return (
            <li key={item.id} className="group relative">
              <a
                href={href({ server: serverKey(item, connections) })}
                aria-current={item.id === current ? 'page' : undefined}
                onClick={onNavigate}
                className={cx(
                  'grid grid-cols-[10px_1fr] items-center gap-x-2.5 rounded py-1.5 pr-8 pl-2',
                  item.id === current ? 'bg-accent-wash' : 'hover:bg-hover',
                )}
              >
                {deploying ? <Working className="-ml-px text-link" /> : <Mark tone={tone} />}
                <span className={cx('truncate', item.id === current ? 'font-semibold' : 'font-medium')}>
                  {serverName(item)}
                </span>
                <span className="col-start-2 truncate text-xs text-muted">
                  {/* While something is needed from the person, that is what the line says. */}
                  {item.label && tone !== 'action' && (
                    <>
                      <span className="font-mono">{item.host}</span>
                      {detail && ', '}
                    </>
                  )}
                  {detail}
                  {item.state === 'ready' && <span className="sr-only">, connected</span>}
                </span>
              </a>
              <DisconnectIcon connection={item} />
            </li>
          )
        })}
      </ul>
      <div className="px-2 pt-1 pb-3">
        <a
          href={href({})}
          aria-current={connecting ? 'page' : undefined}
          onClick={onNavigate}
          className={cx(
            'grid h-8 grid-cols-[10px_1fr] items-center gap-x-2.5 rounded px-2 font-medium',
            connecting
              ? 'bg-accent-wash'
              : 'text-ink-2 hover:bg-hover hover:text-ink',
          )}
        >
          <svg viewBox="0 0 10 10" className="size-2.5" aria-hidden>
            <path d="M5 0v10M0 5h10" stroke="currentColor" strokeWidth="1.6" />
          </svg>
          Connect a server
        </a>
      </div>
      {user && (
        <div className="mt-auto border-t px-2 pt-2">
          <button
            type="button"
            onClick={() => setProfile(true)}
            className="flex w-full items-center justify-between gap-2 rounded px-2 py-1.5 text-left hover:bg-hover"
          >
            <span className="min-w-0">
              <span className="block truncate font-medium">{user.display_name || user.user_id}</span>
              <span className="block truncate font-mono text-xs text-muted">{user.user_id}</span>
            </span>
            <span className="shrink-0 text-xs text-muted">Profile</span>
          </button>
        </div>
      )}
      <ShellLinks className={cx('px-4 pb-3', user ? 'pt-1' : 'mt-auto')} />
      {profile && <ProfileDialog onClose={() => setProfile(false)} />}
    </nav>
  )
}

/** The rail behind a button, for narrow screens. */
export function RailMenu({ current }: { current?: string }) {
  const [open, setOpen] = useState(false)
  return (
    <div className="-ml-2 lg:hidden">
      <IconButton label="Servers and theme" onClick={() => setOpen(true)} aria-haspopup="dialog">
        <MenuIcon />
      </IconButton>
      {open && <RailDrawer current={current} onClose={() => setOpen(false)} />}
    </div>
  )
}

function RailDrawer({ current, onClose }: { current?: string; onClose: () => void }) {
  const ref = useRef<HTMLDialogElement>(null)
  useEffect(() => {
    ref.current?.showModal()
  }, [])
  return (
    <dialog
      ref={ref}
      aria-label="Servers and theme"
      onCancel={(event) => {
        event.preventDefault()
        onClose()
      }}
      onPointerDown={(event) => pressedOutside(event) && onClose()}
      className="m-0 h-dvh max-h-none w-72 max-w-[85vw] side shadow-float"
    >
      <div className="flex h-full flex-col">
        <IconButton label="Close" onClick={onClose} className="absolute top-2 right-2">
          <CloseIcon />
        </IconButton>
        <Rail current={current} onNavigate={onClose} className="min-h-0 flex-1" />
        <div className="border-t p-4 sm:hidden">
          <ThemeSwitch className="w-fit" />
        </div>
      </div>
    </dialog>
  )
}
