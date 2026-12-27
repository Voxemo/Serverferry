'use client'

import { useState, type ReactNode } from 'react'
import { adminApi, adminKeys } from '@/lib/admin-api'
import { setParams, type AdminRoute } from '@/lib/admin-route'
import type { AdminMapping, FoundMapping, FoundProject } from '@/lib/admin-types'
import { cx } from '@/lib/cx'
import { fullTime, serverName, when } from '@/lib/format'
import { invalidate, useResource } from '@/lib/resource'
import { MAPPING_SOURCE } from '@/lib/services'
import { tip } from '@/lib/tip'
import { Button } from '../ui/button'
import { ErrorNote } from '../ui/error-note'
import { useServers } from './filters'
import { MappingDialog, type MappingStart } from './mapping-dialog'
import { Confirm, FilterText, rowClass, Scroll, Table, TextButton, Waiting } from './parts'

const cols =
  'grid-cols-[minmax(150px,1fr)_minmax(220px,1.7fr)_minmax(180px,1.4fr)_minmax(110px,0.8fr)_112px_132px] @max-5xl:grid-cols-[minmax(140px,1fr)_minmax(200px,1.5fr)_minmax(170px,1.3fr)_132px] @max-3xl:grid-cols-1'
const foundCols =
  'grid-cols-[minmax(130px,0.9fr)_minmax(150px,1fr)_minmax(240px,2fr)_minmax(170px,1fr)_232px] @max-5xl:grid-cols-[minmax(120px,0.8fr)_minmax(140px,0.9fr)_minmax(200px,1.8fr)_212px] @max-3xl:grid-cols-1'

type Editing = { mapping?: AdminMapping; start?: MappingStart; found?: string | null }

