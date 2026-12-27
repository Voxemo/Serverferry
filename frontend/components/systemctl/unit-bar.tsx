import { plural } from '@/lib/format'
import type { Unit, UnitAction } from '@/lib/types'
import { isUnitUp, UNIT_VERB } from '@/lib/units'
import { Button } from '../ui/button'

/** What can be done with the ticked services. */
export function UnitBar({
  units,
  onClear,
  onAction,
}: {
  units: Unit[]
  onClear: () => void
  onAction: (action: UnitAction, units: Unit[]) => void
}) {
  if (!units.length) return null
  const up = units.filter(isUnitUp)
  const down = units.filter((unit) => !isUnitUp(unit))

  // The number shows when it is not for all that are ticked: only what runs can stop.
  const button = (action: UnitAction, items: Unit[]) =>
    items.length > 0 && (
      <Button
        blocked={items.map((unit) => unit.refused[action]).find(Boolean)}
        onClick={() => onAction(action, items)}
      >
        <span>
          {UNIT_VERB[action]}
          {items.length < units.length && ` ${items.length}`}
          <span className="sr-only"> of the selected services</span>
        </span>
      </Button>
    )

  return (
    <div
      role="region"
      aria-label="Selected services"
      className="enter-up z-10 flex shrink-0 flex-wrap items-center gap-2 border-t border-ink bg-surface px-4 py-2"
    >
      <p className="min-w-0 flex-1 font-semibold max-sm:basis-full">{plural(units.length, 'service')} selected</p>
      <Button variant="quiet" onClick={onClear}>
        Clear
      </Button>
      {button('start', down)}
      {button('restart', up)}
      {button('stop', up)}
    </div>
  )
}
