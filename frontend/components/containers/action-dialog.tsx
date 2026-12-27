'use client'

import { api } from '@/lib/api'
import { announce } from '@/lib/app'
import { serverName } from '@/lib/format'
import type { Connection, Container, ContainerAction } from '@/lib/types'
import { useAction } from '@/hooks/use-action'
import { EnvironmentMark } from '../shell/environment'
import { Button } from '../ui/button'
import { Dialog } from '../ui/dialog'
import { ErrorNote } from '../ui/error-note'

export function ActionDialog({
  connection,
  container,
  action,
  onClose,
  onDone,
}: {
  connection: Connection
  container: Container
  action: ContainerAction
  onClose: () => void
  onDone: () => void
}) {
  const request = useAction()
  const verb = action === 'stop' ? 'Stop' : 'Restart'
  const name = container.service ?? container.name

  async function run() {
    const done = await request.run(action, () => api.containerAction(connection.id, container.id, action))
    if (!done) return
    announce(`${name}: ${done.status_text || done.state}.`) // what Docker says now, not what was asked for
    onDone()
    onClose()
  }

  return (
    <Dialog
      mark={<EnvironmentMark environment={connection.environment} className="h-6 text-xs" />}
      title={`${verb} ${name} on ${serverName(connection)}`}
      onClose={onClose}
      footer={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button variant="primary" autoFocus busy={Boolean(request.busy)} onClick={() => void run()}>
            {verb} {name}
          </Button>
        </>
      }
    >
      <p className="text-ink-2">
        {action === 'stop'
          ? 'It stays stopped until someone starts it again or the project is deployed.'
          : 'It is unavailable for a moment. The image stays the same, even if a newer one is already pulled.'}
      </p>
      <p className="mt-2 font-mono text-xs wrap-anywhere text-muted">{container.name}</p>
      {request.error && <ErrorNote error={request.error} className="mt-3" />}
    </Dialog>
  )
}
