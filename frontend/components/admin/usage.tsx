'use client'

import type { ReactNode } from 'react'
import { adminApi, adminKeys } from '@/lib/admin-api'
import { adminHref, type AdminRoute } from '@/lib/admin-route'
import type { CloseReason, UsageReport } from '@/lib/admin-types'
import { cx } from '@/lib/cx'
import { list, plural } from '@/lib/format'
import { useResource } from '@/lib/resource'
import { ErrorNote } from '../ui/error-note'
import { Person, rowClass, Scroll, Server, Table, Time, useKept, Waiting } from './parts'
import { Nil, UsageChart } from './usage-chart'

const RANGES = [7, 30, 90]

const cols =
  'grid-cols-[minmax(150px,1.6fr)_repeat(5,minmax(74px,0.7fr))_140px] @max-3xl:grid-cols-[minmax(0,1fr)_auto]'
const right = 'text-right'

export function Usage({ route }: { route: AdminRoute }) {
  const days = RANGES.find((item) => String(item) === route.params.days) ?? 30
  const usage = useResource(adminKeys.usage(days), () => adminApi.usage(days))
  const report = useKept(usage.data)
  const period = `${days}d`

  return (
    <>
      <div className="flex min-h-10 shrink-0 items-center gap-3 border-b px-4 py-1.5">
        <nav aria-label="Period" className="flex h-7 items-stretch rounded bg-sunken p-0.5">
          {RANGES.map((item) => (
            <a
              key={item}
              href={adminHref('usage', { days: item === 30 ? undefined : String(item) })}
              aria-current={item === days ? 'true' : undefined}
              className={cx(
                'flex items-center rounded-sm px-2.5 text-xs',
                item === days
                  ? 'bg-surface font-medium shadow-[0_0_0_1px_var(--line-strong)] dark:bg-raised'
                  : 'text-muted hover:text-ink',
              )}
            >
              {item} days
            </a>
          ))}
        </nav>
      </div>
      <Scroll>
        {report ? (
          <div aria-busy={!usage.data} className={cx('transition-opacity duration-100', !usage.data && 'opacity-60')}>
            {usage.error && <ErrorNote error={usage.error} onRetry={() => void usage.reload()} className="m-4 mb-0" />}
            <Summary report={report} days={days} />
            <UsageChart days={report.days} />

            <h2 className="px-4 pt-8 pb-2 font-semibold">
              People
              <span className="ml-2 font-normal text-muted">by typed name and SSH user, last seen first</span>
            </h2>
            {report.people.length ? (
              <Table
                label="Usage by person"
                cols={cols}
                heads={[
                  { text: 'Person' },
                  { text: 'Connections', className: right },
                  { text: 'Connected for', className: right },
                  { text: 'Failed logins', className: right },
                  { text: 'Deploys', className: right },
                  { text: 'Servers', className: right },
                  { text: 'Last seen', className: 'pl-4' },
                ]}
              >
                {report.people.map((item) => {
                  const person = item.nickname ?? item.ssh_user
                  return (
                    <div role="row" key={`${item.nickname}|${item.ssh_user}`} className={cx(rowClass, cols)}>
                      <Person
                        nickname={item.nickname}
                        user={item.ssh_user}
                        href={adminHref('access', { person, period })}
                        title={`Connections of ${person}`}
                      />
                      <Count value={item.sessions} />
                      <span role="cell" className={cx(right, 'tabular-nums @max-3xl:hidden')}>
                        {item.connected_seconds ? hours(item.connected_seconds) : <Nil />}
                      </span>
                      <Count value={item.failed_logins} bad />
                      <Count value={item.deployments} />
                      <Count value={item.servers} />
                      <Time at={item.last_seen_at} className="@3xl:pl-4 @max-3xl:text-right" />
                      <Narrow>
                        {plural(item.sessions, 'connection')}, {hours(item.connected_seconds)},{' '}
                        {plural(item.deployments, 'deploy')}
                        {item.failed_logins > 0 && `, ${plural(item.failed_logins, 'failed login')}`}
                      </Narrow>
                    </div>
                  )
                })}
              </Table>
            ) : (
              <p className="border-t border-ink px-4 py-3 text-muted">Nobody connected in this period.</p>
            )}

            <h2 className="px-4 pt-8 pb-2 font-semibold">
              Servers
              <span className="ml-2 font-normal text-muted">most used first</span>
            </h2>
            {report.instances.length ? (
              <Table
                label="Usage by server"
                cols={cols}
                heads={[
                  { text: 'Server' },
                  { text: 'Connections', className: right },
                  { text: 'Open now', className: right },
                  { text: 'Failed logins', className: right },
                  { text: 'Deploys', className: right },
                  { text: 'Failed deploys', className: right },
                  { text: 'Last used', className: 'pl-4' },
                ]}
              >
                {report.instances.map((item) => (
                  <div role="row" key={`${item.host}|${item.host_key}`} className={cx(rowClass, cols)}>
                    <Server
                      label={item.label}
                      host={item.host}
                      href={adminHref('access', { server: item.host_key, period })}
                      title={`Connections to ${item.label ?? item.host}`}
                    />
                    <Count value={item.sessions} />
                    <Count value={item.open_now} />
                    <Count value={item.failed_logins} bad />
                    <Count value={item.deployments} />
                    <Count value={item.failed_deployments} bad />
                    {item.last_accessed_at ? (
                      <Time at={item.last_accessed_at} className="@3xl:pl-4 @max-3xl:text-right" />
                    ) : (
                      <span role="cell" className="text-muted @3xl:pl-4">
                        Never
                      </span>
                    )}
                    <Narrow>
                      {plural(item.sessions, 'connection')}, {plural(item.deployments, 'deploy')}
                      {item.failed_deployments > 0 && `, ${item.failed_deployments} failed`}
                    </Narrow>
                  </div>
                ))}
              </Table>
            ) : (
              <p className="border-t border-ink px-4 py-3 text-muted">No server was used in this period.</p>
            )}
            <p className="px-4 pt-3 text-xs text-muted">
              Days start at midnight UTC. Stopping, starting and restarting services counts as a deploy.
            </p>
          </div>
        ) : (
          <Waiting resource={usage}>Counting</Waiting>
        )}
      </Scroll>
    </>
  )
}

