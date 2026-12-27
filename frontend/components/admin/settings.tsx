'use client'

import { useId, useState, type FormEvent, type ReactNode } from 'react'
import { adminApi, adminKeys } from '@/lib/admin-api'
import type { RuntimeSettings } from '@/lib/admin-types'
import { cx } from '@/lib/cx'
import { plural } from '@/lib/format'
import { invalidate, keys, useResource } from '@/lib/resource'
import { createStore } from '@/lib/store'
import { PROJECT_NAME_PATTERN } from '@/lib/types'
import { useAction } from '@/hooks/use-action'
import { Button } from '../ui/button'
import { ErrorNote } from '../ui/error-note'
import { Checkbox, inputClass } from '../ui/field'
import { Scroll, Waiting } from './parts'

type NumberName = Exclude<keyof RuntimeSettings, 'only_registered_instances' | 'require_name' | 'default_project_name'>
type Draft = Record<NumberName, string> &
  Pick<RuntimeSettings, 'only_registered_instances' | 'require_name' | 'default_project_name'>

/** Kept outside the page, so a look at another section does not lose what was typed. */
const edits = createStore<{ changes: Partial<Draft> }>({ changes: {} })
export const useSettingsChanged = () => edits.use((state) => Object.keys(state.changes).length > 0)

const LIMITS: Record<NumberName, { min: number; max: number; unit: string }> = {
  idle_timeout_minutes: { min: 5, max: 480, unit: 'minutes' },
  session_grace_minutes: { min: 1, max: 120, unit: 'minutes' },
  login_failure_limit: { min: 1, max: 20, unit: 'logins' },
  login_failure_window_minutes: { min: 1, max: 120, unit: 'minutes' },
  retention_days: { min: 7, max: 3650, unit: 'days' },
}
const NUMBERS = Object.keys(LIMITS) as NumberName[]

const problemOf = (name: NumberName, text: string) => {
  const { min, max } = LIMITS[name]
  return /^\d+$/.test(text.trim()) && +text >= min && +text <= max
    ? undefined
    : `A whole number from ${min} to ${max}.`
}

const nameProblem = (name: string) =>
  name && !PROJECT_NAME_PATTERN.test(name) ? 'Small letters, digits, - and _ only.' : undefined

export function Settings() {
  const settings = useResource(adminKeys.settings, adminApi.settings)
  return (
    <>
      {settings.data ? (
        <Form saved={settings.data} />
      ) : (
        <Scroll>
          <Waiting resource={settings}>Reading the settings</Waiting>
        </Scroll>
      )}
    </>
  )
}

