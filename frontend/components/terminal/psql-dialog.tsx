'use client'

import { useState, type FormEvent } from 'react'
import { serverName } from '@/lib/format'
import type { Route } from '@/lib/route'
import { openTerminal, toTerminals } from '@/lib/terminals'
import type { Connection, Container } from '@/lib/types'
import { useAction } from '@/hooks/use-action'
import { EnvironmentMark } from '../shell/environment'
import { Button } from '../ui/button'
import { Dialog } from '../ui/dialog'
import { ErrorNote } from '../ui/error-note'
import { Checkbox, Field } from '../ui/field'
import { HelpLink } from '../ui/help-link'

/** Asks how to log in to Postgres, then opens psql in its own terminal tab. */
export function PsqlDialog({
  connection,
  container,
  suggested,
  route,
  onClose,
  onOpened,
}: {
  connection: Connection
  container: Pick<Container, 'id' | 'name'>
  suggested: { username?: string; database?: string; readOnly?: boolean }
  route: Route
  onClose: () => void
  onOpened?: () => void
}) {
  const [readOnly, setReadOnly] = useState(suggested.readOnly ?? true)
  const [problems, setProblems] = useState<{ username?: string; database?: string }>({})
  const action = useAction()

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = event.currentTarget
    const data = new FormData(form)
    const username = String(data.get('db-user') ?? '').trim()
    const database = String(data.get('db-name') ?? '').trim()
    const password = String(data.get('db-password') ?? '')
    setProblems({
      username: username ? undefined : 'Type a Postgres user.',
      database: database ? undefined : 'Type a database name.',
    })
    if (!username || !database) {
      ;(form.elements.namedItem(username ? 'db-name' : 'db-user') as HTMLInputElement).focus()
      return
    }
    const opened = await action.run('open', () =>
      openTerminal(
        connection.id,
        {
          kind: 'psql',
          container_id: container.id,
          psql: { username, database, password: password || null, read_only: readOnly },
        },
        container.name,
      ),
    )
    if (!opened) return
    onOpened?.()
    onClose()
    toTerminals(route)
  }

  return (
    <Dialog
      mark={<EnvironmentMark environment={connection.environment} className="h-6 text-xs" />}
      title={`Open psql on ${serverName(connection)}`}
      onClose={onClose}
      footer={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button type="submit" form="psql-form" variant="primary" busy={Boolean(action.busy)}>
            Open psql{readOnly ? ' read only' : ''}
          </Button>
        </>
      }
    >
      <form id="psql-form" onSubmit={(event) => void submit(event)} noValidate className="grid gap-4 sm:grid-cols-2">
        <p className="-mt-1 font-mono text-xs wrap-anywhere text-muted sm:col-span-2">{container.name}</p>
        {action.error && <ErrorNote error={action.error} className="sm:col-span-2" />}
        <Field
          label="Postgres user"
          name="db-user"
          mono
          defaultValue={suggested.username}
          autoFocus={!suggested.username}
          autoComplete="off"
          autoCapitalize="none"
          spellCheck={false}
          error={problems.username}
        />
        <Field
          label="Database"
          name="db-name"
          mono
          defaultValue={suggested.database}
          autoComplete="off"
          autoCapitalize="none"
          spellCheck={false}
          error={problems.database}
        />
        <Field
          label="Password (optional)"
          name="db-password"
          type="password"
          className="sm:col-span-2"
          autoFocus={Boolean(suggested.username)}
          autoComplete="off"
          note="Only used if Postgres asks for one. Never saved."
        />
        <label className="flex gap-2.5 sm:col-span-2">
          <Checkbox className="mt-[3px]" checked={readOnly} onChange={(event) => setReadOnly(event.target.checked)} />
          <span>
            Read only
            <span className={`block text-xs ${readOnly ? 'text-muted' : 'text-amber'}`}>
              {readOnly
                ? 'Postgres refuses statements that change data. A guard against slips, not a permission: it can be switched off inside psql.'
                : `Statements you type change data on ${serverName(connection)} at once.`}
            </span>
          </span>
        </label>
        <p className="sm:col-span-2">
          <HelpLink to="psql">How to use psql</HelpLink>
        </p>
      </form>
    </Dialog>
  )
}
