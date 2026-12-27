'use client'

import { useEffect, useState, type ReactNode } from 'react'
import { api } from '@/lib/api'
import { announce } from '@/lib/app'
import { cx } from '@/lib/cx'
import { ago, plural } from '@/lib/format'
import { keys, useResource } from '@/lib/resource'
import { navigate, type Route } from '@/lib/route'
import type { Connection, Unit, UnitAction } from '@/lib/types'
import { isMoving, needsAttention, unitName } from '@/lib/units'
import { useAction } from '@/hooks/use-action'
import { useLock } from '@/hooks/use-lock'
import { useNow } from '@/hooks/use-now'
import { Toolbar } from '../shell/toolbar'
import { Button } from '../ui/button'
import { ErrorNote } from '../ui/error-note'
import { Checkbox, inputClass } from '../ui/field'
import { HelpLink } from '../ui/help-link'
import { ChevronIcon } from '../ui/icons'
import { Working } from '../ui/status'
import { UnitActionDialog, type UnitPlan } from './unit-action-dialog'
import { UnitBar } from './unit-bar'
import { UnitFileDialog } from './unit-file-dialog'
import { UnitLogs } from './unit-logs'
import { UnitRow, unitCols } from './unit-row'

/** What `systemctl` manages on this server. Everything here comes from the server itself, nothing is set up. */
export function SystemctlTab({ connection, route }: { connection: Connection; route: Route }) {
  if (connection.capabilities && !connection.capabilities.systemd) {
    return (
      <p className="p-4 text-muted">
        This server does not use systemd, so it has no systemctl services. Its containers are in the Containers tab.
      </p>
    )
  }
  return <Units connection={connection} route={route} />
}

