import type { ReactNode } from 'react'

export type HelpSection =
  | 'codes'
  | 'keys'
  | 'crane'
  | 'registry-login'
  | 'deploy'
  | 'rollback'
  | 'statuses'
  | 'terminal'
  | 'disconnect'
  | 'troubleshooting'
  | 'stop-services'
  | 'container-shell'
  | 'psql'
  | 'logs'
  | 'location'
  | 'project-name'
  | 'mapping'
  | 'save-vs-deploy'
  | 'deploy-all'
  | 'systemctl'
  | 'files'
  | 'git'

/** A link to one section of the help page, in a new tab so that nothing here is lost. */
export function HelpLink({ to, children }: { to: HelpSection; children: ReactNode }) {
  return (
    <a
      href={`/help#${to}`}
      target="_blank"
      rel="noopener"
      className="text-xs text-link underline decoration-transparent underline-offset-2 hover:decoration-current"
    >
      {children}
      <span className="sr-only">, opens the help in a new tab</span>
    </a>
  )
}