export function Mapping({ route }: { route: AdminRoute }) {
  const mappings = useResource(adminKeys.mappings, adminApi.mappings)
  const found = useResource(adminKeys.foundMappings, adminApi.foundMappings)
  const servers = useServers()
  const [editing, setEditing] = useState<Editing | null>(null)
  const [deleting, setDeleting] = useState<AdminMapping | null>(null)
  const { find } = route.params
  const data = mappings.data

  const serverOf = (hostKey: string) => {
    const server = servers.find(hostKey)
    return server ? serverName(server) : hostKey
  }
  const scopeOf = (item: AdminMapping) =>
    !item.host_key
      ? 'every server'
      : item.working_dir
        ? `${item.working_dir} on ${serverOf(item.host_key)}`
        : `all projects on ${serverOf(item.host_key)}`
  const wanted = find?.toLowerCase()
  const fits = (...texts: (string | null | undefined)[]) =>
    !wanted || texts.some((text) => text?.toLowerCase().includes(wanted))
  const shown = data?.filter((item) =>
    fits(item.env_var, item.repo, item.service_name, item.display_name, item.working_dir, item.host_key && serverOf(item.host_key)),
  )
  const projects = (found.data ?? [])
    .map((project) => ({
      ...project,
      services: fits(project.project, project.working_dir, serverOf(project.host_key))
        ? project.services
        : project.services.filter((item) => fits(item.name, item.env_var, item.repo, item.own_repo)),
    }))
    .filter((project) => project.services.length)

  return (
    <>
      <div className="flex min-h-10 shrink-0 items-center gap-2 border-b px-4 py-1.5">
        <FilterText
          label="Find a mapping"
          placeholder="Find a mapping"
          value={find ?? ''}
          onChange={(text) => setParams('mapping', { find: text })}
          className="w-48!"
        />
        <Button size="sm" variant="primary" className="ml-auto" onClick={() => setEditing({})}>
          Add mapping
        </Button>
      </div>
      <Scroll>
        <Heading title="Found in the compose files">
          A mapping says which image a tag in .env belongs to. The app reads that from the image lines of each compose file,
          so usually there is nothing to do here. Use your own only when the tags should be looked up somewhere else. Is it the
          wrong compose file? Set the right one for the server under <a href="#/servers" className="text-link underline underline-offset-2">Servers</a>.
        </Heading>
        {!found.data ? (
          <Waiting resource={found}>Reading what was found</Waiting>
        ) : !projects.length ? (
          <p className="border-t border-ink px-4 py-6 text-muted">
            {wanted
              ? `Nothing found matches “${find}”.`
              : 'Nothing yet. Connect to a server and open its Services page once, then its mappings are listed here.'}
          </p>
        ) : (
          projects.map((project) => (
            <Project
              key={`${project.host_key} ${project.working_dir} ${project.project}`}
              project={project}
              server={serverOf(project.host_key)}
              onEdit={(item) => {
                const mapping = data?.find((row) => row.id === item.mapping_id)
                // A wider mapping stays as it is for the others. This project gets its own.
                if (mapping && item.mapping === 'project') setEditing({ mapping, found: item.repo })
                else
                  setEditing({
                    found: item.repo,
                    start: {
                      env_var: item.env_var!,
                      repo: item.own_repo ?? item.repo ?? '',
                      host_key: project.host_key,
                      working_dir: project.working_dir,
                    },
                  })
              }}
              onReset={(item) => setDeleting(data?.find((row) => row.id === item.mapping_id) ?? null)}
            />
          ))
        )}

        <Heading title="Your own mappings">
          They come before what was found. If several fit, the closest one counts: one project, then one server, then every
          server.
        </Heading>
        {!data ? (
          <Waiting resource={mappings}>Reading the mappings</Waiting>
        ) : !shown?.length ? (
          <p className="border-t border-ink px-4 py-6 text-muted">
            {wanted ? (
              <>
                No mapping matches “{find}”.{' '}
                <TextButton onClick={() => setParams('mapping', {})}>Show all mappings</TextButton>
              </>
            ) : (
              'None. Every tag is looked up where its compose file says.'
            )}
          </p>
        ) : (
          <Table
            label="Mappings"
            cols={cols}
            heads={[
              { text: 'Variable' },
              { text: 'Repository' },
              { text: 'Applies to' },
              { text: 'Shown as', className: '@max-5xl:hidden' },
              { text: 'Changed', className: '@max-5xl:hidden' },
              { text: 'Actions', className: 'sr-only' },
            ]}
          >
            {shown.map((item) => (
              <div role="row" key={item.id} className={cx(rowClass, cols, 'py-1')}>
                <span role="cell" className="truncate font-mono text-xs font-semibold" {...tip(item.env_var)}>
                  {item.env_var}
                </span>
                <span role="cell" className="truncate font-mono text-xs text-ink-2" {...tip(item.repo)}>
                  {item.repo}
                </span>
                <span role="cell" className="min-w-0">
                  {!item.host_key ? (
                    'Every server'
                  ) : (
                    <>
                      <span className="block truncate">{serverOf(item.host_key)}</span>
                      <span className="block truncate text-xs text-muted" {...tip(item.working_dir || undefined)}>
                        {item.working_dir ? (
                          <>
                            only <span className="font-mono">{item.working_dir}</span>
                          </>
                        ) : (
                          'all projects'
                        )}
                      </span>
                    </>
                  )}
                </span>
                <span role="cell" className="min-w-0 truncate @max-5xl:hidden">
                  {item.display_name ?? item.service_name ?? <span className="text-muted">Its service name</span>}
                </span>
                <span role="cell" className="truncate text-muted @max-5xl:hidden" {...tip(fullTime(item.updated_at))}>
                  {when(item.updated_at)}
                </span>
                <span role="cell" className="flex justify-end gap-1 @max-3xl:-ml-2.5 @max-3xl:justify-start">
                  <Button size="sm" variant="quiet" onClick={() => setEditing({ mapping: item })}>
                    Edit<span className="sr-only"> {item.env_var}</span>
                  </Button>
                  <Button size="sm" variant="quiet" onClick={() => setDeleting(item)}>
                    Delete<span className="sr-only"> {item.env_var}</span>
                  </Button>
                </span>
              </div>
            ))}
          </Table>
        )}
        {mappings.error && data && (
          <ErrorNote error={mappings.error} onRetry={() => void mappings.reload()} className="m-4" />
        )}
      </Scroll>
      {editing && (
        <MappingDialog
          {...editing}
          servers={servers.data ?? []}
          onClose={() => setEditing(null)}
        />
      )}
      {deleting && (
        <Confirm
          title={`Use the compose file again for ${deleting.env_var}`}
          action="Delete my mapping"
          onClose={() => setDeleting(null)}
          onConfirm={async () => {
            await adminApi.deleteMapping(deleting.id)
            invalidate(adminKeys.mappings)
          }}
        >
          <p>
            This deletes your mapping to <span className="font-mono text-xs">{deleting.repo}</span>, which counts for{' '}
            {scopeOf(deleting)}. Tags are then looked up where the compose file says
            {deleting.host_key ? ', unless you have a wider mapping for the same variable' : ''}.
          </p>
          <p>No tag, .env file or container changes.</p>
        </Confirm>
      )}
    </>
  )
}

