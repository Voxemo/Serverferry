import { cx } from '@/lib/cx'

/** A choice between a few views. Radio buttons underneath, so arrow keys work. */
export function Segmented<T extends string>({
  label,
  name,
  value,
  options,
  onChange,
  className,
}: {
  label: string
  name: string
  value: T
  options: readonly { id: T; label: string }[]
  onChange: (value: T) => void
  className?: string
}) {
  return (
    <fieldset className={cx('flex h-7 shrink-0 items-stretch rounded bg-sunken p-0.5', className)}>
      <legend className="sr-only">{label}</legend>
      {options.map((item) => (
        <label
          key={item.id}
          className={cx(
            'flex items-center rounded-sm px-2 text-xs whitespace-nowrap transition-colors duration-100 has-focus-visible:outline-2 has-focus-visible:outline-link',
            value === item.id
              ? 'bg-surface font-medium text-ink shadow-[0_0_0_1px_var(--line-strong)] dark:bg-raised'
              : 'text-muted hover:text-ink',
          )}
        >
          <input
            type="radio"
            name={name}
            className="sr-only"
            checked={value === item.id}
            onChange={() => onChange(item.id)}
          />
          {item.label}
        </label>
      ))}
    </fieldset>
  )
}
