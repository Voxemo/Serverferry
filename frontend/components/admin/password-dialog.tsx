'use client'

import { useState, type FormEvent } from 'react'
import { admin, adminApi } from '@/lib/admin-api'
import { useAction } from '@/hooks/use-action'
import { Button } from '../ui/button'
import { Dialog } from '../ui/dialog'
import { ErrorNote } from '../ui/error-note'
import { Field } from '../ui/field'

const SHORTEST = 12

export function PasswordDialog({ onClose }: { onClose: () => void }) {
  const session = admin.use((state) => state.session)
  const action = useAction()
  const [done, setDone] = useState(false)
  const [problems, setProblems] = useState<{ current?: string; next?: string; again?: string }>({})

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (action.busy) return
    const form = event.currentTarget
    const data = new FormData(form)
    const text = (name: string) => String(data.get(name) ?? '')
    const [current, next] = [text('current'), text('next')]
    const found: typeof problems = {}
    if (!current) found.current = 'Type the password you logged in with.'
    if (next.length < SHORTEST) found.next = `Use at least ${SHORTEST} characters. This has ${next.length}.`
    else if (next === current) found.next = 'This is the current password. Choose a different one.'
    else if (text('again') !== next) found.again = 'The two new passwords are not the same.'
    setProblems(found)
    const first = Object.keys(found)[0]
    if (first) return (form.elements.namedItem(first) as HTMLInputElement).focus()
    const changed = await action.run('change', async () => {
      await adminApi.changePassword(current, next)
      return true
    })
    if (!changed) return
    if (session) admin.set({ session: { ...session, default_password: false } })
    setDone(true)
  }

  if (done) {
    return (
      <Dialog
        key="done"
        title="Password changed"
        onClose={onClose}
        footer={
          <Button variant="primary" autoFocus onClick={onClose}>
            Done
          </Button>
        }
      >
        <p className="text-ink-2">
          You stay logged in here. Anyone else who was logged in as admin has to log in again with the new password.
        </p>
      </Dialog>
    )
  }
  return (
    <Dialog
      title="Change the admin password"
      onClose={onClose}
      footer={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button type="submit" form="password-form" variant="primary" busy={Boolean(action.busy)}>
            Change password
          </Button>
        </>
      }
    >
      <form id="password-form" onSubmit={submit} noValidate className="grid gap-4">
        <p className="text-ink-2">
          Everyone who uses this panel shares one login. Pass the new password on through your password manager.
        </p>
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
          note={`At least ${SHORTEST} characters.`}
          error={problems.next}
        />
        <Field label="New password again" name="again" type="password" autoComplete="new-password" error={problems.again} />
        {action.error && <ErrorNote error={action.error} />}
      </form>
    </Dialog>
  )
}
