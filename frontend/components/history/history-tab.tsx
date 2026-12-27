'use client'

import { cx } from '@/lib/cx'
import { invalidate } from '@/lib/resource'
import { href, type Route } from '@/lib/route'
import type { Connection, Project } from '@/lib/types'
import { Toolbar } from '../shell/toolbar'
import { Button } from '../ui/button'
import { Activity } from './activity'
import { Backups } from './backups'
import { Deployments } from './deployments'

const views = [
  { id: null, label: 'Deployments' },
  { id: 'backups', label: '.env backups' },
  { id: 'activity', label: 'Activity' },
]

export function HistoryTab({
  connection,
  project,
  route,
}: {
  connection: Connection
  project?: Project
  route: Route
}) {
  const view = views.find((item) => item.id === route.view)?.id ?? null
  const cid = connection.id
  return (
    <div className="@container min-h-0 flex-1 overflow-y-auto pb-8">
      <Toolbar>
        <nav aria-label="History sections" className="flex h-7 items-stretch rounded bg-sunken p-0.5">
          {views.map((item) => (
            <a
              key={item.label}
              href={href({ ...route, view: item.id })}
              aria-current={item.id === view ? 'page' : undefined}
              className={cx(
                'flex items-center rounded-sm px-2.5 text-xs',
                item.id === view
                  ? 'bg-surface font-medium shadow-[0_0_0_1px_var(--line-strong)] dark:bg-raised'
                  : 'text-muted hover:text-ink',
              )}
            >
              {item.label}
            </a>
          ))}
        </nav>
        <Button
          size="sm"
          variant="quiet"
          onClick={() =>
            [`c/${cid}/deployments`, `c/${cid}/backups/`, `c/${cid}/audit`].forEach((prefix) => invalidate(prefix))
          }
        >
          Read again
        </Button>
      </Toolbar>
      {view === null && <Deployments connection={connection} />}
      {view === 'backups' && <Backups connection={connection} project={project} />}
      {view === 'activity' && <Activity connection={connection} />}
    </div>
  )
}
