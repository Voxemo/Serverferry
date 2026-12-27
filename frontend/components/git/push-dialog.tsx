'use client'

import { useState } from 'react'
import { api } from '@/lib/api'
import { capital, plural, serverName } from '@/lib/format'
import { mergeCommand, repoName, secretsKey } from '@/lib/git'
import type { ErrorInfo, GitPushRequest } from '@/lib/types'
import { EnvironmentMark } from '../shell/environment'
import { Button } from '../ui/button'
import { Dialog } from '../ui/dialog'
import { Notice } from '../ui/error-note'
import { CommitList } from './commit-list'
import { FileList } from './file-list'
import { GitError, Heading, Reading, TerminalButton, type Place } from './parts'
import { SecretsConfirm } from './secrets'
import { useFetched } from './use-fetched'

/** Asks the remote first, shows what would go there, and then pushes exactly that. */
export function PushDialog({
  place,
  busy,
  error,
  onPush,
  onPull,
  onAgain,
  onClose,
}: {
  place: Place
  busy: boolean
  /** Of the push itself. */
  error: ErrorInfo | null
  onPush: (request: GitPushRequest) => void
  /** Opens the dialog for a pull instead. */
  onPull: () => void
  /** Forget that error. */
  onAgain: () => void
  onClose: () => void
}) {
  const { connection, path } = place
  const { data, error: failed, look } = useFetched(connection.id, path, api.gitOutgoing)
  const [confirmed, setConfirmed] = useState('')

  function again() {
    onAgain()
    void look()
  }

  const repo = data?.repo
  const { to, target, commits = [], files = [] } = data ?? {}
  const head = repo?.head
  const count = Math.max((!data?.new_branch && repo?.ahead) || 0, commits.length)
  const amount = `${data?.commits_truncated && count === commits.length ? 'more than ' : ''}${plural(count, 'commit')}`
  const refused = repo?.refused.push
  const secrets = files.filter((file) => file.secret)
  // A new check can find other commits with other files, and then it asks again.
  const agreed = `${to}\n${secretsKey(secrets)}`
  const allowed = !secrets.length || confirmed === agreed
  const both = Boolean(repo?.ahead && repo.behind)

  return (
    <Dialog
      wide
      mark={<EnvironmentMark environment={connection.environment} className="h-6 text-xs" />}
      title={
        <span className="wrap-anywhere">
          Push {repoName(path)} from {serverName(connection)}
        </span>
      }
      onClose={onClose}
      footer={
        <>
          <Button onClick={onClose}>{busy || (data && !to) ? 'Close' : 'Cancel'}</Button>
          {to && target && head && !error && (
            <Button
              variant="primary"
              busy={busy}
              blocked={refused ?? (!allowed && 'First confirm that the files with a password or key may be sent')}
              onClick={() =>
                onPush({ path, expected_head: head.sha, to, target, allow_secrets: secrets.length > 0 && allowed })
              }
            >
              {count ? `Push ${amount}` : 'Push the branch'}
            </Button>
          )}
        </>
      }
    >
      <div className="grid grid-cols-[minmax(0,1fr)] gap-4">
        {error && <GitError error={error} place={place} command="git push" onRetry={again} retryLabel="Check again" />}
        {failed && <GitError error={failed} place={place} command="git fetch" onRetry={again} />}
        {!data && !failed && <Reading className="">Asking the remote what it has. Nothing is sent yet.</Reading>}
        {busy && (
          <p role="status" className="text-ink-2">
            Pushing. It goes on when you close this, and the result is shown here.
          </p>
        )}

        {repo && refused && (
          <Notice
            tone="action"
            action={
              both ? (
                <TerminalButton place={place} command={mergeCommand(repo.upstream)} />
              ) : (
                Boolean(repo.behind) && (
                  <Button size="sm" onClick={onPull}>
                    Pull
                  </Button>
                )
              )
            }
          >
            <p>{refused}</p>
            {both && <p>The app does not merge. Someone has to do that in a terminal. After that, a push is possible.</p>}
          </Notice>
        )}
        {repo && !to && !refused && (
          <Notice>Nothing to push. The remote has every commit of {repo.branch ?? 'this repository'}.</Notice>
        )}
        {data && to && target && (
          <>
            <dl className="grid grid-cols-[auto_minmax(0,1fr)] gap-x-4 gap-y-1">
              <dt className="text-muted">To</dt>
              <dd className="font-mono text-xs leading-5 wrap-anywhere">{data.remote ?? 'Address not known'}</dd>
              <dt className="text-muted">Branch</dt>
              <dd className="wrap-anywhere">
                <span className="font-medium">{target}</span>
                {data.new_branch && <span className="block text-ink-2">It is not there yet. The push creates it.</span>}
              </dd>
            </dl>
            <p className="text-ink-2">Exactly what is listed here is sent. No file on this server changes.</p>
            {secrets.length > 0 && (
              <SecretsConfirm
                what="push"
                files={secrets}
                remote={data.remote}
                checked={allowed}
                onChange={(on) => setConfirmed(on ? agreed : '')}
              />
            )}
            {commits.length > 0 && (
              <CommitList
                place={place}
                title={capital(amount)}
                commits={commits}
                total={data.commits_truncated ? amount : undefined}
              />
            )}
            {files.length > 0 && (
              <section>
                <Heading>
                  {data.files_truncated ? 'Files in these commits' : `${plural(files.length, 'file')} in these commits`}
                </Heading>
                {!data.base && (
                  <p className="mb-2 text-xs text-muted">To see the lines, press Changes next to a commit above.</p>
                )}
                <FileList
                  plain={!data.base}
                  range={{ from: data.base ?? undefined, sha: to }}
                  place={place}
                  label="Files in these commits"
                  files={files}
                  truncated={data.files_truncated}
                />
              </section>
            )}
          </>
        )}
      </div>
    </Dialog>
  )
}
