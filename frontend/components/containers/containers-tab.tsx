'use client'

import { useState } from 'react'
import { api } from '@/lib/api'
import { ago, plural } from '@/lib/format'
import { keys, useResource } from '@/lib/resource'
import { navigate, type Route } from '@/lib/route'
import type { Connection, Container, ContainerAction, Project } from '@/lib/types'
import { useAction } from '@/hooks/use-action'
import { useContainerShell } from '@/hooks/use-container-shell'
import { useLock } from '@/hooks/use-lock'
import { useNow } from '@/hooks/use-now'
import { Toolbar } from '../shell/toolbar'
import { Button } from '../ui/button'
import { ErrorNote } from '../ui/error-note'
import { Working } from '../ui/status'
import { ActionDialog } from './action-dialog'
import { ContainerRow, describe } from './container-row'
import { DownDialog } from './down-dialog'
import { LogsPage } from './logs-page'

export function ContainersTab({
  connection,
  projects,
  route,
}: {
  connection: Connection
  projects: Project[]
  route: Route
}) {
  const cid = connection.id
  const containers = useResource(keys.containers(cid), () => api.containers(cid))
  const lock = useLock(connection)
  const action = useAction()
  const shell = useContainerShell(connection, route)
  const now = useNow(10_000)
  const [confirming, setConfirming] = useState<{ container: Container; action: ContainerAction } | null>(null)
  const [down, setDown] = useState<Project | null>(null)

  if (route.logs) {
    return <LogsPage key={route.logs} connection={connection} name={route.logs} containers={containers} route={route} />
  }

  async function start(container: Container) {
    await action.run(container.id, () => api.containerAction(cid, container.id, 'start'))
    await containers.reload()
  }

  const { data, error } = containers
  const groups = group(data ?? [])

  return (
    <div className="@container min-h-0 flex-1 overflow-y-auto pb-8">
      <Toolbar>
        {containers.at > 0 && (
          <span className="text-xs text-muted">Read {ago(containers.at, Math.max(now, containers.at))}</span>
        )}
        <Button
          size="sm"
          variant="quiet"
          busy={containers.loading && Boolean(data)}
          onClick={() => void containers.reload()}
        >
          Read again
        </Button>
      </Toolbar>

      {(error || action.error || shell.error) && (
        <div className="grid gap-2 px-4 pt-3">
          {error && <ErrorNote error={error} onRetry={() => void containers.reload()} />}
          {action.error && <ErrorNote error={action.error} />}
          {shell.error && <ErrorNote error={shell.error} />}
        </div>
      )}
      {!data && !error && (
        <p className="flex items-center gap-2 p-4 text-muted">
          <Working /> Listing containers
        </p>
      )}
      {data && !data.length && <p className="p-4 text-muted">There are no containers on this server.</p>}

      {groups.map(([name, items]) => {
        // The same name can belong to several folders or compose files. Each is taken down on its own.
        const named = projects.filter((item) => item.name === name)
        const running = named.filter((item) => item.status)
        const own = running.length ? running : named.slice(0, 1)
        const troubled = items.filter((item) => describe(item).tone === 'bad').length
        return (
          <section key={name ?? ''} aria-label={name ?? 'Other containers'} className="mt-4 first-of-type:mt-0">
            <div className="flex min-h-11 items-center gap-3 px-4 pt-1">
              <h2 className="min-w-0 truncate font-semibold">{name ?? 'Not part of a project'}</h2>
              <span className="flex-1 text-muted">
                {plural(items.length, 'container')}
                {troubled > 0 && `, ${troubled} with problems`}
              </span>
              {own.map((project) => (
                <Button key={project.id} size="sm" variant="quiet" blocked={lock} onClick={() => setDown(project)}>
                  Take down
                  {own.length > 1 ? (
                    <span className="font-mono text-xs"> {project.working_dir}</span>
                  ) : (
                    <span className="sr-only"> {name}</span>
                  )}
                </Button>
              ))}
            </div>
            <div role="table" aria-label={`Containers of ${name ?? 'no project'}`} className="border-t border-ink">
              <div role="row" className="sr-only">
                {['Container', 'Image', 'State', 'Ports', 'Actions'].map((heading) => (
                  <span key={heading} role="columnheader">
                    {heading}
                  </span>
                ))}
              </div>
              {items.map((container) => (
                <ContainerRow
                  key={container.id}
                  container={container}
                  busy={action.busy === container.id || shell.busy === container.id}
                  lock={lock}
                  onLogs={() => navigate({ ...route, logs: container.name })}
                  onShell={() => shell.openShell(container)}
                  onPsql={() => container.database && shell.openPsql(container, container.database)}
                  onStart={() => void start(container)}
                  onConfirm={(next) => setConfirming({ container, action: next })}
                />
              ))}
            </div>
          </section>
        )
      })}

      {confirming && (
        <ActionDialog
          {...confirming}
          connection={connection}
          onClose={() => setConfirming(null)}
          onDone={() => void containers.reload()}
        />
      )}
      {shell.dialog}
      {down && <DownDialog connection={connection} project={down} onClose={() => setDown(null)} />}
    </div>
  )
}

/** Compose projects by name, loose containers last. */
function group(containers: Container[]): [string | null, Container[]][] {
  const groups = new Map<string | null, Container[]>()
  for (const container of containers) {
    groups.set(container.project, [...(groups.get(container.project) ?? []), container])
  }
  return [...groups].sort(([a], [b]) => (a === null ? 1 : b === null ? -1 : a.localeCompare(b)))
}
