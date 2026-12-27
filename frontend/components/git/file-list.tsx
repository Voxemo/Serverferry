'use client'

import { useState } from 'react'
import { api } from '@/lib/api'
import { cx } from '@/lib/cx'
import { capital, plural } from '@/lib/format'
import { CHANGE } from '@/lib/git'
import { keys, useResource } from '@/lib/resource'
import type { GitChange } from '@/lib/types'
import { Button } from '../ui/button'
import { DiffView } from '../ui/diff-view'
import { Checkbox } from '../ui/field'
import { ChevronIcon } from '../ui/icons'
import { Mark, Status } from '../ui/status'
import { GitError, Reading, type Place } from './parts'

/** Between which commits the files differ. Neither: the changes that are not in a commit. */
export interface Range {
  sha?: string
  from?: string
}

const STEP = 100

/** Files in one line each. A press opens what changed in it. */
export function FileList({
  place,
  label,
  files,
  range,
  plain,
  select,
  truncated,
  className,
}: {
  place: Place
  label: string
  files: (Pick<GitChange, 'path'> & Partial<GitChange>)[]
  range?: Range
  /** Only the names, where there is no single diff to show. */
  plain?: boolean
  /** With a box in front of each file. */
  select?: { ticked: string[]; onTick: (path: string, on: boolean) => void }
  truncated?: boolean
  className?: string
}) {
  const [open, setOpen] = useState<string[]>([])
  const [shown, setShown] = useState(STEP)
  const left = files.length - shown

  return (
    <div className={cx('@container', className)}>
      <ul aria-label={label} className="border-t">
        {files.slice(0, shown).map((file) => {
          const expanded = open.includes(file.path)
          // Git names a new folder, not the files in it.
          const fixed = plain || file.path.endsWith('/')
          const row = (
            <>
              <ChevronIcon
                className={cx(
                  'mt-1 shrink-0 text-muted transition-transform duration-100',
                  !expanded && '-rotate-90',
                  fixed && 'invisible',
                )}
              />
              <span className="min-w-0 font-mono text-xs leading-5 wrap-anywhere">
                {file.path}
                {file.old_path && (
                  <span className="block font-sans text-muted">
                    was <span className="font-mono">{file.old_path}</span>
                  </span>
                )}
                {file.secret && (
                  <span className="flex gap-1.5 font-sans text-amber">
                    <Mark tone="action" className="mt-[5px]" />
                    <span className="min-w-0">{capital(file.secret)}</span>
                  </span>
                )}
              </span>
              <span className="flex justify-end gap-x-3 text-xs leading-5 @max-md:col-start-2 @max-md:justify-start">
                <Counts file={file} />
                {file.state === 'conflict' ? (
                  <Status tone="bad">{CHANGE.conflict}</Status>
                ) : (
                  file.state && <span className="min-w-16 text-muted">{CHANGE[file.state]}</span>
                )}
              </span>
            </>
          )
          const rowClass =
            'grid w-full min-w-0 flex-1 grid-cols-[12px_minmax(0,1fr)_auto] gap-x-2 px-1 py-1.5 text-left @max-md:grid-cols-[12px_minmax(0,1fr)]'
          return (
            <li key={file.path} className="border-b">
              <div className="flex items-start">
                {select && (
                  <Checkbox
                    aria-label={`Commit ${file.path}`}
                    checked={select.ticked.includes(file.path)}
                    onChange={(event) => select.onTick(file.path, event.target.checked)}
                    className="mt-[9px] mr-1 ml-1"
                  />
                )}
                {fixed ? (
                  <div className={rowClass}>{row}</div>
                ) : (
                  <button
                    type="button"
                    aria-expanded={expanded}
                    onClick={() => setOpen(expanded ? open.filter((path) => path !== file.path) : [...open, file.path])}
                    className={cx(rowClass, '-outline-offset-2 hover:bg-hover')}
                  >
                    {row}
                  </button>
                )}
              </div>
              {expanded && <FileDiff place={place} file={file.path} range={range} />}
            </li>
          )
        })}
      </ul>
      {left > 0 && (
        <Button size="sm" className="mt-2" onClick={() => setShown(shown + STEP)}>
          Show more ({plural(left, 'file')} left)
        </Button>
      )}
      {left <= 0 && truncated && (
        <p className="pt-2 text-xs text-muted">There are more files than the app shows here.</p>
      )}
    </div>
  )
}

function Counts({ file }: { file: Partial<GitChange> }) {
  if (!file.added && !file.removed) return null
  return (
    <span className="flex gap-x-2 font-mono tabular-nums">
      {Boolean(file.added) && (
        <span className="text-green">
          <span aria-hidden>+{file.added}</span>
          <span className="sr-only">{plural(file.added!, 'line')} added</span>
        </span>
      )}
      {Boolean(file.removed) && (
        <span className="text-red">
          <span aria-hidden>−{file.removed}</span>
          <span className="sr-only">{plural(file.removed!, 'line')} removed</span>
        </span>
      )}
    </span>
  )
}

function FileDiff({ place, file, range = {} }: { place: Place; file: string; range?: Range }) {
  const cid = place.connection.id
  const diff = useResource(`${keys.gitRepo(cid, place.path)}diff/${range.from ?? ''}/${range.sha ?? ''}/${file}`, () =>
    api.gitDiff(cid, place.path, file, range),
  )
  const { data, error } = diff
  return (
    <div className="grid grid-cols-[minmax(0,1fr)] gap-2 px-1 pb-3">
      {error && <GitError error={error} place={place} onRetry={() => void diff.reload()} />}
      {!data && !error && <Reading className="py-1">Reading what changed</Reading>}
      {data &&
        (data.binary ? (
          <p className="text-ink-2">This is not a text file, so its changes cannot be shown line by line.</p>
        ) : (
          <DiffView
            unified={data.text}
            label={`Changes in ${file}`}
            // Only the box with the lines is limited, so that the count above it keeps its place.
            className="[&>[role=region]]:max-h-96"
          />
        ))}
      {data?.truncated && (
        <p className="text-xs text-muted">The change is larger than 1 MB. Only the first part is shown.</p>
      )}
    </div>
  )
}
