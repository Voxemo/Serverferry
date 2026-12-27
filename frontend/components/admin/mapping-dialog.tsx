'use client'

import { useId, useState, type FormEvent } from 'react'
import { adminApi, adminKeys } from '@/lib/admin-api'
import { address, hostKeyOf } from '@/lib/admin-text'
import {
  ENV_VAR_PATTERN,
  SERVICE_PATTERN,
  type AdminInstance,
  type AdminMapping,
  type AdminMappingRequest,
} from '@/lib/admin-types'
import { splitImage } from '@/lib/format'
import { invalidate } from '@/lib/resource'
import { REPO_PATTERN } from '@/lib/types'
import { useAction } from '@/hooks/use-action'
import { Button } from '../ui/button'
import { Dialog } from '../ui/dialog'
import { ErrorNote } from '../ui/error-note'
import { Field } from '../ui/field'
import { SelectField } from './parts'

type Scope = 'every' | 'server' | 'project'

const SCOPES: { id: Scope; label: string; note: string }[] = [
  { id: 'every', label: 'Every server', note: 'Wherever this variable is used' },
  { id: 'server', label: 'One server', note: 'All projects on it' },
  { id: 'project', label: 'One project', note: 'One folder on one server' },
]

type Problems = Partial<Record<'env_var' | 'repo' | 'host_key' | 'working_dir' | 'service_name', string>>

/** Where an own mapping is meant to replace what a compose file says. */
export interface MappingStart {
  env_var: string
  repo: string
  host_key: string
  working_dir: string
}

