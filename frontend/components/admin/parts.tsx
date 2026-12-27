'use client'

import { useEffect, useId, useState, type ReactNode, type SelectHTMLAttributes, type TextareaHTMLAttributes } from 'react'
import { cx } from '@/lib/cx'
import { fullTime, when } from '@/lib/format'
import type { Resource } from '@/lib/resource'
import { tip } from '@/lib/tip'
import { useAction } from '@/hooks/use-action'
import { Button } from '../ui/button'
import { Dialog } from '../ui/dialog'
import { ErrorNote } from '../ui/error-note'
import { inputClass } from '../ui/field'
import { ChevronIcon } from '../ui/icons'
import { Mark, Working, type Tone } from '../ui/status'

export type Loaded<T> = Resource<T> & { reload: () => Promise<void> }

// --- data ---

/** Keeps the last answer on screen while the next page or filter loads. */
export function useKept<T>(data: T | undefined): T | undefined {
  const [kept, setKept] = useState(data)
  if (data !== undefined && data !== kept) setKept(data)
  return data ?? kept
}

/** Reads again every `ms` while the page is visible. */
export function usePoll(reload: () => Promise<void>, ms: number) {
  useEffect(() => {
    const timer = setInterval(() => void (document.visibilityState === 'visible' && reload()), ms)
    return () => clearInterval(timer)
  }, [reload, ms])
}

/** The first load of a section, or why it failed. */
export function Waiting({ resource, children }: { resource: Loaded<unknown>; children: string }) {
  if (resource.error && !resource.loading) {
    return <ErrorNote error={resource.error} onRetry={() => void resource.reload()} className="m-4" />
  }
  return (
    <p className="flex items-center gap-2 p-4 text-muted" role="status">
      <Working /> {children}
    </p>
  )
}

/** The part of a section that scrolls. */
export function Scroll({ children }: { children: ReactNode }) {
  return (
    <main id="admin-main" className="@container min-h-0 flex-1 overflow-y-auto pb-8">
      {children}
    </main>
  )
}

// --- tables ---

/** Rows are grids, so a narrow screen can stack the same cells instead of scrolling sideways. */
export function Table({
  label,
  cols,
  heads,
  children,
  dim,
}: {
  label: string
  cols: string
  heads: { text: string; className?: string }[]
  children: ReactNode
  /** The rows are being replaced. */
  dim?: boolean
}) {
  return (
    <div role="table" aria-label={label} aria-busy={dim || undefined} className="border-t border-ink">
      <div role="rowgroup">
        <div
          role="row"
          className={cx('grid h-8 items-center gap-x-4 border-b px-4 text-xs text-muted @max-3xl:sr-only', cols)}
        >
          {heads.map((head) => (
            <span key={head.text} role="columnheader" className={head.className}>
              {head.text}
            </span>
          ))}
        </div>
      </div>
      <div role="rowgroup" className={cx('transition-opacity duration-100', dim && 'opacity-60')}>
        {children}
      </div>
    </div>
  )
}

export const rowClass =
  'grid min-h-9 items-center gap-x-4 border-b px-4 hover:bg-hover @max-3xl:gap-y-0.5 @max-3xl:py-2'

export function Time({ at, className }: { at: string; className?: string }) {
  return (
    <time role="cell" dateTime={at} {...tip(fullTime(at))} className={cx('truncate text-muted tabular-nums', className)}>
      {when(at)}
    </time>
  )
}

interface NameCell {
  className?: string
  /** Makes the whole name a link. */
  href?: string
  title?: string
}

function NameCell({ className, href, title, children }: NameCell & { children: ReactNode }) {
  const inner = 'flex min-w-0 items-baseline gap-2'
  if (!href) {
    return (
      <span role="cell" className={cx(inner, className)}>
        {children}
      </span>
    )
  }
  return (
    <span role="cell" className={cx('min-w-0', className)}>
      <a href={href} {...tip(title)} className={cx(inner, 'rounded underline-offset-2 hover:underline')}>
        {children}
      </a>
    </span>
  )
}