function Form({ saved }: { saved: RuntimeSettings }) {
  const changes = edits.use((state) => state.changes)
  const action = useAction()
  const [done, setDone] = useState(false)
  const [asked, setAsked] = useState(false)
  const count = Object.keys(changes).length

  function set<K extends keyof Draft>(name: K, value: Draft[K]) {
    setDone(false)
    const next = { ...changes, [name]: value }
    if (String(value).trim() === String(saved[name])) delete next[name]
    edits.set({ changes: next })
  }
  const number = (name: NumberName) => {
    const text = changes[name] ?? String(saved[name])
    return {
      name,
      text,
      unit: LIMITS[name].unit,
      was: name in changes ? String(saved[name]) : undefined,
      error: name in changes ? problemOf(name, text) : undefined,
      onChange: (value: string) => set(name, value),
    }
  }
  const bool = (name: 'only_registered_instances' | 'require_name') => ({
    name,
    checked: changes[name] ?? saved[name],
    was: name in changes ? (saved[name] ? 'on' : 'off') : undefined,
    onChange: (value: boolean) => set(name, value),
  })
  const discard = () => {
    edits.set({ changes: {} })
    setAsked(false)
    action.clear()
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (action.busy || !count) return
    const wrong = NUMBERS.find((name) => problemOf(name, changes[name] ?? String(saved[name])))
    const name = (changes.default_project_name ?? saved.default_project_name).trim()
    const badName = !wrong && nameProblem(name)
    setAsked(Boolean(wrong || badName))
    if (badName) return (event.currentTarget.elements.namedItem('default_project_name') as HTMLElement | null)?.focus()
    if (wrong) return (event.currentTarget.elements.namedItem(wrong) as HTMLElement | null)?.focus()
    const body: RuntimeSettings = { ...saved }
    for (const name of NUMBERS) if (changes[name] !== undefined) body[name] = Number(changes[name])
    body.only_registered_instances = changes.only_registered_instances ?? saved.only_registered_instances
    body.require_name = changes.require_name ?? saved.require_name
    body.default_project_name = name
    const result = await action.run('save', async () => {
      const next = await adminApi.saveSettings(body)
      invalidate(adminKeys.settings)
      invalidate(keys.settings)
      return next
    })
    if (!result) return
    edits.set({ changes: {} })
    setDone(true)
  }

  const projectName = changes.default_project_name ?? saved.default_project_name
  const limit = changes.login_failure_limit ?? String(saved.login_failure_limit)
  return (
    <form onSubmit={submit} noValidate className="flex min-h-0 flex-1 flex-col">
      <Scroll>
        <div className="max-w-3xl px-4">
          <Group title="Closing connections">
            <NumberRow label="Close after inactivity" {...number('idle_timeout_minutes')}>
              Closes an SSH connection when nobody used the page for this long. People get a warning first. A running
              deploy keeps its connection.
            </NumberRow>
            <NumberRow label="Close after the last tab" {...number('session_grace_minutes')}>
              How long a connection stays open after the browser tab was closed, so a refresh or a short network drop does
              not ask for the password again.
            </NumberRow>
          </Group>
          <Group title="Logging in to servers">
            <NumberRow label="Failed logins allowed" {...number('login_failure_limit')}>
              Per server, for everyone together. After {problemOf('login_failure_limit', limit) ? 'that many failures' : plural(+limit, 'failure')}, new
              logins to the server wait. This keeps the server from blocking the address of this app.
            </NumberRow>
            <NumberRow label="Failed logins are counted for" {...number('login_failure_window_minutes')}>
              A failed login is forgotten after this time, and logins work again.
            </NumberRow>
            <SwitchRow label="Only registered servers" {...bool('only_registered_instances')}>
              People can connect only to the servers listed under Servers. When off, they can type any address that the app
              can reach.
            </SwitchRow>
            <SwitchRow label="Ask for a name" {...bool('require_name')}>
              People must type their name when they connect. It helps when several people share one SSH user.
            </SwitchRow>
          </Group>
          <Group title="Docker Compose">
            <TextRow
              label="Default project name"
              name="default_project_name"
              text={projectName}
              was={changes.default_project_name === undefined ? undefined : saved.default_project_name || 'empty'}
              error={nameProblem(projectName.trim())}
              onChange={(value) => set('default_project_name', value)}
            >
              Optional. Used with <span className="font-mono text-xs">docker compose -p</span> for a folder that has no
              containers yet, when its compose file and .env give no name. Projects that already run keep their name, and
              only one folder per server gets this one. Empty: the app works the name out itself, usually the folder name.
            </TextRow>
          </Group>
          <Group title="History">
            <NumberRow label="Keep records for" {...number('retention_days')}>
              Connections and activity older than this are deleted once a day, for good. Export them first if you need them
              longer. Deployments are always kept.
            </NumberRow>
          </Group>
        </div>
      </Scroll>
      <footer className={cx('shrink-0 border-t px-4 py-2.5', count > 0 && 'bg-surface')}>
        {action.error && <ErrorNote error={action.error} className="mb-2.5" />}
        <div className="flex min-h-8 flex-wrap items-center gap-2">
          <p role="status" className={cx('min-w-0 flex-1 basis-48 max-sm:basis-full', count ? 'font-medium' : 'text-muted')}>
            {count
              ? asked
                ? 'Correct the marked setting, then save again.'
                : `${plural(count, 'change')} not saved`
              : done
                ? 'Saved. The new settings are in force.'
                : 'Changes apply as soon as you save them, for everyone.'}
          </p>
          {count > 0 && (
            <>
              <Button onClick={discard}>Discard</Button>
              <Button type="submit" variant="primary" busy={Boolean(action.busy)}>
                Save settings
              </Button>
            </>
          )}
        </div>
      </footer>
    </form>
  )
}

