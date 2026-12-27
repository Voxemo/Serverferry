'use client'

import { api } from '@/lib/api'
import { showDeployment } from '@/lib/app'
import { list, plural, serverName } from '@/lib/format'
import type { Connection, Project, Service, ServiceAction } from '@/lib/types'
import { useAction } from '@/hooks/use-action'
import { EnvironmentMark } from '../shell/environment'
import { Button } from '../ui/button'
import { Dialog } from '../ui/dialog'
import { ErrorNote } from '../ui/error-note'
import { HelpLink } from '../ui/help-link'

export interface ActionPlan {
  action: ServiceAction
  services: Service[]
}

export const VERB: Record<ServiceAction, string> = { stop: 'Stop', start: 'Start', restart: 'Restart' }

function meaning(action: ServiceAction, one: boolean): string {
  switch (action) {
    case 'stop':
      return `${one ? 'It goes' : 'They go'} offline and ${one ? 'stays' : 'stay'} off until someone starts or deploys ${one ? 'it' : 'them'}. The containers and their data are kept. Services that depend on ${one ? 'it' : 'them'} may fail meanwhile.`
    case 'start':
      return `Starts with the image that is already there. To start with a new tag, deploy instead.`
    case 'restart':
      return `${one ? 'It is' : 'They are'} offline for a moment. The image and settings stay the same. To switch to a new tag or a newer image, deploy instead.`
  }
}

/** Stop, start or restart without touching tags. Runs like a deploy, with the same output and history. */
export function ServiceActionDialog({
  connection,
  project,
  plan,
  lock,
  onClose,
}: {
  connection: Connection
  project: Project
  plan: ActionPlan
  lock: string | null
  onClose: () => void
}) {
  const request = useAction()
  const { action, services } = plan
  const names = services.map((service) => service.display_name)
  const one = services.length === 1
  const what = one ? names[0]! : plural(services.length, 'service')

  async function run() {
    const started = await request.run(action, () =>
      api.serviceAction(connection.id, project.id, { action, services: services.map((service) => service.name) }),
    )
    if (!started) return
    showDeployment(connection.id, started)
    onClose()
  }

  return (
    <Dialog
      mark={<EnvironmentMark environment={connection.environment} className="h-6 text-xs" />}
      title={`${VERB[action]} ${what} on ${serverName(connection)}`}
      onClose={onClose}
      footer={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button variant="primary" autoFocus busy={Boolean(request.busy)} blocked={lock} onClick={() => void run()}>
            {VERB[action]} {what}
          </Button>
        </>
      }
    >
      {!one && <p className="mb-2 font-medium">{list(names)}</p>}
      <p className="text-ink-2">{meaning(action, one)}</p>
      <p className="mt-2">
        <HelpLink to="stop-services">Stop, start and restart explained</HelpLink>
      </p>
      {request.error && <ErrorNote error={request.error} className="mt-3" />}
      {lock && <p className="mt-3 text-amber first-letter:uppercase">{lock}</p>}
    </Dialog>
  )
}
