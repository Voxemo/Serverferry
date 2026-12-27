'use client'

import { useState, type ReactNode } from 'react'
import type { Route } from '@/lib/route'
import { openContainerShell } from '@/lib/terminals'
import type { Connection, Container, DatabaseInfo } from '@/lib/types'
import { useAction } from './use-action'
import { PsqlDialog } from '@/components/terminal/psql-dialog'

type Target = Pick<Container, 'id' | 'name'>

/** Opening a shell or psql in a container, for the places that offer it. Render `dialog` once. */
export function useContainerShell(connection: Connection, route: Route) {
  const action = useAction()
  const [login, setLogin] = useState<{ container: Target; database: DatabaseInfo } | null>(null)
  const dialog: ReactNode = login && (
    <PsqlDialog
      connection={connection}
      container={login.container}
      suggested={login.database}
      route={route}
      onClose={() => setLogin(null)}
    />
  )
  return {
    openShell: (container: Target) =>
      void action.run(container.id, () => openContainerShell(connection.id, container, route)),
    openPsql: (container: Target, database: DatabaseInfo) => setLogin({ container, database }),
    busy: action.busy,
    error: action.error,
    dialog,
  }
}
