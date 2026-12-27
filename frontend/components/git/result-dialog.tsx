'use client'

import type { ReactNode } from 'react'
import { plural, serverName } from '@/lib/format'
import { checkedOut, repoName } from '@/lib/git'
import { navigate } from '@/lib/route'
import type { GitChange, GitProject, GitResult } from '@/lib/types'
import { EnvironmentMark } from '../shell/environment'
import { Button } from '../ui/button'
import { Dialog } from '../ui/dialog'
import { Notice } from '../ui/error-note'
import { Mark } from '../ui/status'
import { FileList } from './file-list'
import { CommitLine, Heading, TerminalButton, type Place } from './parts'

export type Change = 'pull' | 'push' | 'switch' | 'go_back'

const DONE: Record<Change, string> = {
  pull: 'Pulled',
  push: 'Pushed',
  switch: 'Switched',
  go_back: 'Went back in',
}

/** What really became of it: the commits before and after, or that nothing was changed. */
export function ResultDialog({
  place,
  what,
  result,
  changes,
  onClose,
}: {
  place: Place
  what: Change
  result: GitResult
  /** Files that are not in a commit, to say what the ones in the way are. */
  changes: GitChange[]
  onClose: () => void
}) {
  const { connection, path } = place
  const { ok, message } = result
  const name = repoName(path)
  const server = serverName(connection)
  const failed = what === 'push' ? 'Nothing was pushed from' : 'Nothing was changed in'

  return (
    <Dialog
      wide
      mark={<EnvironmentMark environment={connection.environment} className="h-6 text-xs" />}
      title={
        <span className="wrap-anywhere">
          {ok ? `${DONE[what]} ${name} ${what === 'push' ? 'from' : 'on'} ${server}` : `${failed} ${name}`}
        </span>
      }
      onClose={onClose}
      footer={<Button onClick={onClose}>Close</Button>}
    >
      <div className="grid grid-cols-[minmax(0,1fr)] gap-4">
        <div className="flex gap-2.5">
          <Mark tone={ok ? 'ok' : 'bad'} className="mt-[5px]" />
          <p className="min-w-0 flex-1 wrap-anywhere">{message}</p>
        </div>
        {!ok && <InTheWay place={place} paths={result.blocked_by} changes={changes} />}
        {ok && what === 'push' && result.after && <CommitLine commit={result.after} />}
        {ok && what !== 'push' && <Moved place={place} result={result} />}
      </div>
    </Dialog>
  )
}

/** Another commit is checked out now. */
function Moved({ place, result }: { place: Place; result: GitResult }) {
  const { before, after, files, repo } = result
  const moved = before?.sha !== after?.sha

  const toServices = (project: GitProject) =>
    navigate({ server: place.route.server, tab: 'services', project: project.id })

  return (
    <>
      <dl className="grid grid-cols-[auto_minmax(0,1fr)] gap-x-4 gap-y-2">
        <dt className="text-muted">Now</dt>
        <dd className="font-medium wrap-anywhere">{checkedOut(repo)}</dd>
        {before && moved && (
          <>
            <dt className="text-muted">Before</dt>
            <dd>
              {/* Read before the action, so its names can be on another commit by now. */}
              <CommitLine commit={{ ...before, names: [] }} />
            </dd>
          </>
        )}
        {after && (
          <>
            <dt className="text-muted">{moved ? 'After' : 'Same commit'}</dt>
            <dd>
              <CommitLine commit={after} />
            </dd>
          </>
        )}
      </dl>
      {repo.projects.length > 0 && (
        <Notice
          action={repo.projects.map((project) => (
            <Button key={project.id} size="sm" className="max-w-full" onClick={() => toServices(project)}>
              <span className="truncate">Go to the services of {project.name}</span>
            </Button>
          ))}
        >
          Running containers were not changed by this. To use the new files, deploy.
        </Notice>
      )}
      {repo.submodules && files.length > 0 && <SubmodulesNote place={place} />}
      <section>
        <Heading>{files.length ? `${plural(files.length, 'file')} changed` : 'No files changed'}</Heading>
        {files.length > 0 && (
          <FileList
            place={place}
            label="Files that changed"
            files={files}
            plain={!before || !after}
            range={before && after ? { from: before.sha, sha: after.sha } : undefined}
          />
        )}
      </section>
    </>
  )
}

/** Files with changes on this server that would be overwritten, and what to do about them. */
export function InTheWay({
  place,
  paths,
  changes,
  children,
}: {
  place: Place
  paths: string[]
  changes: GitChange[]
  /** More buttons next to the one for the terminal. */
  children?: ReactNode
}) {
  const one = paths.length === 1
  return (
    <section>
      {paths.length > 0 && (
        <>
          <Heading>{plural(paths.length, 'file')} in the way</Heading>
          <p className="mb-2 text-ink-2">
            {one ? 'It has changes' : 'They have changes'} that are only on this server and would be overwritten. In a
            terminal, put {one ? 'it' : 'them'} aside with <code className="font-mono text-xs">git stash</code>, or undo
            the changes. Move a file away if it is not in git. Then try again.
          </p>
          <FileList
            place={place}
            label="Files in the way"
            files={paths.map((path) => changes.find((change) => change.path === path) ?? { path })}
            className="mb-3"
          />
        </>
      )}
      <div className="flex flex-wrap gap-2">
        <TerminalButton place={place} />
        {children}
      </div>
    </section>
  )
}

export const SubmodulesNote = ({ place }: { place: Place }) => (
  <Notice action={<TerminalButton place={place} command="git submodule update --init" />}>
    This repository uses submodules, which are other repositories inside it. The app does not update them. After a pull
    or switch, run <code className="font-mono text-xs">git submodule update --init</code> in a terminal.
  </Notice>
)