/** The typed name first, then the SSH user, which is the fact. */
export function Person({ nickname, user, ...cell }: NameCell & { nickname: string | null; user: string | null }) {
  return (
    <NameCell {...cell}>
      <span className={cx('truncate', nickname ? 'font-medium' : 'text-muted')}>{nickname ?? 'No name'}</span>
      {user && (
        <span className="min-w-0 shrink-[2] truncate font-mono text-xs text-muted" {...tip(`SSH user ${user}`)}>
          {user}
        </span>
      )}
    </NameCell>
  )
}

export function Server({ label, host, ...cell }: NameCell & { label: string | null; host: string }) {
  return (
    <NameCell {...cell}>
      {label && <span className="shrink-0">{label}</span>}
      <span className={cx('min-w-0 truncate font-mono text-xs leading-5', label ? 'text-muted' : 'text-ink')} {...tip(host)}>
        {host}
      </span>
    </NameCell>
  )
}

/** Text that may carry a mark. The space for the mark is always kept, so the texts line up. */
export function Marked({
  tone,
  children,
  className,
  title,
  wrap,
}: {
  tone?: Tone
  children: ReactNode
  className?: string
  title?: string
  /** Where the end of the text matters more than one height for all rows. */
  wrap?: boolean
}) {
  return (
    <span
      className={cx(
        'grid min-w-0 grid-cols-[10px_minmax(0,1fr)] items-center gap-2',
        !tone && '@max-3xl:block',
        className,
      )}
      {...tip(title)}
    >
      {tone ? <Mark tone={tone} /> : <span className="@max-3xl:hidden" />}
      <span
        className={cx(!wrap && 'truncate', tone === 'bad' ? 'text-red' : tone === 'action' ? 'text-amber' : 'text-ink-2')}
      >
        {children}
      </span>
    </span>
  )
}

export function Detail({ name, children, mono }: { name: string; children: ReactNode; mono?: boolean }) {
  return (
    <div className="min-w-0">
      <dt className="text-xs text-muted">{name}</dt>
      <dd className={cx('break-words', mono && 'font-mono text-xs leading-5')}>{children}</dd>
    </div>
  )
}

export const PAGE_SIZE = 50

export function Pager({
  offset,
  total,
  onChange,
}: {
  offset: number
  total: number
  onChange: (offset: number) => void
}) {
  if (total <= PAGE_SIZE && !offset) return null
  const go = (next: number) => {
    onChange(next)
    document.getElementById('admin-main')?.scrollTo({ top: 0 })
  }
  return (
    <nav aria-label="Pages" className="flex items-center gap-2 px-4 py-3">
      <Button size="sm" disabled={!offset} onClick={() => go(Math.max(0, offset - PAGE_SIZE))}>
        Newer
      </Button>
      <Button size="sm" disabled={offset + PAGE_SIZE >= total} onClick={() => go(offset + PAGE_SIZE)}>
        Older
      </Button>
      <span className="ml-1 text-muted tabular-nums">
        {Math.min(offset + 1, total).toLocaleString()} to {Math.min(offset + PAGE_SIZE, total).toLocaleString()} of{' '}
        {total.toLocaleString()}
      </span>
    </nav>
  )
}

// --- controls ---

export function Select({
  label,
  className,
  children,
  ...rest
}: SelectHTMLAttributes<HTMLSelectElement> & { label: string }) {
  return (
    <span className={cx('relative inline-flex min-w-0 items-center', className)}>
      <select
        {...rest}
        aria-label={label}
        className={cx(inputClass, 'h-7! appearance-none truncate pr-7!', Boolean(rest.value) && 'border-ink-2 font-medium')}
      >
        {children}
      </select>
      <ChevronIcon className="pointer-events-none absolute right-2 text-muted" />
    </span>
  )
}

