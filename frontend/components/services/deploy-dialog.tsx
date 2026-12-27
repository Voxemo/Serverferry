'use client'

import { useState } from 'react'
import { api } from '@/lib/api'
import { showDeployment } from '@/lib/app'
import { list, plural, serverName } from '@/lib/format'
import { picksKey, unpick } from '@/lib/picks'
import { statusOf, tagLine, type RowAction } from '@/lib/services'
import type { Connection, NameConflict, Project, Service, ServiceStatusInfo, TagChange as Change } from '@/lib/types'
import { useEnvPreview, useEnvWrite } from '@/hooks/use-env-write'
import { EnvironmentMark } from '../shell/environment'
import { Button } from '../ui/button'
import { Dialog } from '../ui/dialog'
import { ErrorNote, Notice } from '../ui/error-note'
import { Checkbox } from '../ui/field'
import { HelpLink } from '../ui/help-link'
import { TagChange } from '../ui/tag-change'
import { EnvDiff, SharedLines } from './env-diff'
import { NameConflictNotice } from './name-conflict'

export interface DeployPlan {
  kind: 'deploy' | 'deploy_all'
  action: Exclude<RowAction, 'login' | 'start'>
  services: Service[]
  changes: Change[]
}

const VERB: Record<DeployPlan['action'], { title: string; button: string; on: string }> = {
  deploy: { title: 'Deploy', button: 'Deploy', on: 'to' },
  pull: { title: 'Pull the latest', button: 'Pull latest', on: 'on' },
  rebuild: { title: 'Rebuild', button: 'Rebuild', on: 'on' },
}

