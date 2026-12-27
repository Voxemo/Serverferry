'use client'

import { api } from '@/lib/api'
import { capital, plural, serverName } from '@/lib/format'
import { describeRepo, mergeCommand, repoName } from '@/lib/git'
import type { ErrorInfo, GitChange, GitPullRequest } from '@/lib/types'
import { EnvironmentMark } from '../shell/environment'
import { Button } from '../ui/button'
import { Dialog } from '../ui/dialog'
import { Notice } from '../ui/error-note'
import { CommitList } from './commit-list'
import { FileList } from './file-list'
import { GitError, Heading, Reading, TerminalButton, type Place } from './parts'
import { InTheWay } from './result-dialog'
import { useFetched } from './use-fetched'

/** Asks the remote first, shows what would come, and then pulls exactly that. */
export function PullDialog({
  place,
  lock,
  changes,
  busy,
  error,
  onPull,
  onAgain,
  onClose,
}: {
  place: Place
  lock: string | null
  /** Files that are not in a commit. */
  changes: GitChange[]
  busy: boolean
  /** Of the pull itself. */
  error: ErrorInfo | null
  onPull: (request: GitPullRequest) => void
  /** Forget that error. */
  onAgain: () => void
  onClose: () => void
}) {
  const { connection, path } = place
  const { data, error: failed, look } = useFetched(connection.id, path, api.gitIncoming)

  function again() {
    onAgain()
    void look()
  }

  const repo = data?.repo
  const { to, commits = [], files = [], blocked_by: inTheWay = [] } = data ?? {}
  const head = repo?.head
  const count = Math.max(repo?.behind ?? 0, commits.length)
  const amount = `${data?.commits_truncated && count === commits.length ? 'more than ' : ''}${plural(count, 'commit')}`
  const refused = repo?.refused.pull
  const blocked =
    lock ??
    refused ??
    (inTheWay.length > 0 &&
      `${plural(inTheWay.length, 'file')} with changes on this server ${inTheWay.length === 1 ? 'is' : 'are'} in the way`)

  return (
    <Dialog
      wide
      mark={<EnvironmentMark environment={connection.environment} className="h-6 text-xs" />}
      title={
        <span className="wrap-anywhere">
          Pull {repoName(path)} on {serverName(connection)}
        </span>
      }
      onClose={onClose}
      footer={
        <>
          <Button onClick={onClose}>{busy || (data && !to) ? 'Close' : 'Cancel'}</Button>
          {to && head && !error && (
            <Button
              variant="primary"
              busy={busy}
              blocked={blocked}
              onClick={() => onPull({ path, expected_head: head.sha, to })}
            >
              Pull {amount}
            </Button>
          )}
        </>
      }
    >
      <div className="grid grid-cols-[minmax(0,1fr)] gap-4">
        {error && <GitError error={error} place={place} onRetry={again} retryLabel="Check again" />}
        {failed && <GitError error={failed} place={place} command="git fetch" onRetry={again} />}
        {!data && !failed && <Reading className="">Asking the remote for new commits. No file changes yet.</Reading>}
        {busy && (
          <p role="status" className="text-ink-2">
            Pulling. It goes on when you close this, and the result is shown here.
          </p>
        )}

        {repo && refused && (
          <Notice
            tone="action"
            action={
              Boolean(repo.ahead && repo.behind) && (
                <TerminalButton place={place} command={mergeCommand(repo.upstream)} />
              )
            }
          >
            {refused}
          </Notice>
        )}
        {repo && !to && !refused && (
          <Notice>{repo.behind === 0 ? `Nothing to pull. ${nothing(repo.ahead)}` : `${describeRepo(repo).text}.`}</Notice>
        )}
        {repo && to && (
          <>
            {!refused && (
              <p className="wrap-anywhere text-ink-2">
                Brings {amount} from {repo.upstream ?? 'the remote'} to{' '}
                <span className="font-medium text-ink">{repo.branch}</span> on this server. Exactly what is listed here is
                pulled, also if someone adds a commit there in the meantime.
                {repo.projects.length > 0 && ' Running containers are not changed.'}
              </p>
            )}
            {lock && <Notice>A pull is not possible now. {capital(lock)}</Notice>}
            {inTheWay.length > 0 && (
              <InTheWay place={place} paths={inTheWay} changes={changes}>
                <Button size="sm" onClick={again}>
                  Check again
                </Button>
              </InTheWay>
            )}
            <CommitList
              place={place}
              title={capital(amount)}
              commits={commits}
              total={data.commits_truncated ? amount : undefined}
            />
            <section>
              <Heading>
                {data.files_truncated ? 'Files that change' : `${plural(files.length, 'file')} will change`}
              </Heading>
              {files.length > 0 && (
                <FileList
                  place={place}
                  label="Files that change"
                  files={files}
                  plain={!head}
                  range={head ? { from: head.sha, sha: to } : undefined}
                  truncated={data.files_truncated}
                />
              )}
            </section>
          </>
        )}
      </div>
    </Dialog>
  )
}

const nothing = (ahead: number | null) =>
  ahead
    ? `${plural(ahead, 'commit')} ${ahead === 1 ? 'is' : 'are'} only on this server.`
    : 'This server has every commit of its branch.'
