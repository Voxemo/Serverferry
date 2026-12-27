'use client'

import { useMemo, useState } from 'react'
import { cx } from '@/lib/cx'
import { compare, parseUnified, type Diff, type DiffRow } from '@/lib/diff'
import { plural } from '@/lib/format'
import { Button } from './button'

const STEP = 500

/** Two versions of a text, or a diff that git made, line by line. Scrolls in its own box. */
export function DiffView({
  label,
  className,
  ...source
}: ({ before: string; after: string } | { unified: string }) & { label: string; className?: string }) {
  const { before, after, unified } = { before: '', after: '', unified: undefined, ...source }
  const diff = useMemo(
    () => (unified === undefined ? compare(before, after) : parseUnified(unified)),
    [before, after, unified],
  )
  const [shown, setShown] = useState(STEP)

  if (!diff) return <p className="text-ink-2">The two versions are too different to show line by line.</p>
  if (!diff.rows.length) return <p className="text-ink-2">Nothing in the text changes.</p>
  const width = `${Math.max(...diff.rows.map((row) => Math.max(row.before ?? 0, row.after ?? 0))).toString().length}ch`
  const left = diff.rows.length - shown

  return (
    <div className={cx('grid grid-cols-[minmax(0,1fr)] gap-2', className)}>
      <DiffCount diff={diff} />
      <div
        role="region"
        aria-label={label}
        tabIndex={0}
        className="max-h-[inherit] overflow-auto rounded border bg-surface font-mono text-xs leading-5"
      >
        <div className="w-fit min-w-full">
          {diff.rows.slice(0, shown).map((row, index) => (
            <Row key={index} row={row} width={width} />
          ))}
        </div>
      </div>
      {left > 0 && (
        <Button className="justify-self-start" onClick={() => setShown(shown + STEP * 4)}>
          Show more ({plural(left, 'line')} left)
        </Button>
      )}
    </div>
  )
}

export function DiffCount({ diff }: { diff: Pick<Diff, 'added' | 'removed'> }) {
  return (
    <p className="text-xs text-muted">
      <span className="font-medium text-green">+ {plural(diff.added, 'line')} added</span>
      <span className="px-1.5">·</span>
      <span className="font-medium text-red">− {plural(diff.removed, 'line')} removed</span>
    </p>
  )
}

function Row({ row, width }: { row: DiffRow; width: string }) {
  if (row.kind === 'gap') {
    return (
      <div className="flex border-y bg-sunken px-2 text-muted first:border-t-0">
        <span aria-hidden>···</span>
        <span className="sr-only">Lines without changes left out</span>
        {row.text && <span className="pl-3 whitespace-pre">{row.text}</span>}
      </div>
    )
  }
  if (row.kind === 'note') return <div className="px-2 text-muted italic">{row.text}</div>
  const added = row.kind === 'added'
  const removed = row.kind === 'removed'
  return (
    <div className={cx('flex whitespace-pre', added && 'bg-green-wash', removed && 'bg-red-wash')}>
      {[row.before, row.after].map((number, index) => (
        <span
          key={index}
          aria-hidden
          style={{ minWidth: width }}
          className="box-content shrink-0 px-1.5 text-right text-muted select-none"
        >
          {number}
        </span>
      ))}
      <span className={cx('w-4 shrink-0 select-none', added ? 'text-green' : 'text-red')}>
        <span aria-hidden>{added ? '+' : removed ? '−' : ''}</span>
        {(added || removed) && <span className="sr-only">{added ? 'added' : 'removed'} </span>}
      </span>
      <span className="pr-3">{row.text || ' '}</span>
    </div>
  )
}