/** A labelled select for forms, shaped like Field. */
export function SelectField({
  label,
  note,
  error,
  children,
  className,
  ...rest
}: SelectHTMLAttributes<HTMLSelectElement> & { label: string; note?: ReactNode; error?: string | null }) {
  const id = useId()
  return (
    <div className={className}>
      <label htmlFor={id} className="mb-1 block font-medium">
        {label}
      </label>
      <span className="relative flex items-center">
        <select
          {...rest}
          id={id}
          aria-invalid={error ? true : undefined}
          aria-describedby={note || error ? `${id}-note` : undefined}
          className={cx(inputClass, 'h-9! appearance-none truncate pr-8!')}
        >
          {children}
        </select>
        <ChevronIcon className="pointer-events-none absolute right-2.5 text-muted" />
      </span>
      {(note || error) && (
        <p id={`${id}-note`} className={cx('mt-1 text-xs', error ? 'text-red' : 'text-muted')}>
          {error || note}
        </p>
      )}
    </div>
  )
}

export function TextArea({
  label,
  note,
  className,
  ...rest
}: TextareaHTMLAttributes<HTMLTextAreaElement> & { label: string; note?: string }) {
  const id = useId()
  return (
    <div className={className}>
      <label htmlFor={id} className="mb-1 block font-medium">
        {label}
      </label>
      <textarea
        {...rest}
        id={id}
        aria-describedby={note ? `${id}-note` : undefined}
        className={cx(inputClass, 'h-auto! resize-y py-1.5 leading-5 max-sm:text-[16px]')}
      />
      {note && (
        <p id={`${id}-note`} className="mt-1 text-xs text-muted">
          {note}
        </p>
      )}
    </div>
  )
}

/** Text that is sent once typing pauses. */
export function FilterText({
  label,
  value,
  onChange,
  placeholder,
  className,
}: {
  label: string
  value: string
  onChange: (value: string) => void
  placeholder: string
  className?: string
}) {
  const [text, setText] = useState(value)
  const [seen, setSeen] = useState(value)
  // Changed from outside, for example by clearing the filters.
  if (value !== seen) {
    setSeen(value)
    setText(value)
  }
  useEffect(() => {
    if (text.trim() === seen) return
    const timer = setTimeout(() => {
      setSeen(text.trim())
      onChange(text.trim())
    }, 300)
    return () => clearTimeout(timer)
  }, [text, seen, onChange])
  return (
    <input
      type="search"
      aria-label={label}
      placeholder={placeholder}
      value={text}
      autoComplete="off"
      autoCapitalize="none"
      spellCheck={false}
      onChange={(event) => setText(event.target.value)}
      className={cx(inputClass, 'h-7!', value && 'border-ink-2 font-medium', className)}
    />
  )
}

export function TextButton({ onClick, children }: { onClick: () => void; children: ReactNode }) {
  return (
    <button type="button" className="font-medium text-link underline underline-offset-2" onClick={onClick}>
      {children}
    </button>
  )
}

export function Confirm({
  title,
  children,
  action,
  danger,
  onConfirm,
  onClose,
}: {
  title: string
  children: ReactNode
  /** What the button does, in words. */
  action: string
  danger?: boolean
  onConfirm: () => Promise<unknown>
  onClose: () => void
}) {
  const work = useAction()
  return (
    <Dialog
      title={title}
      onClose={onClose}
      footer={
        <>
          <Button onClick={onClose} autoFocus={danger}>
            Cancel
          </Button>
          <Button
            variant={danger ? 'danger' : 'primary'}
            autoFocus={!danger}
            busy={Boolean(work.busy)}
            onClick={async () => {
              const done = await work.run('confirm', async () => {
                await onConfirm()
                return true
              })
              if (done) onClose()
            }}
          >
            {action}
          </Button>
        </>
      }
    >
      <div className="grid gap-3 text-ink-2">
        {children}
        {work.error && <ErrorNote error={work.error} />}
      </div>
    </Dialog>
  )
}
