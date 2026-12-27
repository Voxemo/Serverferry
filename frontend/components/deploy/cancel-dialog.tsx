'use client'

import { api } from '@/lib/api'
import { showDeployment } from '@/lib/app'
import { serverName, VERBS, who } from '@/lib/format'
import type { Connection, Deployment } from '@/lib/types'
import { useAction } from '@/hooks/use-action'
import { EnvironmentMark } from '../shell/environment'
import { Button } from '../ui/button'
import { Dialog } from '../ui/dialog'
import { ErrorNote } from '../ui/error-note'

export function CancelDialog({
  connection,
  deployment,
  onClose,
}: {
  connection: Connection
  deployment: Deployment
  onClose: () => void
}) {
  const action = useAction()
  const server = serverName(connection)
  const { noun } = VERBS[deployment.kind]
  const name = who(deployment, connection)

  async function cancel() {
    const stopped = await action.run('cancel', () => api.cancelDeployment(connection.id, deployment.id))
    if (!stopped) return
    showDeployment(connection.id, stopped)
    onClose()
  }

  return (
    <Dialog
      mark={<EnvironmentMark environment={connection.environment} className="h-6 text-xs" />}
      title={`Cancel ${name === 'You' ? 'your' : `${name}'s`} ${noun} on ${server}?`}
      onClose={onClose}
      footer={
        <>
          <Button onClick={onClose}>Keep it running</Button>
          <Button
            variant="primary"
            autoFocus
            busy={Boolean(action.busy)}
            blocked={!deployment.can_cancel && 'It is too late to cancel this.'}
            onClick={() => void cancel()}
          >
            Cancel the {noun}
          </Button>
        </>
      }
    >
      <p className="text-ink-2">
        Stops the {noun} on {server}. {consequence(deployment)}
      </p>
      {!deployment.can_cancel && (
        <p className="mt-2 font-medium">It has gone too far to be cancelled. Let it finish.</p>
      )}
      {action.error && <ErrorNote error={action.error} className="mt-3" />}
    </Dialog>
  )
}

function consequence({ changes, step }: Deployment): string {
  // The dialog stays open while the deploy moves on, so this follows the current step.
  if (step === 'start') {
    return `Containers are being replaced already, so check afterwards what is running.${
      changes.length ? ' The new tags stay in .env.' : ''
    }`
  }
  if (!changes.length) return 'What was already done on the server stays.'
  return 'The previous tags go back into .env if nothing was started yet.'
}