export function MappingDialog({
  mapping,
  start,
  found,
  servers,
  onClose,
}: {
  mapping?: AdminMapping
  start?: MappingStart
  /** What the compose file says, if that is known. */
  found?: string | null
  servers: AdminInstance[]
  onClose: () => void
}) {
  const form = useId()
  const [scope, setScope] = useState<Scope>(
    start ? 'project' : !mapping?.host_key ? 'every' : mapping.working_dir ? 'project' : 'server',
  )
  const [draft, setDraft] = useState({
    env_var: (mapping ?? start)?.env_var ?? '',
    repo: (mapping ?? start)?.repo ?? '',
    host_key: (mapping ?? start)?.host_key ?? '',
    working_dir: (mapping ?? start)?.working_dir ?? '',
    service_name: mapping?.service_name ?? '',
    display_name: mapping?.display_name ?? '',
  })
  const [problems, setProblems] = useState<Problems>({})
  const action = useAction()

  function check(): Problems {
    const found: Problems = {}
    const { env_var, repo, host_key, working_dir, service_name } = draft
    if (!env_var.trim()) found.env_var = 'Type the variable as it is written in .env.'
    else if (!ENV_VAR_PATTERN.test(env_var.trim())) found.env_var = 'Letters, digits and _, without the value.'
    if (!repo.trim()) found.repo = 'Type the image name without its tag.'
    else if (splitImage(repo.trim()).tag !== null) found.repo = 'Without the tag, so nothing after the last colon.'
    else if (!REPO_PATTERN.test(repo.trim())) found.repo = 'This is not an image name like registry.example.com/team/api.'
    if (scope !== 'every' && !host_key) found.host_key = 'Choose the server.'
    if (scope === 'project' && !working_dir.trim().startsWith('/')) {
      found.working_dir = 'The folder with the compose file, starting with a slash.'
    }
    if (service_name.trim() && !SERVICE_PATTERN.test(service_name.trim())) {
      found.service_name = 'Service names have letters, digits, dots, dashes and _.'
    }
    return found
  }
  const set = (change: Partial<typeof draft>) => {
    setDraft({ ...draft, ...change })
    setProblems({})
  }
  const bind = (name: keyof typeof draft) => ({
    name,
    value: draft[name],
    autoComplete: 'off',
    onChange: (event: { target: { value: string } }) => set({ [name]: event.target.value }),
    error: name === 'display_name' ? undefined : problems[name],
  })
  const code = { mono: true, autoCapitalize: 'none', spellCheck: false }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (action.busy) return
    const fields = event.currentTarget.elements
    const found = check()
    setProblems(found)
    const first = Object.keys(found)[0]
    if (first) return (fields.namedItem(first) as HTMLElement | null)?.focus()
    const body: AdminMappingRequest = {
      env_var: draft.env_var.trim(),
      repo: draft.repo.trim(),
      host_key: scope === 'every' ? '' : draft.host_key,
      working_dir: scope === 'project' ? draft.working_dir.trim() : '',
      service_name: draft.service_name.trim() || null,
      display_name: draft.display_name.trim() || null,
    }
    const done = await action.run('save', () =>
      mapping ? adminApi.saveMapping(mapping.id, body) : adminApi.addMapping(body),
    )
    if (!done) return
    invalidate(adminKeys.mappings)
    onClose()
  }

  const usable = servers.filter(hostKeyOf)
  const hidden = servers.length - usable.length
  const nameOf = (server: AdminInstance) => (server.label ? `${server.label} (${address(server)})` : address(server))

  return (
    <Dialog
      title={mapping || start ? `Mapping of ${(mapping ?? start)!.env_var}` : 'Add mapping'}
      onClose={onClose}
      footer={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button type="submit" form={form} variant="primary" busy={Boolean(action.busy)}>
            {mapping || start ? 'Save mapping' : 'Add mapping'}
          </Button>
        </>
      }
    >
      <form id={form} onSubmit={submit} noValidate className="grid gap-4">
        <Field
          label="Variable in .env"
          placeholder="API_TAG"
          autoFocus={!mapping && !start}
          {...code}
          {...bind('env_var')}
        />
        <Field
          label="Look up tags in"
          placeholder="registry.example.com/team/api"
          autoFocus={Boolean(start)}
          note={
            <>
              {found && (
                <>
                  The compose file has <span className="font-mono">{found}</span>.{' '}
                </>
              )}
              Docker keeps pulling what the compose file has, so use this only for a copy of the same images.
            </>
          }
          {...code}
          {...bind('repo')}
        />
        <fieldset>
          <legend className="mb-1 font-medium">Applies to</legend>
          <div className="grid gap-px overflow-hidden rounded border border-control bg-line">
            {SCOPES.map((item) => (
              <label
                key={item.id}
                className="flex min-h-8 items-center gap-2.5 bg-surface px-2.5 hover:bg-hover has-checked:bg-sunken"
              >
                <input
                  type="radio"
                  name="scope"
                  checked={scope === item.id}
                  onChange={() => {
                    setScope(item.id)
                    setProblems({})
                  }}
                  className="size-3.5 accent-accent"
                />
                <span className="font-medium">{item.label}</span>
                <span className="truncate text-xs text-muted">{item.note}</span>
              </label>
            ))}
          </div>
        </fieldset>
        {scope !== 'every' && (
          <SelectField
            label="Server"
            name="host_key"
            value={draft.host_key}
            error={problems.host_key}
            note={hidden > 0 ? 'A server needs a known IP address first. Missing one? Connect to it once, then it is listed here.' : undefined}
            onChange={(event) => {
              const next = usable.find((item) => hostKeyOf(item) === event.target.value)
              set({
                host_key: event.target.value,
                working_dir: draft.working_dir || next?.project_dir || '',
              })
            }}
          >
            <option value="">Choose a server</option>
            {usable.map((item) => (
              <option key={`${item.host}:${item.port}`} value={hostKeyOf(item)!}>
                {nameOf(item)}
              </option>
            ))}
            {draft.host_key && !usable.some((item) => hostKeyOf(item) === draft.host_key) && (
              <option value={draft.host_key}>{draft.host_key}</option>
            )}
          </SelectField>
        )}
        {scope === 'project' && (
          <Field
            label="Project folder"
            placeholder="/opt/shop"
            note="The folder with the compose file, as the Services page shows it."
            {...code}
            {...bind('working_dir')}
          />
        )}
        <div className="grid grid-cols-2 items-start gap-3 max-sm:grid-cols-1">
          <Field
            label="Only for the service"
            placeholder="api"
            note="Optional. When several services use the variable."
            {...code}
            {...bind('service_name')}
          />
          <Field label="Shown as" placeholder="API" note="Optional. A friendlier name." maxLength={80} {...bind('display_name')} />
        </div>
        {action.error && <ErrorNote error={action.error} />}
      </form>
    </Dialog>
  )
}
