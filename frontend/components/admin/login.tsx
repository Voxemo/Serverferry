'use client'

import { useState, type FormEvent } from 'react'
import { admin, adminApi } from '@/lib/admin-api'
import { SECTIONS, useAdminRoute } from '@/lib/admin-route'
import { duration } from '@/lib/format'
import { useAction } from '@/hooks/use-action'
import { ThemeSwitch } from '../shell/theme-switch'
import { Button } from '../ui/button'
import { ErrorNote, Notice, useCountdown } from '../ui/error-note'
import { Field } from '../ui/field'
import { PageLink } from './page-link'

export function Login() {
  const route = useAdminRoute()
  const expired = admin.use((state) => state.expired)
  const action = useAction()
  const wait = useCountdown(action.error)
  const [problems, setProblems] = useState<{ username?: string; password?: string }>({})
  const section = SECTIONS.find((item) => item.id === route.section)!.label

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (action.busy || wait) return
    const fields = event.currentTarget.elements
    const username = fields.namedItem('username') as HTMLInputElement
    const password = fields.namedItem('password') as HTMLInputElement
    const found: typeof problems = {}
    if (!username.value.trim()) found.username = 'Type the admin user name.'
    if (!password.value) found.password = 'Type the admin password.'
    setProblems(found)
    if (found.username) return username.focus()
    if (found.password) return password.focus()
    const session = await action.run('login', () => adminApi.login(username.value.trim(), password.value))
    if (session) admin.set({ status: 'in', session, expired: false })
    else {
      password.focus()
      password.select()
    }
  }

  return (
    <div className="flex h-dvh flex-col">
      <header className="side flex h-12 shrink-0 items-center gap-2 px-4">
        <p className="flex-1 font-display text-lg font-semibold">
          Serverferry<span className="ml-2 font-sans text-[13px] font-normal text-muted">Admin</span>
        </p>
        <ThemeSwitch />
      </header>
      <main className="min-h-0 flex-1 overflow-y-auto">
        <div className="mx-auto max-w-[372px] px-4 py-8 md:py-[13vh]">
          <h1 className="font-display text-xl font-semibold">Admin login</h1>
          <p className="mt-1 mb-5 text-muted">
            For access history, servers and settings. You do not need it to deploy:{' '}
            <PageLink to="/">open Serverferry</PageLink>.
          </p>
          <form onSubmit={submit} noValidate className="grid gap-4">
            {expired && !action.error && <Notice>Your admin login has ended. Log in to continue with {section}.</Notice>}
            {action.error && <ErrorNote error={action.error} />}
            <Field
              label="User name"
              name="username"
              autoFocus
              autoComplete="username"
              autoCapitalize="none"
              spellCheck={false}
              error={problems.username}
            />
            <Field
              label="Password"
              name="password"
              type="password"
              autoComplete="current-password"
              error={problems.password}
            />
            <Button
              type="submit"
              variant="primary"
              className="mt-1 h-9"
              busy={Boolean(action.busy)}
              disabled={wait > 0}
            >
              {wait > 0 ? `Wait ${duration(wait * 1000)} before trying again` : 'Log in'}
            </Button>
          </form>
          <details className="mt-5">
            <summary className="w-fit text-muted underline underline-offset-2">Nobody knows the password any more</summary>
            <p className="mt-1.5 text-ink-2">
              Whoever runs this app can set it again. Put a new ADMIN_PASSWORD in the .env file of the app itself, then run
              these two commands in the same folder:
            </p>
            <pre className="mt-1.5 overflow-x-auto font-mono text-xs leading-5">
              {'docker compose up -d\ndocker compose exec backend python -m app.reset_admin'}
            </pre>
          </details>
        </div>
      </main>
    </div>
  )
}
