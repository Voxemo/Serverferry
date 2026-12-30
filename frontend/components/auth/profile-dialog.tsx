'use client'

import { useState } from 'react'
import { app, signOut } from '@/lib/app'
import { fullTime, plural } from '@/lib/format'
import { useAction } from '@/hooks/use-action'
import { Button } from '../ui/button'
import { Dialog } from '../ui/dialog'
import { ErrorNote, Notice } from '../ui/error-note'
import { ChangePasswordForm } from './change-password'

export function ProfileDialog({ onClose }: { onClose: () => void }) {
  const user = app.use((state) => state.user)
  const openCount = app.use(
    (state) => state.connections.filter((item) => item.state === 'ready' || item.state === 'connecting').length,
  )
  const [changed, setChanged] = useState(false)
  const out = useAction()
  if (!user) return null

  return (
    <Dialog
      title="Your profile"
      onClose={onClose}
      footer={
        <>
          <Button
            variant="danger"
            busy={Boolean(out.busy)}
            onClick={() =>
              void out.run('logout', async () => {
                await signOut()
                onClose()
              })
            }
          >
            Sign out
          </Button>
          <span className="flex-1" />
          <Button onClick={onClose}>Close</Button>
          <Button type="submit" form="profile-password-form" variant="primary">
            Change password
          </Button>
        </>
      }
    >
      <div className="grid gap-4">
        <dl className="grid grid-cols-[110px_1fr] gap-y-1.5 border-b pb-4">
          <dt className="text-muted">User ID</dt>
          <dd className="font-mono font-medium">{user.user_id}</dd>
          {user.display_name && (
            <>
              <dt className="text-muted">Name</dt>
              <dd>{user.display_name}</dd>
            </>
          )}
          <dt className="text-muted">Session ends</dt>
          <dd className="text-ink-2">{fullTime(user.expires_at)}</dd>
        </dl>
        {openCount > 0 && (
          <Notice>
            Signing out closes {plural(openCount, 'open server connection')}. Running deployments continue on the
            servers.
          </Notice>
        )}
        {changed && (
          <Notice>
            Password changed. Other browser sessions using this account were signed out.
          </Notice>
        )}
        <div>
          <h3 className="mb-3 font-medium">Change password</h3>
          <ChangePasswordForm
            id="profile-password-form"
            onChanged={(updated) => {
              app.set({ user: updated })
              setChanged(true)
            }}
          />
        </div>
        {out.error && <ErrorNote error={out.error} />}
      </div>
    </Dialog>
  )
}
