'use client'

import { useEffect, useId, useRef, useState, type ReactNode } from 'react'
import { api } from '@/lib/api'
import { cx } from '@/lib/cx'
import { keys, useResource } from '@/lib/resource'
import { PROJECT_NAME_PATTERN, type NameSource, type ProjectName } from '@/lib/types'
import { Button } from '../ui/button'
import { Notice } from '../ui/error-note'
import { inputClass } from '../ui/field'
import { HelpLink } from '../ui/help-link'

export type NameMode = 'automatic' | 'typed' | 'none'

/** Follows the name: "shop, from the folder name". */
export const NAME_SOURCE: Record<NameSource, string> = {
  typed: 'chosen by you',
  containers: 'from the existing containers',
  file: 'from the compose file',
  env: 'from COMPOSE_PROJECT_NAME in .env',
  server_default: 'the default for this server',
  app_default: 'the default for all servers',
  folder: 'from the folder name',
  previous: 'from its earlier containers',
}

/** Waits until typing stops: every answer is a command on the server. */
function useSettled(value: string): string {
  const [settled, setSettled] = useState(value)
  useEffect(() => {
    const timer = setTimeout(() => setSettled(value), 500)
    return () => clearTimeout(timer)
  }, [value])
  return settled
}

/** How the project is called, with the final name and a warning before anything is opened. */
export function ProjectNameChoice({
  cid,
  folder,
  env,
  files,
  mode,
  name,
  problem,
  onMode,
  onName,
}: {
  cid: string
  folder: string
  env: string
  files: string
  mode: NameMode
  name: string
  problem: string | null
  onMode: (mode: NameMode) => void
  onName: (name: string) => void
}) {
  const id = useId()
  const asked = JSON.stringify([folder, env, files])
  const settled = useSettled(asked)
  const [path, envPath, compose] = JSON.parse(settled) as [string, string, string]
  const names = useResource(path.startsWith('/') ? keys.projectNames(cid, settled) : null, () =>
    api.projectNames(cid, path, envPath, compose),
  )
  const known = asked === settled && !names.error ? names.data : undefined
  const typed = name.trim()
  const final: ProjectName | undefined =
    mode === 'typed'
      ? PROJECT_NAME_PATTERN.test(typed)
        ? { name: typed, source: 'typed' }
        : undefined
      : mode === 'none'
        ? known?.without
        : known?.automatic
  const clash = Boolean(final && known?.existing.length && !known.existing.includes(final.name))

  // In the dialog the answer can be below the edge.
  const outcome = useRef<HTMLDivElement>(null)
  const chosen = useRef(mode)
  useEffect(() => {
    if (chosen.current === mode && !clash) return
    chosen.current = mode
    outcome.current?.scrollIntoView({ block: 'nearest' })
  }, [mode, clash])

  const option = (value: NameMode, label: string, note: ReactNode, field?: ReactNode) => (
    <div className="border-b py-2">
      <label className="flex gap-2.5">
        <input
          type="radio"
          name={`${id}-name`}
          className="mt-[3px] size-3.5 shrink-0 accent-accent"
          checked={mode === value}
          onChange={() => onMode(value)}
        />
        <span>
          <span className={cx(mode === value && 'font-medium')}>{label}</span>
          <span className="block text-xs text-muted">{note}</span>
        </span>
      </label>
      {field}
    </div>
  )

  return (
    <fieldset className="min-w-0">
      <legend className="mb-1 font-medium">Project name</legend>
      <div className="border-t">
        {option(
          'automatic',
          'Automatic (recommended)',
          'Keeps the name its containers already have. Otherwise the app finds the right one.',
        )}
        {option(
          'typed',
          'Use this name',
          <>
            Like <span className="font-mono">docker compose -p</span> by hand.
          </>,
          mode === 'typed' && (
            <div className="mt-1.5 pl-6">
              <input
                aria-label="Project name"
                aria-invalid={problem ? true : undefined}
                aria-describedby={problem ? `${id}-problem` : undefined}
                value={name}
                onChange={(event) => onName(event.target.value)}
                placeholder="shop"
                maxLength={63}
                autoFocus
                autoComplete="off"
                autoCapitalize="none"
                spellCheck={false}
                className={cx(inputClass, 'h-9 font-mono')}
              />
              {problem && (
                <p id={`${id}-problem`} className="mt-1 text-xs text-red">
                  {problem}
                </p>
              )}
            </div>
          ),
        )}
        {option(
          'none',
          'No project name',
          <>
            Like Docker Compose without <span className="font-mono">-p</span>: the name in the compose file or .env, else the
            folder name.
          </>,
        )}
      </div>
      <div ref={outcome} className="pt-2">
        <p className="text-xs text-muted" aria-live="polite">
          {final ? (
            <>
              Name: <span className="font-mono font-medium text-ink">{final.name}</span>, {NAME_SOURCE[final.source]}.{' '}
            </>
          ) : mode === 'typed' || !path.startsWith('/') ? null : names.loading || asked !== settled ? (
            'Finding the name. '
          ) : names.error ? (
            `${names.error.message} `
          ) : null}
          <HelpLink to="project-name">How the name is chosen</HelpLink>
        </p>
        {clash && final && known && (
          <Notice
            tone="action"
            className="mt-2"
            action={
              <Button size="sm" onClick={() => onMode('automatic')}>
                Use {known.automatic.name} (suggested)
              </Button>
            }
          >
            The containers of this folder already have the name <span className="font-mono">{known.existing.join(' and ')}</span>. With{' '}
            <span className="font-mono">{final.name}</span>, a deploy would start a second copy of them.
          </Notice>
        )}
      </div>
    </fieldset>
  )
}