const ENDS: Partial<Record<CloseReason, string>> = {
  user: 'by the user',
  idle: 'after being idle',
  tab_closed: 'after the last tab was closed',
  connection_lost: 'because the connection was lost',
  admin: 'by an admin',
  app_stopped: 'because the app was restarted',
}

/** What the period looked like, in one sentence, then what usually ends a connection. */
function Summary({ report, days }: { report: UsageReport; days: number }) {
  const sum = (pick: (day: UsageReport['days'][number]) => number) =>
    report.days.reduce((all, day) => all + pick(day), 0)
  const connections = sum((day) => day.sessions)
  const deploys = sum((day) => day.deployments)
  const failed = sum((day) => day.failed_deployments)
  const people = report.people.filter((item) => item.sessions).length
  const ends = (Object.keys(ENDS) as CloseReason[])
    .map((reason) => ({ count: report.closed_by[reason] ?? 0, text: ENDS[reason] }))
    .filter((item) => item.count)
    .sort((a, b) => b.count - a.count)

  return (
    <div className="max-w-3xl px-4 pt-4">
      <p>
        In the last {days} days, <Strong>{plural(people, 'person', 'people')}</Strong> made{' '}
        <Strong>{plural(connections, 'connection')}</Strong> and started <Strong>{plural(deploys, 'deploy')}</Strong>
        {failed > 0 && (
          <>
            , of which <Strong>{failed}</Strong> failed
          </>
        )}
        .
      </p>
      {ends.length > 0 && (
        <p className="text-muted">Connections closed: {list(ends.map((item) => `${item.count} ${item.text}`))}.</p>
      )}
    </div>
  )
}

const Strong = ({ children }: { children: ReactNode }) => <span className="font-semibold">{children}</span>

function hours(seconds: number) {
  if (seconds < 3600) return `${seconds ? Math.max(1, Math.round(seconds / 60)) : 0} min`
  return `${(seconds / 3600).toFixed(seconds < 36_000 ? 1 : 0)} h`
}

function Count({ value, bad }: { value: number; bad?: boolean }) {
  return (
    <span role="cell" className={cx(right, 'tabular-nums @max-3xl:hidden', bad && value > 0 && 'text-red')}>
      {value || <Nil />}
    </span>
  )
}

/** The numbers as words, for screens too narrow for the columns. */
function Narrow({ children }: { children: ReactNode }) {
  return <span className="col-span-2 hidden text-xs text-muted @max-3xl:block">{children}</span>
}