function Units({ connection, route }: { connection: Connection; route: Route }) {
  const cid = connection.id
  const units = useResource(keys.units(cid), () => api.units(cid))
  const { data, error, reload } = units
  const lock = useLock(connection)
  const action = useAction()
  const now = useNow(10_000)
  const [query, setQuery] = useState('')
  const [system, setSystem] = useState(false)
  const [ticked, setTicked] = useState<string[]>([])
  const [plan, setPlan] = useState<UnitPlan | null>(null)
  const [file, setFile] = useState<Unit | null>(null)
  const [said, setSaid] = useState<{ name: string; text: string } | null>(null)

  // The logs show the state in their heading, next to lines that arrive live.
  const every = data?.some(isMoving) ? 5000 : route.logs ? 15_000 : null
  useEffect(() => {
    if (!every) return
    const timer = setInterval(() => void reload(), every)
    return () => clearInterval(timer)
  }, [every, reload])

  useEffect(() => {
    if (!said) return
    const timer = setTimeout(() => setSaid(null), 8000)
    return () => clearTimeout(timer)
  }, [said])

  if (route.logs) return <UnitLogs connection={connection} name={route.logs} units={units} route={route} />

  const at = Math.max(now, units.at)
  const words = query.toLowerCase().split(/\s+/).filter(Boolean)
  const shown = (data ?? []).filter((unit) => {
    const text = `${unit.name} ${unit.description}`.toLowerCase()
    return words.every((word) => text.includes(word))
  })
  const troubled = shown.filter(needsAttention)
  const own = shown.filter((unit) => unit.own && !needsAttention(unit))
  const others = shown.filter((unit) => !unit.own && !needsAttention(unit))
  const open = system || words.length > 0

  /** Without a question first: starting, reading settings again and start on boot take nothing away. */
  async function run(unit: Unit, what: UnitAction) {
    const results = await action.run(unit.name, () => api.unitAction(cid, what, [unit.name]))
    void reload()
    if (!results) return
    if (results.every((result) => result.ok)) {
      const text = results[0]!.message
      announce(`${unitName(unit)}: ${text}`)
      setSaid({ name: unit.name, text })
    } else {
      setPlan({ action: what, units: [unit], results })
    }
  }

  const table = (items: Unit[], label: string) => (
    <div role="table" aria-label={label} className="border-t border-ink">
      <div role="row" className="sr-only">
        {['Select', 'Service', 'State', 'Starts on boot', 'Actions'].map((heading) => (
          <span key={heading} role="columnheader">
            {heading}
          </span>
        ))}
      </div>
      {items.map((unit) => (
        <UnitRow
          key={unit.name}
          unit={unit}
          passed={(at - units.at) / 1000}
          said={said?.name === unit.name ? said.text : null}
          busy={action.busy === unit.name}
          lock={lock}
          ticked={ticked.includes(unit.name)}
          onTick={(on) => setTicked(on ? [...ticked, unit.name] : ticked.filter((name) => name !== unit.name))}
          onLogs={() => navigate({ ...route, logs: unit.name })}
          onFile={() => setFile(unit)}
          onRun={(what) => void run(unit, what)}
          onAsk={(what) => setPlan({ action: what, units: [unit] })}
        />
      ))}
    </div>
  )

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <Toolbar>
        {units.at > 0 && <span className="text-xs text-muted max-lg:hidden">Read {ago(units.at, at)}</span>}
        <input
          type="search"
          value={query}
          onChange={(event) => setQuery(event.target.value)}
          onKeyDown={(event) => event.key === 'Escape' && setQuery('')}
          aria-label="Filter systemctl services"
          placeholder="Filter services"
          className={`${inputClass} h-7! w-40! max-md:w-0! max-md:flex-1`}
        />
        <Button size="sm" variant="quiet" busy={units.loading && Boolean(data)} onClick={() => void reload()}>
          Read again
        </Button>
      </Toolbar>

      <div className="@container min-h-0 flex-1 overflow-y-auto pb-8">
        {(error || action.error) && (
          <div className="grid gap-2 px-4 pt-3">
            {error && <ErrorNote error={error} onRetry={() => void reload()} />}
            {action.error && <ErrorNote error={action.error} />}
          </div>
        )}
        {!data && !error && (
          <p className="flex items-center gap-2 p-4 text-muted">
            <Working /> Asking systemctl for its services
          </p>
        )}

        {troubled.length > 0 && (
          <Group
            title="Need attention"
            note={plural(troubled.length, 'service')}
            items={troubled}
            ticked={ticked}
            onTicked={setTicked}
          >
            {table(troubled, 'Services that need attention')}
          </Group>
        )}
        {own.length > 0 && (
          <Group
            title="Your services"
            note={`${plural(own.length, 'service')} that someone added to this server`}
            items={own}
            ticked={ticked}
            onTicked={setTicked}
          >
            {table(own, 'Your services')}
          </Group>
        )}
        {data && !words.length && !data.some((unit) => unit.own) && (
          <p className="px-4 pt-4 text-muted">
            Nobody added a service of their own to this server. Everything below came with the operating system or a
            package.
          </p>
        )}
        {others.length > 0 && (
          <section aria-label="From the operating system" className="mt-4 first:mt-0">
            <h2 className="flex min-h-11 flex-wrap items-center gap-x-3 px-4 pt-1">
              <button
                type="button"
                aria-expanded={open}
                disabled={words.length > 0}
                onClick={() => setSystem(!system)}
                className="-ml-1 flex items-center gap-1.5 rounded px-1 font-semibold enabled:hover:bg-hover"
              >
                <ChevronIcon className={cx('transition-transform duration-100', !open && '-rotate-90')} />
                From the operating system
              </button>
              <span className="text-muted">
                {plural(others.length, 'service')}
                {!open && ', such as cron, ssh and everything installed as a package'}
              </span>
            </h2>
            {open && table(others, 'Services of the operating system')}
          </section>
        )}
        {data && words.length > 0 && !shown.length && (
          <p className="px-4 py-8 text-muted">
            No service matches “{query}”.{' '}
            <button
              type="button"
              className="font-medium text-link underline underline-offset-2"
              onClick={() => setQuery('')}
            >
              Clear the filter
            </button>
          </p>
        )}
        {data && (
          <p className="px-4 pt-4">
            <HelpLink to="systemctl">About systemctl services</HelpLink>
          </p>
        )}
      </div>

      <UnitBar
        units={(data ?? []).filter((unit) => ticked.includes(unit.name))}
        onClear={() => setTicked([])}
        onAction={(what, chosen) => setPlan({ action: what, units: chosen })}
      />

      {plan && (
        <UnitActionDialog
          connection={connection}
          plan={plan}
          lock={lock}
          onDone={() => {
            setTicked([])
            void reload()
          }}
          onFailed={(results) => setPlan({ ...plan, results })}
          onLogs={(name) => {
            setPlan(null)
            navigate({ ...route, logs: name })
          }}
          onClose={() => setPlan(null)}
        />
      )}
      {file && <UnitFileDialog connection={connection} unit={file} onClose={() => setFile(null)} />}
    </div>
  )
}

/** A heading with a box that ticks everything below it. */
function Group({
  title,
  note,
  items,
  ticked,
  onTicked,
  children,
}: {
  title: string
  note: string
  items: Unit[]
  ticked: string[]
  onTicked: (names: string[]) => void
  children: ReactNode
}) {
  const names = items.filter((unit) => !unit.protected).map((unit) => unit.name)
  const on = names.filter((name) => ticked.includes(name)).length
  return (
    <section aria-label={title} className="mt-4 first:mt-0">
      <div className={cx('grid min-h-11 items-center px-4 pt-1 pb-0.5', unitCols)}>
        <div className="flex">
          {names.length > 0 && (
            <Checkbox
              aria-label={`Select all: ${title}`}
              checked={on === names.length}
              indeterminate={on > 0 && on < names.length}
              onChange={(event) => {
                const rest = ticked.filter((name) => !names.includes(name))
                onTicked(event.target.checked ? [...rest, ...names] : rest)
              }}
            />
          )}
        </div>
        <div className="col-start-2 -col-end-1 flex min-w-0 flex-wrap items-baseline gap-x-3">
          <h2 className="font-semibold">{title}</h2>
          <span className="text-muted">{note}</span>
        </div>
      </div>
      {children}
    </section>
  )
}
