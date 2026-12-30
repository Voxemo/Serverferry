'use client'

import { useState, type FormEvent } from 'react'
import { api } from '@/lib/api'
import { signedIn, signOut } from '@/lib/app'
import type { UserSession } from '@/lib/types'
import { useAction } from '@/hooks/use-action'
import { ThemeSwitch } from '../shell/theme-switch'
import { Button } from '../ui/button'
import { ErrorNote, Notice } from '../ui/error-note'
import { Field } from '../ui/field'
import { PASSWORD_MIN, validateNewPassword } from './password-rules'

export function ChangePasswordForm({
  id = 'user-password-form',
  onChanged,
  submitLabel = 'Change password',
  showButton = false,
}: {
  id?: string
  onChanged: (updated: UserSession) => void
  submitLabel?: string
  showButton?: boolean
}) {
  const action = useAction()
  const [problems, setProblems] = useState<{ current?: string; next?: string; again?: string }>({})

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (action.busy) return
    const form = event.currentTarget
    const data = new FormData(form)
    const text = (name: string) => String(data.get(name) ?? '')
    const [current, next, again] = [text('current'), text('next'), text('again')]
    const found: typeof problems = validateNewPassword(next, again, current)
    if (!current) found.current = 'Type your current password.'
    setProblems(found)
    const first = Object.keys(found)[0]
    if (first) return (form.elements.namedItem(first) as HTMLInputElement).focus()
    const updated = await action.run('change', () => api.authChangePassword(current, next))
    if (!updated) return
    form.reset()
    onChanged(updated)
  }

  return (
    <form id={id} onSubmit={submit} noValidate className="grid gap-4">
      <Field
        label="Current password"
        name="current"
        type="password"
        autoFocus
        autoComplete="current-password"
        error={problems.current}
      />
      <Field
        label="New password"
        name="next"
        type="password"
        autoComplete="new-password"
        note={`At least ${PASSWORD_MIN} characters.`}
        error={problems.next}
      />
      <Field
        label="New password again"
        name="again"
        type="password"
        autoComplete="new-password"
        error={problems.again}
      />
      {action.error && <ErrorNote error={action.error} />}
      {showButton && (
        <Button type="submit" variant="primary" className="mt-1 h-9" busy={Boolean(action.busy)}>
          {submitLabel}
        </Button>
      )}
    </form>
  )
}

export function ForcePasswordChange({ user }: { user: UserSession }) {
  const out = useAction()
  return (
    <div className="flex h-dvh flex-col">
      <header className="side flex h-12 shrink-0 items-center gap-2 px-4">
        <p className="flex-1 font-display text-lg font-semibold">Serverferry</p>
        <ThemeSwitch />
      </header>
      <main className="min-h-0 flex-1 overflow-y-auto">
        <div className="mx-auto max-w-[400px] px-4 py-8 md:py-[11vh]">
          <h1 className="font-display text-xl font-semibold">Choose a new password</h1>
          <p className="mt-1 mb-4 text-muted">
            Signed in as <span className="font-mono text-ink">{user.user_id}</span>.
          </p>
          <div className="mb-5">
            <Notice tone="action">
              An administrator asked you to change your password before opening any servers.
            </Notice>
          </div>
          <ChangePasswordForm
            showButton
            submitLabel="Save new password"
            onChanged={(updated) => void signedIn(updated)}
          />
          <div className="mt-5 border-t pt-4">
            <Button
              variant="quiet"
              busy={Boolean(out.busy)}
              onClick={() => void out.run('logout', signOut)}
            >
              Sign out instead
            </Button>
            {out.error && <ErrorNote error={out.error} className="mt-2" />}
          </div>
        </div>
      </main>
    </div>
  )
}
