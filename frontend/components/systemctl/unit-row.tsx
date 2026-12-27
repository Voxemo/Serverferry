import { cx } from '@/lib/cx'
import { tip } from '@/lib/tip'
import type { Unit, UnitAction } from '@/lib/types'
import { describeUnit, isUnitUp, UNIT_VERB, unitName, whyNot } from '@/lib/units'
import { Button } from '../ui/button'
import { Checkbox } from '../ui/field'
import { Menu, MenuItem, MenuLine } from '../ui/menu'
import { Status } from '../ui/status'

// Under 768px of table width: name and status on the first line, start on boot and the actions on the second.
export const unitCols =
  'gap-x-4 grid-cols-[20px_minmax(130px,1.3fr)_minmax(200px,1fr)_130px_160px] @max-3xl:gap-x-2 @max-3xl:grid-cols-[24px_minmax(0,1fr)_auto]'

const BOOT = { on: 'Starts on boot', off: 'Not on boot', fixed: 'Started by others' }

export function UnitRow({
  unit,
  passed,
  said,
  busy,
  lock,
  ticked,
  onTick,
  onLogs,
  onFile,
  onRun,
  onAsk,
}: {
  unit: Unit
  /** Seconds since the list was read. */
  passed: number
  /** What an action from this row did, for a moment. */
  said: string | null
  busy: boolean
  /** A deployment is running, so Docker must stay up. */
  lock: string | null
  ticked: boolean
  onTick: (on: boolean) => void
  onLogs: () => void
  onFile: () => void
  onRun: (action: UnitAction) => void
  /** For stop and restart, which ask first. */
  onAsk: (action: UnitAction) => void
}) {
  const name = unitName(unit)
  const { tone, text, more } = describeUnit(unit, passed)
  const up = isUnitUp(unit)
  const blocked = (action: UnitAction) => whyNot(unit, action) ?? (unit.protected === 'docker' ? lock : null)
  const boot = unit.boot === 'on' ? 'disable' : 'enable'
  // ssh is often off on boot, and still there: a socket starts it.
  const starts = unit.boot === 'off' && unit.triggered_by.length ? 'fixed' : unit.boot

  return (
    <div
      role="row"
      className={cx(
        'grid min-h-9 items-center border-b px-4 hover:bg-hover @max-3xl:gap-y-0.5 @max-3xl:py-2',
        unitCols,
        ticked && 'bg-accent-wash',
      )}
    >
      <div role="cell" className="flex">
        {!unit.protected && (
          <Checkbox
            aria-label={`Select ${name}`}
            checked={ticked}
            onChange={(event) => onTick(event.target.checked)}
          />
        )}
      </div>
      <div role="rowheader" className="min-w-0 py-1" {...tip(`${unit.name}: ${unit.description}`)}>
        <span className="block truncate font-medium">{name}</span>
        {unit.description !== unit.name && (
          <span className="block truncate text-xs text-muted">{unit.description}</span>
        )}
      </div>
      <div role="cell" className="min-w-0 @max-3xl:max-w-48 @max-3xl:text-right" {...tip(more)}>
        <Status tone={tone} className="max-w-full">
          {text}
        </Status>
        {said && <span className="block truncate text-xs text-ink-2">{said}</span>}
        {!said && unit.needs_daemon_reload && (
          <span className="block truncate text-xs text-amber">Its service file was changed</span>
        )}
      </div>
      <div
        role="cell"
        className="truncate text-muted @max-3xl:col-start-2 @max-3xl:text-xs"
        {...tip(starts === 'fixed' && 'Another service, a timer or a socket decides when it starts')}
      >
        {BOOT[starts]}
      </div>
      <div role="cell" className="flex items-center justify-end">
        {!up && unit.state !== 'stopping' && unit.protected !== 'system' && (
          <Button size="sm" variant="quiet" busy={busy} blocked={blocked('start')} onClick={() => onRun('start')}>
            Start<span className="sr-only"> {name}</span>
          </Button>
        )}
        <Button size="sm" variant="quiet" onClick={onLogs}>
          Logs<span className="sr-only"> of {name}</span>
        </Button>
        <Menu label={`More for ${name}`}>
          {unit.protected === 'system' ? (
            <p className="max-w-64 px-2.5 py-1.5 text-xs text-muted">{whyNot(unit, 'stop')}</p>
          ) : unit.protected ? (
            <>
              {up && (
                <MenuItem blocked={blocked('restart')} onSelect={() => onAsk('restart')}>
                  Restart
                </MenuItem>
              )}
              <p className="max-w-64 px-2.5 py-1.5 text-xs text-muted">{whyNot(unit, 'stop')}</p>
            </>
          ) : (
            <>
              {(up || unit.state === 'stopping') && (
                <>
                  <MenuItem blocked={blocked('restart')} onSelect={() => onAsk('restart')}>
                    Restart
                  </MenuItem>
                  <MenuItem blocked={blocked('stop')} onSelect={() => onAsk('stop')}>
                    Stop
                  </MenuItem>
                  <MenuItem
                    blocked={blocked('reload')}
                    note="Reads its settings again without stopping"
                    onSelect={() => onRun('reload')}
                  >
                    {UNIT_VERB.reload}
                  </MenuItem>
                </>
              )}
              <MenuItem
                blocked={blocked(boot)}
                note={
                  unit.boot === 'on'
                    ? 'Now it starts together with the server'
                    : 'Now it stays off when the server starts'
                }
                onSelect={() => onRun(boot)}
              >
                {UNIT_VERB[boot]}
              </MenuItem>
            </>
          )}
          <MenuLine />
          <MenuItem onSelect={onFile}>Service file</MenuItem>
        </Menu>
      </div>
    </div>
  )
}
