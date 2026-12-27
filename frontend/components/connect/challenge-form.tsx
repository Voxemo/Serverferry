'use client'

import { useState, type FormEvent } from 'react'
import { api } from '@/lib/api'
import { addConnection } from '@/lib/app'
import { cx } from '@/lib/cx'
import type { ChallengePrompt, Connection } from '@/lib/types'
import { useAction } from '@/hooks/use-action'
import { useNow } from '@/hooks/use-now'
import { Button } from '../ui/button'
import { ErrorNote } from '../ui/error-note'
import { Field } from '../ui/field'
import { HelpLink } from '../ui/help-link'

const isCode = (prompt: string) => !/pass(word|phrase)/i.test(prompt) || /one.?time|otp/i.test(prompt)

/** Whatever the server asks during login or after sudo su: a one-time code, a second password, or both. */
export function ChallengeForm({ connection, prompt }: { connection: Connection; prompt: ChallengePrompt }) {
  const action = useAction()
  const [missing, setMissing] = useState<number | null>(null)
  const now = useNow(500)
  const left = Math.max(0, Math.ceil((Date.parse(prompt.expires_at) - now) / 1000))
  const sudo = prompt.stage === 'sudo'

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (action.busy || !left) return
    const form = event.currentTarget
    const data = new FormData(form)
    const empty = prompt.fields.findIndex((_, index) => !data.get(`answer-${index}`))
    setMissing(empty < 0 ? null : empty)
    if (empty >= 0) return (form.elements.namedItem(`answer-${empty}`) as HTMLInputElement).focus()
    const answers = prompt.fields.map((field, index) => {
      const value = String(data.get(`answer-${index}`) ?? '')
      // Codes are often copied as "123 456".
      return isCode(field.prompt) ? value.replace(/\s+/g, '') : value
    })
    await action.run('answer', async () => addConnection(await api.answerChallenge(connection.id, prompt.id, answers)))
  }

  return (
    <form onSubmit={submit} noValidate className="enter-up mt-1 grid gap-3">
      <p className="whitespace-pre-line text-ink-2">
        {prompt.instructions ||
          (sudo
            ? 'sudo su asks for this. The app needs it once, for the whole connection.'
            : 'The server asks for one more thing before it lets you in.')}
      </p>
      {sudo && prompt.fields.some((field) => isCode(field.prompt)) && (
        <p className="text-muted">Most codes work only once. If you just used one to log in, wait for the next.</p>
      )}
      {prompt.fields.map((field, index) => {
        const code = isCode(field.prompt)
        return (
          <Field
            key={index}
            label={field.prompt.trim().replace(/:$/, '') || 'Answer'}
            name={`answer-${index}`}
            type={field.echo ? 'text' : 'password'}
            autoFocus={index === 0}
            autoComplete={code ? 'one-time-code' : 'current-password'}
            inputMode={code ? 'numeric' : undefined}
            autoCapitalize="none"
            spellCheck={false}
            mono
            error={missing === index ? 'Type the answer first.' : null}
          />
        )
      })}
      {prompt.fields.some((field) => isCode(field.prompt)) && (
        <p>
          <HelpLink to="codes">Where do I find it?</HelpLink>
        </p>
      )}
      <div className="flex items-center gap-4">
        <Button type="submit" variant="primary" busy={Boolean(action.busy)} disabled={!left}>
          Continue
        </Button>
        <p className={cx(left <= 15 ? 'text-amber' : 'text-muted')}>
          {left ? (
            <>
              <span className="font-mono tabular-nums">{left}s</span> left to answer
            </>
          ) : (
            'Time is up. The server is ending this login.'
          )}
        </p>
      </div>
      {action.error && <ErrorNote error={action.error} />}
    </form>
  )
}
