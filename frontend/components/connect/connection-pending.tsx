'use client'

import { app, disconnect } from '@/lib/app'
import { cx } from '@/lib/cx'
import { serverName } from '@/lib/format'
import { navigate } from '@/lib/route'
import type { CloseReason, Connection, ConnectionState } from '@/lib/types'
import { useAction } from '@/hooks/use-action'
import { Button } from '../ui/button'
import { ErrorNote } from '../ui/error-note'
import { Mark, Working } from '../ui/status'
import { ChallengeForm } from './challenge-form'
import { ConnectForm } from './connect-form'
import { HostKeyForm } from './host-key-form'

/** A connection that is not ready: logging in, asking something, failed, or ended. */
export function ConnectionPending({ connection }: { connection: Connection }) {
  const over = connection.state === 'failed' || connection.state === 'closed'
  return (
    <main className="min-h-0 flex-1 overflow-y-auto">
      <div className="mx-auto max-w-[420px] px-4 py-8 md:py-[9vh]">
        {over ? <LogInAgain connection={connection} /> : <Progress connection={connection} />}
      </div>
    </main>
  )
}

const order: ConnectionState[] = [
  'connecting',
  'awaiting_host_key',
  'awaiting_challenge',
  'elevating',
  'checking_tools',
]

function Progress({ connection }: { connection: Connection }) {
  const { prompt } = connection
  const sudoAsks = prompt?.kind === 'challenge' && prompt.stage === 'sudo'
  const at = order.indexOf(sudoAsks ? 'elevating' : connection.state)
  const steps = [
    { from: 0, to: 2, label: `Log in as ${connection.username}`, active: 'Reaching the server and logging in' },
    { from: 3, to: 3, label: 'Become root with sudo su' },
    { from: 4, to: 4, label: 'Check Docker, Compose and crane' },
  ]
  const action = useAction()

  return (
    <>
      <h1 className="font-display text-xl font-semibold">Connecting to {serverName(connection)}</h1>
      <p className="mt-1 font-mono text-xs text-muted">
        {connection.username}@{connection.host}:{connection.port}
      </p>
      <ol className="mt-6" aria-live="polite">
        {steps.map((step, index) => {
          const done = at > step.to
          const active = at >= step.from && !done
          return (
            <li key={step.label} className="relative grid grid-cols-[12px_minmax(0,1fr)] gap-x-3 pb-4 last:pb-0">
              {index < steps.length - 1 && (
                <span aria-hidden className="absolute top-5 bottom-0 left-[5.5px] w-px bg-line-strong" />
              )}
              <span className="flex h-5 items-center justify-center">
                {active && !prompt ? (
                  <Working className="text-link" />
                ) : (
                  <Mark tone={done ? 'ok' : active ? 'action' : 'idle'} />
                )}
              </span>
              <div>
                <p className={cx(active ? 'font-semibold' : !done && 'text-muted')}>
                  {active && !prompt && step.active ? step.active : step.label}
                  <span className="sr-only">{done ? ', done' : active ? ', in progress' : ', waiting'}</span>
                </p>
                {active && prompt?.kind === 'host_key' && (
                  <HostKeyForm key={prompt.id} connection={connection} prompt={prompt} />
                )}
                {active && prompt?.kind === 'challenge' && (
                  <ChallengeForm key={prompt.id} connection={connection} prompt={prompt} />
                )}
              </div>
            </li>
          )
        })}
      </ol>
      {prompt?.kind !== 'host_key' && (
        <Button
          className="mt-6 ml-6"
          busy={action.busy === 'cancel'}
          onClick={async () => {
            await action.run('cancel', () => disconnect(connection))
            navigate({})
          }}
        >
          Cancel login
        </Button>
      )}
      {action.error && <ErrorNote error={action.error} className="mt-4" />}
    </>
  )
}

const CLOSED: Record<CloseReason, string> = {
  user: 'You disconnected.',
  idle: 'Nobody used Serverferry for a while, so it closed the connection.',
  tab_closed: 'The connection was closed a while after the last browser tab.',
  connection_lost: 'The connection to the server was lost. Check that the server and your VPN are up.',
  admin: 'An administrator closed the connection.',
  login_failed: 'The login did not succeed.',
  login_cancelled: 'The login was cancelled.',
  app_stopped: 'Serverferry was restarted, which closes all connections.',
}

function LogInAgain({ connection }: { connection: Connection }) {
  const ended = app.use((state) => Boolean(state.ended[`${connection.host}:${connection.port}`]))
  const action = useAction()
  const failed = connection.state === 'failed' && !ended
  const { error, close_reason: reason } = connection
  const why = reason ? CLOSED[reason] : (error?.message ?? `The connection to ${serverName(connection)} was closed.`)
  return (
    <>
      <h1 className="font-display text-xl font-semibold">
        {failed
          ? `Could not connect to ${serverName(connection)}`
          : `Your session on ${serverName(connection)} ended, log in again`}
      </h1>
      <p className="mt-1 mb-5 text-muted">
        {failed ? 'Nothing was changed on the server.' : `${why} Anything already deploying continues on the server.`}
      </p>
      <ConnectForm
        prefill={{ host: connection.host, port: connection.port, username: connection.username }}
        previous={connection}
        error={failed ? error : null}
      />
      <Button
        variant="quiet"
        className="mt-3 w-full"
        busy={action.busy === 'remove'}
        onClick={async () => {
          await action.run('remove', () => disconnect(connection))
          navigate({})
        }}
      >
        Remove from my list
      </Button>
    </>
  )
}
