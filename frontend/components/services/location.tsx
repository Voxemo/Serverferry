'use client'

import { serverName } from '@/lib/format'
import { href, type Route } from '@/lib/route'
import type { Connection, Project } from '@/lib/types'
import { envOf, filesOf, OpenFolderForm, ProjectRows } from '../shell/project-chooser'
import { NAME_SOURCE } from '../shell/project-name-choice'
import { CopyValue } from '../ui/copy-value'
import { Dialog } from '../ui/dialog'
import { HelpLink } from '../ui/help-link'

/** Where this page reads and writes: server, folder, compose file, .env, project. Always visible, each part copies. */
export function LocationLine({
  connection,
  project,
  route,
  onChange,
}: {
  connection: Connection
  project: Project
  route: Route
  onChange: () => void
}) {
  return (
    <div
      role="group"
      aria-label="Where this page works"
      className="flex min-h-8 flex-wrap items-center gap-x-2 border-b bg-sunken px-4 py-1 text-xs text-muted"
    >
      <CopyValue name="server" value={connection.host} />
      <Separator />
      <CopyValue name="folder" value={project.working_dir} />
      <Separator />
      <CopyValue name="compose file" value={project.config_files.join(':')} shown={filesOf(project)} />
      with
      <CopyValue name=".env path" value={project.env_path} shown={envOf(project)} />
      as project
      <span className="inline-flex max-w-full flex-wrap items-center">
        <CopyValue name="project name (docker compose -p)" value={project.name} />, {NAME_SOURCE[project.name_source]}
      </span>
      <button
        type="button"
        onClick={onChange}
        className="ml-1 rounded font-medium text-link underline decoration-transparent underline-offset-2 hover:decoration-current"
      >
        Change<span className="sr-only"> the folder, compose file, .env file or project name</span>
      </button>
      <a
        href={href({ server: route.server, tab: 'files', project: project.id, path: project.working_dir })}
        className="rounded font-medium text-link underline decoration-transparent underline-offset-2 hover:decoration-current"
      >
        Open in Files<span className="sr-only">: the folder of this project</span>
      </a>
    </div>
  )
}

const Separator = () => (
  <svg viewBox="0 0 6 10" className="h-2 w-1.5 shrink-0 text-muted" aria-hidden>
    <path d="m1 1 4 4-4 4" fill="none" stroke="currentColor" strokeWidth="1.2" />
  </svg>
)

export function LocationDialog({
  connection,
  project,
  projects,
  onChoose,
  onClose,
}: {
  connection: Connection
  project: Project
  projects: Project[]
  onChoose: (project: Project) => void
  onClose: () => void
}) {
  return (
    <Dialog title={`Where to work on ${serverName(connection)}`} onClose={onClose}>
      <p className="mb-3 text-ink-2">
        The app goes to one folder, as you would with cd, and works with its compose file and .env.{' '}
        <HelpLink to="location">More about the location</HelpLink>
      </p>
      {projects.length > 0 && (
        <div className="mb-5 max-h-60 overflow-y-auto border-t border-ink [&_button]:rounded-none [&_li]:border-b">
          <ProjectRows projects={projects} current={project} onChoose={onChoose} />
        </div>
      )}
      <OpenFolderForm connection={connection} current={project} onOpen={onChoose} />
    </Dialog>
  )
}
