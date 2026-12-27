import { cx } from '@/lib/cx'

/** Help and Admin open in their own tab, so terminals, logs and picked tags stay as they are. */
export function ShellLinks({ className }: { className?: string }) {
  return (
    <nav aria-label="Help and administration" className={cx('flex gap-4', className)}>
      {[
        { path: '/help', label: 'Help' },
        { path: '/admin', label: 'Admin' },
      ].map((item) => (
        <a
          key={item.path}
          href={item.path}
          target="_blank"
          rel="noopener"
          className="text-muted hover:text-ink hover:underline hover:underline-offset-2"
        >
          {item.label}
          <span className="sr-only">, opens in a new tab</span>
        </a>
      ))}
    </nav>
  )
}
