import type { ReactNode } from 'react'
import { cx } from '@/lib/cx'

export type Tone = 'ok' | 'action' | 'bad' | 'idle'

const colors: Record<Tone, string> = {
  ok: 'text-green',
  action: 'text-amber',
  bad: 'text-red',
  idle: 'text-muted',
}

/** One shape per state, so it also reads without colour: disc, diamond, cross, ring. */
export function Mark({ tone, className }: { tone: Tone; className?: string }) {
  return (
    <svg viewBox="0 0 10 10" className={cx('size-2.5 shrink-0', colors[tone], className)} aria-hidden>
      {tone === 'ok' && <circle cx="5" cy="5" r="3.5" fill="currentColor" />}
      {tone === 'action' && <path d="M5 .4 9.6 5 5 9.6.4 5Z" fill="currentColor" />}
      {tone === 'bad' && <path d="m1.4 1.4 7.2 7.2m0-7.2L1.4 8.6" stroke="currentColor" strokeWidth="2.2" />}
      {tone === 'idle' && <circle cx="5" cy="5" r="3.25" fill="none" stroke="currentColor" strokeWidth="1.5" />}
    </svg>
  )
}

export function Status({ tone, children, className }: { tone: Tone; children: ReactNode; className?: string }) {
  return (
    <span className={cx('inline-flex min-w-0 items-center gap-2', className)}>
      <Mark tone={tone} />
      <span className={cx('truncate', tone === 'ok' || tone === 'idle' ? 'text-muted' : colors[tone])}>{children}</span>
    </span>
  )
}

/** Something is running. Three quarters of a ring, so it differs from "idle" even when it does not turn. */
export function Working({ className }: { className?: string }) {
  return (
    <svg viewBox="0 0 12 12" className={cx('turn size-3 shrink-0', className)} aria-hidden>
      <path d="M6 1.25A4.75 4.75 0 1 1 1.25 6" fill="none" stroke="currentColor" strokeWidth="1.75" />
    </svg>
  )
}
