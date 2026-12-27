import type { Environment } from '@/lib/types'

/** Production is a solid plate: ink, not maroon, so it looks neither like a button nor like an error. */
export function EnvironmentMark({ environment, className = '' }: { environment: Environment; className?: string }) {
  if (environment === 'production') {
    return (
      <span className={`inline-flex items-center rounded-sm bg-ink px-2 font-semibold text-on-ink ${className}`}>
        Production
      </span>
    )
  }
  if (environment === 'staging') {
    return (
      <span className={`inline-flex items-center rounded-sm border border-line-strong px-2 text-ink-2 ${className}`}>
        Staging
      </span>
    )
  }
  return null
}
