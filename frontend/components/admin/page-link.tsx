import type { ReactNode } from 'react'

/** Another page of this app. A full load on purpose: every page keeps its own place in the URL hash. */
export function PageLink({ to, className, children }: { to: string; className?: string; children: ReactNode }) {
  return (
    <a href={to} className={className ?? 'font-medium text-link underline underline-offset-2'}>
      {children}
    </a>
  )
}
