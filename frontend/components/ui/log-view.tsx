'use client'

import { memo, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { PLAIN, parseLine, type Span } from '@/lib/ansi'
import { cx } from '@/lib/cx'
import { Button } from './button'

const MAX_LINES = 12_000
/** Lines are grouped, so the browser can skip what is out of view. */
const GROUP = 200

interface Line {
  number: number
  raw: string
  spans: Span[]
  plain: string
}

/** Follows new output until the reader scrolls up, then stays where they are. */
export function LogView({
  text,
  label,
  wrap = true,
  query = '',
  match = 0,
  onMatches,
  follows = true,
  start = 'end',
  empty,
  className,
}: {
  text: string
  label: string
  wrap?: boolean
  query?: string
  /** Which match to bring into view. */
  match?: number
  onMatches?: (count: number) => void
  /** More lines may come, so offer to go back to the newest. */
  follows?: boolean
  start?: 'end' | 'top'
  empty: ReactNode
  className?: string
}) {
  const box = useRef<HTMLDivElement>(null)
  const [follow, setFollow] = useState(start === 'end')
  const { lines, hidden } = useMemo(() => parse(text), [text])
  const needle = query.toLowerCase()
  const groups = useMemo(() => {
    const result: Line[][] = []
    for (let at = 0; at < lines.length; at += GROUP) result.push(lines.slice(at, at + GROUP))
    return result
  }, [lines])
  const matching = useMemo(
    () => (needle ? lines.filter((line) => line.plain.toLowerCase().includes(needle)).map((line) => line.number) : []),
    [lines, needle],
  )
  const current = matching.length
    ? matching[((match % matching.length) + matching.length) % matching.length]
    : undefined

  useLayoutEffect(() => {
    onMatches?.(matching.length)
  }, [matching.length, onMatches])

  useLayoutEffect(() => {
    if (follow && !needle && box.current) box.current.scrollTop = box.current.scrollHeight
  }, [lines, follow, needle, wrap])

  useLayoutEffect(() => {
    if (current === undefined) return
    box.current?.querySelector(`[data-line="${current}"]`)?.scrollIntoView({ block: 'center' })
  }, [current])

  return (
    <div className={cx('relative flex min-h-0 flex-col bg-sunken', className)}>
      <div
        ref={box}
        role="log"
        aria-label={label}
        aria-live="off"
        tabIndex={0}
        onScroll={(event) => {
          const { scrollHeight, scrollTop, clientHeight } = event.currentTarget
          setFollow(scrollHeight - scrollTop - clientHeight < 24)
        }}
        className="min-h-0 flex-1 overflow-auto py-2 font-mono text-xs leading-[18px] focus-visible:-outline-offset-2"
      >
        {hidden > 0 && <p className="px-4 text-muted">{hidden.toLocaleString()} earlier lines are not shown.</p>}
        {lines.length ? (
          groups.map((group) => (
            <LogLines
              key={group[0]!.number}
              lines={group}
              wrap={wrap}
              needle={needle}
              current={current !== undefined && group.some((line) => line.number === current) ? current : undefined}
            />
          ))
        ) : (
          <p className="px-4 font-sans text-[13px] text-muted">{empty}</p>
        )}
      </div>
      {follows && !follow && !needle && (
        <Button
          size="sm"
          className="absolute right-5 bottom-3 bg-raised! shadow-float"
          onClick={() => {
            setFollow(true)
            if (box.current) box.current.scrollTop = box.current.scrollHeight
          }}
        >
          Go to newest
        </Button>
      )}
    </div>
  )
}

function parse(text: string): { lines: Line[]; hidden: number } {
  if (!text) return { lines: [], hidden: 0 }
  const raw = text.split('\n')
  if (raw[raw.length - 1] === '') raw.pop()
  const hidden = Math.max(0, raw.length - MAX_LINES)
  let style = PLAIN
  const lines = raw.slice(hidden).map((item, index) => {
    const { spans, end } = parseLine(item, style)
    style = end
    return { number: hidden + index + 1, raw: item, spans, plain: spans.map((span) => span.text).join('') }
  })
  return { lines, hidden }
}

const LogLines = memo(
  function LogLines({
    lines,
    wrap,
    needle,
    current,
  }: {
    lines: Line[]
    wrap: boolean
    needle: string
    current: number | undefined
  }) {
    return (
      <div
        className={cx('[content-visibility:auto]', !wrap && 'w-max min-w-full')}
        style={{ containIntrinsicSize: `auto ${lines.length * 18}px` }}
      >
        {lines.map((line) => {
          const found = needle && line.plain.toLowerCase().includes(needle)
          return (
            <div
              key={line.number}
              data-line={line.number}
              className={cx(
                'min-h-[18px] px-4',
                wrap ? 'break-words whitespace-pre-wrap' : 'whitespace-pre',
                line.number === current && 'bg-accent-wash',
              )}
            >
              {line.spans.map((span, index) => (
                <span key={index} className={span.className || undefined}>
                  {found ? highlight(span.text, needle) : span.text}
                </span>
              ))}
            </div>
          )
        })}
      </div>
    )
  },
  (before, after) =>
    before.wrap === after.wrap &&
    before.needle === after.needle &&
    before.current === after.current &&
    before.lines.length === after.lines.length &&
    before.lines.every((line, index) => line.raw === after.lines[index]!.raw),
)

function highlight(text: string, needle: string): ReactNode[] {
  const parts: ReactNode[] = []
  const lower = text.toLowerCase()
  let last = 0
  for (let at = lower.indexOf(needle); at >= 0; at = lower.indexOf(needle, last)) {
    parts.push(text.slice(last, at))
    last = at + needle.length
    parts.push(
      <mark key={at} className="rounded-[2px] bg-link text-on-ink">
        {text.slice(at, last)}
      </mark>,
    )
  }
  parts.push(text.slice(last))
  return parts
}
