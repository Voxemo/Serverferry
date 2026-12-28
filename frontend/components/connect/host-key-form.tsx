'use client'

import { useEffect, useState } from 'react'
import { adminApi } from '@/lib/admin-api'
import { api } from '@/lib/api'
import { addConnection } from '@/lib/app'
import type { Connection, HostKeyPrompt } from '@/lib/types'
import { useAction } from '@/hooks/use-action'
import { Button } from '../ui/button'
import { ErrorNote } from '../ui/error-note'
import { Checkbox } from '../ui/field'

/** Whether an admin is signed in in this browser. Keeps looking, because signing in happens in another tab. */
function useIsAdmin(ask: boolean) {
  const [isAdmin, setIsAdmin] = useState(false)
  useEffect(() => {
    if (!ask) return
    let gone = false
    const look = () =>
      adminApi.session().then(
        () => !gone && setIsAdmin(true),
        () => !gone && setIsAdmin(false),
      )
    void look()
    window.addEventListener('focus', look)
    const timer = setInterval(look, 4000)
    return () => {
      gone = true
      window.removeEventListener('focus', look)
      clearInterval(timer)
    }
  }, [ask])
  return isAdmin
}

/** Confirm who we are talking to. A key that changed is a different, louder question than a new one: the answer counts
 *  for everyone, so the backend takes a yes only from an admin. */
export function HostKeyForm({ connection, prompt }: { connection: Connection; prompt: HostKeyPrompt }) {
  const action = useAction()
  const [checked, setChecked] = useState(false)
  const isAdmin = useIsAdmin(Boolean(prompt.previous_fingerprint))

  const answer = (accept: boolean) =>
    action.run(accept ? 'accept' : 'reject', async () =>
      addConnection(
        accept && prompt.previous_fingerprint
          ? await adminApi.trustChangedKey(connection.id, prompt.id)
          : await api.answerHostKey(connection.id, prompt.id, accept),
      ),
    )

  if (prompt.previous_fingerprint) {
    return (
      <div role="alert" className="enter-up mt-3 rounded border-2 border-red bg-red-wash p-4">
        <h2 className="font-display text-lg font-semibold text-red">This may not be the server you trusted</h2>
        <p className="mt-1.5">
          {connection.host} now presents a different key. Either the server was rebuilt, or something is intercepting
          the connection to read your password. Nothing has been sent to it yet.
        </p>
        <dl className="mt-3 grid gap-2">
          <Fingerprint label="Trusted until now" value={prompt.previous_fingerprint} muted />
          <Fingerprint label={`Presented now (${prompt.key_type})`} value={prompt.fingerprint} />
        </dl>
        {isAdmin ? (
          <label className="mt-4 flex gap-2.5">
            <Checkbox className="mt-[3px]" checked={checked} onChange={(event) => setChecked(event.target.checked)} />
            <span>I know why the key was replaced, and the new fingerprint is right. This counts for everyone.</span>
          </label>
        ) : (
          <p className="mt-4">
            Only an administrator can trust the new key, because that counts for everyone who uses this app. Tell them what
            you see here. Are you one?{' '}
            <a href="/admin" target="_blank" rel="noopener" className="text-link underline underline-offset-2">
              Sign in to the admin panel
            </a>
            , then come back to this page.
          </p>
        )}
        <div className="mt-4 flex flex-wrap gap-2">
          <Button variant="primary" autoFocus onClick={() => answer(false)} busy={action.busy === 'reject'}>
            Stop connecting
          </Button>
          {isAdmin && (
            <Button
              variant="danger"
              busy={action.busy === 'accept'}
              blocked={!checked && 'confirm above that the key was replaced'}
              onClick={() => answer(true)}
            >
              Trust the new key
            </Button>
          )}
        </div>
        {action.error && <ErrorNote error={action.error} className="mt-3" />}
      </div>
    )
  }

  return (
    <div className="enter-up mt-1">
      <p className="text-ink-2">
        Nobody has connected to this server from here before. Check its fingerprint, then trust it. Your password or
        key has not been sent yet.
      </p>
      <dl className="mt-3">
        <Fingerprint label={`Fingerprint (${prompt.key_type})`} value={prompt.fingerprint} />
      </dl>
      <details className="mt-3">
        <summary className="w-fit text-muted underline underline-offset-2">How to check it</summary>
        <p className="mt-1 text-ink-2">
          Run this in a session on that server you already trust. One line should match.
        </p>
        <code className="mt-1.5 block font-mono text-xs break-all">
          for f in /etc/ssh/ssh_host_*_key.pub; do ssh-keygen -lf $f; done
        </code>
      </details>
      <div className="mt-4 flex flex-wrap gap-2">
        <Button variant="primary" autoFocus onClick={() => answer(true)} busy={action.busy === 'accept'}>
          Trust this server
        </Button>
        <Button onClick={() => answer(false)} busy={action.busy === 'reject'}>
          Stop connecting
        </Button>
      </div>
      {action.error && <ErrorNote error={action.error} className="mt-3" />}
    </div>
  )
}

function Fingerprint({ label, value, muted }: { label: string; value: string; muted?: boolean }) {
  return (
    <div>
      <dt className="text-xs text-muted">{label}</dt>
      <dd className={`font-mono text-[13px] break-all ${muted ? 'text-ink-2' : 'font-semibold'}`}>{value}</dd>
    </div>
  )
}
