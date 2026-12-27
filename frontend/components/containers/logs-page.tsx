'use client'

import { containerLog } from '@/lib/api'
import { splitImage } from '@/lib/format'
import type { Resource } from '@/lib/resource'
import type { Route } from '@/lib/route'
import type { Connection, Container } from '@/lib/types'
import { useContainerShell } from '@/hooks/use-container-shell'
import { LogScreen } from '../logs/log-screen'
import { Button } from '../ui/button'
import { ContainerId } from '../ui/copy-value'
import { ErrorNote } from '../ui/error-note'

/** Logs of one container. The URL holds its name, so a recreated container is found too. */
export function LogsPage({
  connection,
  name,
  containers,
  route,
}: {
  connection: Connection
  name: string
  containers: Resource<Container[]>
  route: Route
}) {
  const container = containers.data?.find((item) => item.name === name || item.id === name)
  const shell = useContainerShell(connection, route)
  const tag = container && splitImage(container.image).tag
  const running = container?.state === 'running'

  return (
    <>
      <LogScreen
        route={route}
        name={name}
        fileName={container?.name}
        source={container && containerLog(connection.id, container.id)}
        missing={Boolean(containers.data && !container)}
        gone={`The container ${name} is not on this server any more. It may have been removed or replaced.`}
        back="All containers"
        heading={
          <>
            <h2 className="flex min-w-0 items-baseline gap-2">
              <span className="truncate font-semibold">{container?.service ?? name}</span>
              {tag && <span className="truncate font-mono text-[13px] font-semibold text-ink-2">{tag}</span>}
            </h2>
            {container && <ContainerId id={container.id} />}
          </>
        }
        tools={
          container &&
          running && (
            <>
              {container.database && (
                <Button size="sm" variant="quiet" onClick={() => shell.openPsql(container, container.database!)}>
                  Open psql
                </Button>
              )}
              <Button
                size="sm"
                variant="quiet"
                busy={shell.busy === container.id}
                onClick={() => shell.openShell(container)}
              >
                Open shell
              </Button>
            </>
          )
        }
      >
        {shell.error && <ErrorNote error={shell.error} className="m-4 mb-0" />}
      </LogScreen>
      {shell.dialog}
    </>
  )
}