function Heading({ title, children }: { title: string; children: ReactNode }) {
  return (
    <div className="max-w-3xl px-4 pt-5 pb-3">
      <h2 className="font-semibold">{title}</h2>
      <p className="mt-0.5 text-muted">{children}</p>
    </div>
  )
}

function Project({
  project,
  server,
  onEdit,
  onReset,
}: {
  project: FoundProject
  server: string
  onEdit: (item: FoundMapping) => void
  onReset: (item: FoundMapping) => void
}) {
  return (
    <section className="mb-6" aria-label={`${project.project} on ${server}`}>
      <p className="flex flex-wrap items-baseline gap-x-3 px-4 pb-1.5">
        <span className="font-medium">{project.project}</span>
        <span className="text-ink-2">{server}</span>
        <span className="min-w-0 font-mono text-xs wrap-anywhere text-muted">
          {project.config_files.join(', ') || project.working_dir}
        </span>
        <span className="ml-auto text-xs text-muted" {...tip(fullTime(project.seen_at))}>
          Last read: {when(project.seen_at)}
        </span>
      </p>
      <Table
        label={`Mappings of ${project.project}`}
        cols={foundCols}
        heads={[
          { text: 'Service' },
          { text: 'Variable in .env' },
          { text: 'Tags are looked up in' },
          { text: 'Where from', className: '@max-5xl:hidden' },
          { text: 'Actions', className: 'sr-only' },
        ]}
      >
        {project.services.map((item) => {
          const own = item.mapping !== 'compose'
          return (
            <div role="row" key={item.name} className={cx(rowClass, foundCols, 'py-1')}>
              <span role="cell" className="truncate font-medium" {...tip(item.name)}>
                {item.name}
              </span>
              <span role="cell" className="truncate font-mono text-xs" {...tip(item.env_var)}>
                {item.env_var ?? (
                  <span className="font-sans text-muted">
                    {item.tag_source === 'build' ? 'None, built on the server' : 'None, fixed tag'}
                  </span>
                )}
              </span>
              <span role="cell" className="min-w-0 font-mono text-xs" {...tip(item.image_line)}>
                <span className="block leading-5 wrap-anywhere text-ink">{(own ? item.own_repo : item.repo) ?? ''}</span>
                {own && <span className="block leading-5 wrap-anywhere text-muted line-through">{item.repo}</span>}
              </span>
              <span role="cell" className={cx('truncate @max-5xl:hidden', own ? 'font-medium' : 'text-muted')}>
                {MAPPING_SOURCE[item.mapping]}
              </span>
              <span role="cell" className="flex justify-end gap-1 @max-3xl:-ml-2.5 @max-3xl:justify-start">
                {own && item.mapping_id !== null && (
                  <Button size="sm" variant="quiet" onClick={() => onReset(item)}>
                    Use compose file<span className="sr-only"> for {item.env_var}</span>
                  </Button>
                )}
                {item.env_var && (
                  <Button size="sm" variant="quiet" onClick={() => onEdit(item)}>
                    {item.mapping === 'project' ? 'Edit' : 'Use my own'}
                    <span className="sr-only"> for {item.env_var}</span>
                  </Button>
                )}
              </span>
            </div>
          )
        })}
      </Table>
    </section>
  )
}
