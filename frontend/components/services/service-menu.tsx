'use client'

import { api } from '@/lib/api'
import { keys, useResource } from '@/lib/resource'
import { isUp, mainContainer } from '@/lib/services'
import type { Connection, ContainerSummary, DatabaseInfo, Service, ServiceAction } from '@/lib/types'
import { MenuItem, MenuLine } from '../ui/menu'

/** Everything about one service that is not its tag. Rendered while its menu is open. */
export function ServiceMenu({
  connection,
  service,
  lock,
  onLogs,
  onShell,
  onPsql,
  onAction,
}: {
  connection: Connection
  service: Service
  lock: string | null
  onLogs: (container: ContainerSummary) => void
  onShell: (container: ContainerSummary) => void
  onPsql: (container: ContainerSummary, database: DatabaseInfo) => void
  onAction: (service: Service, action: ServiceAction) => void
}) {
  // Only the container list knows which one is a database.
  const containers = useResource(keys.containers(connection.id), () => api.containers(connection.id))
  const all = service.containers.length ? service.containers : []
  const main = mainContainer(service)
  const several = all.length > 1
  const up = isUp(service)
  const databaseOf = (id: string) => containers.data?.find((item) => item.id === id)?.database

  return (
    <>
      {all.map((container) => {
        const running = container.state === 'running'
        const database = databaseOf(container.id)
        const note = several ? container.name : undefined
        return (
          <div key={container.id} role="none">
            {/* On wide tables one container's logs have their own button in the row. */}
            <MenuItem note={note} className={several ? undefined : '@5xl:hidden'} onSelect={() => onLogs(container)}>
              Logs
            </MenuItem>
            <MenuItem note={note} blocked={!running && 'It is not running'} onSelect={() => onShell(container)}>
              Open shell
            </MenuItem>
            {database && (
              <MenuItem
                note={note}
                blocked={!running && 'It is not running'}
                onSelect={() => onPsql(container, database)}
              >
                Open psql
              </MenuItem>
            )}
          </div>
        )
      })}
      {main && <MenuLine />}
      {up ? (
        <>
          <MenuItem blocked={lock} onSelect={() => onAction(service, 'restart')}>
            Restart
          </MenuItem>
          <MenuItem blocked={lock} onSelect={() => onAction(service, 'stop')}>
            Stop
          </MenuItem>
        </>
      ) : (
        <MenuItem blocked={lock} onSelect={() => onAction(service, 'start')}>
          Start
        </MenuItem>
      )}
    </>
  )
}
