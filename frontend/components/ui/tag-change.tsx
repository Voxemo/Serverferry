import { cx } from '@/lib/cx'
import { tip } from '@/lib/tip'

const sizes = {
  sm: 'text-[13px]',
  md: 'text-[14px]',
  lg: 'text-[20px] leading-7',
}

/**
 * The one way a tag, or a change of tag, is written anywhere in the app:
 * the old value muted, an arrow, the new value strong. Where space is short the old value gives way first.
 */
export function TagChange({
  from,
  to,
  size = 'md',
  wrap,
  className,
}: {
  from?: string | null
  to: string | null
  size?: keyof typeof sizes
  wrap?: boolean
  className?: string
}) {
  const changed = from !== undefined && from !== to
  return (
    <span
      className={cx(
        'inline-flex max-w-full min-w-0 items-baseline gap-[0.5em] font-mono',
        wrap && 'flex-wrap',
        sizes[size],
        className,
      )}
    >
      {changed && (
        <>
          <span
            className={cx('text-muted', wrap ? 'break-all' : 'min-w-[4ch] shrink truncate')}
            {...tip(from)}
          >
            <span className="sr-only">from </span>
            {from ?? 'none'}
          </span>
          <Arrow />
          <span className="sr-only">to</span>
        </>
      )}
      <span
        className={cx(
          'font-semibold',
          wrap ? 'break-all' : changed ? 'max-w-[calc(100%-7ch)] shrink-0 truncate' : 'min-w-0 truncate',
        )}
        {...tip(to)}
      >
        {to ?? 'no tag'}
      </span>
    </span>
  )
}

function Arrow() {
  return (
    <svg viewBox="0 0 18 10" className="h-[0.62em] w-[1.12em] shrink-0 self-center text-muted" aria-hidden>
      <path d="M0 5h16M11.5.75 16 5l-4.5 4.25" fill="none" stroke="currentColor" strokeWidth="1.6" />
    </svg>
  )
}
