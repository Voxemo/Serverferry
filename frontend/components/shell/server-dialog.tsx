'use client'

import { useState, type FormEvent } from 'react'
import { api } from '@/lib/api'
import { upsertConnection } from '@/lib/app'
import { cx } from '@/lib/cx'
import { serverName } from '@/lib/format'
import { keys, useResource } from '@/lib/resource'
import type { Connection, Environment } from '@/lib/types'
import { useAction } from '@/hooks/use-action'
import { Button } from '../ui/button'
import { Dialog } from '../ui/dialog'
import { ErrorNote } from '../ui/error-note'
import { Field } from '../ui/field'
import { DisconnectButton } from './disconnect'

const environments: { id: Environment; label: string; note: string }[] = [
  { id: 'production', label: 'Production', note: 'Marked in the header and named on every deploy button' },
  { id: 'staging', label: 'Staging', note: 'A quiet marker in the header' },
  { id: 'other', label: 'Other', note: 'No marker' },
]

const ENVIRONMENT: Record<Environment, string> = {
  production: 'Production server',
  staging: 'Staging server',
  other: 'Server',
}

export function ServerDialog({ connection, onClose }: { connection: Connection; onClose: () => void }) {
  const [label, setLabel] = useState(connection.label ?? '')
  const [environment, setEnvironment] = useState(connection.environment)
  const action = useAction()
  const tools = connection.capabilities
  const instances = useResource(keys.instances, api.instances)
  const known = instances.data?.find((item) => item.host === connection.host && item.port === connection.port)
  // Its name and environment are set in the admin panel, and only there.
  const registered = known?.registered ?? !instances.data

  async function save(event: FormEvent) {
    event.preventDefault()
    const updated = await action.run('save', () =>
      api.setLabel(connection.id, { label: label.trim() || null, environment }),
    )
    if (!updated) return
    upsertConnection(updated)
    onClose()
  }

  return (
    <Dialog
      title={serverName(connection)}
      onClose={onClose}
      footer={
        <>
          <DisconnectButton connection={connection} size="md" className="mr-auto" />
          <Button onClick={onClose}>{registered ? 'Close' : 'Cancel'}</Button>
          {!registered && (
            <Button type="submit" form="server-form" variant="primary" busy={action.busy === 'save'}>
              Save
            </Button>
          )}
        </>
      }
    >
      <form id="server-form" onSubmit={save} className="grid gap-4">
        {registered ? (
          <p className="text-ink-2">
            {[ENVIRONMENT[connection.environment], connection.location].filter(Boolean).join(', ')}. Its name and
            environment are set in the admin panel.
          </p>
        ) : (
          <>
            <Field
              label="Name"
              value={label}
              maxLength={60}
              placeholder={connection.host}
              onChange={(event) => setLabel(event.target.value)}
              note="Everyone on your team sees this name."
            />
            <fieldset>
              <legend className="mb-1 font-medium">Environment</legend>
              <div className="border-t">
                {environments.map((item) => (
                  <label key={item.id} className="flex gap-2.5 border-b py-2">
                    <input
                      type="radio"
                      name="environment"
                      className="mt-[3px] size-3.5 accent-accent"
                      checked={environment === item.id}
                      onChange={() => setEnvironment(item.id)}
                    />
                    <span>
                      <span className={cx(environment === item.id && 'font-medium')}>{item.label}</span>
                      <span className="block text-xs text-muted">{item.note}</span>
                    </span>
                  </label>
                ))}
              </div>
            </fieldset>
          </>
        )}
        {tools && (
          <dl className="grid grid-cols-[96px_1fr] gap-y-1">
            <Tool name="Login" value={`${connection.username}@${connection.host}:${connection.port}`} />
            <Tool name="System" value={[tools.os_name, tools.arch].filter(Boolean).join(', ')} />
            <Tool name="Docker" value={tools.docker_version} />
            <Tool name="Compose" value={tools.compose_version} />
            <Tool name="crane" value={tools.crane ?? (tools.skopeo ? 'using skopeo instead' : null)} />
          </dl>
        )}
        {action.error && <ErrorNote error={action.error} />}
      </form>
    </Dialog>
  )
}

function Tool({ name, value }: { name: string; value: string | null }) {
  return (
    <>
      <dt className="text-muted">{name}</dt>
      <dd className={cx('min-w-0 break-words', value ? 'font-mono text-xs leading-5' : 'text-muted')}>
        {value || 'not installed'}
      </dd>
    </>
  )
}
