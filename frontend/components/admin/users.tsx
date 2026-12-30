'use client'

import { useState } from 'react'
import { adminApi } from '@/lib/admin-api'
import { setParams, type AdminRoute } from '@/lib/admin-route'
import type { AdminUser } from '@/lib/admin-types'
import { when } from '@/lib/format'
import { useResource } from '@/lib/resource'
import { Button } from '../ui/button'
import { Confirm, FilterText, Marked, rowClass, Scroll, Table, TextButton, usePoll, Waiting } from './parts'
import { CreateUserDialog, EditUserDialog, ResetUserPasswordDialog } from './user-dialog'

const cols =
  'grid-cols-[minmax(130px,1fr)_minmax(130px,1fr)_190px_112px_80px_248px] @max-5xl:grid-cols-[minmax(120px,1fr)_190px_104px_240px] @max-3xl:grid-cols-[minmax(0,1fr)_auto]'

export function Users({ route }: { route: AdminRoute }) {
  const users = useResource('admin/users', adminApi.users)
  usePoll(users.reload, 30_000)
  const [creating, setCreating] = useState(false)
  const [editing, setEditing] = useState<AdminUser | null>(null)
  const [resetting, setResetting] = useState<AdminUser | null>(null)
  const [deleting, setDeleting] = useState<AdminUser | null>(null)
  const find = route.params.find ?? ''
  const data = users.data
  const wanted = find.toLowerCase()
  const shown = data?.filter(
    (item) => !wanted || [item.user_id, item.display_name].some((text) => text?.toLowerCase().includes(wanted)),
  )

  return (
    <>
      <div className="flex min-h-10 shrink-0 items-center gap-2 border-b px-4 py-1.5">
        <FilterText
          label="Find a user"
          placeholder="Find a user"
          value={find}
          onChange={(text) => setParams('users', { find: text })}
          className="w-48!"
        />
        <Button size="sm" variant="primary" className="ml-auto" onClick={() => setCreating(true)}>
          Create user
        </Button>
      </div>
      <Scroll>
        {!data ? (
          <Waiting resource={users}>Reading the users</Waiting>
        ) : !data.length ? (
          <div className="max-w-xl px-4 py-6">
            <p className="font-medium">No users yet</p>
            <p className="mt-1 text-ink-2">
              Create a user ID and password for each person who should log in to Serverferry. They can change their
              password from their profile at any time.
            </p>
            <Button className="mt-3" variant="primary" onClick={() => setCreating(true)}>
              Create user
            </Button>
          </div>
        ) : !shown?.length ? (
          <p className="px-4 py-6 text-muted">
            No user matches “{find}”.{' '}
            <TextButton onClick={() => setParams('users', {})}>Show all users</TextButton>
          </p>
        ) : (
          <Table
            label="Users"
            cols={cols}
            heads={[
              { text: 'User ID' },
              { text: 'Name', className: '@max-5xl:hidden' },
              { text: 'Status' },
              { text: 'Last login' },
              { text: 'Sessions', className: '@max-5xl:hidden' },
              { text: 'Actions' },
            ]}
          >
            {shown.map((item) => {
              const status = !item.enabled
                ? { text: 'Disabled', tone: 'bad' as const }
                : item.must_change_password
                  ? { text: 'Must change password', tone: 'action' as const }
                  : { text: 'Active', tone: 'ok' as const }
              return (
                <div role="row" key={item.user_id} className={`${rowClass} ${cols}`}>
                  <span role="cell" className="min-w-0">
                    <span className="block truncate font-mono font-medium">{item.user_id}</span>
                    <span className="mt-0.5 block @3xl:hidden">
                      <Marked tone={status.tone}>{status.text}</Marked>
                    </span>
                  </span>
                  <span role="cell" className="truncate text-ink-2 @max-5xl:hidden">
                    {item.display_name || '—'}
                  </span>
                  <span role="cell" className="@max-3xl:hidden">
                    <Marked tone={status.tone}>{status.text}</Marked>
                  </span>
                  <span role="cell" className="truncate text-xs text-muted @max-3xl:hidden">
                    {item.last_login_at ? when(item.last_login_at) : 'Never'}
                  </span>
                  <span role="cell" className="tabular-nums text-ink-2 @max-5xl:hidden">
                    {item.active_sessions}
                  </span>
                  <span role="cell" className="flex flex-wrap items-center gap-1 @min-3xl:flex-nowrap">
                    <Button size="sm" variant="quiet" onClick={() => setEditing(item)}>
                      Edit
                    </Button>
                    <Button size="sm" variant="quiet" onClick={() => setResetting(item)}>
                      Reset password
                    </Button>
                    <Button
                      size="sm"
                      variant="quiet"
                      onClick={() => setDeleting(item)}
                    >
                      Delete
                    </Button>
                  </span>
                </div>
              )
            })}
          </Table>
        )}
      </Scroll>
      {creating && (
        <CreateUserDialog
          onClose={() => setCreating(false)}
          onCreated={() => void users.reload()}
        />
      )}
      {editing && (
        <EditUserDialog
          user={editing}
          onClose={() => setEditing(null)}
          onSaved={() => void users.reload()}
        />
      )}
      {resetting && (
        <ResetUserPasswordDialog
          user={resetting}
          onClose={() => setResetting(null)}
          onReset={() => void users.reload()}
        />
      )}
      {deleting && (
        <Confirm
          title={`Delete user ${deleting.user_id}?`}
          action="Delete user"
          danger
          onClose={() => setDeleting(null)}
          onConfirm={async () => {
            await adminApi.deleteUser(deleting.user_id)
            await users.reload()
          }}
        >
          Their active sessions will be signed out and open server connections will close. Past deployments and
          activity records stay in the history.
        </Confirm>
      )}
    </>
  )
}
