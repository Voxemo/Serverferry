'use client'

import { useState } from 'react'
import { api } from '@/lib/api'
import { cx } from '@/lib/cx'
import { fullTime, when } from '@/lib/format'
import { keys, useResource } from '@/lib/resource'
import { tip } from '@/lib/tip'
import type { GitCommit } from '@/lib/types'
import { Button } from '../ui/button'
import { ChevronIcon } from '../ui/icons'
import { CommitDetail } from './commit-list'
import { CommitId, GitError, Names, Reading, type Place } from './parts'

/** What the server sends at a time. */
const PAGE = 50

const cols =
  'gap-x-4 grid-cols-[minmax(0,1fr)_72px_minmax(80px,160px)_116px] @max-3xl:grid-cols-[auto_minmax(0,1fr)_auto] @max-3xl:gap-x-3'

/** The commits behind the current one, newest first. */
export function History({ place }: { place: Place }) {
  const [pages, setPages] = useState(1)
  return (
    <div role="table" aria-label="Commits">
      <div
        role="row"
        className={cx('grid h-8 items-center border-b border-b-ink px-4 text-xs text-muted @max-3xl:sr-only', cols)}
      >
        {['Commit', 'Id', 'Who', 'When'].map((heading) => (
          <span key={heading} role="columnheader" className="first:pl-5">
            {heading}
          </span>
        ))}
      </div>
      {Array.from({ length: pages }, (_, index) => (
        <Page
          key={index}
          place={place}
          skip={index * PAGE}
          onMore={index === pages - 1 ? () => setPages(pages + 1) : undefined}
        />
      ))}
    </div>
  )
}

function Page({ place, skip, onMore }: { place: Place; skip: number; onMore?: () => void }) {
  const cid = place.connection.id
  const page = useResource(`${keys.gitRepo(cid, place.path)}history/${skip}`, () =>
    api.gitHistory(cid, place.path, skip),
  )
  const [open, setOpen] = useState<string[]>([])
  const { data, error } = page

  return (
    <>
      {error && <GitError error={error} place={place} onRetry={() => void page.reload()} className="m-4" />}
      {!data && !error && <Reading>Reading the history</Reading>}
      {data?.map((commit) => {
        const expanded = open.includes(commit.sha)
        return (
          <Commit
            key={commit.sha}
            place={place}
            commit={commit}
            open={expanded}
            onToggle={() => setOpen(expanded ? open.filter((sha) => sha !== commit.sha) : [...open, commit.sha])}
          />
        )
      })}
      {data && !data.length && (
        <p className="p-4 text-muted">{skip ? 'There are no older commits.' : 'This repository has no commits yet.'}</p>
      )}
      {data && data.length >= PAGE && onMore && (
        <div className="px-4 pt-3">
          <Button size="sm" onClick={onMore}>
            Show more<span className="sr-only"> commits</span>
          </Button>
        </div>
      )}
    </>
  )
}

function Commit({
  place,
  commit,
  open,
  onToggle,
}: {
  place: Place
  commit: GitCommit
  open: boolean
  onToggle: () => void
}) {
  return (
    <>
      <div
        role="row"
        className={cx('grid min-h-9 items-start border-b px-4 py-1.5 hover:bg-hover @max-3xl:py-2', cols, open && 'bg-hover')}
      >
        <div role="cell" className="min-w-0 @max-3xl:col-span-3">
          <button
            type="button"
            aria-expanded={open}
            onClick={onToggle}
            className="flex w-full items-start gap-2 rounded py-0.5 text-left"
            {...tip(!open && commit.subject)}
          >
            <ChevronIcon
              className={cx('mt-1 shrink-0 text-muted transition-transform duration-100', !open && '-rotate-90')}
            />
            <span className={cx('min-w-0 flex-1', open ? 'font-medium wrap-anywhere' : 'truncate @max-3xl:whitespace-normal @max-3xl:wrap-anywhere')}>
              <Names names={commit.names} />
              {commit.subject || 'No message'}
            </span>
          </button>
        </div>
        <div role="cell" className="flex @max-3xl:pl-5">
          <CommitId commit={commit} />
        </div>
        <span role="cell" className="min-w-0 truncate py-0.5 @max-3xl:text-xs @max-3xl:text-muted" {...tip(commit.author)}>
          {commit.author}
        </span>
        <time
          role="cell"
          dateTime={commit.at}
          {...tip(fullTime(commit.at))}
          className="py-0.5 text-muted tabular-nums @max-3xl:text-xs"
        >
          {when(commit.at)}
        </time>
      </div>
      {open && (
        <div role="row" className="border-b">
          <div role="cell" className="px-4 py-3 pl-9 @max-3xl:pl-4">
            <CommitDetail place={place} commit={commit} />
          </div>
        </div>
      )}
    </>
  )
}
