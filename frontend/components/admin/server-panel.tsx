'use client'

import { useEffect, useRef, useState, type FormEvent, type ReactNode } from 'react'
import { adminApi, adminKeys } from '@/lib/admin-api'
import { address, ENVIRONMENTS, hostKeyOf, resolvePath } from '@/lib/admin-text'
import type { AdminInstance, AdminInstanceRequest } from '@/lib/admin-types'
import { plural, serverName, when } from '@/lib/format'
import { invalidate } from '@/lib/resource'
import { PROJECT_NAME_PATTERN, USERNAME_PATTERN, type Environment } from '@/lib/types'
import { useAction } from '@/hooks/use-action'
import { Button, IconButton } from '../ui/button'
import { CopyButton } from '../ui/copy-button'
import { ErrorNote } from '../ui/error-note'
import { Checkbox, Field } from '../ui/field'
import { CloseIcon } from '../ui/icons'
import { Confirm, SelectField, TextArea, TextButton } from './parts'

interface Draft {
  host: string
  port: string
  label: string
  environment: Environment
  location: string
  default_username: string
  project_dir: string
  env_path: string
  compose_file: string
  project_name: string
  notes: string
  enabled: boolean
}

const draftOf = (server?: AdminInstance): Draft => ({
  host: server?.host ?? '',
  port: String(server?.port ?? 22),
  label: server?.label ?? '',
  environment: server?.environment ?? 'other',
  location: server?.location ?? '',
  default_username: server?.default_username ?? '',
  project_dir: server?.project_dir ?? '',
  env_path: server?.env_path ?? '',
  compose_file: server?.compose_file ?? '',
  project_name: server?.project_name ?? '',
  notes: server?.notes ?? '',
  enabled: server?.enabled ?? true,
})

type Problems = Partial<Record<keyof Draft, string>>

function check(draft: Draft, servers: AdminInstance[], isNew: boolean): Problems {
  const found: Problems = {}
  const host = draft.host.trim().toLowerCase()
  if (isNew) {
    if (!host) found.host = 'Type the host name or IP address of the server.'
    else if (/^\S+:\d+$/.test(host) && host.split(':').length === 2) found.host = 'Put the port in its own field.'
    else if (/[\s/@]/.test(host)) found.host = 'Only the name or IP address, without a user name or a path.'
    else if (servers.some((item) => item.registered && item.host === host && String(item.port) === draft.port.trim())) {
      found.host = 'This server is already in the list.'
    }
    if (!/^\d{1,5}$/.test(draft.port.trim()) || +draft.port < 1 || +draft.port > 65535) {
      found.port = 'A number from 1 to 65535.'
    }
  }
  const user = draft.default_username.trim()
  if (user && !USERNAME_PATTERN.test(user)) found.default_username = 'SSH user names have no spaces or special characters.'
  const folder = draft.project_dir.trim()
  if (folder && !folder.startsWith('/')) found.project_dir = 'Start with a slash, like /opt/shop.'
  else if (/\/(docker-)?compose[^/]*\.ya?ml$/.test(folder)) found.project_dir = 'The folder, without the compose file.'
  if (draft.env_path.trim() && !folder) found.project_dir = 'Fill this in too when you set a .env location.'
  if (draft.compose_file.trim() && !folder) found.project_dir = 'Fill this in too when you set a compose file.'
  const name = draft.project_name.trim()
  if (name && !PROJECT_NAME_PATTERN.test(name)) {
    found.project_name = 'Small letters, digits, - and _ only, starting with a letter or digit.'
  }
  return found
}

