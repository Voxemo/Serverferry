'use client'

import { useState, type FormEvent } from 'react'
import { api } from '@/lib/api'
import { app, signedIn } from '@/lib/app'
import { duration } from '@/lib/format'
import { useAction } from '@/hooks/use-action'
import { PageLink } from '../admin/page-link'
import { ThemeSwitch } from '../shell/theme-switch'
import { Button } from '../ui/button'
import { ErrorNote, Notice, useCountdown } from '../ui/error-note'
import { Field } from '../ui/field'

export function LoginScreen() {
  const hasUsers = app.use((state) => state.hasUsers)
  const expired = app.use((state) => state.authExpired)
  const action = useAction()
  const wait = useCountdown(action.error)
  const [problems, setProblems] = useState<{ user_id?: string; password?: string }>({})

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (action.busy || wait) return
    const fields = event.currentTarget.elements
    const userId = fields.namedItem('user_id') as HTMLInputElement
    const password = fields.namedItem('password') as HTMLInputElement
    const found: typeof problems = {}
    if (!userId.value.trim()) found.user_id = 'Type your user ID.'
    if (!password.value) found.password = 'Type your password.'
    setProblems(found)
    if (found.user_id) return userId.focus()
    if (found.password) return password.focus()
    const session = await action.run('login', async () => {
      const user = await api.authLogin(userId.value.trim(), password.value)
      await signedIn(user)
      return user
    })
    if (!session) {
      password.focus()
      password.select()
    }
  }

  return (
    <div className="flex h-dvh flex-col">
      <header className="side flex h-12 shrink-0 items-center gap-2 px-4">
        <p className="flex-1 font-display text-lg font-semibold">Serverferry</p>
        <a
          href="/help"
          target="_blank"
          rel="noopener"
          className="mr-2 text-muted hover:text-ink hover:underline hover:underline-offset-2"
        >
          Help
        </a>
        <a
          href="/admin"
          target="_blank"
          rel="noopener"
          className="mr-2 text-muted hover:text-ink hover:underline hover:underline-offset-2"
        >
          Admin
        </a>
        <ThemeSwitch />
      </header>
      <main className="min-h-0 flex-1 overflow-y-auto">
        <div className="mx-auto max-w-[372px] px-4 py-8 md:py-[13vh]">
          <h1 className="font-display text-xl font-semibold">Sign in</h1>
          <p className="mt-1 mb-5 text-muted">Use the user ID and password an administrator gave you.</p>
          {!hasUsers && (
            <div className="mb-4">
              <Notice tone="action">
                No user accounts exist yet. Open the <PageLink to="/admin#/users">Admin panel</PageLink> to create the
                first user.
              </Notice>
            </div>
          )}
          <form onSubmit={submit} noValidate className="grid gap-4">
            {expired && !action.error && <Notice>Your login has ended. Sign in again to continue.</Notice>}
            {action.error && <ErrorNote error={action.error} />}
            <Field
              label="User ID"
              name="user_id"
              mono
              autoFocus
              autoComplete="username"
              autoCapitalize="none"
              spellCheck={false}
              error={problems.user_id}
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
              disabled={wait > 0 || !hasUsers}
            >
              {wait > 0 ? `Wait ${duration(wait * 1000)} before trying again` : 'Sign in'}
            </Button>
          </form>
          <p className="mt-5 text-xs text-muted">
            Accounts are created by administrators. Forgot your password? Ask an admin to reset it.
          </p>
        </div>
      </main>
    </div>
  )
}