function Group({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="pt-5">
      <h2 className="border-b border-ink pb-2 text-base font-semibold">{title}</h2>
      {children}
    </section>
  )
}

const row = 'grid grid-cols-[minmax(0,1fr)_208px] items-start gap-x-8 gap-y-2 border-b py-3 max-sm:grid-cols-1'

function TextRow({
  label,
  name,
  text,
  was,
  error,
  onChange,
  children,
}: {
  label: string
  name: string
  text: string
  was?: string
  error?: string
  onChange: (value: string) => void
  children: ReactNode
}) {
  const id = useId()
  return (
    <div className={row}>
      <div>
        <label htmlFor={id} className="font-medium">
          {label}
        </label>
        <p id={`${id}-note`} className="text-muted">
          {children}
        </p>
      </div>
      <div>
        <input
          id={id}
          name={name}
          autoComplete="off"
          autoCapitalize="none"
          spellCheck={false}
          maxLength={63}
          value={text}
          aria-invalid={error ? true : undefined}
          aria-describedby={`${id}-note ${id}-state`}
          onChange={(event) => onChange(event.target.value)}
          className={cx(inputClass, 'font-mono', was !== undefined && 'font-semibold')}
        />
        <p id={`${id}-state`} className={cx('mt-1 text-xs', error ? 'text-red' : 'text-muted')}>
          {error ?? (was !== undefined && `was ${was}`)}
        </p>
      </div>
    </div>
  )
}

function NumberRow({
  label,
  name,
  text,
  unit,
  was,
  error,
  onChange,
  children,
}: {
  label: string
  name: string
  text: string
  unit: string
  was?: string
  error?: string
  onChange: (value: string) => void
  children: ReactNode
}) {
  const id = useId()
  return (
    <div className={row}>
      <div>
        <label htmlFor={id} className="font-medium">
          {label}
        </label>
        <p id={`${id}-note`} className="text-muted">
          {children}
        </p>
      </div>
      <div>
        <div className="flex items-center gap-2">
          <input
            id={id}
            name={name}
            inputMode="numeric"
            autoComplete="off"
            value={text}
            aria-invalid={error ? true : undefined}
            aria-describedby={`${id}-note ${id}-state`}
            onChange={(event) => onChange(event.target.value)}
            className={cx(inputClass, 'w-20! text-right font-mono tabular-nums', was !== undefined && 'font-semibold')}
          />
          <span className="text-ink-2">{unit}</span>
          {was !== undefined && !error && <span className="text-xs text-muted">was {was}</span>}
        </div>
        <p id={`${id}-state`} className={error ? 'mt-1 text-xs text-red' : 'sr-only'}>
          {error ?? unit}
        </p>
      </div>
    </div>
  )
}

function SwitchRow({
  label,
  name,
  checked,
  was,
  onChange,
  children,
}: {
  label: string
  name: string
  checked: boolean
  was?: string
  onChange: (value: boolean) => void
  children: ReactNode
}) {
  const id = useId()
  return (
    <div className={row}>
      <div>
        <label htmlFor={id} className="font-medium">
          {label}
        </label>
        <p id={`${id}-note`} className="text-muted">
          {children}
        </p>
      </div>
      <label className="flex min-h-8 items-center gap-2">
        <Checkbox
          id={id}
          name={name}
          checked={checked}
          aria-describedby={`${id}-note`}
          onChange={(event) => onChange(event.target.checked)}
        />
        <span className={was ? 'font-semibold' : 'text-ink-2'}>{checked ? 'On' : 'Off'}</span>
        {was && <span className="text-xs text-muted">was {was}</span>}
      </label>
    </div>
  )
}
