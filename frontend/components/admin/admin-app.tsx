'use client'

import { useEffect, useRef, useState, type ReactNode } from 'react'
import { admin, leaveAdmin, openAdmin } from '@/lib/admin-api'
import { adminHref, SECTIONS, useAdminRoute, type AdminRoute, type Section } from '@/lib/admin-route'
import { pressedOutside } from '@/lib/backdrop'
import { cx } from '@/lib/cx'
import { useAction } from '@/hooks/use-action'
import { ThemeSwitch } from '../shell/theme-switch'
import { Button, IconButton } from '../ui/button'
import { ErrorNote } from '../ui/error-note'
import { CloseIcon, MenuIcon } from '../ui/icons'
import { Mark, Working } from '../ui/status'
import { Access } from './access'
import { Activity } from './activity'
import { Deployments } from './deployments'
import { Login } from './login'
import { Mapping } from './mapping'
import { PageLink } from './page-link'
import { PasswordDialog } from './password-dialog'
import { Servers } from './servers'
import { Settings, useSettingsChanged } from './settings'
import { Usage } from './usage'
import { Users } from './users'

export function AdminApp() {
  const status = admin.use((state) => state.status)
  const error = admin.use((state) => state.error)
  useEffect(() => void openAdmin(), [])

  if (status === 'in') return <Panel />
  if (status === 'out') return <Login />
  return (
    <main className="mx-auto w-full max-w-md px-4 pt-[14vh]">
      {status === 'failed' && error ? (
        <ErrorNote error={error} onRetry={() => void openAdmin()} />
      ) : (
        <p className="flex items-center gap-2 text-muted">
          <Working /> Opening the admin panel
        </p>
      )}
    </main>
  )
}

const VIEWS: Record<Section, (props: { route: AdminRoute }) => ReactNode> = {
  access: Access,
  usage: Usage,
  deployments: Deployments,
  activity: Activity,
  users: Users,
  servers: Servers,
  mapping: Mapping,
  settings: Settings,
}

function Panel() {
  const route = useAdminRoute()
  const [menu, setMenu] = useState(false)
  const [changing, setChanging] = useState(false)
  const session = admin.use((state) => state.session)
  const label = SECTIONS.find((item) => item.id === route.section)!.label
  const View = VIEWS[route.section]

  useEffect(() => {
    document.title = `${label} · Admin · Serverferry`
  }, [label])

  return (
    <div className="flex h-dvh">
      <Nav section={route.section} onPassword={() => setChanging(true)} className="hidden w-52 lg:flex" />
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="flex h-12 shrink-0 items-center gap-2 border-b px-4">
          <IconButton
            label="Sections and account"
            aria-haspopup="dialog"
            onClick={() => setMenu(true)}
            className="-ml-2 lg:hidden"
          >
            <MenuIcon />
          </IconButton>
          <h1 className="flex-1 truncate font-display text-lg font-semibold">
            {label}
            <span className="ml-2 font-sans text-[13px] font-normal text-muted lg:hidden">Admin</span>
          </h1>
          <ThemeSwitch className="max-sm:hidden" />
        </header>
        {session?.default_password && <DefaultPassword onChange={() => setChanging(true)} />}
        <View key={route.section} route={route} />
      </div>
      {menu && (
        <Drawer onClose={() => setMenu(false)}>
          <Nav
            section={route.section}
            onNavigate={() => setMenu(false)}
            onPassword={() => {
              setMenu(false)
              setChanging(true)
            }}
            className="min-h-0 flex-1"
          />
        </Drawer>
      )}
      {changing && <PasswordDialog onClose={() => setChanging(false)} />}
    </div>
  )
}

