'use client'

import { useState, type ReactNode } from 'react'
import { api } from '@/lib/api'
import { announce } from '@/lib/app'
import { cx } from '@/lib/cx'
import { ago, capital, fullTime, list, plural, when } from '@/lib/format'
import { changeDraft, checkedOut, describeRepo, GIT_ACTIONS, mergeCommand, refreshRepo, repoName } from '@/lib/git'
import { keys, useResource } from '@/lib/resource'
import { href, navigate, type Route } from '@/lib/route'
import { tip } from '@/lib/tip'
import type { Connection, GitAction, GitCommitRequest, GitDetail, GitRepo, GitResult } from '@/lib/types'
import { useAction } from '@/hooks/use-action'
import { useLock } from '@/hooks/use-lock'
import { useNow } from '@/hooks/use-now'
import { Toolbar } from '../shell/toolbar'
import { Button } from '../ui/button'
import { CopyValue } from '../ui/copy-value'
import { ErrorNote, Notice } from '../ui/error-note'
import { BackIcon } from '../ui/icons'
import { Mark, Status } from '../ui/status'
import { Branches } from './branches'
import { Changes } from './changes'
import { GoBackDialog } from './go-back-dialog'
import { History } from './history'
import { CommitId, GitError, linkClass, Names, Reading, TerminalButton, type Place } from './parts'
import { PullDialog } from './pull-dialog'
import { PushDialog } from './push-dialog'
import { ResultDialog, SubmodulesNote, type Change } from './result-dialog'
import { SwitchDialog, type Target } from './switch-dialog'

type Open =
  | { kind: 'pull' | 'push' | 'go_back' }
  | { kind: 'switch'; start: Target | null }
  | { kind: 'result'; what: Change; result: GitResult }

const VIEWS = [
  { id: null, label: 'Changes' },
  { id: 'history', label: 'History' },
  { id: 'branches', label: 'Branches' },
]

/** These change the files of a project, so they wait for a deployment. */
const LOCKED: GitAction[] = ['pull', 'switch', 'go_back']