/** Adds or edits one server while the list stays in view. */
export function ServerPanel({
  server,
  servers,
  onChanged,
  onClose,
  onDone,
}: {
  server?: AdminInstance
  servers: AdminInstance[]
  onChanged: (changed: boolean) => void
  onClose: () => void
  /** Saved: show this server. Removed: show none. */
  onDone: (server?: AdminInstance) => void
}) {
  const isNew = !server
  const [original] = useState(() => draftOf(server))
  const [draft, setDraft] = useState(original)
  const [problems, setProblems] = useState<Problems>({})
  const [alsoClose, setAlsoClose] = useState(true)
  const [asking, setAsking] = useState<'forget' | 'remove' | null>(null)
  const [saved, setSaved] = useState(false)
  const action = useAction()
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

  const set = (change: Partial<Draft>) => {
    const next = { ...draft, ...change }
    setDraft(next)
    setSaved(false)
    onChanged((Object.keys(next) as (keyof Draft)[]).some((name) => next[name] !== original[name]))
    if (Object.keys(problems).length) setProblems(check(next, servers, isNew))
  }
  const bind = (name: Exclude<keyof Draft, 'enabled' | 'environment'>) => ({
    name,
    value: draft[name],
    onChange: (event: { target: { value: string } }) => set({ [name]: event.target.value }),
    error: problems[name],
  })

  const folder = draft.project_dir.trim().replace(/(.)\/+$/, '$1')
  const env = resolvePath(folder, draft.env_path.trim())
  const files = draft.compose_file.split(',').map((file) => file.trim()).filter(Boolean)
  const open = server?.open_now ?? 0
  const turningOff = open > 0 && !draft.enabled

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (action.busy) return
    const form = event.currentTarget
    const found = check(draft, servers, isNew)
    setProblems(found)
    const first = Object.keys(found)[0]
    if (first) return (form.elements.namedItem(first) as HTMLElement | null)?.focus()
    const text = (value: string) => value.trim() || null
    const body: AdminInstanceRequest = {
      label: text(draft.label),
      environment: draft.environment,
      location: text(draft.location),
      notes: text(draft.notes),
      default_username: text(draft.default_username),
      project_dir: text(draft.project_dir),
      env_path: text(draft.env_path),
      compose_file: text(draft.compose_file),
      project_name: text(draft.project_name),
      enabled: draft.enabled,
    }
    const result = await action.run('save', async () => {
      const next = await adminApi.saveInstance(draft.host.trim(), Number(draft.port), body)
      const key = hostKeyOf(next)
      if (turningOff && alsoClose && key) {
        const sessions = await adminApi.sessions({ open: true, host_key: key, limit: 200 })
        await Promise.all(sessions.items.map((item) => adminApi.closeSession(item.id)))
      }
      return next
    })
    invalidate(adminKeys.instances)
    invalidate('admin/sessions')
    if (!result) return
    onChanged(false)
    // A new server opens as itself; an existing one stays as it is, now saved.
    if (isNew || !server.registered) onDone(result)
    else setSaved(true)
  }

  const title = isNew ? 'Add server' : serverName(server)
  return (
    <aside
      ref={root}
      tabIndex={-1}
      aria-label={isNew ? title : `Settings of ${title}`}
      onKeyDown={(event) => {
        if (event.key === 'Escape' && !event.defaultPrevented && !asking) onClose()
      }}
      className="enter-side flex w-[420px] shrink-0 flex-col border-l bg-surface max-xl:absolute max-xl:inset-y-0 max-xl:right-0 max-xl:z-20 max-xl:shadow-float max-sm:fixed max-sm:inset-0 max-sm:z-40 max-sm:w-auto"
    >
      <header className="flex items-start gap-3 border-b px-4 pt-3 pb-2.5">
        <div className="min-w-0 flex-1">
          <h2 className="truncate font-display text-lg font-semibold">{title}</h2>
          <p className="truncate text-xs text-muted">
            {isNew ? (
              'It appears in everyone’s list of servers.'
            ) : (
              <>
                <span className="font-mono">{address(server)}</span>
                {server.ip && server.ip !== server.host && <span className="font-mono">, {server.ip}</span>}
              </>
            )}
          </p>
        </div>
        <IconButton label="Close" onClick={onClose} className="-mr-2">
          <CloseIcon />
        </IconButton>
      </header>

      <form onSubmit={submit} noValidate className="flex min-h-0 flex-1 flex-col">
        <div className="min-h-0 flex-1 overflow-y-auto px-4 pt-4 pb-6">
          <div className="grid gap-4">
            {server && !server.registered && (
              <p className="text-ink-2">
                {server.last_connected_at
                  ? `Someone connected here on their own, last ${when(server.last_connected_at)}.`
                  : 'Someone typed this address on their own.'}{' '}
                Saving registers it.
              </p>
            )}
            {isNew && (
              <div className="grid grid-cols-[minmax(0,1fr)_84px] items-start gap-3">
                <Field
                  label="Host or IP address"
                  mono
                  autoFocus
                  autoCapitalize="none"
                  autoComplete="off"
                  spellCheck={false}
                  placeholder="10.20.0.14"
                  {...bind('host')}
                />
                <Field label="SSH port" mono inputMode="numeric" {...bind('port')} />
              </div>
            )}
            <Field
              label="Name"
              maxLength={60}
              placeholder="web-1"
              note="Shown instead of the address everywhere."
              {...bind('label')}
            />
            <div className="grid grid-cols-2 items-start gap-3">
              <SelectField
                label="Environment"
                value={draft.environment}
                onChange={(event) => set({ environment: event.target.value as Environment })}
              >
                {Object.entries(ENVIRONMENTS).map(([id, label]) => (
                  <option key={id} value={id}>
                    {label}
                  </option>
                ))}
              </SelectField>
              <Field label="Location" maxLength={120} placeholder="Mumbai, rack 4" {...bind('location')} />
            </div>
            {draft.environment === 'production' && (
              <p className="-mt-2.5 text-xs text-muted">
                Production servers are marked on every page and in every deploy dialog.
              </p>
            )}
            <Field
              label="SSH user to suggest"
              mono
              autoCapitalize="none"
              autoComplete="off"
              spellCheck={false}
              maxLength={64}
              note="Filled in on the connect page. People can change it."
              {...bind('default_username')}
            />
          </div>

          <Part title="Where the app works">
            <Field
              label="Project folder"
              mono
              autoCapitalize="none"
              autoComplete="off"
              spellCheck={false}
              placeholder="/opt/shop"
              note="The app goes here after sudo su. Leave empty to let it find the projects that run on the server."
              {...bind('project_dir')}
            />
            <Field
              label=".env location"
              mono
              autoCapitalize="none"
              autoComplete="off"
              spellCheck={false}
              placeholder=".env"
              note="Leave empty for .env inside the project folder. Can be relative to that folder, or start with a slash."
              {...bind('env_path')}
            />
            <Field
              label="Compose file"
              mono
              autoCapitalize="none"
              autoComplete="off"
              spellCheck={false}
              placeholder="docker-compose.yml"
              note="The file the services and mappings are read from. Leave empty for docker-compose.yml, or what already runs. Several: with commas, in the order of -f."
              {...bind('compose_file')}
            />
            <Field
              label="Default project name"
              mono
              autoCapitalize="none"
              autoComplete="off"
              spellCheck={false}
              maxLength={63}
              placeholder="worked out automatically"
              note="Optional, for docker compose -p. Only used for a folder without containers whose compose file and .env give no name. Leave empty to let the app work it out."
              {...bind('project_name')}
            />
            {folder.startsWith('/') && env && (
              <div className="overflow-x-auto rounded border bg-bg px-3 py-2 font-mono text-xs leading-5">
                <p className="mb-1 font-sans text-muted">What the app does after login</p>
                <p className="whitespace-nowrap">
                  <Prompt>$</Prompt>sudo su
                </p>
                <p className="whitespace-nowrap">
                  <Prompt>#</Prompt>cd {folder}
                </p>
                <p className="whitespace-nowrap">
                  <Prompt>#</Prompt>cat {env}
                </p>
                <p className="whitespace-nowrap">
                  <Prompt>#</Prompt>docker compose -p {'<name>'}
                  {files.map((file) => ` -f ${file}`).join('')} ps
                </p>
              </div>
            )}
          </Part>

          <Part title="Access">
            <label className="flex gap-2.5">
              <Checkbox
                checked={draft.enabled}
                onChange={(event) => set({ enabled: event.target.checked })}
                className="mt-[3px]"
              />
              <span>
                <span className="font-medium">People can connect to this server</span>
                <span className="block text-xs text-muted">When off, new logins are refused with a message.</span>
              </span>
            </label>
            {turningOff && (
              <label className="flex gap-2.5 rounded bg-amber-wash px-3 py-2.5">
                <Checkbox
                  checked={alsoClose}
                  onChange={(event) => setAlsoClose(event.target.checked)}
                  className="mt-[3px]"
                />
                <span>
                  <span className="font-medium">Also disconnect {plural(open, 'open connection')}</span>
                  <span className="block text-xs text-ink-2">
                    Otherwise {open === 1 ? 'it stays' : 'they stay'} open until the person leaves. Running deploys
                    continue on the server either way.
                  </span>
                </span>
              </label>
            )}
            {server && (
              <div>
                <p className="font-medium">Server key</p>
                {server.host_fingerprint ? (
                  <>
                    <p className="flex items-start gap-1">
                      <span className="min-w-0 flex-1 font-mono text-xs leading-5 break-all text-ink-2">
                        {server.host_fingerprint}
                      </span>
                      <CopyButton text={() => server.host_fingerprint!} label="Copy the fingerprint" />
                    </p>
                    <p className="text-xs text-muted">
                      If the server shows another key, only an administrator can accept it.{' '}
                      <TextButton onClick={() => setAsking('forget')}>Forget this key</TextButton>
                    </p>
                  </>
                ) : (
                  <p className="text-xs text-muted">Not known yet. The first person who connects confirms it.</p>
                )}
              </div>
            )}
          </Part>

          <Part title="Notes">
            <TextArea
              label="For other administrators"
              rows={3}
              maxLength={2000}
              value={draft.notes}
              onChange={(event) => set({ notes: event.target.value })}
            />
          </Part>

          {server?.registered && (
            <div className="mt-6 border-t pt-4">
              <Button size="sm" onClick={() => setAsking('remove')}>
                Remove server
              </Button>
            </div>
          )}
        </div>

        <footer className="grid gap-2 border-t px-4 py-3">
          {action.error && <ErrorNote error={action.error} />}
          <div className="flex items-center gap-2">
            <Button type="submit" variant="primary" busy={Boolean(action.busy)}>
              {isNew ? 'Add server' : server.registered ? 'Save' : 'Register server'}
            </Button>
            <Button onClick={onClose}>{saved ? 'Close' : 'Cancel'}</Button>
            <span role="status" className="text-muted">
              {saved && 'Saved'}
            </span>
          </div>
        </footer>
      </form>

      {asking === 'forget' && server && (
        <Confirm
          title={`Forget the key of ${title}`}
          action="Forget key"
          onClose={() => setAsking(null)}
          onConfirm={async () => {
            await adminApi.forgetHostKey(server.host, server.port)
            invalidate(adminKeys.instances)
          }}
        >
          <p>
            Do this only when you know why the key changed: the server was reinstalled, replaced, or its SSH keys were
            made again. Whoever connects next then confirms the new fingerprint for everyone.
          </p>
          <p>
            It is safer to connect to the server yourself, in this browser. The app shows both fingerprints, and you can
            accept the new one there.
          </p>
          <p>
            If nobody can explain the change, do not forget the key. Someone may be answering in place of the server, and
            would receive the passwords people type.
          </p>
        </Confirm>
      )}
      {asking === 'remove' && server && (
        <Confirm
          title={`Remove ${title} from the list`}
          action="Remove server"
          danger
          onClose={() => setAsking(null)}
          onConfirm={async () => {
            await adminApi.removeInstance(server.host, server.port)
            invalidate(adminKeys.instances)
            onDone()
          }}
        >
          <p>
            Its name, folder and notes are deleted. Nothing changes on the server itself, and its access and deploy
            history stays here.
          </p>
          <p>
            People can still connect by typing the address, unless Settings allow registered servers only. To block a
            server, turn off its access instead.
          </p>
        </Confirm>
      )}
    </aside>
  )
}

function Part({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="mt-6 border-t pt-4">
      <h3 className="mb-3 text-base font-semibold">{title}</h3>
      <div className="grid gap-4">{children}</div>
    </section>
  )
}

const Prompt = ({ children }: { children: string }) => <span className="mr-2 text-muted select-none">{children}</span>
