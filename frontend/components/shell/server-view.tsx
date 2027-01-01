'use client'

import { useState } from 'react'
import { api } from '@/lib/api'
import { keys, useResource } from '@/lib/resource'
import { navigate, serverKey, type Route } from '@/lib/route'
import { remembered } from '@/lib/store'
import { app } from '@/lib/app'
import type { Connection, Project } from '@/lib/types'
import { ContainersTab } from '../containers/containers-tab'
import { DatabaseTab } from '../database/database-tab'
import { DeployStrip } from '../deploy/deploy-strip'
import { FilesTab } from '../files/files-tab'
import { GitTab } from '../git/git-tab'
import { HistoryTab } from '../history/history-tab'
import { ServicesTab } from '../services/services-tab'
import { SystemctlTab } from '../systemctl/systemctl-tab'
import { TerminalTab } from '../terminal/terminal-tab'
import { ProjectChooser } from './project-chooser'
import { ServerHeader } from './server-header'
import { Tabs } from './tabs'
import { ToolbarSlot } from './toolbar'

/** Everything about one connected server. The tab and project come from the URL. */
export function ServerView({ connection, route }: { connection: Connection; route: Route }) {
  const cid = connection.id
  const [slot, setSlot] = useState<HTMLElement | null>(null)
  const connections = app.use((state) => state.connections)
  const projects = useResource(keys.projects(cid), () => api.projects(cid))

  const memory = `project.${connection.host}:${connection.port}`
  const wanted = route.project ?? remembered.get(memory)
  const all = projects.data ?? []
  const project =
    all.find((item) => item.id === wanted) ??
    // The folder an admin set for this server, else the only one there is.
    (route.project ? undefined : all.find((item) => item.is_default)) ??
    (all.length === 1 ? all[0] : undefined)

  function choose(next: Project) {
    remembered.set(memory, next.id)
    navigate({ ...route, server: serverKey(connection, connections), project: next.id, logs: null })
    if (!all.some((item) => item.id === next.id)) void projects.reload()
  }

  return (
    <ToolbarSlot value={slot}>
      <ServerHeader connection={connection} project={project} projects={all} onChoose={choose} />
      <Tabs route={route} project={project} slot={setSlot} />
      <main className="flex min-h-0 flex-1 flex-col">
        {route.tab === 'services' &&
          (project ? (
            <ServicesTab
              key={project.id}
              connection={connection}
              project={project}
              projects={all}
              route={route}
              onChangeProject={choose}
            />
          ) : (
            <ProjectChooser
              connection={connection}
              projects={projects}
              onChoose={choose}
              missing={Boolean(route.project && projects.data)}
            />
          ))}
        {route.tab === 'containers' && <ContainersTab connection={connection} projects={all} route={route} />}
        {route.tab === 'systemctl' && <SystemctlTab connection={connection} route={route} />}
        {route.tab === 'files' && <FilesTab key={cid} connection={connection} project={project} route={route} />}
        {route.tab === 'git' && <GitTab key={cid} connection={connection} project={project} route={route} />}
        {route.tab === 'database' && <DatabaseTab key={cid} connection={connection} />}
        {route.tab === 'terminal' && <TerminalTab connection={connection} project={project} route={route} />}
        {route.tab === 'history' && <HistoryTab connection={connection} project={project} route={route} />}
      </main>
      <DeployStrip connection={connection} />
    </ToolbarSlot>
  )
}
