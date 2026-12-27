'use client'

import { useId, type FormEvent } from 'react'
import { capital, plural } from '@/lib/format'
import { changeDraft, secretsKey, useDraft, type CommitDraft } from '@/lib/git'
import type { ErrorInfo, GitCommitRequest, GitDetail, GitResult } from '@/lib/types'
import { Button } from '../ui/button'
import { Notice } from '../ui/error-note'
import { Checkbox, Field } from '../ui/field'
import { Mark } from '../ui/status'
import { FileList } from './file-list'
import { GitError, TerminalButton, type Place } from './parts'
import { SecretsConfirm } from './secrets'

/** What the server takes in one commit. */
const MOST = 500
const NAME = /^[^\x00-\x1f\x7f<>]{1,100}$/
const EMAIL = /^[^\x00-\x20\x7f<>@]+@[^\x00-\x20\x7f<>@]+$/

/** Files that differ from the last commit, and the form that puts some of them into a new one. */
export function Changes({
  place,
  detail,
  blocked,
  busy,
  error,
  made,
  onCommit,
}: {
  place: Place
  detail: GitDetail
  /** Why nothing can be committed now. */
  blocked: string | null
  busy: boolean
  error: ErrorInfo | null
  /** What became of the last commit from here. */
  made: GitResult | null
  onCommit: (request: GitCommitRequest) => void
}) {
  const cid = place.connection.id
  const { path } = place
  const { repo, changes } = detail
  const draft = useDraft(cid, path)
  const change = (next: Partial<CommitDraft>) => changeDraft(cid, path, next)

  // Files can disappear from the list while they are ticked, for example when someone undoes a change.
  const ticked = changes.filter((file) => draft.ticked.includes(file.path))
  const usual = changes.filter((file) => !file.secret)
  const marked = changes.length - usual.length

  if (!changes.length) {
    return repo.changed === null ? (
      <Notice className="m-4" action={<TerminalButton place={place} />}>
        It took too long to look for changed files, so they are not listed. In a terminal,{' '}
        <code className="font-mono text-xs">git status</code> shows them.
      </Notice>
    ) : (
      <p className="p-4 text-muted">
        No changed files. Everything in this folder is as in the last commit, except for files that git ignores.
      </p>
    )
  }

  function onTick(file: string, on: boolean) {
    const rest = ticked.map((item) => item.path).filter((item) => item !== file)
    change({ ticked: on ? [...rest, file] : rest })
  }

  return (
    <div className="grid grid-cols-[minmax(0,1fr)] gap-x-8 gap-y-6 px-4 pt-3 @5xl:grid-cols-[minmax(0,1fr)_360px]">
      <div className="min-w-0">
        <p className="mb-2 text-muted">
          These files are different from the last commit. Press one to see what changed, tick the ones to commit.
        </p>
        <label className="flex w-fit items-center gap-2 py-1.5 pl-1">
          <Checkbox
            checked={usual.length > 0 && usual.every((file) => ticked.includes(file))}
            indeterminate={ticked.length > 0 && !usual.every((file) => ticked.includes(file))}
            disabled={!usual.length}
            onChange={(event) => {
              const secrets = ticked.filter((file) => file.secret)
              change({ ticked: (event.target.checked ? [...secrets, ...usual] : []).map((file) => file.path) })
            }}
          />
          <span className="font-medium">All files</span>
          {marked > 0 && (
            <span className="text-muted">
              without the {marked === 1 ? 'one' : marked} that can hold a password or key
            </span>
          )}
        </label>
        <FileList
          place={place}
          label="Changed files"
          files={changes}
          select={{ ticked: ticked.map((file) => file.path), onTick }}
          truncated={detail.changes_truncated}
        />
      </div>
      <CommitForm
        place={place}
        detail={detail}
        draft={draft}
        ticked={ticked}
        blocked={blocked}
        busy={busy}
        error={error}
        failed={made && !made.ok ? made : null}
        onChange={change}
        onCommit={onCommit}
      />
    </div>
  )
}

