'use client'

import { useId, useRef, useState } from 'react'
import { cx } from '@/lib/cx'
import { Button } from '../ui/button'
import { inputClass } from '../ui/field'

/** Lives only in the form, never in browser storage. `name` is set once the key is complete. */
export interface PrivateKey {
  text: string
  name: string | null
}

export const NO_KEY: PrivateKey = { text: '', name: null }
const MAX_SIZE = 30_000 // as in the backend

/** Whether the key itself asks for a passphrase. A wrong guess does no harm: the backend says so too. */
export function isProtected(text: string): boolean {
  if (text.includes('ENCRYPTED') || /^Encryption: (?!none)/m.test(text)) return true
  const start = /-----BEGIN OPENSSH PRIVATE KEY-----\s+([A-Za-z0-9+/]{40})/.exec(text)?.[1]
  // The name of the cipher comes after "openssh-key-v1", a zero byte and four bytes of length.
  return start ? !atob(start).startsWith('none', 19) : false
}

const isComplete = (text: string) => /-----BEGIN [A-Z ]*PRIVATE KEY-----[^]+-----END [A-Z ]*PRIVATE KEY-----/.test(text)

/** Choose, drop or paste a private key. A complete one is hidden behind its name, so nobody reads it over a shoulder. */
export function KeyField({
  value,
  onChange,
  error,
  className,
}: {
  value: PrivateKey
  onChange: (key: PrivateKey) => void
  error?: string | null
  className?: string
}) {
  const id = useId()
  const picker = useRef<HTMLInputElement>(null)
  const [problem, setProblem] = useState<string | null>(null)
  const shown = problem ?? error

  async function read(file: File | undefined) {
    if (!file) return
    if (file.size > MAX_SIZE) return setProblem(`${file.name} is too big for a key. Choose another file.`)
    try {
      const text = await file.text()
      setProblem(null)
      onChange({ text, name: file.name })
    } catch {
      setProblem(`${file.name} could not be read. Open it in a text editor and paste the text here.`)
    }
  }

  return (
    <div
      className={className}
      onDragOver={(event) => event.preventDefault()}
      onDrop={(event) => {
        if (!event.dataTransfer.files.length) return
        event.preventDefault()
        void read(event.dataTransfer.files[0])
      }}
    >
      <label htmlFor={id} className="mb-1 block font-medium">
        Private key
      </label>
      {value.name === null ? (
        <>
          <textarea
            id={id}
            name="key"
            rows={3}
            value={value.text}
            onChange={(event) => {
              const text = event.target.value
              setProblem(null)
              onChange({ text, name: isComplete(text) ? 'Pasted key' : null })
            }}
            placeholder="Paste it here, or choose the file"
            autoComplete="off"
            autoCapitalize="none"
            autoCorrect="off"
            // A key must not go to a spell checker, which some browsers run online.
            spellCheck={false}
            aria-invalid={shown ? true : undefined}
            aria-describedby={`${id}-note`}
            className={cx(inputClass, 'block h-auto! resize-none py-1.5 font-mono text-xs')}
          />
          <Button className="mt-2" onClick={() => picker.current?.click()}>
            Choose file
          </Button>
        </>
      ) : (
        <div className="flex h-9 items-center gap-2 rounded bg-sunken pr-1 pl-2.5">
          <span id={id} className="min-w-0 flex-1 truncate font-mono text-[13px]">
            {value.name}
          </span>
          <Button size="sm" variant="quiet" onClick={() => onChange(NO_KEY)}>
            Remove
          </Button>
        </div>
      )}
      <input
        ref={picker}
        type="file"
        tabIndex={-1}
        aria-hidden
        className="hidden"
        onChange={(event) => {
          void read(event.target.files?.[0])
          event.target.value = '' // the same file can be chosen again
        }}
      />
      <p id={`${id}-note`} className={cx('mt-1 text-xs', shown ? 'text-red' : 'text-muted')}>
        {shown ||
          (value.name === null
            ? 'Usually in the folder .ssh, for example id_ed25519. Not the file that ends in .pub.'
            : 'Used once to log in, then forgotten. Never saved.')}
      </p>
    </div>
  )
}
