'use client'

import { useState, type FormEvent, type MouseEvent, type ReactNode } from 'react'
import { api } from '@/lib/api'
import { announce } from '@/lib/app'
import { cx } from '@/lib/cx'
import { ago, fullTime, list, plural, when } from '@/lib/format'
import {
  addedFolders,
  checkedOut,
  describeChanges,
  describeRepo,
  plainFolder,
  rememberFolders,
  repoName,
} from '@/lib/git'
import { keys, peek, useResource } from '@/lib/resource'
import { href, navigate, type Route } from '@/lib/route'
import { openTerminal, toTerminals } from '@/lib/terminals'
import { tip } from '@/lib/tip'
import type { Connection, GitRepo, GitRepos } from '@/lib/types'
import { useAction } from '@/hooks/use-action'
import { useNow } from '@/hooks/use-now'
import { Toolbar } from '../shell/toolbar'
import { Button } from '../ui/button'
import { CopyButton } from '../ui/copy-button'
import { Dialog } from '../ui/dialog'
import { ErrorNote } from '../ui/error-note'
import { Field, inputClass } from '../ui/field'
import { HelpLink } from '../ui/help-link'
import { Status } from '../ui/status'
import { linkClass, Reading } from './parts'

const LOOKS_IN = ['the folders of the Docker projects', '/opt', '/srv', '/home', '/var/www', '/root']

export function RepoList({ connection, route }: { connection: Connection; route: Route }) {
  const cid = connection.id
  const key = keys.gitRepos(cid)
  // Read when it runs, so that a folder that was just added is part of the next request.
  const repos = useResource(key, () => api.gitRepos(cid, addedFolders(connection)))
  const { data, error, reload } = repos
  const now = Math.max(useNow(10_000), repos.at)
  const [folders, setFolders] = useState(() => addedFolders(connection))
  const [query, setQuery] = useState('')
  const [adding, setAdding] = useState(false)

  function keep(next: string[]) {
    rememberFolders(connection, next)
    setFolders(next)
  }

  /** Null when it was added, else why not. */
  async function add(path: string): Promise<string | null> {
    const before = addedFolders(connection)
    if (!before.includes(path)) keep([...before, path])
    await reload()
    // Without an answer the folder stays: the list shows the error, and what became of the folder after the next try.
    if (!peek<GitRepos>(key)?.missing.includes(path)) return null
    keep(addedFolders(connection).filter((folder) => folder !== path))
    return `${path} is not a git repository.`
  }

  const words = query.toLowerCase().split(/\s+/).filter(Boolean)
  const shown = (data?.repos ?? []).filter((repo) => {
    const parts = [repo.path, repo.branch, repo.remote, repo.head?.subject, ...repo.projects.map((item) => item.name)]
    const text = parts.join(' ').toLowerCase()
    return words.every((word) => text.includes(word))
  })
  const docker = shown.filter((repo) => repo.projects.length > 0)
  const others = shown.filter((repo) => !repo.projects.length)
  const none = data?.git && !data.repos.length

  const table = (items: GitRepo[], label: string) => (
    <div role="table" aria-label={label} className="border-t border-ink">
      <div role="row" className="sr-only">
        {['Repository', 'Checked out', 'State', 'Last commit'].map((heading) => (
          <span key={heading} role="columnheader">
            {heading}
          </span>
        ))}
      </div>
      {items.map((repo) => (
        <RepoRow key={repo.path} repo={repo} now={now} route={route} />
      ))}
    </div>
  )

  return (
    <div className="@container min-h-0 flex-1 overflow-y-auto pb-8">
      <Toolbar>
        {repos.at > 0 && <span className="text-xs text-muted max-lg:hidden">Read {ago(repos.at, now)}</span>}
        {data?.git && (
          <>
            <input
              type="search"
              value={query}
              onChange={(event) => setQuery(event.target.value)}
              onKeyDown={(event) => event.key === 'Escape' && setQuery('')}
              aria-label="Filter repositories"
              placeholder="Filter repositories"
              className={`${inputClass} h-7! w-44! max-md:w-0! max-md:flex-1`}
            />
            <Button size="sm" variant="quiet" onClick={() => setAdding(true)}>
              Add a folder
            </Button>
          </>
        )}
        <Button size="sm" variant="quiet" busy={repos.loading && Boolean(data)} onClick={() => void reload()}>
          Read again
        </Button>
      </Toolbar>

      {error && <ErrorNote error={error} onRetry={() => void reload()} className="mx-4 mt-3" />}
      {!data && !error && (
        <Reading>Looking for git repositories on this server. The first time can take up to 25 seconds.</Reading>
      )}
      {data && !data.git && <NoGit connection={connection} route={route} />}

      {docker.length > 0 && (
        <Group title="With a Docker project" note={plural(docker.length, 'repository', 'repositories')}>
          {table(docker, 'Repositories with a Docker project')}
        </Group>
      )}
      {others.length > 0 && (
        <Group
          title={docker.length ? 'Other repositories' : 'Repositories'}
          note={plural(others.length, 'repository', 'repositories')}
        >
          {table(others, docker.length ? 'Other repositories' : 'Repositories')}
        </Group>
      )}

      {none && (
        <div className="max-w-xl p-4">
          <p className="font-medium">No git repository found</p>
          <p className="mt-0.5 text-muted">
            The app looked in {list([...LOOKS_IN, ...folders])}. If yours is somewhere else, add its folder.
          </p>
          <Button size="sm" className="mt-3" onClick={() => setAdding(true)}>
            Add a folder
          </Button>
        </div>
      )}
      {Boolean(data?.repos.length) && !shown.length && (
        <p className="px-4 py-8 text-muted">
          No repository matches “{query}”.{' '}
          <button type="button" className={linkClass} onClick={() => setQuery('')}>
            Clear the filter
          </button>
        </p>
      )}
      {data?.truncated && (
        <p className="px-4 pt-3 text-muted">
          There can be more repositories than are listed here. Add the folder of the one you miss.
        </p>
      )}

      {data?.git && folders.length > 0 && (
        <Group title="Folders you added" note="Remembered in this browser, for this server">
          <ul aria-label="Folders you added" className="border-t border-ink">
            {folders.map((folder) => (
              <li key={folder} className="flex min-h-9 items-center gap-x-4 border-b px-4 py-1">
                <span className="min-w-0 flex-1">
                  <span className="block font-mono text-xs leading-5 wrap-anywhere">{folder}</span>
                  {data.missing.includes(folder) && <Status tone="bad">Not a git repository</Status>}
                </span>
                <Button
                  size="sm"
                  variant="quiet"
                  onClick={() => {
                    keep(folders.filter((item) => item !== folder))
                    announce(`${folder} removed from your list. The folder itself was not changed.`)
                    void reload()
                  }}
                >
                  Remove<span className="sr-only"> {folder} from this list</span>
                </Button>
              </li>
            ))}
          </ul>
        </Group>
      )}

      {data && (
        <p className="px-4 pt-4">
          <HelpLink to="git">About git repositories</HelpLink>
        </p>
      )}

      {adding && <AddFolderDialog onAdd={add} onClose={() => setAdding(false)} />}
    </div>
  )
}

