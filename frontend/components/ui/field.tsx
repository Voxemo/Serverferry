'use client'

import { useId, useState, type InputHTMLAttributes, type ReactNode, type Ref, type SelectHTMLAttributes } from 'react'
import { cx } from '@/lib/cx'
import { ChevronIcon } from './icons'

export const inputClass =
  'h-8 w-full min-w-0 rounded border border-control bg-surface px-2.5 text-[13px] text-ink transition-colors duration-100 hover:border-ink-2 focus:border-link focus-visible:outline-offset-0 aria-invalid:border-red'

/** A labelled field. A password can be shown while typing. */
export function Field({
  label,
  note,
  error,
  mono,
  className,
  ref,
  type,
  ...input
}: Omit<InputHTMLAttributes<HTMLInputElement>, 'title'> & {
  label: string
  note?: ReactNode
  error?: string | null
  mono?: boolean
  ref?: Ref<HTMLInputElement>
}) {
  const id = useId()
  const [shown, setShown] = useState(false)
  const secret = type === 'password'
  const described = error || note ? `${id}-note` : undefined
  return (
    <div className={className}>
      <label htmlFor={id} className="mb-1 block font-medium">
        {label}
      </label>
      <span className="relative block">
        <input
          {...input}
          ref={ref}
          id={id}
          type={secret && shown ? 'text' : type}
          // A shown password must not go to a spell checker, which some browsers run online.
          {...(secret && { spellCheck: false, autoCapitalize: 'none', autoCorrect: 'off' })}
          aria-invalid={error ? true : undefined}
          aria-describedby={described}
          className={cx(inputClass, 'h-9', mono && 'font-mono', secret && 'pr-14!')}
        />
        {secret && (
          <button
            type="button"
            aria-pressed={shown}
            aria-label={`${shown ? 'Hide' : 'Show'} ${label}`}
            aria-controls={id}
            // Keep the focus, and the place of the cursor, in the field.
            onPointerDown={(event) => event.preventDefault()}
            onClick={() => setShown(!shown)}
            className="absolute inset-y-1 right-1 rounded px-2 text-xs font-medium text-ink-2 hover:bg-hover hover:text-ink"
          >
            {shown ? 'Hide' : 'Show'}
          </button>
        )}
      </span>
      {described && (
        <p id={described} className={cx('mt-1 text-xs', error ? 'text-red' : 'text-muted')}>
          {error || note}
        </p>
      )}
    </div>
  )
}

/** A native list, so it works as each device expects. */
export function Select({
  tall,
  className,
  children,
  ...select
}: Omit<SelectHTMLAttributes<HTMLSelectElement>, 'title'> & { /** As high as the fields of a form. */ tall?: boolean }) {
  return (
    <span className={cx('relative inline-flex', className)}>
      <select
        {...select}
        className={cx(
          'w-full appearance-none rounded border bg-surface pr-7 pl-2.5 text-[13px] text-ink transition-colors duration-100 focus:border-link aria-invalid:border-red',
          tall ? 'h-9 border-control hover:border-ink-2' : 'h-7 border-line-strong hover:border-control',
        )}
      >
        {children}
      </select>
      <ChevronIcon className="pointer-events-none absolute top-1/2 right-2 -translate-y-1/2 text-muted" />
    </span>
  )
}

export function Checkbox({
  indeterminate,
  className,
  ...input
}: Omit<InputHTMLAttributes<HTMLInputElement>, 'title'> & { indeterminate?: boolean }) {
  return (
    <input
      {...input}
      type="checkbox"
      ref={(node) => {
        if (node) node.indeterminate = Boolean(indeterminate)
      }}
      className={cx('size-3.5 shrink-0 accent-accent', className)}
    />
  )
}
