'use client'

import { useState, type ReactNode } from 'react'
import { stripAnsi } from '@/lib/ansi'
import type { LogSource } from '@/lib/api'
import { logQuery, parseLogOptions, rememberLogOptions, type LogOptions } from '@/lib/log-options'
import { navigate, type Route } from '@/lib/route'
import { useLog, type LogState } from '@/hooks/use-log'
import { Toolbar } from '../shell/toolbar'
import { Button } from '../ui/button'
import { Notice } from '../ui/error-note'
import { HelpLink } from '../ui/help-link'
import { BackIcon } from '../ui/icons'
import { LogView } from '../ui/log-view'
import { Status, type Tone } from '../ui/status'
import { LogControls } from './log-controls'
import { LogExport } from './log-export'
import { LogSearch } from './log-search'

const STATE: Record<LogState, [Tone, string]> = {
  opening: ['idle', 'Opening'],
  live: ['ok', 'Live'],
  done: ['idle', 'Not live'],
  reconnecting: ['action', 'Reconnecting'],
  full: ['bad', 'Not connected'],
  gone: ['bad', 'Not connected'],
  invalid: ['bad', 'Not read'],
}

/** One log, whatever writes it: options, search, export and the lines themselves. The URL holds its name. */
export function LogScreen({
  route,
  name,
  fileName = name,
  source,
  missing,
  gone,
  back,
  heading,
  tools,
  fewHint,
  children,
}: {
  route: Route
  name: string
  fileName?: string
  /** Unknown until the list it is in has been read. */
  source: LogSource | undefined
  /** It is not in that list. */
  missing: boolean
  /** Sentence for when it is missing. */
  gone: string
  /** Label of the way back: "All containers". */
  back: string
  heading: ReactNode
  /** Buttons for the tool bar. */
  tools?: ReactNode
  /** What it can mean when there is next to nothing in the whole log. */
  fewHint?: string
  /** Messages above the lines. */
  children?: ReactNode
}) {
  const options = parseLogOptions(route.log)
  const [wrap, setWrap] = useState(true)
  const [typed, setTyped] = useState(options.search)
  const [match, setMatch] = useState(0)
  const [matches, setMatches] = useState(0)
  const query = logQuery(options).toString()
  const log = useLog(source?.live, query)

  const change = (next: Partial<LogOptions>) => {
    const all = { ...options, ...next }
    if (all.mode === 'head') all.follow = false
    rememberLogOptions(all)
    navigate({ ...route, log: logQuery(all).toString() }, { replace: true })
  }
  const leave = () => navigate({ ...route, logs: null, log: null })

  const [tone, label] = STATE[missing ? 'gone' : log.state]
  const search = typed.trim()
  const few =
    (log.state === 'live' || log.state === 'done') &&
    !options.search &&
    !options.since &&
    log.text.trimEnd().split('\n').length < 6

  return (
    <div className="@container flex min-h-0 flex-1 flex-col">
      <Toolbar>
        {tools}
        {source && (
          <>
            <HelpLink to="logs">Help with logs</HelpLink>
            <LogExport
              name={fileName}
              source={source.file}
              options={options}
              search={search}
              matches={matches}
              text={() => stripAnsi(log.text)}
            />
          </>
        )}
      </Toolbar>

      <div className="flex min-h-11 flex-wrap items-center gap-x-3 gap-y-1 px-4 pt-1">
        <Button size="sm" variant="quiet" className="-ml-2 pl-1.5!" onClick={leave}>
          <BackIcon />
          {back}
        </Button>
        {heading}
        <Status tone={tone}>{label}</Status>
        <LogSearch
          value={typed}
          matches={matches}
          match={match}
          whole={options.search}
          onType={(value) => {
            setTyped(value)
            setMatch(0)
          }}
          onStep={(by) => setMatch(match + by)}
          onWhole={() => {
            setMatch(0)
            change({ search })
          }}
        />
      </div>
      <div className="border-b px-4 pt-1 pb-2">
        <LogControls options={options} wrap={wrap} onChange={change} onWrap={setWrap} onReload={log.retry} />
      </div>

      {options.search && (
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1 border-b bg-accent-wash px-4 py-1.5">
          <p className="min-w-0 flex-1">
            Only lines with <span className="font-mono text-xs font-semibold wrap-anywhere">{options.search}</span> in
            the whole log, the {options.mode === 'head' ? 'first' : 'last'} {options.lines.toLocaleString()} of them.
          </p>
          <Button size="sm" onClick={() => change({ search: '' })}>
            Show all lines
          </Button>
        </div>
      )}
      {log.state === 'invalid' && (
        <Notice
          tone="action"
          className="m-4"
          action={
            <Button size="sm" onClick={() => change({ mode: 'tail', lines: 200, follow: true, since: '', search: '' })}>
              Show the last 200 lines
            </Button>
          }
        >
          The server did not accept these settings for the log.
        </Notice>
      )}
      {children}
      {(missing || log.state === 'full' || log.state === 'gone') && (
        <Notice
          tone="action"
          className="m-4"
          action={
            <Button size="sm" onClick={missing ? leave : log.retry}>
              {missing ? back : 'Try again'}
            </Button>
          }
        >
          {log.state === 'full' && !missing
            ? 'Too many terminals and logs are open on this server. Close one, then try again.'
            : gone}
        </Notice>
      )}

      {few && fewHint && <p className="border-b px-4 py-2 text-muted">{fewHint}</p>}
      <LogView
        // Another part of the log starts at its own end.
        key={`${options.mode}${options.search}`}
        text={log.text}
        label={`Logs of ${name}`}
        wrap={wrap}
        query={search}
        match={match}
        onMatches={setMatches}
        start={options.mode === 'head' ? 'top' : 'end'}
        follows={options.mode === 'tail' && log.state === 'live'}
        empty={
          log.state === 'opening'
            ? 'Opening the log'
            : log.state === 'invalid'
              ? 'Nothing was read.'
              : options.search
                ? 'No line in the log contains this.'
                : options.since
                  ? 'Nothing was logged in this time.'
                  : log.state === 'live'
                    ? 'Nothing logged yet. New lines appear here.'
                    : 'This log is empty.'
        }
        className="flex-1"
      />
    </div>
  )
}
