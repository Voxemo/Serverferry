'use client'

import { useEffect, useState, type ReactNode } from 'react'
import { cx } from '@/lib/cx'
import { duration } from '@/lib/format'
import type { ErrorInfo } from '@/lib/types'
import { Button } from './button'
import { Mark } from './status'

/** Seconds left until `retry_after` has passed. */
export function useCountdown(error: ErrorInfo | null | undefined): number {
  const [state, setState] = useState({ error, left: error?.retry_after ?? 0 })
  if (state.error !== error) setState({ error, left: error?.retry_after ?? 0 })
  useEffect(() => {
    if (!error?.retry_after) return
    const end = Date.now() + error.retry_after * 1000
    const timer = setInterval(() => {
      const left = Math.max(0, Math.ceil((end - Date.now()) / 1000))
      setState({ error, left })
      if (!left) clearInterval(timer)
    }, 500)
    return () => clearInterval(timer)
  }, [error])
  return state.left
}

export function ErrorNote({
  error,
  onRetry,
  retryLabel = 'Try again',
  children,
  className,
}: {
  error: ErrorInfo
  onRetry?: () => void
  retryLabel?: string
  children?: ReactNode
  className?: string
}) {
  const left = useCountdown(error)
  return (
    <div role="alert" className={cx('rounded bg-red-wash px-3 py-2.5', className)}>
      <div className="flex gap-2.5">
        <Mark tone="bad" className="mt-[5px]" />
        <div className="min-w-0 flex-1 break-words">
          <p className="font-medium">{error.message}</p>
          {error.hint && <p className="text-ink-2">{error.hint}</p>}
          {left > 0 && (
            <p className="text-ink-2">
              You can try again in <span className="font-mono tabular-nums">{duration(left * 1000)}</span>.
            </p>
          )}
          {error.detail && (
            <details className="mt-1">
              <summary className="w-fit text-ink-2 underline underline-offset-2">Show server output</summary>
              <pre className="mt-1.5 max-h-48 overflow-auto font-mono text-xs break-words whitespace-pre-wrap text-ink-2">
                {error.detail}
              </pre>
            </details>
          )}
          {(onRetry || children) && (
            <div className="mt-2 flex flex-wrap gap-2">
              {onRetry && (
                <Button size="sm" onClick={onRetry} disabled={left > 0}>
                  {retryLabel}
                </Button>
              )}
              {children}
            </div>
          )}
        </div>
      </div>
    </div>
  )
}

/** A plain notice. Amber only when the user should do something about it. */
export function Notice({
  tone = 'idle',
  children,
  action,
  className,
}: {
  tone?: 'idle' | 'action'
  children: ReactNode
  action?: ReactNode
  className?: string
}) {
  return (
    <div
      className={cx(
        'flex flex-wrap items-center gap-x-4 gap-y-2 rounded px-3 py-2',
        tone === 'action' ? 'bg-amber-wash' : 'bg-sunken',
        className,
      )}
    >
      <div className="flex min-w-0 flex-1 basis-64 gap-2.5">
        <Mark tone={tone} className="mt-[5px]" />
        <div className="min-w-0 flex-1 text-ink-2">{children}</div>
      </div>
      {action}
    </div>
  )
}
