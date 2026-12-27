'use client'

import { useState, type ReactNode } from 'react'
import { cx } from '@/lib/cx'
import { ago, fullTime, plural, when } from '@/lib/format'
import { describeBranch } from '@/lib/git'
import { tip } from '@/lib/tip'
import type { GitBranch, GitDetail } from '@/lib/types'
import { Button } from '../ui/button'
import { Status } from '../ui/status'
import type { Target } from './switch-dialog'

const cols =
  'gap-x-4 grid-cols-[minmax(130px,1fr)_minmax(180px,1fr)_minmax(180px,1.4fr)_84px] @max-3xl:grid-cols-[minmax(0,1fr)_auto]'

const TAGS = 30

/** Every branch and tag this server knows, which can be older than what is at the remote. */
export function Branches({
  detail,
  now,
  blocked,
  onSwitch,
}: {
  detail: GitDetail
  now: number
  blocked: string | null
  onSwitch: (target: Target) => void
}) {
  const [shown, setShown] = useState(TAGS)
  const { repo, branches, tags } = detail
  const here = branches.filter((branch) => branch.local)
  const remote = branches.filter((branch) => !branch.local)
  const left = tags.length - shown

  const table = (items: GitBranch[], label: string) => (
    <div role="table" aria-label={label} className="border-t border-ink">
      <div role="row" className="sr-only">
        {['Branch', 'State', 'Last commit', 'Actions'].map((heading) => (
          <span key={heading} role="columnheader">
            {heading}
          </span>
        ))}
      </div>
      {items.map((branch) => (
        <BranchRow
          key={`${branch.local} ${branch.name}`}
          branch={branch}
          blocked={blocked}
          onSwitch={() => onSwitch({ kind: 'branch', name: branch.name })}
        />
      ))}
    </div>
  )

  return (
    <>
      <p className="px-4 py-2 text-muted">
        {repo.fetched_at
          ? `As of the last check for new commits, ${ago(Date.parse(repo.fetched_at), now)}.`
          : 'As of when it was cloned. Check for new commits to see newer branches and tags.'}
      </p>
      <Part title="On this server" note={plural(here.length, 'branch', 'branches')}>
        {here.length ? table(here, 'Branches on this server') : <Empty>There are no branches on this server yet.</Empty>}
      </Part>
      {remote.length > 0 && (
        <Part title="Only at the remote so far" note={plural(remote.length, 'branch', 'branches')}>
          {table(remote, 'Branches only at the remote')}
        </Part>
      )}
      <Part title="Tags" note={plural(tags.length, 'tag')}>
        {tags.length ? (
          <ul aria-label="Tags" className="border-t border-ink">
            {tags.slice(0, shown).map((tag) => {
              const current = !repo.branch && Boolean(repo.head?.names.includes(tag))
              return (
                <li
                  key={tag}
                  className={cx('flex min-h-9 items-center gap-x-4 border-b px-4 hover:bg-hover', current && 'bg-accent-wash')}
                >
                  <span className="min-w-0 flex-1 py-1 font-mono text-xs leading-5 wrap-anywhere">{tag}</span>
                  {current ? (
                    <span className="text-muted">Here now</span>
                  ) : (
                    <Button
                      size="sm"
                      variant="quiet"
                      blocked={blocked}
                      onClick={() => onSwitch({ kind: 'tag', name: tag })}
                    >
                      Switch<span className="sr-only"> to the tag {tag}</span>
                    </Button>
                  )}
                </li>
              )
            })}
          </ul>
        ) : (
          <Empty>There are no tags.</Empty>
        )}
        {left > 0 && (
          <Button size="sm" className="mt-3 ml-4" onClick={() => setShown(shown + TAGS * 5)}>
            Show more ({plural(left, 'tag')} left)
          </Button>
        )}
      </Part>
    </>
  )
}

const Empty = ({ children }: { children: ReactNode }) => <p className="px-4 pb-1 text-muted">{children}</p>

function Part({ title, note, children }: { title: string; note: string; children: ReactNode }) {
  return (
    <section aria-label={title} className="mt-4 first-of-type:mt-0">
      <div className="flex min-h-9 flex-wrap items-center gap-x-3 px-4">
        <h3 className="font-semibold">{title}</h3>
        <span className="text-muted">{note}</span>
      </div>
      {children}
    </section>
  )
}

function BranchRow({
  branch,
  blocked,
  onSwitch,
}: {
  branch: GitBranch
  blocked: string | null
  onSwitch: () => void
}) {
  const { tone, text, more } = describeBranch(branch)
  return (
    <div
      role="row"
      className={cx(
        'grid min-h-9 items-center border-b px-4 py-1 hover:bg-hover @max-3xl:gap-y-0.5 @max-3xl:py-2',
        cols,
        branch.current && 'bg-accent-wash',
      )}
    >
      <div role="rowheader" className={cx('min-w-0 wrap-anywhere', branch.current && 'font-semibold')}>
        {branch.name}
      </div>
      <div role="cell" className="min-w-0 @max-3xl:order-1 @max-3xl:col-span-2" {...tip(more)}>
        <Status tone={tone} className="max-w-full">
          {text}
        </Status>
      </div>
      <div role="cell" className="min-w-0 @max-3xl:order-2 @max-3xl:col-span-2">
        {branch.subject && (
          <span className="block truncate" {...tip(branch.subject)}>
            {branch.subject}
          </span>
        )}
        {branch.at && (
          <time dateTime={branch.at} {...tip(fullTime(branch.at))} className="block text-xs text-muted">
            {when(branch.at)}
          </time>
        )}
      </div>
      <div role="cell" className="flex justify-end">
        {branch.current ? (
          <span className="text-muted">Here now</span>
        ) : (
          <Button size="sm" variant="quiet" blocked={blocked} onClick={onSwitch}>
            Switch<span className="sr-only"> to {branch.name}</span>
          </Button>
        )}
      </div>
    </div>
  )
}