/** One repository: what is checked out, what can be done with it, and its changes, history and branches. */
export function RepoPage({ connection, path, route }: { connection: Connection; path: string; route: Route }) {
  const cid = connection.id
  const detail = useResource(keys.gitRepo(cid, path), () => api.gitRepo(cid, path))
  const { data, error } = detail
  const repo = data?.repo
  const lock = useLock(connection)
  const check = useAction()
  const change = useAction()
  const commit = useAction()
  const now = useNow(10_000)
  const [open, setOpen] = useState<Open | null>(null)
  const [made, setMade] = useState<GitResult | null>(null)

  const place: Place = { connection, route, path, owner: repo?.owner }
  const name = repoName(path)
  const view = VIEWS.find((item) => item.id === route.view)?.id ?? null

  const refusedFor = (action: GitAction): string | null =>
    repo?.refused[action] ?? (LOCKED.includes(action) ? lock : null)
  /** One at a time, also when the dialog of the first was closed. */
  const blockedFor = (action: GitAction): string | null =>
    refusedFor(action) ?? (change.busy || commit.busy ? 'Something else is still running in this repository' : null)

  function show(next: Open) {
    change.clear()
    check.clear()
    setOpen(next)
  }

  /** While it still runs, what goes wrong is shown on the page. Otherwise it was read already. */
  function close() {
    if (!change.busy) change.clear()
    setOpen(null)
  }

  async function fetchNow() {
    const found = await check.run('fetch', () => api.gitFetch(cid, path))
    refreshRepo(cid, path)
    if (found) announce(`${name}: ${describeRepo(found).text}`)
  }

  /** The result is shown even if the dialog was closed in the meantime. An error is shown there, or on the page. */
  async function run(what: Change, work: () => Promise<GitResult>) {
    const result = await change.run(what, work)
    refreshRepo(cid, path)
    if (!result) return
    announce(result.message)
    if (what === 'push' && result.ok) setMade(null)
    setOpen({ kind: 'result', what, result })
  }

  async function commitFiles(request: GitCommitRequest) {
    setMade(null)
    const result = await commit.run('commit', () => api.gitCommitFiles(cid, request))
    refreshRepo(cid, path)
    if (!result) return
    setMade(result)
    announce(result.ok ? madeText(result) : `Nothing was committed. ${result.message}`)
    if (result.ok) changeDraft(cid, path, { ticked: [], message: '', confirmed: '' })
  }

  const begin: Record<(typeof GIT_ACTIONS)[number]['id'], () => void> = {
    fetch: () => void fetchNow(),
    pull: () => show({ kind: 'pull' }),
    push: () => show({ kind: 'push' }),
    switch: () => show({ kind: 'switch', start: null }),
    go_back: () => show({ kind: 'go_back' }),
  }
  const state = repo && describeRepo(repo)
  const usable = data && repo && !repo.problem
  // The step that makes sense now is the one main button.
  const next = repo?.behind ? 'pull' : repo?.ahead ? 'push' : null
  // Gone as soon as another commit is checked out, or the push has happened elsewhere.
  const fresh = made?.ok && made.after && repo?.head?.sha === made.after.sha && repo.ahead !== 0 ? made : null

  return (
    <div className="@container min-h-0 flex-1 overflow-y-auto pb-8">
      <Toolbar>
        <Button
          size="sm"
          variant="quiet"
          onClick={() => navigate({ ...route, tab: 'files', path: repo?.path ?? path, file: null, view: null })}
        >
          Show in Files
        </Button>
        <TerminalButton variant="quiet" place={place} />
        <Button
          size="sm"
          variant="quiet"
          busy={detail.loading && Boolean(data)}
          onClick={() => refreshRepo(cid, path)}
        >
          Read again
        </Button>
      </Toolbar>

      <div className="flex min-h-11 flex-wrap items-center gap-x-3 gap-y-1 px-4 pt-1">
        <Button
          size="sm"
          variant="quiet"
          className="-ml-2 pl-1.5!"
          onClick={() => navigate({ ...route, path: null, view: null })}
        >
          <BackIcon />
          All repositories
        </Button>
        <h2 className="min-w-0 font-semibold wrap-anywhere">{name}</h2>
        {state && (
          <span className="flex max-w-full min-w-0" {...tip(state.more)}>
            <Status tone={state.tone}>{state.text}</Status>
          </span>
        )}
        {usable && repo.remote && (
          <span className="text-xs text-muted" {...tip(repo.fetched_at && fullTime(repo.fetched_at))}>
            {repo.fetched_at
              ? `Checked for new commits ${ago(Date.parse(repo.fetched_at), Math.max(now, detail.at))}`
              : 'Never checked for new commits'}
          </span>
        )}
      </div>

      {error && (
        <GitError error={error} place={place} onRetry={() => void detail.reload()} className="mx-4 my-2" />
      )}
      {!data && !error && <Reading>Reading the repository</Reading>}
      {repo?.problem && (
        <ErrorNote
          error={{ code: 'command_failed', message: 'This repository could not be read.', hint: repo.problem }}
          onRetry={() => void detail.reload()}
          className="mx-4 my-2"
        >
          <TerminalButton place={place} />
        </ErrorNote>
      )}

      {usable && (
        <>
          <Facts repo={repo} detail={data} route={route} />

          <div role="group" aria-label="Actions" className="flex flex-wrap gap-2 px-4 pt-3">
            {GIT_ACTIONS.map(({ id, label }) => (
              <Button
                key={id}
                size="sm"
                variant={id === next && !blockedFor(id) ? 'primary' : 'default'}
                busy={id === 'fetch' ? Boolean(check.busy) : change.busy === id}
                blocked={blockedFor(id)}
                onClick={begin[id]}
              >
                {id === 'push' && repo.ahead ? `Push ${plural(repo.ahead, 'commit')}` : label}
              </Button>
            ))}
          </div>
          <Reasons repo={repo} />

          <div className="grid grid-cols-[minmax(0,1fr)] gap-2 px-4 pt-3 empty:hidden">
            {check.error && open?.kind !== 'switch' && (
              <GitError error={check.error} place={place} command="git fetch" onRetry={() => void fetchNow()} />
            )}
            {change.error && !open && <GitError error={change.error} place={place} />}
            {repo.busy && (
              <Notice tone="action" action={<TerminalButton place={place} />}>
                {capital(repo.busy)}. Someone has to finish or cancel it in a terminal.
              </Notice>
            )}
            {!repo.busy && Boolean(repo.ahead && repo.behind) && (
              <Notice tone="action" action={<TerminalButton place={place} command={mergeCommand(repo.upstream)} />}>
                {plural(repo.behind ?? 0, 'commit')} from {repo.upstream} and {plural(repo.ahead ?? 0, 'commit')} on this
                server have to be merged. The app does not merge, so someone has to do that in a terminal.
              </Notice>
            )}
            {repo.submodules && <SubmodulesNote place={place} />}
            {fresh && (
              <Notice
                action={
                  repo.remote && (
                    <Button size="sm" blocked={blockedFor('push')} onClick={() => show({ kind: 'push' })}>
                      Push
                    </Button>
                  )
                }
              >
                {madeText(fresh)}
              </Notice>
            )}
          </div>

          <div className="mt-4 border-b px-4 pb-2">
            <nav aria-label="Parts of this repository" className="flex h-7 w-fit items-stretch rounded bg-sunken p-0.5">
              {VIEWS.map((item) => (
                <a
                  key={item.label}
                  href={href({ ...route, view: item.id })}
                  aria-current={item.id === view ? 'page' : undefined}
                  className={cx(
                    'flex items-center gap-1.5 rounded-sm px-2.5 text-xs',
                    item.id === view
                      ? 'bg-surface font-medium shadow-[0_0_0_1px_var(--line-strong)] dark:bg-raised'
                      : 'text-muted hover:text-ink',
                  )}
                >
                  {item.label}
                  {item.id === null && data.changes.length > 0 && (
                    <span className="tabular-nums">
                      {repo.changed ?? data.changes.length}
                      <span className="sr-only"> files</span>
                    </span>
                  )}
                </a>
              ))}
            </nav>
          </div>

          {view === null && (
            <Changes
              place={place}
              detail={data}
              blocked={refusedFor('commit') ?? (change.busy ? 'something else is still running in this repository.' : null)}
              busy={Boolean(commit.busy)}
              error={commit.error}
              made={made}
              onCommit={(request) => void commitFiles(request)}
            />
          )}
          {view === 'history' && <History place={place} />}
          {view === 'branches' && (
            <Branches
              detail={data}
              now={Math.max(now, detail.at)}
              blocked={blockedFor('switch')}
              onSwitch={(start) => show({ kind: 'switch', start })}
            />
          )}

          {open?.kind === 'pull' && (
            <PullDialog
              place={place}
              lock={lock}
              changes={data.changes}
              busy={change.busy === 'pull'}
              error={change.error}
              onPull={(request) => void run('pull', () => api.gitPull(cid, request))}
              onAgain={change.clear}
              onClose={close}
            />
          )}
          {open?.kind === 'push' && (
            <PushDialog
              place={place}
              busy={change.busy === 'push'}
              error={change.error}
              onPush={(request) => void run('push', () => api.gitPush(cid, request))}
              onPull={() => show({ kind: 'pull' })}
              onAgain={change.clear}
              onClose={close}
            />
          )}
          {open?.kind === 'switch' && (
            <SwitchDialog
              place={place}
              detail={data}
              start={open.start}
              now={Math.max(now, detail.at)}
              blocked={refusedFor('switch')}
              busy={change.busy === 'switch'}
              error={change.error}
              checking={Boolean(check.busy)}
              checkError={check.error}
              onCheck={() => void fetchNow()}
              onSwitch={(request) => void run('switch', () => api.gitSwitch(cid, request))}
              onClose={close}
            />
          )}
          {open?.kind === 'go_back' && (
            <GoBackDialog
              place={place}
              detail={data}
              blocked={refusedFor('go_back')}
              busy={change.busy === 'go_back'}
              error={change.error}
              onGoBack={(request) => void run('go_back', () => api.gitGoBack(cid, request))}
              onClose={close}
            />
          )}
        </>
      )}
      {open?.kind === 'result' && (
        <ResultDialog
          place={place}
          what={open.what}
          result={open.result}
          changes={data?.changes ?? []}
          onClose={close}
        />
      )}
    </div>
  )
}