function Nav({
  section,
  className,
  onNavigate,
  onPassword,
}: {
  section: Section
  className?: string
  onNavigate?: () => void
  onPassword: () => void
}) {
  const session = admin.use((state) => state.session)
  const unsaved = useSettingsChanged()
  const out = useAction()
  const quiet =
    'flex h-7 w-full items-center rounded px-2 text-left text-ink-2 hover:bg-hover hover:text-ink max-lg:h-9'
  return (
    <div className={cx('side flex shrink-0 flex-col overflow-y-auto', className)}>
      <p className="flex h-12 shrink-0 items-baseline px-4 font-display text-lg leading-[48px]! font-semibold">
        Serverferry<span className="ml-2 font-sans text-[13px] font-normal text-muted">Admin</span>
      </p>
      <nav aria-label="Admin sections" className="px-2">
        {(['records', 'setup'] as const).map((group) => (
          <ul
            key={group}
            aria-label={group === 'records' ? 'Records' : 'Setup'}
            className={group === 'setup' ? 'mt-2 border-t pt-2' : undefined}
          >
            {SECTIONS.filter((item) => item.group === group).map((item) => {
              const current = item.id === section
              return (
                <li key={item.id}>
                  <a
                    href={adminHref(item.id)}
                    aria-current={current ? 'page' : undefined}
                    onClick={onNavigate}
                    className={cx(
                      'flex h-8 items-center justify-between rounded px-2 max-lg:h-9',
                      current
                        ? 'bg-accent-wash font-semibold'
                        : 'font-medium text-ink-2 hover:bg-hover hover:text-ink',
                    )}
                  >
                    {item.label}
                    {item.id === 'settings' && unsaved && !current && (
                      <span className="text-xs font-normal text-muted">not saved</span>
                    )}
                  </a>
                </li>
              )
            })}
          </ul>
        ))}
      </nav>
      <div className="min-h-6 flex-1" />
      <div className="px-2 pb-3">
        <PageLink to="/" className={quiet}>
          Back to Serverferry
        </PageLink>
        <PageLink to="/help#admin" className={quiet}>
          Admin guide
        </PageLink>
        <div className="mt-2 border-t pt-2">
          <p className="truncate px-2 text-xs leading-6 text-muted">Logged in as {session?.username}</p>
          <button type="button" className={quiet} onClick={onPassword}>
            Change password
          </button>
          <button
            type="button"
            className={quiet}
            aria-busy={Boolean(out.busy)}
            onClick={() => void out.run('out', leaveAdmin)}
          >
            Log out
          </button>
          {out.error && (
            <p role="alert" className="px-2 text-xs text-red">
              {out.error.message}
            </p>
          )}
        </div>
      </div>
    </div>
  )
}

function Drawer({ onClose, children }: { onClose: () => void; children: ReactNode }) {
  const ref = useRef<HTMLDialogElement>(null)
  useEffect(() => {
    ref.current?.showModal()
  }, [])
  return (
    <dialog
      ref={ref}
      aria-label="Sections and account"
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
        {children}
        <div className="border-t p-4 sm:hidden">
          <ThemeSwitch className="w-fit" />
        </div>
      </div>
    </dialog>
  )
}

const DISMISSED = 'admin.default-password-notice'
const wasDismissed = () => {
  try {
    return sessionStorage.getItem(DISMISSED) === '1'
  } catch {
    return false
  }
}

function DefaultPassword({ onChange }: { onChange: () => void }) {
  const [hidden, setHidden] = useState(wasDismissed)
  if (hidden) return null
  return (
    <section
      aria-label="Default password"
      className="flex shrink-0 flex-wrap items-center gap-x-4 gap-y-1 border-b bg-amber-wash px-4 py-1.5"
    >
      <p className="flex min-w-0 flex-1 basis-72 gap-2.5">
        <Mark tone="action" className="mt-[5px]" />
        <span>
          <span className="font-medium">This panel still uses the password it was installed with.</span>{' '}
          <span className="text-ink-2">Anyone who can read the app’s setup files can log in here.</span>
        </span>
      </p>
      <span className="flex gap-1">
        <Button size="sm" onClick={onChange}>
          Change password
        </Button>
        <Button
          size="sm"
          variant="quiet"
          title="Hides this until you open a new browser tab"
          onClick={() => {
            try {
              sessionStorage.setItem(DISMISSED, '1')
            } catch {}
            setHidden(true)
          }}
        >
          Not now
        </Button>
      </span>
    </section>
  )
}
