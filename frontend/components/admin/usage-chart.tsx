'use client'

import { useState, type KeyboardEvent } from 'react'
import { cx } from '@/lib/cx'
import { plural } from '@/lib/format'
import type { DayUsage } from '@/lib/admin-types'

const DAY = new Intl.DateTimeFormat(undefined, { weekday: 'short', day: 'numeric', month: 'short', timeZone: 'UTC' })
const SHORT = new Intl.DateTimeFormat(undefined, { day: 'numeric', month: 'short', timeZone: 'UTC' })
const at = (day: string) => new Date(`${day}T00:00:00Z`)

// Hatched and outlined, so a failure also reads without colour and in print.
const FAILED =
  'border border-red [background:repeating-linear-gradient(135deg,var(--red)_0_1.5px,transparent_1.5px_4px)]'

interface Band {
  name: string
  height: string
  ok: (day: DayUsage) => number
  failed: (day: DayUsage) => number
}

const BANDS: Band[] = [
  { name: 'Connections', height: 'h-20', ok: (day) => day.sessions, failed: (day) => day.failed_logins },
  {
    name: 'Deploys',
    height: 'h-16',
    ok: (day) => day.deployments - day.failed_deployments,
    failed: (day) => day.failed_deployments,
  },
]

const describe = (day: DayUsage) =>
  [
    plural(day.sessions, 'connection'),
    day.failed_logins && plural(day.failed_logins, 'failed login'),
    plural(day.deployments, 'deploy'),
    day.failed_deployments && `${day.failed_deployments} of them failed`,
  ]
    .filter(Boolean)
    .join(', ')

/** Two small bar charts on the same days. Each has its own scale, written next to it. */
export function UsageChart({ days }: { days: DayUsage[] }) {
  const [active, setActive] = useState<number | null>(null)
  const [keyboard, setKeyboard] = useState(false)
  const day = active === null ? null : days[active]
  // A date under every day for a week, then under every seventh or fourteenth, counted back from today.
  const step = days.length <= 7 ? 1 : days.length <= 31 ? 7 : 14
  const dated = (index: number) => (days.length - 1 - index) % step === 0

  function move(event: KeyboardEvent) {
    const change = { ArrowLeft: -1, ArrowRight: 1, PageUp: -7, PageDown: 7, Home: -days.length, End: days.length }[
      event.key
    ]
    if (!change) return
    event.preventDefault()
    setKeyboard(true)
    setActive(Math.max(0, Math.min(days.length - 1, (active ?? days.length) + change)))
  }

  return (
    <figure className="px-4 pt-3">
      <figcaption className="flex min-h-5 flex-wrap items-baseline gap-x-5 gap-y-1">
        <span className="min-w-0 flex-1 basis-80" aria-live={keyboard ? 'polite' : 'off'}>
          {day ? (
            <>
              <span className="font-medium">{DAY.format(at(day.day))}</span>
              <span className="text-ink-2">: {describe(day)}</span>
            </>
          ) : (
            <span className="text-muted">Point at a day to read its numbers.</span>
          )}
        </span>
        <span className="flex gap-4 text-xs text-muted">
          <span className="flex items-center gap-1.5">
            <span aria-hidden className="size-2.5 bg-control" /> Worked
          </span>
          <span className="flex items-center gap-1.5">
            <span aria-hidden className={cx('size-2.5', FAILED)} /> Failed
          </span>
        </span>
      </figcaption>

      <div
        role="group"
        tabIndex={0}
        aria-label={`Connections and deploys per day, ${plural(days.length, 'day')}. Use the arrow keys to read one day at a time.`}
        onKeyDown={move}
        onPointerLeave={() => setActive(null)}
        onBlur={() => setActive(null)}
        className="mt-3 rounded"
      >
        {BANDS.map((band) => {
          const top = Math.max(1, ...days.map((item) => band.ok(item) + band.failed(item)))
          return (
            <div key={band.name} className="mb-3 grid grid-cols-[88px_minmax(0,1fr)] gap-x-3 max-sm:grid-cols-1">
              <div className="flex flex-col max-sm:mb-1 max-sm:flex-row max-sm:items-baseline max-sm:gap-2">
                <span className="font-medium">{band.name}</span>
                <span className="text-xs text-muted">top: {top} a day</span>
              </div>
              <div className={cx('flex border-t border-b border-t-line border-b-control', band.height)}>
                {days.map((item, index) => {
                  const ok = band.ok(item)
                  const failed = band.failed(item)
                  return (
                    <div
                      key={item.day}
                      onPointerEnter={() => {
                        setKeyboard(false)
                        setActive(index)
                      }}
                      className={cx(
                        'flex h-full min-w-0 flex-1 flex-col justify-end px-px',
                        active === index && 'bg-hover',
                      )}
                    >
                      <div className="mx-auto flex h-full w-full max-w-5 flex-col justify-end gap-px">
                        {failed > 0 && (
                          <div
                            className={cx('min-h-[3px] shrink-0', FAILED)}
                            style={{ height: `${(failed / top) * 100}%` }}
                          />
                        )}
                        {ok > 0 && (
                          <div
                            className={cx('min-h-[2px]', active === index ? 'bg-ink' : 'bg-control')}
                            style={{ height: `${(ok / top) * 100}%` }}
                          />
                        )}
                      </div>
                    </div>
                  )
                })}
              </div>
            </div>
          )
        })}
        <div aria-hidden className="-mt-1.5 ml-[100px] flex h-4 max-sm:ml-0">
          {days.map((item, index) => (
            <span key={item.day} className="relative min-w-0 flex-1">
              {dated(index) && (
                <span
                  className={cx(
                    'absolute top-0 text-xs whitespace-nowrap text-muted',
                    index === days.length - 1
                      ? 'right-0'
                      : index < step / 4
                        ? 'left-0'
                        : 'left-1/2 -translate-x-1/2',
                  )}
                >
                  {index === days.length - 1 ? 'Today' : SHORT.format(at(item.day))}
                </span>
              )}
            </span>
          ))}
        </div>
      </div>

      <details className="mt-3">
        <summary className="w-fit text-muted underline underline-offset-2">Show the numbers per day</summary>
        <div className="mt-2 max-h-72 max-w-xl overflow-auto border-t border-ink">
          <table className="w-full text-right tabular-nums">
            <thead className="sticky top-0 bg-bg text-xs text-muted">
              <tr className="h-8 border-b *:px-2 *:font-normal">
                <th className="text-left">Day</th>
                <th>Connections</th>
                <th>Failed logins</th>
                <th>Deploys</th>
                <th>Failed deploys</th>
              </tr>
            </thead>
            <tbody>
              {[...days].reverse().map((item) => (
                <tr key={item.day} className="h-7 border-b *:px-2">
                  <th scope="row" className="text-left font-normal">
                    {DAY.format(at(item.day))}
                  </th>
                  <td>{item.sessions || <Nil />}</td>
                  <td>{item.failed_logins || <Nil />}</td>
                  <td>{item.deployments || <Nil />}</td>
                  <td>{item.failed_deployments || <Nil />}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </details>
    </figure>
  )
}

/** Zeros step back, so the numbers that matter stand out. */
export const Nil = () => <span className="text-muted">0</span>
