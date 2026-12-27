'use client'

import { useId, useState, type KeyboardEvent } from 'react'
import { cx } from '@/lib/cx'
import { ago, capital, plural, serverName, when } from '@/lib/format'
import { repoName } from '@/lib/git'
import type { ErrorInfo, GitBranch, GitDetail, GitSwitchRequest } from '@/lib/types'
import { EnvironmentMark } from '../shell/environment'
import { Button } from '../ui/button'
import { Dialog } from '../ui/dialog'
import { Notice } from '../ui/error-note'
import { inputClass } from '../ui/field'
import { GitError, type Place } from './parts'

export type Target = Pick<GitSwitchRequest, 'kind' | 'name'>

const GROUPS = ['On this server', 'Only at the remote so far', 'Tags'] as const

interface Option extends Target {
  group: (typeof GROUPS)[number]
  branch?: GitBranch
  current: boolean
}

/** Of each group. The rest is found with the filter. */
const LIMIT = 100

/** Another branch or a tag. A combobox: the arrow keys move, Enter picks, and the button does it. */
export function SwitchDialog({
  place,
  detail,
  start,
  now,
  blocked,
  busy,
  error,
  checking,
  checkError,
  onCheck,
  onSwitch,
  onClose,
}: {
  place: Place
  detail: GitDetail
  /** Chosen before it opened. */
  start: Target | null
  now: number
  blocked: string | null
  busy: boolean
  error: ErrorInfo | null
  /** Asking the remote for newer branches and tags. */
  checking: boolean
  checkError: ErrorInfo | null
  onCheck: () => void
  onSwitch: (request: GitSwitchRequest) => void
  onClose: () => void
}) {
  const id = useId()
  const { connection, path } = place
  const { repo, branches, tags } = detail
  const [query, setQuery] = useState('')
  const [active, setActive] = useState(0)
  const [pick, setPick] = useState<Target | null>(start)

  const all: Option[] = [
    ...branches.map(
      (branch): Option => ({
        kind: 'branch',
        name: branch.name,
        group: GROUPS[branch.local ? 0 : 1],
        branch,
        current: branch.current,
      }),
    ),
    ...tags.map(
      (name): Option => ({
        kind: 'tag',
        name,
        group: 'Tags',
        current: !repo.branch && Boolean(repo.head?.names.includes(name)),
      }),
    ),
  ]
  const words = query.toLowerCase().split(/\s+/).filter(Boolean)
  const matches = all.filter((option) => words.every((word) => option.name.toLowerCase().includes(word)))
  const groups = GROUPS.map((title) => {
    const items = matches.filter((option) => option.group === title)
    return { title, items: items.slice(0, LIMIT), left: items.length - LIMIT }
  }).filter((group) => group.items.length)
  const options = groups.flatMap((group) => group.items)
  const at = Math.min(active, options.length - 1)
  const chosen = pick && all.find((option) => same(option, pick) && !option.current)
  const head = repo.head

  function onKeyDown(event: KeyboardEvent) {
    const move = { ArrowDown: 1, ArrowUp: -1, PageDown: 8, PageUp: -8 }[event.key]
    if (move) {
      event.preventDefault()
      const next = Math.max(0, Math.min(options.length - 1, at + move))
      setActive(next)
      document.getElementById(`${id}-${next}`)?.scrollIntoView({ block: 'nearest' })
    } else if (event.key === 'Enter') {
      event.preventDefault()
      const option = options[at]
      if (option && !option.current) setPick(option)
    } else if (event.key === 'Escape' && query) {
      // The first press clears the filter, the next one closes the dialog.
      event.preventDefault()
      setQuery('')
      setActive(0)
    }
  }

  return (
    <Dialog
      wide
      mark={<EnvironmentMark environment={connection.environment} className="h-6 text-xs" />}
      title={
        <span className="wrap-anywhere">
          Switch {repoName(path)} on {serverName(connection)}
        </span>
      }
      onClose={onClose}
      footer={
        <>
          <Button onClick={onClose}>{busy ? 'Close' : 'Cancel'}</Button>
          <Button
            variant="primary"
            busy={busy}
            blocked={blocked || (!head && 'There is no commit yet') || (!chosen && 'Choose a branch or a tag first')}
            className="max-w-full min-w-0"
            onClick={() =>
              chosen && head && onSwitch({ path, expected_head: head.sha, kind: chosen.kind, name: chosen.name })
            }
          >
            <span className="truncate">{chosen ? `Switch to ${chosen.name}` : 'Switch'}</span>
          </Button>
        </>
      }
    >
      <div className="grid grid-cols-[minmax(0,1fr)] gap-3">
        {error && <GitError error={error} place={place} />}
        {blocked && <Notice>Switching is not possible now. {capital(blocked)}</Notice>}
        <div>
          <input
            role="combobox"
            aria-label="Branch or tag"
            aria-expanded={options.length > 0}
            aria-controls={`${id}-list`}
            aria-activedescendant={options.length ? `${id}-${at}` : undefined}
            aria-autocomplete="list"
            autoFocus
            autoComplete="off"
            autoCapitalize="none"
            spellCheck={false}
            value={query}
            placeholder="Filter branches and tags"
            onChange={(event) => {
              setQuery(event.target.value)
              setActive(0)
            }}
            onKeyDown={onKeyDown}
            className={cx(inputClass, 'h-9')}
          />
          <div
            id={`${id}-list`}
            role="listbox"
            aria-label="Branches and tags"
            className="mt-2 max-h-[min(300px,40dvh)] overflow-y-auto border-y"
          >
            {groups.map((group) => (
              <div key={group.title} role="group" aria-label={group.title}>
                <p aria-hidden className="bg-sunken px-2 py-1 text-xs text-muted">
                  {group.title}
                </p>
                {group.items.map((option) => {
                  const index = options.indexOf(option)
                  return (
                    <Row
                      key={`${option.kind} ${option.name}`}
                      id={`${id}-${index}`}
                      option={option}
                      active={index === at}
                      picked={Boolean(chosen && same(option, chosen))}
                      onPick={() => {
                        setActive(index)
                        setPick(option)
                      }}
                    />
                  )
                })}
                {group.left > 0 && (
                  <p className="px-2 py-1.5 text-xs text-muted">
                    {group.left} more. Type a part of the name to find them.
                  </p>
                )}
              </div>
            ))}
            {!options.length && (
              <p className="px-2 py-3 text-muted">
                {all.length ? `No branch or tag matches “${query}”.` : 'There are no branches or tags yet.'}
              </p>
            )}
          </div>
          <div className="mt-1 flex flex-wrap items-center gap-x-2 text-xs text-muted">
            <span className="min-w-0 flex-1">
              {repo.fetched_at
                ? `As of the last check, ${ago(Date.parse(repo.fetched_at), now)}.`
                : 'As of when it was cloned.'}{' '}
              Something missing?
            </span>
            <Button size="sm" variant="quiet" busy={checking} blocked={repo.refused.fetch} onClick={onCheck}>
              Check again
            </Button>
          </div>
        </div>
        {checkError && <GitError error={checkError} place={place} command="git fetch" />}
        <div aria-live="polite" className="grid gap-2 text-ink-2">
          {chosen && (
            <>
              <p className="wrap-anywhere">{explain(chosen)}</p>
              <p>
                Your commits and branches stay. Files with changes of their own are never overwritten: if one is in the
                way, nothing happens.{repo.projects.length > 0 && ' Running containers are not changed.'}
              </p>
            </>
          )}
          {busy && <p>Switching. It goes on when you close this, and the result is shown here.</p>}
        </div>
      </div>
    </Dialog>
  )
}

