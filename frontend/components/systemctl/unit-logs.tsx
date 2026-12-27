import { unitLog } from '@/lib/api'
import type { Resource } from '@/lib/resource'
import type { Route } from '@/lib/route'
import type { Connection, Unit } from '@/lib/types'
import { describeUnit, unitName } from '@/lib/units'
import { useNow } from '@/hooks/use-now'
import { LogScreen } from '../logs/log-screen'

/** What a service wrote to systemd's journal. */
export function UnitLogs({
  connection,
  name,
  units,
  route,
}: {
  connection: Connection
  name: string
  units: Resource<Unit[]>
  route: Route
}) {
  const now = useNow(10_000)
  const unit = units.data?.find((item) => item.name === name)
  return (
    <LogScreen
      key={name}
      route={route}
      name={name}
      fileName={unitName({ name })}
      source={unit && unitLog(connection.id, unit.name)}
      missing={Boolean(units.data && !unit)}
      gone={`The service ${name} is not on this server any more.`}
      back="All systemctl services"
      heading={
        <h2 className="flex min-w-0 items-baseline gap-2">
          <span className="truncate font-semibold">{unitName({ name })}</span>
          {unit && <span className="truncate text-muted">{describeUnit(unit, (now - units.at) / 1000).text}</span>}
        </h2>
      }
      fewHint="Only a few lines? Then this service may write its log to a file of its own, for example in /var/log. You can read that in the Terminal tab."
    />
  )
}
