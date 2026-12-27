'use client'

import { api } from '@/lib/api'
import { showDeployment } from '@/lib/app'
import { list, serverName } from '@/lib/format'
import type { Connection, Deployment } from '@/lib/types'
import { useAction } from '@/hooks/use-action'
import { useLock } from '@/hooks/use-lock'
import { EnvironmentMark } from '../shell/environment'
import { Button } from '../ui/button'
import { Dialog } from '../ui/dialog'
import { ErrorNote } from '../ui/error-note'
import { HelpLink } from '../ui/help-link'
import { TagChange } from '../ui/tag-change'

export function RollBackDialog({
  connection,
  deployment,
  onClose,
}: {
  connection: Connection
  deployment: Deployment
  onClose: () => void
}) {
  const action = useAction()
  const lock = useLock(connection)

  async function rollBack() {
    const started = await action.run('roll back', () => api.rollBack(connection.id, deployment.id))
    if (!started) return
    showDeployment(connection.id, started)
    onClose()
  }

  return (
    <Dialog
      mark={<EnvironmentMark environment={connection.environment} className="h-6 text-xs" />}
      title={`Roll back ${deployment.project} on ${serverName(connection)}`}
      onClose={onClose}
      footer={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button
            variant="primary"
            autoFocus
            busy={Boolean(action.busy)}
            blocked={lock}
            onClick={() => void rollBack()}
          >
            Roll back on {serverName(connection)}
          </Button>
        </>
      }
    >
      <div className="grid gap-3">
        <ul className="border-t border-ink">
          {deployment.changes.map((change) => (
            <li key={change.env_var} className="border-b py-2">
              <TagChange from={change.to_tag} to={change.from_tag} wrap />
              <span className="block text-xs text-muted">
                {change.services.length ? list(change.services) : <span className="font-mono">{change.env_var}</span>}
              </span>
            </li>
          ))}
        </ul>
        <p className="text-ink-2">
          Puts back only the tags this deploy changed, then pulls and restarts those services. Later changes to other
          tags stay as they are. <HelpLink to="rollback">More about rolling back</HelpLink>
        </p>
        {action.error && <ErrorNote error={action.error} />}
      </div>
    </Dialog>
  )
}