function Group({ title, note, children }: { title: string; note: string; children: ReactNode }) {
  return (
    <section aria-label={title} className="mt-4 first:mt-0">
      <div className="flex min-h-11 flex-wrap items-center gap-x-3 px-4 pt-1">
        <h2 className="font-semibold">{title}</h2>
        <span className="text-muted">{note}</span>
      </div>
      {children}
    </section>
  )
}

const cols =
  'gap-x-4 grid-cols-[minmax(150px,1.1fr)_minmax(110px,0.7fr)_minmax(190px,1fr)_minmax(180px,1.4fr)] @max-3xl:grid-cols-[minmax(0,1fr)_auto]'

function RepoRow({ repo, now, route }: { repo: GitRepo; now: number; route: Route }) {
  const { tone, text, more } = describeRepo(repo)
  const changes = describeChanges(repo)
  const projects = repo.projects.map((item) => item.name)
  const target = { ...route, path: repo.path, view: null }

  /** The whole row, for the mouse. The name is a real link, for everything else. */
  function onClick(event: MouseEvent) {
    if ((event.target as Element).closest('a, button') || getSelection()?.toString()) return
    navigate(target)
  }

  return (
    <div
      role="row"
      onClick={onClick}
      className={cx('grid min-h-9 cursor-pointer items-start border-b px-4 py-1.5 hover:bg-hover @max-3xl:gap-y-1 @max-3xl:py-2', cols)}
    >
      <div role="rowheader" className="min-w-0">
        <a href={href(target)} className="block truncate rounded font-medium hover:underline" {...tip(repo.path)}>
          {repoName(repo.path)}
        </a>
        <span className="block truncate font-mono text-xs text-muted">{repo.path}</span>
        {projects.length > 0 && (
          <span className="block text-xs wrap-anywhere text-ink-2">
            Docker {projects.length === 1 ? 'project' : 'projects'} {list(projects)}
          </span>
        )}
      </div>
      <div role="cell" className="min-w-0 @max-3xl:max-w-40 @max-3xl:text-right">
        {!repo.problem && (
          <span className="block truncate" {...tip(repo.upstream && `Follows ${repo.upstream}`)}>
            {checkedOut(repo)}
          </span>
        )}
      </div>
      <div role="cell" className="min-w-0 @max-3xl:col-span-2" {...tip(more)}>
        <Status tone={tone} className="max-w-full">
          {text}
        </Status>
        {repo.problem ? (
          <span className="block text-xs wrap-anywhere text-ink-2">{repo.problem}</span>
        ) : (
          <span className="block text-xs text-muted">
            {changes && <span className="text-ink-2">{changes}</span>}
            {changes && repo.remote && ', '}
            {repo.remote && checkedText(repo, now, Boolean(changes))}
          </span>
        )}
      </div>
      <div role="cell" className="min-w-0 @max-3xl:col-span-2">
        {repo.head && (
          <>
            <span className="block truncate" {...tip(repo.head.subject)}>
              {repo.head.subject}
            </span>
            <span className="block truncate text-xs text-muted">
              {repo.head.author},{' '}
              <time dateTime={repo.head.at} {...tip(fullTime(repo.head.at))}>
                {when(repo.head.at)}
              </time>
            </span>
          </>
        )}
      </div>
    </div>
  )
}