/** The last look before anything runs: which services, which tags, and the exact .env lines. */
export function DeployDialog({
  connection,
  project,
  plan,
  infoOf,
  envSha,
  conflict,
  lock,
  onUseProject,
  onClose,
}: {
  connection: Connection
  project: Project
  plan: DeployPlan
  infoOf: (service: Service) => ServiceStatusInfo | undefined
  envSha: string
  conflict: NameConflict | null
  lock: string | null
  onUseProject: (project: Project) => void
  onClose: () => void
}) {
  const [recreate, setRecreate] = useState(false)
  const [secondCopy, setSecondCopy] = useState(false)
  const preview = useEnvPreview(connection.id, project.id, plan.changes)
  const write = useEnvWrite(connection.id, project.id)
  const name = serverName(connection)
  const verb = VERB[plan.action]
  const picked = new Map(plan.changes.map((change) => [change.env_var, change.tag]))

  const rows = plan.services.map((service) => {
    const pick = service.env_var ? picked.get(service.env_var) : undefined
    return { service, line: tagLine(service, pick), effect: effectOf(service, infoOf(service), pick, recreate) }
  })
  const changing = plan.kind === 'deploy' ? rows : rows.filter((row) => row.effect.changes)
  const stopped =
    plan.kind === 'deploy_all' ? plan.services.filter((service) => infoOf(service)?.status === 'stopped') : []
  const staying = rows.length - changing.length

  const what =
    plan.kind === 'deploy_all'
      ? `all of ${project.name}`
      : plan.services.length === 1
        ? plan.services[0]!.display_name
        : plural(plan.services.length, 'service')
  const waiting = plan.changes.length > 0 && !preview.data

  async function deploy() {
    const deployment = await write.run('deploy', () =>
      api.deploy(connection.id, project.id, {
        kind: plan.kind,
        services: plan.kind === 'deploy' ? plan.services.map((service) => service.name) : [],
        changes: plan.changes,
        recreate,
        expected_sha256: preview.data?.sha256 ?? envSha,
        second_copy: secondCopy,
      }),
    )
    if (!deployment) return
    showDeployment(connection.id, deployment)
    unpick(
      picksKey(connection, project.id),
      plan.changes.map((change) => change.env_var),
      plan.services.map((service) => service.name),
    )
    onClose()
  }

  return (
    <Dialog
      wide
      mark={<EnvironmentMark environment={connection.environment} className="h-6 text-xs" />}
      title={`${verb.title} ${what} ${verb.on} ${name}`}
      onClose={onClose}
      footer={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button
            variant="primary"
            autoFocus
            busy={write.busy === 'deploy'}
            blocked={lock}
            disabled={waiting || Boolean(conflict?.second_copy && !secondCopy)}
            onClick={() => void deploy()}
          >
            {verb.button} {verb.on} {name}
          </Button>
        </>
      }
    >
      <div className="grid grid-cols-[minmax(0,1fr)] gap-4">
        {write.moved && (
          <Notice tone="action">
            Someone edited .env on the server while you were here, so nothing was deployed. The lines below are up to
            date again and your picks are kept. Check them, then deploy.
          </Notice>
        )}

        {conflict && (
          <NameConflictNotice
            connection={connection}
            project={project}
            conflict={conflict}
            onUse={(next) => {
              onClose()
              onUseProject(next)
            }}
            accepted={secondCopy}
            onAccept={setSecondCopy}
          />
        )}

        {stopped.length > 0 && (
          <Notice tone="action">
            {list(stopped.map((service) => service.display_name))} {stopped.length === 1 ? 'was' : 'were'} stopped on
            purpose. Deploy all starts {stopped.length === 1 ? 'it' : 'them'} again. To keep{' '}
            {stopped.length === 1 ? 'it' : 'them'} off, select the other services and use Deploy selected.
          </Notice>
        )}

        {changing.length > 0 ? (
          <ul className="border-t border-ink">
            {changing.map(({ service, line, effect }) => (
              <li
                key={service.name}
                className="grid grid-cols-[minmax(0,2fr)_minmax(0,3fr)] items-baseline gap-x-4 border-b py-2 max-sm:grid-cols-1"
              >
                <span className="truncate font-medium">{service.display_name}</span>
                <span className="min-w-0">
                  {line.to && <TagChange {...line} wrap />}
                  {effect.text && <span className="block text-xs text-muted">{effect.text}</span>}
                </span>
              </li>
            ))}
          </ul>
        ) : (
          <p className="text-ink-2">
            Everything was up to date at the last check. Images that changed since then are still pulled.
          </p>
        )}
        {staying > 0 && changing.length > 0 && (
          <p className="text-muted">
            {staying === 1
              ? '1 other service is up to date and keeps running.'
              : `${staying} other services are up to date and keep running.`}
          </p>
        )}

        {plan.changes.length > 0 && (
          <div>
            <h3 className="mb-1 font-medium">
              Change in <span className="font-mono text-xs">.env</span>
            </h3>
            {preview.data ? (
              <>
                <EnvDiff lines={preview.data.lines} />
                <SharedLines changes={plan.changes} services={plan.services} />
              </>
            ) : preview.error ? (
              <ErrorNote error={preview.error} onRetry={() => void preview.reload()} />
            ) : (
              <p className="text-muted">Reading the file</p>
            )}
          </div>
        )}

        {plan.kind === 'deploy_all' && (
          <label className="flex gap-2.5">
            <Checkbox className="mt-[3px]" checked={recreate} onChange={(event) => setRecreate(event.target.checked)} />
            <span>
              Recreate everything
              <span className="block text-xs text-muted">
                Also restarts the services that did not change. Expect a short interruption of all of them.
              </span>
            </span>
          </label>
        )}

        <p className="-mt-1 text-xs text-muted">
          Services that change are offline for a moment while their container is replaced.{' '}
          {plan.kind === 'deploy_all' ? (
            <HelpLink to="deploy-all">What Deploy all does</HelpLink>
          ) : (
            <HelpLink to="deploy">What a deploy does</HelpLink>
          )}
        </p>

        {write.error && <ErrorNote error={write.error} />}
        {lock && <p className="text-amber first-letter:uppercase">{lock}</p>}
      </div>
    </Dialog>
  )
}

function effectOf(
  service: Service,
  info: ServiceStatusInfo | undefined,
  pick: string | undefined,
  recreate: boolean,
): { changes: boolean; text: string | null } {
  if (pick) return { changes: true, text: null }
  if (service.running_tag && service.tag && service.running_tag !== service.tag) {
    return { changes: true, text: 'Already saved in .env' }
  }
  switch (info?.status) {
    case 'update_available':
      return { changes: true, text: 'Same tag, newer image' }
    case 'restart_needed':
      return { changes: true, text: 'Starts the image that is already pulled' }
    case 'not_pulled':
      return { changes: true, text: 'Pulls the image and starts it' }
    case 'stopped':
      return { changes: true, text: 'Stopped now. This starts it again' }
    case 'finished':
    case 'not_running':
      return { changes: true, text: 'Starts it' }
    case 'built_locally':
      return { changes: true, text: 'Builds the image again from its source folder' }
    case 'up_to_date':
      return recreate
        ? { changes: true, text: 'Same image, new container' }
        : {
            changes: statusOf(service, info).tone === 'bad',
            text: 'Same tag. Restarts only if the image changed since the last check',
          }
    default:
      return { changes: true, text: 'Pulls the image and restarts if it changed' }
  }
}
