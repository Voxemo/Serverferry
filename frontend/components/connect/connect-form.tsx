'use client'

import { useEffect, useRef, useState, type FormEvent } from 'react'
import { api } from '@/lib/api'
import { addConnection, app, clearEnded, disconnect } from '@/lib/app'
import { duration } from '@/lib/format'
import { keys, useResource } from '@/lib/resource'
import { navigate, useRoute } from '@/lib/route'
import { remembered } from '@/lib/store'
import { USERNAME_PATTERN, type Connection, type ErrorInfo } from '@/lib/types'
import { useAction } from '@/hooks/use-action'
import { Button } from '../ui/button'
import { ErrorNote, useCountdown } from '../ui/error-note'
import { Field } from '../ui/field'
import { HelpLink } from '../ui/help-link'
import { Segmented } from '../ui/segmented'
import { isProtected, KeyField, NO_KEY } from './key-field'
import { ServerSelect } from './server-select'

export interface Prefill {
  host: string
  port: number
  username: string
}

const METHODS = [
  { id: 'password', label: 'Password' },
  { id: 'key', label: 'SSH key' },
] as const

export function ConnectForm({
  prefill,
  previous,
  error,
}: {
  prefill: Prefill
  /** A failed or closed attempt this one replaces. */
  previous?: Connection
  error?: ErrorInfo | null
}) {
  const route = useRoute()
  const action = useAction()
  const form = useRef<HTMLFormElement>(null)
  // Only the choice is remembered, never a key or password.
  const [method, setMethod] = useState<'password' | 'key'>(() => (remembered.get('login') === 'key' ? 'key' : 'password'))
  const [key, setKey] = useState(NO_KEY)
  const withKey = method === 'key'
  const [problems, setProblems] = useState<
    Partial<Record<'host' | 'port' | 'username' | 'nickname' | 'key', string>>
  >({})
  const settings = useResource(keys.settings, api.settings)
  const nameRequired = settings.data?.require_name ?? false
  const listOnly = settings.data?.only_registered_instances ?? false
  const shownError = action.error ?? error
  const wait = useCountdown(shownError)
  // Said at the field itself: the top of this form may be scrolled away.
  const keyProblem = shownError?.code === 'key_invalid' || shownError?.code === 'key_passphrase' ? shownError : null
  const explained = keyProblem && [keyProblem.message, keyProblem.hint].filter(Boolean).join(' ')

  // The form is long, and the cursor is put near its end: do not let that scroll the error away.
  const note = useRef<HTMLDivElement>(null)
  useEffect(() => {
    note.current?.scrollIntoView({ block: 'nearest' }) // newer browsers return a promise: not for React
  }, [shownError])

  // "deploy@10.0.0.10:2222" pasted into the first field fills all three.
  function splitAddress(input: HTMLInputElement) {
    const match = /^(?:ssh\s+)?(?:([^@\s]+)@)?([^@:\s]+)(?::(\d{1,5}))?$/.exec(input.value.trim())
    if (!match || !form.current) return
    const fields = form.current.elements
    input.value = match[2] ?? ''
    if (match[1]) (fields.namedItem('username') as HTMLInputElement).value = match[1]
    if (match[3]) (fields.namedItem('port') as HTMLInputElement).value = match[3]
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (action.busy || wait) return
    const element = event.currentTarget
    splitAddress(element.elements.namedItem('host') as HTMLInputElement)
    const data = new FormData(element)
    const text = (name: string) => String(data.get(name) ?? '').trim()
    const host = text('host')
    const port = Number(text('port'))
    const username = text('username')
    const password = String(data.get('password') ?? '')
    const passphrase = String(data.get('passphrase') ?? '')
    const nickname = text('nickname')

    const found: typeof problems = {}
    if (!host || /\s/.test(host)) found.host = 'Type an IP address or host name.'
    if (!Number.isInteger(port) || port < 1 || port > 65535) found.port = '1 to 65535'
    if (!USERNAME_PATTERN.test(username)) found.username = 'Type the user name you use for SSH.'
    if (withKey && !key.text.trim()) found.key = 'Choose or paste your private key first.'
    if (nameRequired && !nickname) found.nickname = 'Type your name, so teammates know who is deploying.'
    setProblems(found)
    const first = Object.keys(found)[0]
    if (first) return (element.elements.namedItem(first) as HTMLInputElement).focus()

    remembered.set('nickname', nickname || null)
    remembered.set('login', withKey ? 'key' : null)
    const connection = await action.run('connect', () =>
      api.connect({
        host,
        port,
        username,
        password,
        ...(withKey && { private_key: key.text, key_passphrase: passphrase }),
        nickname: nickname || null,
      }),
    )
    if (!connection) {
      const passphraseField = element.elements.namedItem('passphrase') as HTMLInputElement | null
      if (passphraseField) return passphraseField.focus()
      return (element.elements.namedItem('password') as HTMLInputElement | null)?.focus({ preventScroll: true })
    }

    addConnection(connection)
    // The server may have dropped the failed attempt by itself when this one started.
    const listed = app.get().connections.some((item) => item.id === previous?.id)
    if (previous && listed && previous.id !== connection.id) await disconnect(previous).catch(() => {})
    const server = `${host}:${port}`
    clearEnded(server)
    const shared = app
      .get()
      .connections.some((item) => item.id !== connection.id && `${item.host}:${item.port}` === server)
    navigate({ ...route, server: shared ? `${username}@${server}` : server })
  }

  const focus = !prefill.host ? 'host' : !prefill.username ? 'username' : 'password'
  return (
    <form ref={form} onSubmit={submit} noValidate className="grid grid-cols-[minmax(0,1fr)_88px] gap-x-3 gap-y-4">
      {shownError && !keyProblem && (
        <div ref={note} className="col-span-2 scroll-mt-28">
          <ErrorNote error={shownError}>
            <HelpLink to="troubleshooting">What to check</HelpLink>
          </ErrorNote>
        </div>
      )}
      {listOnly ? (
        <ServerSelect prefill={prefill} error={problems.host} />
      ) : (
        <>
          <Field
            label="Server"
            name="host"
            mono
            defaultValue={prefill.host}
            autoFocus={focus === 'host'}
            autoComplete="off"
            autoCapitalize="none"
            spellCheck={false}
            placeholder="10.0.0.10"
            error={problems.host}
            onBlur={(event) => splitAddress(event.currentTarget)}
          />
          <Field
            label="Port"
            name="port"
            mono
            defaultValue={prefill.port}
            inputMode="numeric"
            autoComplete="off"
            error={problems.port}
          />
        </>
      )}
      <Field
        label="User name"
        name="username"
        className="col-span-2"
        mono
        defaultValue={prefill.username}
        autoFocus={focus === 'username'}
        autoComplete="username"
        autoCapitalize="none"
        spellCheck={false}
        error={problems.username}
      />
      <div className="col-span-2">
        <p aria-hidden className="mb-1 font-medium">
          Log in with
        </p>
        <Segmented
          label="Log in with"
          name="method"
          value={method}
          options={METHODS}
          onChange={setMethod}
          className="h-9! *:flex-1 *:justify-center"
        />
      </div>
      {withKey && (
        <KeyField
          className="col-span-2"
          value={key}
          onChange={(next) => {
            setKey(next)
            action.clear()
            setProblems({ ...problems, key: undefined })
          }}
          error={problems.key ?? (keyProblem?.code === 'key_invalid' ? explained : null)}
        />
      )}
      {withKey && key.text && (isProtected(key.text) || keyProblem?.code === 'key_passphrase') && (
        <Field
          label="Passphrase of the key"
          name="passphrase"
          type="password"
          className="col-span-2"
          autoFocus
          autoComplete="off"
          error={keyProblem?.code === 'key_passphrase' ? explained : null}
          note="It opens the key. Never saved, and not sent to the server."
        />
      )}
      <Field
        label={withKey ? 'Password for sudo' : 'Password'}
        name="password"
        type="password"
        className="col-span-2"
        autoFocus={focus === 'password'}
        autoComplete="current-password"
        note={
          withKey
            ? 'Kept in memory until you disconnect. Never saved. Only used for sudo su, not to log in. Leave it empty if sudo su asks for none.'
            : 'Kept in memory until you disconnect. Never saved. Leave it empty to be asked for each password, for example if the code goes right after it.'
        }
      />
      <Field
        label="Your name"
        name="nickname"
        className="col-span-2"
        defaultValue={remembered.get('nickname') ?? ''}
        maxLength={40}
        autoComplete="nickname"
        note="Shown to teammates while you deploy."
        required={nameRequired}
        error={problems.nickname}
      />
      <Button
        type="submit"
        variant="primary"
        className="col-span-2 mt-1 h-9"
        busy={Boolean(action.busy)}
        disabled={wait > 0}
      >
        {wait > 0 ? `Try again in ${duration(wait * 1000)}` : 'Connect'}
      </Button>
      <p className="col-span-2 -mt-1 text-xs text-muted">Connections and deployments are recorded with your name.</p>
    </form>
  )
}
