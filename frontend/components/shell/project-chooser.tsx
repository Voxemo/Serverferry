'use client'

import { useState, type FormEvent } from 'react'
import { api } from '@/lib/api'
import { cx } from '@/lib/cx'
import { keys, useResource, type Resource } from '@/lib/resource'
import { PROJECT_NAME_PATTERN, type Connection, type Project } from '@/lib/types'
import { useAction } from '@/hooks/use-action'
import { Button } from '../ui/button'
import { ErrorNote, Notice } from '../ui/error-note'
import { Field } from '../ui/field'
import { Working } from '../ui/status'
import { ProjectNameChoice, type NameMode } from './project-name-choice'

/** Fills the page until a compose project is chosen. */
export function ProjectChooser({
  connection,
  projects,
  onChoose,
  missing,
}: {
  connection: Connection
  projects: Resource<Project[]> & { reload: () => Promise<void> }
  onChoose: (project: Project) => void
  /** The project in the URL is not on this server. */
  missing: boolean
}) {
  const { data, error, loading } = projects
  if (!data && loading) {
    return (
      <p className="flex items-center gap-2 p-4 text-muted">
        <Working /> Looking for Compose projects
      </p>
    )
  }
  const found = Boolean(data?.length)
  return (
    <div className="min-h-0 flex-1 overflow-y-auto">
      <div className="mx-auto max-w-[480px] px-4 py-8 md:py-[9vh]">
        {error && !data ? (
          <ErrorNote error={error} onRetry={() => void projects.reload()} />
        ) : (
          <>
            <h2 className="font-display text-xl font-semibold">
              {found ? 'Which project do you want to work on?' : 'No Compose projects found'}
            </h2>
            <p className="mt-1 text-muted">
              {found
                ? 'These are the Compose projects Docker knows on this server.'
                : 'Docker only lists projects that were started at least once. Type the folder that holds the compose file.'}
            </p>
            {missing && found && (
              <Notice className="mt-4">The project in this link is not open here. Choose it again below.</Notice>
            )}
            {found && (
              <div className="mt-5 border-t border-ink [&_button]:rounded-none [&_li]:border-b">
                <ProjectRows projects={data!} onChoose={onChoose} />
              </div>
            )}
          </>
        )}
        <div className="mt-6">
          <OpenFolderForm connection={connection} onOpen={onChoose} />
        </div>
      </div>
    </div>
  )
}

export function ProjectRows({
  projects,
  current,
  onChoose,
}: {
  projects: Project[]
  current?: Project
  onChoose: (project: Project) => void
}) {
  return (
    <ul>
      {projects.map((item) => (
        <li key={item.id}>
          <button
            type="button"
            aria-current={item.id === current?.id || undefined}
            onClick={() => onChoose(item)}
            className={cx(
              'grid w-full grid-cols-[minmax(0,1fr)_auto] gap-x-4 rounded px-2 py-1.5 text-left hover:bg-hover',
              item.id === current?.id && 'bg-accent-wash hover:bg-accent-wash',
            )}
          >
            <span className="truncate font-medium">{item.name}</span>
            <span className="text-xs leading-5 text-muted">{item.status?.replace(/\((\d+)\)/g, ' $1')}</span>
            <span className="col-span-2 truncate font-mono text-xs text-muted">
              {item.working_dir}
              {!usesStandardFile(item) && ` · ${filesOf(item)}`}
            </span>
          </button>
        </li>
      ))}
    </ul>
  )
}

const short = (project: Project, path: string) =>
  path.startsWith(`${project.working_dir}/`) ? path.slice(project.working_dir.length + 1) : path

/** The compose files, relative to the folder where possible. */
export const filesOf = (project: Project) => project.config_files.map((file) => short(project, file)).join(', ')
export const envOf = (project: Project) => short(project, project.env_path)
const usesStandardFile = (project: Project) => ['docker-compose.yml', ''].includes(filesOf(project))

const typedFiles = (text: string) =>
  text
    .split(',')
    .map((file) => file.trim())
    .filter(Boolean)

