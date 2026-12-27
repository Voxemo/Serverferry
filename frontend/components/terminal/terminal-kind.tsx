import type { ReactNode } from 'react'
import { serverName } from '@/lib/format'
import type { TerminalNote } from '@/lib/terminals'
import { tip } from '@/lib/tip'
import type { Connection, TerminalInfo } from '@/lib/types'
import { Mark } from '../ui/status'

const SHAPES: Record<TerminalInfo['kind'], ReactNode> = {
  // A prompt, a box and a cylinder: the server itself, a container on it, a database in one.
  server: <path d="m3 4 4 4-4 4m5.5 0H13" />,
  container: <path d="M2.75 5 8 2.25 13.25 5v6L8 13.75 2.75 11zm0 0L8 7.75 13.25 5M8 7.75v6" />,
  psql: (
    <path d="M13 4c0 1.1-2.2 2-5 2S3 5.1 3 4s2.2-2 5-2 5 .9 5 2zm0 0v8c0 1.1-2.2 2-5 2s-5-.9-5-2V4m10 4c0 1.1-2.2 2-5 2s-5-.9-5-2" />
  ),
}

export const KIND: Record<TerminalInfo['kind'], string> = {
  server: 'Server',
  container: 'Container',
  psql: 'Database',
}

export const KindIcon = ({ kind }: { kind: TerminalInfo['kind'] }) => (
  <svg viewBox="0 0 16 16" width="14" height="14" fill="none" stroke="currentColor" strokeWidth="1.3" aria-hidden>
    {SHAPES[kind]}
  </svg>
)

/** Says in words where typed commands go, so nobody runs them in the wrong place. */
export function TerminalPlace({
  terminal,
  note,
  connection,
}: {
  terminal: TerminalInfo
  note: TerminalNote
  connection: Connection
}) {
  const strong = 'font-semibold text-ink'
  const server = <span className={strong}>{serverName(connection)}</span>
  const container = <span className="font-mono text-xs font-semibold text-ink">{note.container ?? terminal.title}</span>

  return (
    <p className="flex min-w-0 flex-1 basis-60 items-center gap-2 text-muted">
      <span className="shrink-0 text-ink-2">
        <KindIcon kind={terminal.kind} />
      </span>
      {terminal.kind === 'server' && (
        <span className="truncate">
          On the server {server} as {terminal.root ? 'root' : connection.username}
          {note.cwd && (
            <>
              , opened in <span className="font-mono text-xs">{note.cwd}</span>
            </>
          )}
        </span>
      )}
      {terminal.kind === 'container' && (
        <span className="truncate" {...tip('Files changed here are lost when the container is replaced by a deploy')}>
          Inside the container {container} on {server}. A deploy discards files changed here.
        </span>
      )}
      {terminal.kind === 'psql' && (
        <>
          <span className="truncate">
            Database{' '}
            <span className="font-mono text-xs font-semibold text-ink">
              {note.database ? `${note.username}@${note.database}` : terminal.title.replace(/^db: /, '')}
            </span>{' '}
            on {server}
            {note.container && (
              <>
                , in <span className="font-mono text-xs">{note.container}</span>
              </>
            )}
          </span>
          {note.readOnly !== undefined && (
            <span className="inline-flex shrink-0 items-center gap-1.5 font-medium">
              <Mark tone={note.readOnly ? 'idle' : 'action'} />
              <span className={note.readOnly ? 'text-ink-2' : 'text-amber'}>
                {note.readOnly ? 'Read only' : 'Can change data'}
              </span>
            </span>
          )}
        </>
      )}
    </p>
  )
}