function checkedText(repo: GitRepo, now: number, inside: boolean) {
  const text = repo.fetched_at
    ? `Checked for new commits ${ago(Date.parse(repo.fetched_at), now)}`
    : 'Never checked for new commits'
  return inside ? text.charAt(0).toLowerCase() + text.slice(1) : text
}

function AddFolderDialog({ onAdd, onClose }: { onAdd: (path: string) => Promise<string | null>; onClose: () => void }) {
  const [text, setText] = useState('')
  const [problem, setProblem] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  async function submit(event: FormEvent) {
    event.preventDefault()
    if (busy) return
    const path = plainFolder(text)
    if (!path) return setProblem('Type the full path of the folder. It starts with /')
    setProblem(null)
    setBusy(true)
    const failed = await onAdd(path)
    setBusy(false)
    if (failed) return setProblem(failed)
    onClose()
  }

  return (
    <Dialog
      title="Add a folder with a git repository"
      onClose={onClose}
      footer={
        <>
          <Button onClick={onClose}>{busy ? 'Close' : 'Cancel'}</Button>
          <Button type="submit" form="add-git-folder" variant="primary" busy={busy}>
            Add the folder
          </Button>
        </>
      }
    >
      <form id="add-git-folder" onSubmit={(event) => void submit(event)} noValidate className="grid gap-3">
        <Field
          label="Folder on the server"
          mono
          autoFocus
          autoComplete="off"
          autoCapitalize="none"
          spellCheck={false}
          placeholder="/data/app"
          value={text}
          onChange={(event) => {
            setText(event.target.value)
            setProblem(null)
          }}
          error={problem}
          note="This browser remembers it for this server. Nothing is changed in the folder."
        />
        {busy && <Reading className="">Looking in the folder. This can take up to 25 seconds.</Reading>}
      </form>
    </Dialog>
  )
}

const INSTALL = [
  ['Debian and Ubuntu', 'apt-get update && apt-get install git'],
  ['Red Hat, Rocky, Alma and Fedora', 'dnf install git'],
] as const

function NoGit({ connection, route }: { connection: Connection; route: Route }) {
  const action = useAction()
  return (
    <div className="max-w-xl p-4">
      <p className="font-medium">Git is not installed on this server.</p>
      <p className="mt-0.5 text-muted">Install it in a root terminal, then press Read again.</p>
      <dl className="mt-3 grid gap-2">
        {INSTALL.map(([system, command]) => (
          <div key={system}>
            <dt className="text-xs text-muted">{system}</dt>
            <dd className="flex items-center gap-2">
              <code className="min-w-0 flex-1 rounded border bg-sunken px-2 py-1 font-mono text-xs wrap-anywhere">
                {command}
              </code>
              <CopyButton text={() => command} />
            </dd>
          </div>
        ))}
      </dl>
      <Button
        size="sm"
        className="mt-3"
        busy={Boolean(action.busy)}
        onClick={() =>
          void action.run('open', () => openTerminal(connection.id, {})).then((opened) => opened && toTerminals(route))
        }
      >
        Open a root terminal
      </Button>
      {action.error && <ErrorNote error={action.error} className="mt-3" />}
    </div>
  )
}