export function OpenFolderForm({
  connection,
  current,
  onOpen,
}: {
  connection: Connection
  /** Starts with what is open now filled in, to correct it. */
  current?: Project
  onOpen: (project: Project) => void
}) {
  const action = useAction()
  const start = {
    path: current?.working_dir ?? '',
    files: current && !usesStandardFile(current) ? filesOf(current) : '',
    name: current?.name_source === 'typed' ? current.name : '',
    mode: (current?.name_source === 'typed' ? 'typed' : 'automatic') as NameMode,
    env: current && envOf(current) !== '.env' ? current.env_path : '',
  }
  const [draft, setDraft] = useState(start)
  const [folder, setFolder] = useState(start.path)
  const [problem, setProblem] = useState<string | null>(null)
  const [badPath, setBadPath] = useState<string | null>(null)
  const found = useResource(folder.startsWith('/') ? keys.composeFiles(connection.id, folder) : null, () =>
    api.composeFiles(connection.id, folder),
  )
  const picked = typedFiles(draft.files)
  const files = found.data?.files ?? []

  function setPath(path: string) {
    // What belongs to the old folder must not follow to another one: the name least of all.
    const keep = (name: 'files' | 'env') => (draft[name] === start[name] ? '' : draft[name])
    const back = path === start.path
    setDraft(back ? { ...start } : { path, files: keep('files'), env: keep('env'), name: '', mode: draft.mode === 'none' ? 'none' : 'automatic' })
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const path = draft.path.trim()
    const name = draft.name.trim()
    setBadPath(path.startsWith('/') ? null : 'Type the full path. It starts with /')
    if (!path.startsWith('/')) return
    if (draft.mode === 'typed' && !PROJECT_NAME_PATTERN.test(name)) {
      return setProblem('Small letters, digits, - and _ only, starting with a letter or digit.')
    }
    setProblem(null)
    const project = await action.run('open', () =>
      api.openProject(connection.id, {
        path,
        env_path: draft.env.trim() || null,
        compose_file: picked.join(',') || null,
        project_name: draft.mode === 'typed' ? name : null,
        no_project_name: draft.mode === 'none',
      }),
    )
    if (project) onOpen(project)
  }

  const input = { mono: true, autoComplete: 'off', autoCapitalize: 'none', spellCheck: false }
  return (
    <form onSubmit={submit} noValidate className="grid gap-3.5">
      <Field
        {...input}
        label={current ? 'Folder' : 'Open another folder'}
        value={draft.path}
        onChange={(event) => setPath(event.target.value)}
        onBlur={() => setFolder(draft.path.trim())}
        placeholder="/srv/app"
        error={badPath}
      />
      <div>
        <Field
          {...input}
          label="Compose file"
          value={draft.files}
          onChange={(event) => setDraft({ ...draft, files: event.target.value })}
          placeholder="docker-compose.yml"
          note="Leave empty for the standard one. Several files: separate them with commas, in the order of -f."
        />
        {files.length > 1 && (
          <div className="mt-1.5 flex flex-wrap items-center gap-1.5 text-xs text-muted" role="group" aria-label="Compose files in this folder">
            In this folder:
            {files.map((file) => (
              <button
                key={file}
                type="button"
                aria-pressed={picked.includes(file)}
                onClick={() =>
                  setDraft({
                    ...draft,
                    files: (picked.includes(file) ? picked.filter((item) => item !== file) : [...picked, file]).join(', '),
                  })
                }
                className="h-6 rounded border border-line-strong px-1.5 font-mono text-ink-2 hover:border-control hover:text-ink aria-pressed:border-link aria-pressed:bg-accent-wash aria-pressed:text-ink"
              >
                {file}
              </button>
            ))}
          </div>
        )}
      </div>
      <Field
        {...input}
        label=".env file"
        value={draft.env}
        onChange={(event) => setDraft({ ...draft, env: event.target.value })}
        placeholder="/etc/app/production.env"
        note="Only if it is not in the folder."
      />
      <ProjectNameChoice
        cid={connection.id}
        folder={folder}
        env={draft.env.trim()}
        files={picked.join(',')}
        mode={draft.mode}
        name={draft.name}
        problem={problem}
        onMode={(mode) => {
          setProblem(null)
          setDraft({ ...draft, mode })
        }}
        onName={(name) => {
          setProblem(null)
          setDraft({ ...draft, name })
        }}
      />
      {action.error && <ErrorNote error={action.error} />}
      <Button type="submit" className="justify-self-start" busy={Boolean(action.busy)}>
        Open folder
      </Button>
    </form>
  )
}
