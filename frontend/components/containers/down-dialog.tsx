'use client'

import { useState, type FormEvent } from 'react'
import { api } from '@/lib/api'
import { showDeployment } from '@/lib/app'
import { serverName } from '@/lib/format'
import type { Connection, Project } from '@/lib/types'
import { useAction } from '@/hooks/use-action'
import { useLock } from '@/hooks/use-lock'
import { EnvironmentMark } from '../shell/environment'
import { Button } from '../ui/button'
import { Dialog } from '../ui/dialog'
import { ErrorNote } from '../ui/error-note'
import { Field } from '../ui/field'

/** `docker compose down`. Typing the name makes sure it is meant, and meant for this project. */
export function DownDialog({
  connection,
  project,
  onClose,
}: {
  connection: Connection
  project: Project
  onClose: () => void
}) {
  const [typed, setTyped] = useState('')
  const action = useAction()
  const lock = useLock(connection)
  const matches = typed.trim() === project.name

  async function submit(event: FormEvent) {
    event.preventDefault()
    if (!matches || action.busy || lock) return
    const started = await action.run('down', () => api.composeDown(connection.id, project.id, project.name))
    if (!started) return
    showDeployment(connection.id, started)
    onClose()
  }

  return (
    <Dialog
      mark={<EnvironmentMark environment={connection.environment} className="h-6 text-xs" />}
      title={`Take down ${project.name} on ${serverName(connection)}`}
      onClose={onClose}
      footer={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button
            type="submit"
            form="down-form"
            variant="danger"
            busy={Boolean(action.busy)}
            blocked={lock || (!matches && 'type the project name first')}
          >
            Take down {project.name}
          </Button>
        </>
      }
    >
      <form id="down-form" onSubmit={submit} className="grid gap-4">
        <p className="text-ink-2">
          Stops and removes the containers of every service in this compose file, so all of them go offline. Volumes, images
          and .env are kept. Deploy all brings it back. To switch services off and keep their containers, stop them instead.
        </p>
        <p className="font-mono text-xs wrap-anywhere text-muted">{project.config_files.join(', ')}</p>
        <Field
          label={`Type ${project.name} to confirm`}
          mono
          autoFocus
          autoComplete="off"
          autoCapitalize="none"
          spellCheck={false}
          value={typed}
          onChange={(event) => setTyped(event.target.value)}
        />
        {action.error && <ErrorNote error={action.error} />}
      </form>
    </Dialog>
  )
}
