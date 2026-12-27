import type { ButtonHTMLAttributes } from 'react'
import { cx } from '@/lib/cx'
import { tip } from '@/lib/tip'
import { Working } from './status'

type Variant = 'primary' | 'default' | 'quiet' | 'danger'

const base =
  'inline-flex shrink-0 items-center justify-center gap-1.5 rounded font-medium whitespace-nowrap transition-colors duration-100 select-none'

const variants: Record<Variant, string> = {
  primary: 'border border-accent-edge bg-accent text-on-accent hover:bg-accent-hover',
  default: 'border border-line-strong bg-surface text-ink hover:border-control hover:bg-hover',
  quiet: 'text-ink-2 hover:bg-hover hover:text-ink',
  danger: 'bg-red text-on-red hover:opacity-90',
}

const off = 'cursor-not-allowed text-muted'

export interface ButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: Variant
  size?: 'sm' | 'md'
  /** Shows progress and ignores clicks. */
  busy?: boolean
  /** Why it cannot be used now. Stays focusable, so the reason can be read. */
  blocked?: string | null | false
}

export function Button({
  variant = 'default',
  size = 'md',
  busy,
  blocked,
  className,
  children,
  onClick,
  type = 'button',
  disabled,
  title,
  ...rest
}: ButtonProps) {
  const inactive = Boolean(busy || blocked || disabled)
  return (
    <button
      {...rest}
      type={type}
      disabled={disabled}
      aria-disabled={inactive || undefined}
      aria-busy={busy || undefined}
      // The reason is also in the button's text, for screen readers.
      {...(blocked ? { 'data-tip': blocked } : tip(title))}
      onClick={(event) => {
        if (inactive) event.preventDefault()
        else onClick?.(event)
      }}
      className={cx(
        base,
        size === 'sm' ? 'h-7 px-2.5 text-[13px]' : 'h-8 px-3 text-[13px]',
        inactive && !busy ? cx(off, variant !== 'quiet' && 'border border-transparent bg-sunken') : variants[variant],
        busy && 'cursor-progress',
        className,
      )}
    >
      {busy && <Working />}
      {children}
      {blocked && <span className="sr-only">, unavailable: {blocked}</span>}
    </button>
  )
}

export function IconButton({ label, className, ...rest }: Omit<ButtonHTMLAttributes<HTMLButtonElement>, 'title'> & { label: string }) {
  return (
    <button
      type="button"
      {...rest}
      aria-label={label}
      data-tip={label}
      className={cx(
        'inline-flex size-8 shrink-0 items-center justify-center rounded text-muted transition-colors duration-100 hover:bg-hover hover:text-ink',
        className,
      )}
    />
  )
}