function CommitForm({
  place,
  detail,
  draft,
  ticked,
  blocked,
  busy,
  error,
  failed,
  onChange,
  onCommit,
}: {
  place: Place
  detail: GitDetail
  draft: CommitDraft
  ticked: GitDetail['changes']
  blocked: string | null
  busy: boolean
  error: ErrorInfo | null
  failed: GitResult | null
  onChange: (next: Partial<CommitDraft>) => void
  onCommit: (request: GitCommitRequest) => void
}) {
  const id = useId()
  const { repo } = detail
  const secrets = ticked.filter((file) => file.secret)
  const key = secretsKey(secrets)
  const allowed = !secrets.length || draft.confirmed === key
  const name = draft.name.trim()
  const email = draft.email.trim()
  const badName = name && !NAME.test(name) ? 'At most 100 characters, without < and >' : null
  const badEmail = email && !EMAIL.test(email) ? 'This is not an email address' : null
  const what = ticked.length ? `Commit ${plural(ticked.length, 'file')}` : 'Commit'

  const missing =
    blocked ||
    (!ticked.length && 'First tick the files to commit') ||
    (ticked.length > MOST && `At most ${MOST} files fit in one commit here`) ||
    (!draft.message.trim() && 'First write what was changed') ||
    (!repo.author && (!name || !email || badName || badEmail) && 'First fill in a name and an email address') ||
    (!allowed && 'First confirm that the files with a password or key may be committed')

  function submit(event: FormEvent) {
    event.preventDefault()
    if (missing || busy) return
    onCommit({
      path: place.path,
      expected_head: repo.head?.sha ?? null,
      files: ticked.map((file) => file.path),
      message: draft.message.trim(),
      ...(!repo.author && { author_name: name, author_email: email, remember_author: draft.remember }),
      allow_secrets: secrets.length > 0 && allowed,
    })
  }

  return (
    <form
      onSubmit={submit}
      noValidate
      aria-label="New commit"
      className="grid max-w-2xl min-w-0 grid-cols-[minmax(0,1fr)] content-start gap-3 @5xl:sticky @5xl:top-3 @5xl:self-start"
    >
      <div>
        <label htmlFor={`${id}-message`} className="mb-1 block font-medium">
          What was changed
        </label>
        <textarea
          id={`${id}-message`}
          rows={4}
          maxLength={10_000}
          value={draft.message}
          aria-describedby={`${id}-note`}
          onChange={(event) => onChange({ message: event.target.value })}
          // 16px stops phones from zooming in on focus.
          className="block w-full min-w-0 resize-y rounded border border-control bg-surface px-2.5 py-1.5 text-[13px] text-ink transition-colors duration-100 hover:border-ink-2 focus:border-link focus-visible:outline-offset-0 max-sm:text-[16px]"
        />
        <p id={`${id}-note`} className="mt-1 text-xs text-muted">
          The first line is the short summary that lists show. Leave an empty line below it to explain more.
        </p>
      </div>

      {repo.author ? (
        <p className="wrap-anywhere text-ink-2">
          Recorded as <span className="font-medium text-ink">{repo.author}</span>, as set up on the server.
        </p>
      ) : (
        <div role="group" aria-label="Who makes this commit" className="grid gap-3">
          <p className="text-ink-2">Git on this server does not know who makes this commit. Everyone who sees it can read this.</p>
          <Field
            label="Name"
            autoComplete="name"
            value={draft.name}
            onChange={(event) => onChange({ name: event.target.value })}
            error={badName}
          />
          <Field
            label="Email"
            type="email"
            autoComplete="email"
            value={draft.email}
            onChange={(event) => onChange({ email: event.target.value })}
            error={badEmail}
          />
          <label className="flex items-start gap-2">
            <Checkbox
              checked={draft.remember}
              onChange={(event) => onChange({ remember: event.target.checked })}
              className="mt-[3px]"
            />
            <span>
              Remember for this repository
              <span className="block text-xs text-muted">For everyone who commits here as {repo.owner}</span>
            </span>
          </label>
        </div>
      )}

      {secrets.length > 0 && (
        <SecretsConfirm
          what="commit"
          files={secrets}
          remote={repo.remote}
          checked={allowed}
          onChange={(on) => onChange({ confirmed: on ? key : '' })}
        />
      )}
      {blocked && <Notice>A commit is not possible now. {capital(blocked)}</Notice>}
      {error && <GitError error={error} place={place} />}
      {failed && (
        <div role="alert" className="flex gap-2.5 rounded bg-red-wash px-3 py-2.5">
          <Mark tone="bad" className="mt-[5px]" />
          <div className="min-w-0 flex-1 wrap-anywhere">
            <p className="font-medium">Nothing was committed</p>
            <p className="text-ink-2">{failed.message}</p>
          </div>
        </div>
      )}
      <div className="flex flex-wrap items-center gap-3">
        <Button type="submit" variant="primary" busy={busy} blocked={missing}>
          {what}
        </Button>
        <span className="min-w-0 flex-1 text-xs text-muted">
          {repo.branch ? `On ${repo.branch}, on this server only.` : 'On this server only.'} Nothing is sent until you
          push.
        </span>
      </div>
    </form>
  )
}
