'use client'

import { useState, type FormEvent, type ReactNode } from 'react'
import { api } from '@/lib/api'
import { registryOf, splitImage } from '@/lib/format'
import { invalidate, keys } from '@/lib/resource'
import { canChangeTag, MAPPING_SOURCE } from '@/lib/services'
import { REPO_PATTERN, type Connection, type Project, type Service } from '@/lib/types'
import { useAction } from '@/hooks/use-action'
import { filesOf } from '../shell/project-chooser'
import { Button } from '../ui/button'
import { ErrorNote } from '../ui/error-note'
import { Field } from '../ui/field'
import { HelpLink } from '../ui/help-link'
import { ChevronIcon } from '../ui/icons'

/** How the app knows which images belong to this tag, and a way to look somewhere else. */
export function MappingInfo({
  connection,
  project,
  service,
}: {
  connection: Connection
  project: Project
  service: Service
}) {
  const [editing, setEditing] = useState(false)
  const [problem, setProblem] = useState<string | null>(null)
  const action = useAction()
  const { env_var: envVar, repo, found_repo: found, mapping } = service
  if (!service.image_line) return null
  const own = mapping !== 'compose'

  async function change(name: string, work: () => Promise<unknown>) {
    const done = await action.run(name, async () => {
      await work()
      return true
    })
    if (!done) return
    setEditing(false)
    invalidate(keys.services(connection.id, project.id))
    invalidate(keys.status(connection.id, project.id))
  }

  function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const next = String(new FormData(event.currentTarget).get('repo') ?? '').trim()
    if (splitImage(next).tag !== null) return setProblem('Without the tag, so nothing after the last colon.')
    if (!REPO_PATTERN.test(next)) return setProblem('Type an image name such as registry.example.com/team/app.')
    setProblem(null)
    void change('save', () => api.setMapping(connection.id, project.id, envVar!, { repo: next }))
  }

  return (
    <details className="group border-b">
      <summary className="flex min-h-9 list-none items-center gap-2 px-4 hover:bg-hover [&::-webkit-details-marker]:hidden">
        <ChevronIcon className="-rotate-90 text-muted transition-transform duration-100 group-open:rotate-0" />
        <span className="font-medium">Mapping</span>
        <span className="ml-auto truncate text-xs text-muted">
          {envVar ? MAPPING_SOURCE[mapping] : 'Fixed in the compose file'}
        </span>
      </summary>
      <div className="grid gap-3 px-4 pt-1 pb-4">
        <dl className="grid grid-cols-[84px_minmax(0,1fr)] gap-x-3 gap-y-1.5 text-xs">
          <Row name="Compose file">{filesOf(project)}</Row>
          <Row name="Image line">{service.image_line}</Row>
          <Row name="Variable">{envVar ?? <Plain>None, the tag is written in the line itself</Plain>}</Row>
          <Row name="Repository">
            {repo ?? <Plain>Not known</Plain>}
            {own && repo !== found && <Plain>Instead of {found}, which the compose file has</Plain>}
          </Row>
          <Row name="Registry">
            {(repo && registryOf(repo)) ?? <Plain>Docker Hub, as the image line names no other</Plain>}
          </Row>
        </dl>

        {editing ? (
          <form onSubmit={save} noValidate className="grid gap-2">
            <Field
              label="Look up tags in"
              name="repo"
              mono
              autoFocus
              defaultValue={repo ?? ''}
              autoComplete="off"
              autoCapitalize="none"
              spellCheck={false}
              error={problem}
              note={`For ${envVar} in this project, for everyone. Docker still pulls what the image line says, so use this only for a copy of the same images.`}
            />
            <div className="flex gap-2">
              <Button size="sm" type="submit" variant="primary" busy={action.busy === 'save'}>
                Save mapping
              </Button>
              <Button size="sm" variant="quiet" onClick={() => setEditing(false)}>
                Cancel
              </Button>
            </div>
          </form>
        ) : (
          <div className="flex flex-wrap items-center gap-2">
            {canChangeTag(service) && (
              <Button size="sm" onClick={() => setEditing(true)}>
                {mapping === 'project' ? 'Change' : 'Use my own'}
              </Button>
            )}
            {mapping === 'project' && (
              <Button
                size="sm"
                busy={action.busy === 'reset'}
                onClick={() => void change('reset', () => api.deleteMapping(connection.id, project.id, envVar!))}
              >
                Use the compose file again
              </Button>
            )}
            <HelpLink to="mapping">What is this?</HelpLink>
          </div>
        )}
        {(mapping === 'server' || mapping === 'everywhere') && !editing && (
          <p className="text-xs text-muted">
            An administrator set this. It can be removed in the admin panel, under Mapping.
          </p>
        )}
        {action.error && <ErrorNote error={action.error} />}
      </div>
    </details>
  )
}

const Row = ({ name, children }: { name: string; children: ReactNode }) => (
  <>
    <dt className="text-muted">{name}</dt>
    <dd className="min-w-0 font-mono wrap-anywhere">{children}</dd>
  </>
)

const Plain = ({ children }: { children: ReactNode }) => <span className="block font-sans text-muted">{children}</span>
