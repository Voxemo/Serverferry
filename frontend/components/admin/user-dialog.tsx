'use client'

import { useState, type FormEvent } from 'react'
import { adminApi } from '@/lib/admin-api'
import { USER_ID_PATTERN, type AdminUser } from '@/lib/admin-types'
import { useAction } from '@/hooks/use-action'
import { generatePassword, PASSWORD_MIN, validateNewPassword } from '../auth/password-rules'
import { Button } from '../ui/button'
import { CopyButton } from '../ui/copy-button'
import { Dialog } from '../ui/dialog'
import { ErrorNote, Notice } from '../ui/error-note'
import { Checkbox, Field } from '../ui/field'

export function CreateUserDialog({
  onClose,
  onCreated,
}: {
  onClose: () => void
  onCreated: (user: AdminUser) => void
}) {
  const action = useAction()
  const [password, setPassword] = useState('')
  const [mustChange, setMustChange] = useState(true)
  const [created, setCreated] = useState<{ user: AdminUser; password: string } | null>(null)
  const [problems, setProblems] = useState<{ user_id?: string; password?: string }>({})

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (action.busy) return
    const form = event.currentTarget
    const data = new FormData(form)
    const userId = String(data.get('user_id') ?? '').trim().toLowerCase()
    const displayName = String(data.get('display_name') ?? '').trim() || null
    const found: typeof problems = {}
    if (!USER_ID_PATTERN.test(userId)) {
      found.user_id = 'Use 2–40 letters, numbers, dots, dashes or underscores.'
    }
    const pwCheck = validateNewPassword(password, password)
    if (pwCheck.next) found.password = pwCheck.next
    setProblems(found)
    const first = Object.keys(found)[0]
    if (first) return (form.elements.namedItem(first) as HTMLInputElement | null)?.focus()
    const user = await action.run('create', () =>
      adminApi.createUser({
        user_id: userId,
        display_name: displayName,
        password,
        must_change_password: mustChange,
      }),
    )
    if (!user) return
    onCreated(user)
    setCreated({ user, password })
  }

  if (created) {
    return (
      <Dialog
        key="created"
        title={`User ${created.user.user_id} created`}
        onClose={onClose}
        footer={
          <Button variant="primary" autoFocus onClick={onClose}>
            Done
          </Button>
        }
      >
        <div className="grid gap-3">
          <p className="text-ink-2">
            Share this user ID and password with the user once. Serverferry does not keep the password and cannot show
            it again after you close this window.
          </p>
          <dl className="grid grid-cols-[96px_1fr_auto] items-center gap-2 border-y py-3">
            <dt className="text-muted">User ID</dt>
            <dd className="font-mono font-medium">{created.user.user_id}</dd>
            <CopyButton text={() => created.user.user_id} label="Copy user ID" />
            <dt className="text-muted">Password</dt>
            <dd className="font-mono break-all">{created.password}</dd>
            <CopyButton text={() => created.password} label="Copy password" />
          </dl>
          {created.user.must_change_password && (
            <Notice>They will be asked to choose a new password on their first login.</Notice>
          )}
        </div>
      </Dialog>
    )
  }

  return (
    <Dialog
      title="Create user"
      onClose={onClose}
      footer={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button type="submit" form="create-user-form" variant="primary" busy={Boolean(action.busy)}>
            Create user
          </Button>
        </>
      }
    >
      <form id="create-user-form" onSubmit={submit} noValidate className="grid gap-4">
        <Field
          label="User ID"
          name="user_id"
          mono
          autoFocus
          autoComplete="off"
          autoCapitalize="none"
          spellCheck={false}
          placeholder="asha.k"
          note="Lowercase, 2–40 characters. Used to sign in."
          error={problems.user_id}
        />
        <Field
          label="Name (optional)"
          name="display_name"
          maxLength={80}
          placeholder="Asha Kulkarni"
          note="Shown in the app and in activity logs."
        />
        <div className="grid gap-1.5">
          <Field
            label="Password"
            name="password"
            type="password"
            autoComplete="new-password"
            value={password}
            onChange={(event) => setPassword(event.target.value)}
            note={`At least ${PASSWORD_MIN} characters.`}
            error={problems.password}
          />
          <div>
            <Button
              size="sm"
              onClick={() => {
                setPassword(generatePassword())
                setProblems((prev) => ({ ...prev, password: undefined }))
              }}
            >
              Generate strong password
            </Button>
          </div>
        </div>
        <label className="flex gap-2.5">
          <Checkbox
            className="mt-[3px]"
            checked={mustChange}
            onChange={(event) => setMustChange(event.target.checked)}
          />
          <span>
            Ask user to change password on first login
            <span className="block text-xs text-muted">
              They cannot open any servers until they pick a new password.
            </span>
          </span>
        </label>
        {action.error && <ErrorNote error={action.error} />}
      </form>
    </Dialog>
  )
}