function madeText({ after, repo, message }: GitResult) {
  if (!after) return message
  const where = repo.branch ? ` on ${repo.branch}` : ''
  return `Commit ${after.short} made${where}. It is only on this server${repo.remote ? ' until you push it' : ''}.`
}

function Facts({ repo, detail, route }: { repo: GitRepo; detail: GitDetail; route: Route }) {
  const { head } = repo
  return (
    <dl className="grid grid-cols-[auto_minmax(0,1fr)] gap-x-4 gap-y-0.5 px-4">
      <Fact label={repo.branch ? 'Branch' : 'Checked out'}>
        <span className="font-medium">{checkedOut(repo, detail.tags)}</span>
        {repo.branch && (
          <span className="text-muted">{repo.upstream ? `, follows ${repo.upstream}` : ', follows no remote branch'}</span>
        )}
        {!repo.branch && head && (
          <span className="text-muted">. To pull, switch to a branch first.</span>
        )}
      </Fact>
      <Fact label="Last commit">
        {head ? (
          <>
            <Names names={head.names.filter((name) => name !== repo.branch && name !== repo.upstream)} />
            {head.subject}
            <span className="flex flex-wrap items-center gap-x-3 text-xs text-muted">
              <CommitId commit={head} />
              <span className="min-w-0 wrap-anywhere">{head.author}</span>
              <time dateTime={head.at} {...tip(fullTime(head.at))}>
                {when(head.at)}
              </time>
            </span>
          </>
        ) : (
          <span className="text-muted">None yet</span>
        )}
      </Fact>
      <Fact label="Remote">
        {repo.remote ? (
          <CopyValue name="address" value={repo.remote} className="text-xs" />
        ) : (
          <span className="text-muted">None, this repository is only on this server</span>
        )}
      </Fact>
      <Fact label="Folder">
        <CopyValue name="folder" value={repo.path} className="text-xs" />
      </Fact>
      <Fact label="Owner">
        {repo.owner}
        <span className="text-muted">, git runs as this user here</span>
      </Fact>
      {repo.projects.length > 0 && (
        <Fact label={repo.projects.length === 1 ? 'Docker project' : 'Docker projects'}>
          <span className="flex flex-wrap gap-x-3">
            {repo.projects.map((project) => (
              <a
                key={project.id}
                href={href({ server: route.server, tab: 'services', project: project.id })}
                className={linkClass}
              >
                {project.name}
              </a>
            ))}
          </span>
        </Fact>
      )}
    </dl>
  )
}

const Fact = ({ label, children }: { label: string; children: ReactNode }) => (
  <>
    <dt className="py-0.5 text-muted">{label}</dt>
    <dd className="min-w-0 py-0.5 wrap-anywhere">{children}</dd>
  </>
)

/** Why a button is grey, in text too: on a phone there is no hover. The same reason is said once. */
function Reasons({ repo }: { repo: GitRepo }) {
  const groups = new Map<string, string[]>()
  for (const { id, label } of GIT_ACTIONS) {
    const reason = repo.refused[id]
    if (reason) groups.set(reason, [...(groups.get(reason) ?? []), label])
  }
  if (!groups.size) return null
  return (
    <ul className="grid gap-0.5 px-4 pt-2 text-xs text-ink-2">
      {[...groups].map(([reason, labels]) => (
        <li key={reason} className="flex gap-2 wrap-anywhere">
          <Mark tone="idle" className="mt-[3px]" />
          <span className="min-w-0">
            <span className="font-medium">{list(labels)}</span>: {reason}
          </span>
        </li>
      ))}
    </ul>
  )
}
