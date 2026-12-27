'use client'

import { useEffect, useId, useMemo, useState, type KeyboardEvent, type ReactNode } from 'react'
import { api, toErrorInfo } from '@/lib/api'
import { cx } from '@/lib/cx'
import type { Resource } from '@/lib/resource'
import { TAG_PATTERN, type ErrorInfo, type Service, type TagCheck, type TagList } from '@/lib/types'
import { Button } from '../ui/button'
import { inputClass } from '../ui/field'
import { Mark, Working, type Tone } from '../ui/status'

const LIMIT = 200

type Check = { tag: string; result?: TagCheck; error?: ErrorInfo }

/** Asks the registry about a typed tag, shortly after typing stops. */
function useTagCheck(cid: string, pid: string, repo: string, tag: string | null): Check | null {
  const [check, setCheck] = useState<Check | null>(null)
  useEffect(() => {
    if (!tag) return
    let current = true
    const timer = setTimeout(() => {
      api.checkTag(cid, pid, repo, tag).then(
        (result) => current && setCheck({ tag, result }),
        (error) => current && setCheck({ tag, error: toErrorInfo(error) }),
      )
    }, 350)
    return () => {
      current = false
      clearTimeout(timer)
    }
  }, [cid, pid, repo, tag])
  return tag ? (check?.tag === tag ? check : { tag }) : null
}

/** Search the registry's tags or type one. A combobox: the arrow keys move, Enter picks. */
export function TagPicker({
  cid,
  pid,
  repo,
  service,
  pick,
  tags,
  listing,
  onPick,
  onLogin,
}: {
  cid: string
  pid: string
  repo: string
  service: Service
  pick: string | undefined
  tags: Resource<TagList>
  /** False when the server has neither crane nor skopeo. */
  listing: boolean
  onPick: (tag: string) => void
  onLogin: () => void
}) {
  const id = useId()
  const [query, setQuery] = useState('')
  const [active, setActive] = useState(0)

  const text = query.trim()
  const all = useMemo(() => tags.data?.tags ?? [], [tags.data])
  const matches = useMemo(() => {
    const needle = text.toLowerCase()
    return needle ? all.filter((tag) => tag.toLowerCase().includes(needle)) : all
  }, [all, text])
  const listed = matches.slice(0, LIMIT)
  const typed = text && !all.includes(text) ? text : null
  const valid = typed ? TAG_PATTERN.test(typed) : false
  const check = useTagCheck(cid, pid, repo, valid ? typed : null)
  // A registry that cannot answer does not block the pick: the server checks again before it writes.
  const usable = valid && Boolean(check?.error || (check?.result && check.result.result !== 'not_found'))

  const options = typed ? [...listed, typed] : listed
  const at = Math.min(active, options.length - 1)
  const chosen = pick ?? service.tag

  function onKeyDown(event: KeyboardEvent) {
    const move = { ArrowDown: 1, ArrowUp: -1, PageDown: 8, PageUp: -8 }[event.key]
    if (move) {
      event.preventDefault()
      const next = Math.max(0, Math.min(options.length - 1, at + move))
      setActive(next)
      document.getElementById(`${id}-${next}`)?.scrollIntoView({ block: 'nearest' })
    } else if (event.key === 'Enter' && options[at]) {
      event.preventDefault()
      if (options[at] !== typed || usable) onPick(options[at])
    } else if (event.key === 'Escape' && query) {
      // The first press clears the search, the next one closes the panel.
      event.preventDefault()
      setQuery('')
      setActive(0)
    }
  }

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <input
        role="combobox"
        aria-label={`Tag for ${service.display_name}`}
        aria-expanded={options.length > 0}
        aria-controls={`${id}-list`}
        aria-activedescendant={options.length ? `${id}-${at}` : undefined}
        aria-autocomplete="list"
        autoFocus
        autoComplete="off"
        autoCapitalize="none"
        spellCheck={false}
        value={query}
        placeholder={listing ? 'Search tags, or type one' : 'Type a tag'}
        onChange={(event) => {
          setQuery(event.target.value)
          setActive(0)
        }}
        onKeyDown={onKeyDown}
        className={cx(inputClass, 'h-9 shrink-0 font-mono text-[14px]')}
      />

      <div className="mt-2 min-h-24 flex-1 overflow-y-auto border-t">
        <ul id={`${id}-list`} role="listbox" aria-label="Tags">
          {listed.map((tag, index) => (
            <Option
              key={tag}
              id={`${id}-${index}`}
              active={at === index}
              chosen={chosen === tag}
              picked={pick === tag && tag !== service.tag}
              onPick={() => onPick(tag)}
            >
              <span className={cx('min-w-0 truncate', chosen === tag && 'font-semibold')}>{tag}</span>
              {(tag === service.running_tag || tag === service.tag) && (
                <span className={cx('shrink-0 font-sans text-xs', pick !== tag && 'text-muted')}>
                  {tag !== service.running_tag
                    ? 'Saved, not deployed'
                    : service.containers.some((container) => container.state === 'running')
                      ? 'Running now'
                      : 'Deployed, not running'}
                </span>
              )}
            </Option>
          ))}
          {typed && (
            <Option
              id={`${id}-${listed.length}`}
              active={at === listed.length}
              chosen={pick === typed}
              disabled={!usable}
              onPick={() => onPick(typed)}
            >
              <span className="min-w-0 truncate">
                <span className="font-sans text-muted">Use </span>
                <span className="font-semibold">{typed}</span>
              </span>
              <CheckResult valid={valid} check={check} />
            </Option>
          )}
        </ul>
        {check?.result?.result === 'auth_required' && (
          <Button size="sm" className="mt-2" onClick={onLogin}>
            Log in to registry
          </Button>
        )}
        {matches.length > LIMIT && (
          <p className="px-2 py-2 text-muted">
            Showing the first {LIMIT} of {matches.length.toLocaleString()}. Type to narrow them down.
          </p>
        )}
        {listing && !tags.data && !tags.error && (
          <p className="flex items-center gap-2 px-2 py-2 text-muted">
            <Working /> Asking the registry for tags
          </p>
        )}
        {tags.data && !tags.data.tags.length && !typed && (
          <p className="px-2 py-2 text-muted">This repository has no tags yet.</p>
        )}
      </div>
    </div>
  )
}