export function EditUserDialog({
  user,
  onClose,
  onSaved,
}: {
  user: AdminUser
  onClose: () => void
  onSaved: (updated: AdminUser) => void
}) {
  const action = useAction()
  const [displayName, setDisplayName] = useState(user.display_name ?? '')
  const [enabled, setEnabled] = useState(user.enabled)
  const [mustChange, setMustChange] = useState(user.must_change_password)

  async function submit(event: FormEvent) {
    event.preventDefault()
    if (action.busy) return
    const updated = await action.run('save', () =>
      adminApi.updateUser(user.user_id, {
        display_name: displayName.trim() || null,
        enabled,
        must_change_password: mustChange,
      }),
    )
    if (!updated) return
    onSaved(updated)
    onClose()
  }

  return (
    <Dialog
      title={`Edit ${user.user_id}`}
      onClose={onClose}
      footer={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button type="submit" form="edit-user-form" variant="primary" busy={Boolean(action.busy)}>
            Save changes
          </Button>
        </>
      }
    >
      <form id="edit-user-form" onSubmit={submit} noValidate className="grid gap-4">
        <Field
          label="Name"
          name="display_name"
          autoFocus
          maxLength={80}
          value={displayName}
          onChange={(event) => setDisplayName(event.target.value)}
          note="Shown in the app and in activity logs."
        />
        <label className="flex gap-2.5">
          <Checkbox
            className="mt-[3px]"
            checked={enabled}
            onChange={(event) => setEnabled(event.target.checked)}
          />
          <span>
            Account enabled
            <span className="block text-xs text-muted">
              Turning this off signs the user out right away and closes their open server connections.
            </span>
          </span>
        </label>
        <label className="flex gap-2.5">
          <Checkbox
            className="mt-[3px]"
            checked={mustChange}
            onChange={(event) => setMustChange(event.target.checked)}
          />
          <span>
            Ask user to change password
            <span className="block text-xs text-muted">
              Requires a new password on their next action or login.
            </span>
          </span>
        </label>
        {action.error && <ErrorNote error={action.error} />}
      </form>
    </Dialog>
  )
}

export function ResetUserPasswordDialog({
  user,
  onClose,
  onReset,
}: {
  user: AdminUser
  onClose: () => void
  onReset: (updated: AdminUser) => void
}) {
  const action = useAction()
  const [password, setPassword] = useState('')
  const [mustChange, setMustChange] = useState(true)
  const [savedPassword, setSavedPassword] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)

  async function submit(event: FormEvent) {
    event.preventDefault()
    if (action.busy) return
    const check = validateNewPassword(password, password)
    if (check.next) return setError(check.next)
    setError(null)
    const updated = await action.run('reset', () =>
      adminApi.resetUserPassword(user.user_id, {
        new_password: password,
        must_change_password: mustChange,
      }),
    )
    if (!updated) return
    onReset(updated)
    setSavedPassword(password)
  }

  if (savedPassword !== null) {
    return (
      <Dialog
        key="done"
        title={`Password reset for ${user.user_id}`}
        onClose={onClose}
        footer={
          <Button variant="primary" autoFocus onClick={onClose}>
            Done
          </Button>
        }
      >
        <div className="grid gap-3">
          <p className="text-ink-2">
            Active sessions for this user were signed out. Share the new password once — it is not stored in plain text
            and cannot be viewed again.
          </p>
          <dl className="grid grid-cols-[96px_1fr_auto] items-center gap-2 border-y py-3">
            <dt className="text-muted">User ID</dt>
            <dd className="font-mono font-medium">{user.user_id}</dd>
            <CopyButton text={() => user.user_id} label="Copy user ID" />
            <dt className="text-muted">Password</dt>
            <dd className="font-mono break-all">{savedPassword}</dd>
            <CopyButton text={() => savedPassword} label="Copy password" />
          </dl>
        </div>
      </Dialog>
    )
  }

  return (
    <Dialog
      title={`Reset password for ${user.user_id}`}
      onClose={onClose}
      footer={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button type="submit" form="reset-user-pw-form" variant="primary" busy={Boolean(action.busy)}>
            Reset password
          </Button>
        </>
      }
    >
      <form id="reset-user-pw-form" onSubmit={submit} noValidate className="grid gap-4">
        <p className="text-ink-2">
          Signs this user out of every browser session and closes their open server connections.
        </p>
        <div className="grid gap-1.5">
          <Field
            label="New password"
            name="password"
            type="password"
            autoFocus
            autoComplete="new-password"
            value={password}
            onChange={(event) => setPassword(event.target.value)}
            note={`At least ${PASSWORD_MIN} characters.`}
            error={error}
          />
          <div>
            <Button
              size="sm"
              onClick={() => {
                setPassword(generatePassword())
                setError(null)
              }}
            >
              Generate strong password
            </Button>
          </div>
        </div>
        <label className="flex gap-2.5">
          <Checkbox
            className="mt-[3px]"
            checked={mustChange}
            onChange={(event) => setMustChange(event.target.checked)}
          />
          <span>Ask user to change password on next login</span>
        </label>
        {action.error && <ErrorNote error={action.error} />}
      </form>
    </Dialog>
  )
}
