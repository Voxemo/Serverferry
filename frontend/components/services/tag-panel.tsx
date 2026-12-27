'use client'

import { useEffect, useRef } from 'react'
import { list } from '@/lib/format'
import { picksKey, tied, unpick, usePicks } from '@/lib/picks'
import type { Route } from '@/lib/route'
import { canChangeTag, groupTagLine, statusOf, tagLine } from '@/lib/services'
import { tip } from '@/lib/tip'
import type { Connection, NameConflict, Project, Service, ServiceStatusInfo } from '@/lib/types'
import { Button, IconButton } from '../ui/button'
import { ContainerId } from '../ui/copy-value'
import { ChevronIcon, CloseIcon } from '../ui/icons'
import { Status } from '../ui/status'
import { TagChange } from '../ui/tag-change'
import { MappingInfo } from './mapping-info'
import { TagEditor } from './tag-editor'

/** The choice of a tag, for one service or for all that share it, while the table stays in view. */
export function TagPanel({
  connection,
  project,
  route,
  service,
  infoOf,
  services,
  conflict,
  lock,
  onUseProject,
  onClose,
}: {
  connection: Connection
  project: Project
  route: Route
  service: Service
  infoOf: (service: Service) => ServiceStatusInfo | undefined
  services: Service[]
  conflict: NameConflict | null
  lock: string | null
  onUseProject: (project: Project) => void
  onClose: () => void
}) {
  const key = picksKey(connection, project.id)
  const picks = usePicks(key)
  const editable = canChangeTag(service)
  const envVar = service.env_var
  const pick = editable && envVar ? picks.tags[envVar] : undefined
  const group = [service, ...services.filter((item) => service.shares_tag_with.includes(item.name))]
  const shared = group.length > 1
  const names = list(group.map((item) => item.display_name))
  const { line, same } = groupTagLine(group, pick)

  const root = useRef<HTMLElement>(null)
  // Give the focus back to the control that opened the panel.
  useEffect(() => {
    const opener = document.querySelector<HTMLElement>('[data-opens-panel][aria-expanded="true"]')
    if (!root.current?.contains(document.activeElement)) root.current?.focus()
    return () => {
      const lost = !document.activeElement || document.activeElement === document.body
      if (lost && opener?.isConnected) opener.focus({ preventScroll: true })
    }
  }, [])

  return (
    <aside
      ref={root}
      tabIndex={-1}
      aria-label={`${editable ? 'Change tag of' : 'Details of'} ${names}`}
      onKeyDown={(event) => {
        if (event.key === 'Escape' && !event.defaultPrevented) onClose()
      }}
      className="enter-side flex w-[400px] shrink-0 flex-col border-l bg-surface max-xl:absolute max-xl:inset-y-0 max-xl:right-0 max-xl:z-20 max-xl:shadow-float max-sm:fixed max-sm:inset-0 max-sm:z-40 max-sm:w-auto"
    >
      <header className="flex items-start gap-3 px-4 pt-3">
        <div className="min-w-0 flex-1">
          <h2 className="truncate font-display text-lg font-semibold">
            {shared ? `One tag for ${group.length} services` : service.display_name}
          </h2>
          <p className="truncate font-mono text-xs text-muted" {...tip(service.repo)}>
            {service.repo ?? 'no image name'}
          </p>
        </div>
        <IconButton label="Close" onClick={onClose} className="-mr-2">
          <CloseIcon />
        </IconButton>
      </header>

      <div className="mt-3 border-y bg-bg px-4 py-3">
        <div className="flex min-h-7 items-center gap-3">
          <div className="min-w-0 flex-1">
            <TagChange {...line} size="lg" wrap />
          </div>
          {pick && envVar && (
            <Button size="sm" variant="quiet" className="-mr-2" onClick={() => unpick(key, [envVar], tied(service))}>
              Undo
            </Button>
          )}
        </div>
        {shared && (
          <p className="mt-1 text-ink-2">
            Change it once and {group.length === 2 ? 'both services' : `all ${group.length} services`} change. They read
            the same line in .env: <span className="font-mono text-xs font-medium wrap-anywhere">{envVar}</span>
          </p>
        )}
        {!shared && <State service={service} info={infoOf(service)} picked={Boolean(pick)} className="mt-1.5" />}
      </div>

      {shared ? (
        // With many services this scrolls by itself, so the list of tags keeps its place.
        <ul aria-label="Services with this tag" className="max-h-[36%] shrink-0 overflow-y-auto">
          {group.map((item) => (
            <li key={item.name}>
              <details className="group/service border-b">
                <summary className="flex min-h-9 list-none items-center gap-2 px-4 hover:bg-hover [&::-webkit-details-marker]:hidden">
                  <ChevronIcon className="shrink-0 -rotate-90 text-muted transition-transform duration-100 group-open/service:rotate-0" />
                  <span className="truncate font-medium">{item.display_name}</span>
                  {!same && <TagChange {...tagLine(item, pick)} size="sm" />}
                  <Status tone={statusOf(item, infoOf(item)).tone} className="ml-auto max-w-[60%] text-xs">
                    {statusOf(item, infoOf(item)).label}
                  </Status>
                </summary>
                <State service={item} info={infoOf(item)} className="px-4 pb-2" />
                <div className="border-t [&>details]:border-b-0">
                  <MappingInfo connection={connection} project={project} service={item} />
                </div>
              </details>
            </li>
          ))}
        </ul>
      ) : (
        <MappingInfo key={service.name} connection={connection} project={project} service={service} />
      )}

      <div className="flex min-h-0 flex-1 flex-col gap-3 overflow-y-auto px-4 pt-3 pb-4">
        {editable && new Set(group.map((item) => item.repo)).size > 1 && (
          <p className="text-xs text-muted">
            These services use different images. The list has the tags of{' '}
            <span className="font-medium">{service.display_name}</span>. Before anything is changed, the app checks that
            the tag exists for the others too.
          </p>
        )}
        {editable ? (
          <TagEditor {...{ connection, project, route, service, conflict, lock, pick, onUseProject, onClose }} />
        ) : (
          <WhyFixed service={service} project={project} />
        )}
      </div>
    </aside>
  )
}

