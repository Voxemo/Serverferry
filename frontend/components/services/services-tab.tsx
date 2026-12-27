'use client'

import { useEffect, useMemo, useRef, useState } from 'react'
import { api } from '@/lib/api'
import { ago, plural, serverName } from '@/lib/format'
import { clearPicks, picksKey, select, tied, toChanges, unpick, usePicks } from '@/lib/picks'
import { keys, useResource } from '@/lib/resource'
import { navigate, type Route } from '@/lib/route'
import { isUp, sortServices, statusOf, type RowAction } from '@/lib/services'
import { openRegistryLogin } from '@/lib/terminals'
import { tip } from '@/lib/tip'
import type { Connection, ContainerSummary, Project, Service, ServiceAction, ServiceStatusInfo } from '@/lib/types'
import { useAction } from '@/hooks/use-action'
import { useContainerShell } from '@/hooks/use-container-shell'
import { useLock } from '@/hooks/use-lock'
import { useNow } from '@/hooks/use-now'
import { DownDialog } from '../containers/down-dialog'
import { Toolbar } from '../shell/toolbar'
import { Button } from '../ui/button'
import { ErrorNote, Notice } from '../ui/error-note'
import { inputClass } from '../ui/field'
import { HelpLink } from '../ui/help-link'
import { Mark } from '../ui/status'
import { DeployDialog, type DeployPlan } from './deploy-dialog'
import { NameConflictNotice } from './name-conflict'
import { PendingBar } from './pending-bar'
import { ServiceActionDialog, type ActionPlan } from './service-action-dialog'
import { ServiceMenu } from './service-menu'
import { ServicesTable, TableSkeleton } from './services-table'
import { TagPanel } from './tag-panel'
import { UnmappedVars } from './unmapped-vars'
import { LocationDialog, LocationLine } from './location'

