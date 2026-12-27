'use client'

import type { ReactNode } from 'react'
import { cx } from '@/lib/cx'
import { errorText, fullTime, when } from '@/lib/format'
import { asOwner } from '@/lib/git'
import type { Route } from '@/lib/route'
import { openTerminal, toTerminals } from '@/lib/terminals'
import { tip } from '@/lib/tip'
import type { Connection, ErrorInfo, GitCommit } from '@/lib/types'
import { useAction } from '@/hooks/use-action'
import { Button } from '../ui/button'
import { CopyValue } from '../ui/copy-value'
import { ErrorNote } from '../ui/error-note'
import { Working } from '../ui/status'

/** Where a repository is, for everything that opens something about it. */
export interface Place {
  connection: Connection
  route: Route
  path: string
  /** Git runs as this user. Unknown until it has been read. */
  owner?: string
}

export const linkClass = 'rounded font-medium text-link underline underline-offset-2'

export const Reading = ({ children, className = 'p-4' }: { children: ReactNode; className?: string }) => (
  <p role="status" className={cx('flex items-center gap-2 text-muted', className)}>
    <Working /> {children}
  </p>
)

/** A root terminal in the folder, with the command typed but not started. */
export function TerminalButton({
  place,
  command = 'git status',
  size = 'sm',
  variant,
}: {
  place: Place
  command?: string
  size?: 'sm' | 'md'
  variant?: 'quiet'
}) {
  const action = useAction()
  const { connection, route, path, owner } = place
  async function open() {
    const prefill = owner ? asOwner(owner, command) : null
    const opened = await action.run('open', () => openTerminal(connection.id, { cwd: path, prefill }))
    if (opened) toTerminals(route)
  }
  return (
    <>
      <Button size={size} variant={variant} busy={Boolean(action.busy)} onClick={() => void open()}>
        Open a terminal here
      </Button>
      {action.error && (
        <span role="alert" className="basis-full text-red">
          {errorText(action.error)}
        </span>
      )}
    </>
  )
}

/** What went wrong with git, with the way out where that is a terminal. */
export function GitError({
  error,
  place,
  command,
  onRetry,
  retryLabel,
  className,
}: {
  error: ErrorInfo
  place: Place
  command?: string
  onRetry?: () => void
  retryLabel?: string
  className?: string
}) {
  const terminal = ['git_no_access', 'git_refused', 'command_failed'].includes(error.code)
  return (
    <ErrorNote error={error} onRetry={onRetry} retryLabel={retryLabel} className={className}>
      {terminal && <TerminalButton place={place} command={command} />}
    </ErrorNote>
  )
}

export const CommitId = ({ commit, className }: { commit: GitCommit; className?: string }) => (
  <CopyValue name="commit id" value={commit.sha} shown={commit.short} className={cx('shrink-0 text-xs', className)} />
)

/** Branches and tags at a commit. */
export function Names({ names }: { names: string[] }) {
  return names.map((name) => (
    <span
      key={name}
      className="mr-1.5 inline-block max-w-full truncate rounded-sm border border-line-strong px-1 align-middle font-mono text-xs leading-4 text-ink-2"
      {...tip(name)}
    >
      {name}
    </span>
  ))
}

/** One commit on two lines: what, then its id, who and when. */
export function CommitLine({ commit }: { commit: GitCommit }) {
  return (
    <div className="min-w-0">
      <p className="wrap-anywhere">
        <Names names={commit.names} />
        {commit.subject}
      </p>
      <div className="flex min-w-0 flex-wrap items-center gap-x-3 text-xs text-muted">
        <CommitId commit={commit} />
        <span className="min-w-0 wrap-anywhere">{commit.author}</span>
        <time dateTime={commit.at} {...tip(fullTime(commit.at))}>
          {when(commit.at)}
        </time>
      </div>
    </div>
  )
}

/** The heading of a part of a dialog. */
export const Heading = ({ children }: { children: ReactNode }) => <h3 className="mb-1.5 font-semibold">{children}</h3>