function Option({
  id,
  active,
  chosen,
  picked,
  disabled,
  onPick,
  children,
}: {
  id: string
  active: boolean
  chosen: boolean
  /** A new tag, not only the one it already has. */
  picked?: boolean
  disabled?: boolean
  onPick: () => void
  children: ReactNode
}) {
  return (
    <li
      id={id}
      role="option"
      aria-selected={chosen}
      aria-disabled={disabled || undefined}
      // Keep the focus in the search field.
      onMouseDown={(event) => event.preventDefault()}
      onClick={() => !disabled && onPick()}
      className={cx(
        'relative flex min-h-8 items-center justify-between gap-3 border-b px-2 py-1 font-mono text-[13px]',
        picked ? 'bg-accent text-on-accent' : chosen ? 'bg-accent-wash' : active ? 'bg-hover' : 'hover:bg-hover',
        active && 'before:absolute before:inset-y-0 before:left-0 before:w-0.5',
        active && (picked ? 'before:bg-on-accent' : 'before:bg-link'),
        disabled ? 'cursor-default' : 'cursor-pointer',
      )}
    >
      {children}
    </li>
  )
}

function CheckResult({ valid, check }: { valid: boolean; check: Check | null }) {
  const [tone, text] = describe(valid, check)
  return (
    <span aria-live="polite" className="flex shrink-0 items-center gap-1.5 font-sans text-xs text-ink-2">
      {tone ? <Mark tone={tone} className="size-2" /> : <Working />}
      {text}
    </span>
  )
}

function describe(valid: boolean, check: Check | null): [Tone | null, string] {
  if (!valid) return ['bad', 'Not a valid tag']
  if (check?.error) return ['action', 'Could not be checked']
  switch (check?.result?.result) {
    case 'exists':
      return ['ok', 'In the registry']
    case 'not_found':
      return ['bad', 'Not in the registry']
    case 'auth_required':
      return ['action', 'Registry login needed']
    case 'unreachable':
      return ['action', 'Registry unreachable']
    default:
      return [null, 'Checking']
  }
}