const same = (a: Target, b: Target) => a.kind === b.kind && a.name === b.name

function explain({ kind, name, branch }: Option): string {
  if (kind === 'tag') {
    return `The files become those of ${name}. A tag never moves on, so there is nothing to pull until you switch back to a branch.`
  }
  if (!branch?.local) return `Creates the branch ${name} on this server, as it is at the remote. Later you can pull into it.`
  const behind = branch.behind
    ? ` It is ${plural(branch.behind, 'commit')} behind ${branch.upstream}, so pull after switching to get the newest.`
    : ''
  return `The files become those of ${name}, as it is on this server.${behind}`
}

function Row({
  id,
  option,
  active,
  picked,
  onPick,
}: {
  id: string
  option: Option
  active: boolean
  picked: boolean
  onPick: () => void
}) {
  const { name, branch, current } = option
  const note = current
    ? 'Here now'
    : branch && !branch.local
      ? 'Only at the remote'
      : branch?.behind
        ? `${plural(branch.behind, 'commit')} to pull`
        : null
  return (
    <div
      id={id}
      role="option"
      aria-selected={picked}
      aria-disabled={current || undefined}
      // Keep the focus in the filter.
      onMouseDown={(event) => event.preventDefault()}
      onClick={() => !current && onPick()}
      className={cx(
        'relative flex min-h-8 items-center justify-between gap-3 border-b px-2 py-1 last:border-b-0',
        picked ? 'bg-accent text-on-accent' : current ? 'bg-accent-wash' : active ? 'bg-hover' : 'hover:bg-hover',
        active && 'before:absolute before:inset-y-0 before:left-0 before:w-0.5',
        active && (picked ? 'before:bg-on-accent' : 'before:bg-link'),
        current ? 'cursor-default' : 'cursor-pointer',
      )}
    >
      <span className="min-w-0">
        <span className={cx('block font-mono text-xs leading-5 wrap-anywhere', (picked || current) && 'font-semibold')}>
          {name}
        </span>
        {branch?.subject && (
          <span className={cx('block truncate text-xs', !picked && 'text-muted')}>
            {branch.at && `${when(branch.at)}, `}
            {branch.subject}
          </span>
        )}
      </span>
      {note && <span className={cx('shrink-0 text-xs', !picked && 'text-muted')}>{note}</span>}
    </div>
  )
}