/** What one service does now, and its containers. */
function State({
  service,
  info,
  picked,
  className,
}: {
  service: Service
  info: ServiceStatusInfo | undefined
  /** Its new tag is only picked, so the state of the old one says nothing. */
  picked?: boolean
  className?: string
}) {
  const status = picked
    ? { label: 'Picked, not saved', tone: 'idle' as const, help: undefined }
    : statusOf(service, info)
  return (
    <div className={className}>
      <Status tone={status.tone}>{status.label}</Status>
      {!picked && status.help && <p className="pl-[18px] text-xs text-muted">{status.help}</p>}
      {!picked && info?.message && info.message !== status.help && (
        <p className="pl-[18px] text-xs break-words text-muted">{info.message}</p>
      )}
      {service.containers.map((container) => (
        <p key={container.id} className="flex items-center gap-2 pl-[18px] text-xs text-muted">
          <ContainerId id={container.id} />
          <span className="truncate">{container.status_text}</span>
        </p>
      ))}
    </div>
  )
}

function WhyFixed({ service, project }: { service: Service; project: Project }) {
  const file = <code className="font-mono text-xs wrap-anywhere">{project.config_files[0] ?? project.working_dir}</code>
  if (service.tag_source === 'build') {
    return (
      <p className="text-ink-2">
        This image is built on the server from the source folder named in {file}, so there is no tag to choose. Rebuild
        runs the build again with the code that is there now.
      </p>
    )
  }
  return (
    <div className="grid gap-2 text-ink-2">
      <p>
        The tag is written directly in {file}. Only tags that come from .env can be changed here. You can still pull and
        restart the service.
      </p>
      <p>To manage it here, put a variable in the compose file and its value in .env:</p>
      <pre className="overflow-x-auto rounded border px-2.5 py-1.5 font-mono text-xs leading-5">
        {`image: ${service.repo ?? 'repository'}:\${${service.name.toUpperCase().replace(/[^A-Z0-9]/g, '_')}_TAG}`}
      </pre>
    </div>
  )
}