export function ServicesTab({
  connection,
  project,
  projects,
  route,
  onChangeProject,
}: {
  connection: Connection
  project: Project
  projects: Project[]
  route: Route
  onChangeProject: (project: Project) => void
}) {
  const cid = connection.id
  const pid = project.id
  const view = useResource(keys.services(cid, pid), () => api.services(cid, pid))
  const status = useResource(keys.status(cid, pid), (refresh) => api.status(cid, pid, refresh))
  const key = picksKey(connection, pid)
  const picks = usePicks(key)
  const lock = useLock(connection)
  const login = useAction()
  const shell = useContainerShell(connection, route)

  const [query, setQuery] = useState('')
  const [open, setOpen] = useState<string | null>(null)
  const [plan, setPlan] = useState<DeployPlan | null>(null)
  const [acting, setActing] = useState<ActionPlan | null>(null)
  const [moving, setMoving] = useState(false)
  const [down, setDown] = useState(false)
  const filter = useRef<HTMLInputElement>(null)

  // Rows are ordered when statuses first arrive and when asked to check again, not while you work.
  const [ordered, setOrdered] = useState<ServiceStatusInfo[] | undefined>(status.data)
  if (!ordered && status.data) setOrdered(status.data)

  const services = useMemo(() => view.data?.services ?? [], [view.data])
  const shown = useMemo(() => {
    const words = query.toLowerCase().split(/\s+/).filter(Boolean)
    // One that shares its tag brings the others along: what is done to the tag is done to all of them.
    const matching = services.filter((service) => {
      const text = [service.name, service.display_name, service.repo, service.tag, service.env_var]
        .join(' ')
        .toLowerCase()
      return words.every((word) => text.includes(word))
    })
    const names = new Set(matching.flatMap(tied))
    return sortServices(services, ordered).filter((service) => names.has(service.name))
  }, [services, ordered, query])

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      const target = event.target as HTMLElement
      if (event.key !== '/' || event.ctrlKey || event.metaKey || document.querySelector('dialog[open]')) return
      if (target.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(target.tagName)) return
      event.preventDefault()
      filter.current?.focus()
    }
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [])

  const infoOf = (service: Service) => status.data?.find((info) => info.service === service.name)
  const attention = services.filter((service) => statusOf(service, infoOf(service)).rank < 7).length
  const stopped = services.filter((service) => infoOf(service)?.status === 'stopped').length
  const finished = services.filter((service) => infoOf(service)?.status === 'finished').length
  const byName = (names: string[]) => services.filter((service) => names.includes(service.name))
  const opened = services.find((service) => service.name === open)

  function act(service: Service, action: RowAction) {
    if (action === 'login') {
      void login.run('login', () => openRegistryLogin(cid, service.repo, project.working_dir, route))
      return
    }
    if (action === 'start') return setActing({ action, services: [service] })
    const pick = service.env_var ? picks.tags[service.env_var] : undefined
    setPlan({
      kind: 'deploy',
      action,
      services: byName(tied(service)),
      changes: pick && service.env_var ? [{ env_var: service.env_var, tag: pick }] : [],
    })
  }

  const showLogs = (container: ContainerSummary) =>
    navigate({ ...route, tab: 'containers', view: null, logs: container.name })

  function actOnSelected(action: ServiceAction) {
    const chosen = byName(picks.selected)
    setActing({ action, services: action === 'start' ? chosen.filter((item) => !isUp(item)) : chosen.filter(isUp) })
  }

  function planSelected() {
    const chosen = byName(picks.selected)
    const vars = new Set(chosen.map((service) => service.env_var))
    setPlan({
      kind: 'deploy',
      action: 'deploy',
      services: chosen,
      changes: toChanges(picks.tags).filter((change) => vars.has(change.env_var)),
    })
  }

  async function checkAgain() {
    await Promise.all([view.reload(), status.reload()])
    setOrdered(undefined)
  }

  const location = <LocationLine connection={connection} project={project} route={route} onChange={() => setMoving(true)} />
  const locationDialog = moving && (
    <LocationDialog
      connection={connection}
      project={project}
      projects={projects}
      onChoose={(next) => {
        setMoving(false)
        if (next.id === project.id) void checkAgain()
        onChangeProject(next)
      }}
      onClose={() => setMoving(false)}
    />
  )

  if (!view.data) {
    return (
      <div className="@container min-h-0 flex-1 overflow-y-auto">
        {location}
        {view.error ? (
          <div className="mx-auto w-full max-w-lg px-4 pt-[7vh]">
            <ErrorNote error={view.error} onRetry={() => void view.reload()}>
              <Button size="sm" onClick={() => setMoving(true)}>
                Change folder
              </Button>
            </ErrorNote>
          </div>
        ) : (
          <TableSkeleton />
        )}
        {locationDialog}
      </div>
    )
  }
  const { env, unmapped, name_conflict: conflict } = view.data

  return (
    <div className="flex min-h-0 flex-1">
      <Toolbar>
        <input
          ref={filter}
          type="search"
          value={query}
          onChange={(event) => setQuery(event.target.value)}
          onKeyDown={(event) => {
            if (event.key !== 'Escape') return
            setQuery('')
            event.currentTarget.blur()
          }}
          aria-label="Filter services"
          aria-keyshortcuts="/"
          {...tip('Press / to come here')}
          placeholder="Filter services"
          className={`${inputClass} h-7! w-32! max-md:w-0! xl:w-44! max-md:flex-1`}
        />
        <Button
          size="sm"
          variant="quiet"
          busy={status.loading && Boolean(status.data)}
          onClick={() => void checkAgain()}
        >
          <span>
            Check<span className="max-sm:sr-only"> again</span>
          </span>
        </Button>
        <Button
          size="sm"
          blocked={lock || (!services.some((service) => service.containers.length) && 'this project has no containers')}
          onClick={() => setDown(true)}
        >
          <span>
            Take down<span className="max-sm:sr-only"> all</span>
          </span>
        </Button>
        <Button
          size="sm"
          variant="primary"
          blocked={lock}
          onClick={() => setPlan({ kind: 'deploy_all', action: 'deploy', services, changes: toChanges(picks.tags) })}
        >
          <span>
            Deploy all<span className="max-xl:sr-only"> to {serverName(connection)}</span>
          </span>
        </Button>
      </Toolbar>

      <div className="flex min-w-0 flex-1 flex-col">
        <div className="@container min-h-0 flex-1 overflow-y-auto">
          {location}
          <div className="flex min-h-9 flex-wrap items-center justify-between gap-x-6 px-4 py-2 text-muted">
            <Summary
              attention={attention}
              stopped={stopped}
              finished={finished}
              total={services.length}
              checked={status.at}
              loading={!status.data && status.loading}
            />
            <span className="flex gap-4">
              {status.data?.some((info) => info.status === 'login_required') && (
                <HelpLink to="registry-login">How to log in to a registry</HelpLink>
              )}
              <HelpLink to="statuses">What the statuses mean</HelpLink>
            </span>
          </div>

          <div className="grid gap-2 px-4 empty:hidden [&>:last-child]:mb-3">
            {status.error && (
              <ErrorNote error={status.error} onRetry={() => void status.reload()} retryLabel="Check again" />
            )}
            {login.error && <ErrorNote error={login.error} />}
            {shell.error && <ErrorNote error={shell.error} />}
            {conflict && (
              <NameConflictNotice
                connection={connection}
                project={project}
                conflict={conflict}
                onUse={onChangeProject}
              />
            )}
            {!env.exists && (
              <Notice
                tone="action"
                action={
                  <Button size="sm" onClick={() => setMoving(true)}>
                    Change
                  </Button>
                }
              >
                There is no file at <code className="font-mono text-xs wrap-anywhere">{env.path}</code>. If your .env is
                somewhere else, choose it. Otherwise saving a tag creates it here.
              </Notice>
            )}
            {env.warnings.map((warning) => (
              <Notice key={warning} tone="action">
                {warning}
              </Notice>
            ))}
          </div>

          <ServicesTable
            services={shown}
            infoOf={infoOf}
            picks={picks}
            open={open}
            lock={lock}
            busyLogin={login.busy !== null}
            onSelect={(names, on) => select(key, names, on)}
            onOpen={(service) => setOpen(open === service.name ? null : service.name)}
            onAction={act}
            onLogs={showLogs}
            menu={(service) => (
              <ServiceMenu
                connection={connection}
                service={service}
                lock={lock}
                onLogs={showLogs}
                onShell={shell.openShell}
                onPsql={shell.openPsql}
                onAction={(item, action) => setActing({ action, services: [item] })}
              />
            )}
            onUndo={(service) => service.env_var && unpick(key, [service.env_var], tied(service))}
          />
          {!shown.length && (
            <div className="px-4 py-8 text-muted">
              {services.length ? (
                <>
                  No service matches “{query}”.{' '}
                  <button
                    type="button"
                    className="font-medium text-link underline underline-offset-2"
                    onClick={() => setQuery('')}
                  >
                    Clear the filter
                  </button>
                </>
              ) : (
                `The compose file in ${project.working_dir} defines no services.`
              )}
            </div>
          )}
          {unmapped.length > 0 && (
            <UnmappedVars project={project} unmapped={unmapped} />
          )}
        </div>
        <PendingBar
          connection={connection}
          project={project}
          services={services}
          picks={picks}
          up={byName(picks.selected).filter(isUp).length}
          lock={lock}
          onAction={actOnSelected}
          onDeploy={planSelected}
          onDiscard={() => clearPicks(key)}
        />
      </div>

      {opened && (
        <TagPanel
          key={opened.name}
          connection={connection}
          project={project}
          route={route}
          service={opened}
          infoOf={infoOf}
          services={services}
          conflict={conflict}
          lock={lock}
          onUseProject={onChangeProject}
          onClose={() => setOpen(null)}
        />
      )}
      {locationDialog}
      {shell.dialog}
      {down && <DownDialog connection={connection} project={project} onClose={() => setDown(false)} />}
      {acting && (
        <ServiceActionDialog
          connection={connection}
          project={project}
          plan={acting}
          lock={lock}
          onClose={() => setActing(null)}
        />
      )}
      {plan && (
        <DeployDialog
          connection={connection}
          project={project}
          plan={plan}
          infoOf={infoOf}
          envSha={env.sha256}
          conflict={conflict}
          lock={lock}
          onUseProject={onChangeProject}
          onClose={() => setPlan(null)}
        />
      )}
    </div>
  )
}

function Summary({
  attention,
  stopped,
  finished,
  total,
  checked,
  loading,
}: {
  attention: number
  stopped: number
  finished: number
  total: number
  checked: number
  loading: boolean
}) {
  const now = useNow(10_000)
  return (
    <p className="flex items-center gap-2">
      <Mark tone={attention ? 'action' : loading || stopped ? 'idle' : 'ok'} />
      <span>
        <span className="font-medium text-ink">
          {attention
            ? `${attention} of ${plural(total, 'service')} need${attention === 1 ? 's' : ''} attention`
            : loading
              ? plural(total, 'service')
              : stopped
                ? `${stopped} of ${plural(total, 'service')} stopped`
                : finished
                  ? `${total - finished} of ${plural(total, 'service')} running and up to date, ${finished} finished`
                  : total === 1
                    ? '1 service, up to date'
                    : `All ${total} services up to date`}
        </span>
        {loading ? ', checking the registry' : checked ? `, checked ${ago(checked, Math.max(now, checked))}` : ''}
      </span>
    </p>
  )
}
