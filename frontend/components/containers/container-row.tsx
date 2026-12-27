import { cx } from '@/lib/cx'
import { splitImage } from '@/lib/format'
import { tip } from '@/lib/tip'
import type { Container, ContainerAction } from '@/lib/types'
import { Button } from '../ui/button'
import { ContainerId } from '../ui/copy-value'
import { Menu, MenuItem } from '../ui/menu'
import { Status, type Tone } from '../ui/status'

const cols =
  'grid-cols-[minmax(130px,1fr)_minmax(200px,1.6fr)_minmax(200px,0.9fr)_minmax(0,0.8fr)_272px] @max-5xl:grid-cols-[minmax(80px,1fr)_minmax(150px,1.2fr)_184px_272px] @max-3xl:grid-cols-[minmax(0,1fr)_auto]'

/** An exit nobody asked for is trouble, a finished job is not. */
export function describe(container: Container): { tone: Tone; text: string } {
  if (container.health === 'unhealthy') return { tone: 'bad', text: container.status_text }
  switch (container.state) {
    case 'running':
      return { tone: container.health === 'starting' ? 'action' : 'ok', text: container.status_text }
    case 'restarting':
    case 'dead':
      return { tone: 'bad', text: container.status_text }
    case 'exited':
      // Exit code 0 is a job that finished, not a failure.
      return { tone: /\(0\)/.test(container.status_text) ? 'idle' : 'bad', text: container.status_text }
    default:
      return { tone: 'idle', text: container.status_text || container.state }
  }
}

export function ContainerRow({
  container,
  busy,
  lock,
  onLogs,
  onShell,
  onPsql,
  onStart,
  onConfirm,
}: {
  container: Container
  /** Starting it or opening a shell in it. */
  busy: boolean
  lock: string | null
  onLogs: () => void
  onShell: () => void
  onPsql: () => void
  onStart: () => void
  onConfirm: (action: ContainerAction) => void
}) {
  const { repo, tag } = splitImage(container.image)
  const { tone, text } = describe(container)
  const stopped = ['exited', 'created', 'dead'].includes(container.state)
  const running = container.state === 'running'
  const short = repo.split('/').slice(-1)[0]

  return (
    <div
      role="row"
      className={cx(
        'grid min-h-9 items-center gap-x-4 border-b px-4 hover:bg-hover @max-3xl:gap-y-0.5 @max-3xl:py-2',
        cols,
      )}
    >
      <div role="rowheader" className="min-w-0 py-1">
        <span className="block truncate font-medium" {...tip(container.name)}>
          {container.service ?? container.name}
        </span>
        <ContainerId id={container.id} className="h-5!" />
      </div>
      <div
        role="cell"
        className="flex min-w-0 items-baseline font-mono @max-3xl:order-3 @max-3xl:col-span-2"
        {...tip(container.image)}
      >
        <span className="shrink-[99999] truncate text-xs text-muted">{short}</span>
        {tag && (
          <>
            <span className="text-xs text-muted">:</span>
            <span className="truncate text-[13px] font-semibold">{tag}</span>
          </>
        )}
      </div>
      <div role="cell" className="min-w-0 @max-3xl:order-2 @max-3xl:text-right">
        <Status tone={tone} className="max-w-full">
          {text}
        </Status>
      </div>
      <div role="cell" className="truncate font-mono text-xs text-muted @max-5xl:hidden" {...tip(container.ports)}>
        {container.ports}
      </div>
      <div
        role="cell"
        className="flex items-center justify-end @max-3xl:order-4 @max-3xl:col-span-2 @max-3xl:-mx-2.5 @max-3xl:justify-start"
      >
        {container.database && running && (
          <Button size="sm" variant="quiet" onClick={onPsql}>
            Open psql<span className="sr-only"> in {container.name}</span>
          </Button>
        )}
        {stopped ? (
          <Button size="sm" variant="quiet" busy={busy} blocked={lock} onClick={onStart}>
            Start<span className="sr-only"> {container.name}</span>
          </Button>
        ) : (
          <Button size="sm" variant="quiet" busy={busy} blocked={!running && 'it is not running'} onClick={onShell}>
            Open shell<span className="sr-only"> in {container.name}</span>
          </Button>
        )}
        <Button size="sm" variant="quiet" onClick={onLogs}>
          Logs<span className="sr-only"> of {container.name}</span>
        </Button>
        {stopped ? (
          <span className="w-7" />
        ) : (
          <Menu label={`More for ${container.name}`}>
            <MenuItem blocked={lock} onSelect={() => onConfirm('restart')}>
              Restart
            </MenuItem>
            <MenuItem blocked={lock} onSelect={() => onConfirm('stop')}>
              Stop
            </MenuItem>
          </Menu>
        )}
      </div>
    </div>
  )
}
