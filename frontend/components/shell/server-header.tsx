'use client'

import { useState } from 'react'
import { cx } from '@/lib/cx'
import { serverName } from '@/lib/format'
import { tip } from '@/lib/tip'
import type { Connection, Project } from '@/lib/types'
import { ChevronIcon } from '../ui/icons'
import { DisconnectButton } from './disconnect'
import { EnvironmentMark } from './environment'
import { ProjectPicker } from './project-picker'
import { RailMenu } from './rail'
import { ServerDialog } from './server-dialog'
import { ThemeSwitch } from './theme-switch'

export function ServerHeader({
  connection,
  project,
  projects,
  onChoose,
}: {
  connection: Connection
  project?: Project
  projects: Project[]
  onChoose: (project: Project) => void
}) {
  const [editing, setEditing] = useState(false)
  const production = connection.environment === 'production'
  return (
    <header
      className={cx('flex h-12 shrink-0 items-center gap-3 border-b px-4', production && 'border-t-[3px] border-t-ink')}
    >
      <RailMenu current={connection.id} />
      <EnvironmentMark environment={connection.environment} className="h-6 shrink-0 text-xs" />
      <h1 className="min-w-0">
        <button
          type="button"
          onClick={() => setEditing(true)}
          {...tip('Name, environment and tools')}
          className="group -mx-1.5 flex h-8 max-w-[calc(100%+12px)] items-center gap-2 rounded px-1.5 hover:bg-hover"
        >
          <span className="truncate font-display text-lg font-semibold">{serverName(connection)}</span>
          <span className="truncate font-mono text-xs text-muted max-md:hidden">
            {connection.username}
            {connection.label && `@${connection.host}${connection.port === 22 ? '' : `:${connection.port}`}`}
          </span>
          <ChevronIcon className="shrink-0 text-muted" />
          <span className="sr-only">, server details</span>
        </button>
      </h1>
      {(project || projects.length > 0) && (
        <span aria-hidden className="h-5 w-px shrink-0 bg-line-strong max-sm:hidden" />
      )}
      <ProjectPicker connection={connection} project={project} projects={projects} onChoose={onChoose} />
      <div className="flex-1" />
      <ThemeSwitch className="max-sm:hidden" />
      <DisconnectButton connection={connection} className="max-sm:hidden" />
      {editing && <ServerDialog connection={connection} onClose={() => setEditing(false)} />}
    </header>
  )
}
