'use client'

import { useCallback, useEffect, useMemo, useRef, useState, type DragEvent } from 'react'
import { api, toErrorInfo } from '@/lib/api'
import { cx } from '@/lib/cx'
import {
  fileSize,
  opensAs,
  parentOf,
  rememberFolder,
  sortEntries,
  type Sort,
  type SortBy,
} from '@/lib/files'
import { plural } from '@/lib/format'
import { keys, useResource } from '@/lib/resource'
import { href, navigate, type Route } from '@/lib/route'
import { openTerminal, toTerminals } from '@/lib/terminals'
import type { Connection, ErrorInfo, FileEntry, FileSearch, Project } from '@/lib/types'
import { addUploads } from '@/lib/upload'
import { useAction } from '@/hooks/use-action'
import { Toolbar } from '../shell/toolbar'
import { Button } from '../ui/button'
import { ErrorNote, Notice } from '../ui/error-note'
import { Checkbox, inputClass } from '../ui/field'
import { HelpLink } from '../ui/help-link'
import { ChevronIcon } from '../ui/icons'
import { Menu, MenuItem, MenuLine } from '../ui/menu'
import { Working } from '../ui/status'
import { DeleteDialog } from './delete-dialog'
import { entryCols, EntryRow, type EntryAction } from './entry-row'
import { NameDialog, type Naming } from './name-dialog'
import type { Outcome } from './outcome'
import { SelectionBar, useDownloadBlock } from './parts'
import { PermissionsDialog } from './permissions-dialog'
import { TransferDialog } from './transfer-dialog'

type Ask =
  | { what: 'name'; naming: Naming }
  | { what: 'copy' | 'move' | 'delete'; entries: FileEntry[] }
  | { what: 'permissions'; entry: FileEntry }

/** Rows drawn at first, and how many follow each time the end comes near. */
const STEP = 200
const NONE: FileEntry[] = []
const NO_TICKS: ReadonlySet<string> = new Set()

/** One folder: its files, a filter, a search in everything below, and what can be done with them. */
export function FolderView({
  connection,
  project,
  route,
  path,
  sort,
  changes,
  onSort,
  onOutcome,
}: {
  connection: Connection
  project?: Project
  route: Route
  path: string
  sort: Sort
  /** Goes up when something was done, so that a search on screen is made again. */
  changes: number
  onSort: (sort: Sort) => void
  onOutcome: (outcome: Outcome) => void
}) {
  const cid = connection.id
  const folder = useResource(keys.folder(cid, path), () => api.folder(cid, path))
  const { data, error } = folder
  const action = useAction()
  const noDownload = useDownloadBlock(cid)
  const [query, setQuery] = useState('')
  const [deep, setDeep] = useState<string | null>(null)
  const search = useSearch(cid, path, deep, changes)
  const [ticked, setTicked] = useState<ReadonlySet<string>>(NO_TICKS)
  const [ask, setAsk] = useState<Ask | null>(null)
  const [count, setCount] = useState(STEP)
  const [over, setOver] = useState(false)
  const [refused, setRefused] = useState<string | null>(null)
  const picker = useRef<HTMLInputElement>(null)

  // Links on the way are followed by the server, and the app goes on from the real place.
  const real = data?.path
  const projectId = project?.id
  useEffect(() => {
    if (!real) return
    rememberFolder(connection, real, projectId)
    if (real !== path) navigate({ ...route, path: real }, { replace: true })
  }, [connection, real, path, projectId, route])

  const readOnly = data?.read_only ?? null
  const all = (deep === null ? data?.entries : search.found?.matches) ?? NONE
  const shown = useMemo(() => {
    const words = deep === null ? query.toLowerCase().split(/\s+/).filter(Boolean) : []
    const matches = (name: string) => words.every((word) => name.includes(word))
    return sortEntries(words.length ? all.filter((entry) => matches(entry.name.toLowerCase())) : all, sort)
  }, [all, deep, query, sort])
  const usable = shown.filter((entry) => entry.usable)
  const chosen = ticked.size ? all.filter((entry) => ticked.has(entry.path)) : NONE
  const movable = chosen.filter((entry) => !entry.locked)
  const on = ticked.size ? usable.filter((entry) => ticked.has(entry.path)).length : 0
  const stuck = readOnly ?? (movable.length ? null : (chosen[0]?.locked ?? null))

  function linkOf(entry: FileEntry) {
    const kind = opensAs(entry)
    if (!kind) return null
    return kind === 'folder'
      ? href({ ...route, path: entry.path, file: null, view: null })
      : href({ ...route, path: deep === null ? path : parentOf(entry.path), file: entry.path, view: null })
  }

  const { run } = action
  const terminal = useCallback(
    async (cwd: string) => {
      if (await run('terminal', () => openTerminal(cid, { root: true, cwd }))) toTerminals(route)
    },
    [run, cid, route],
  )
  const act = useCallback(
    (entry: FileEntry, what: EntryAction) => {
      if (what === 'terminal') return void terminal(entry.path)
      if (what === 'rename') return setAsk({ what: 'name', naming: { kind: 'rename', entry } })
      if (what === 'permissions') return setAsk({ what, entry })
      setAsk({ what, entries: [entry] })
    },
    [terminal],
  )
  const tick = useCallback((item: string, wanted: boolean) => {
    setTicked((before) => {
      const next = new Set(before)
      if (wanted) next.add(item)
      else next.delete(item)
      return next
    })
  }, [])

  function after(outcome: Outcome) {
    setTicked(NO_TICKS)
    onOutcome(outcome)
  }

  function upload(files: File[]) {
    if (!data || !files.length) return
    const taken = new Map(
      data.entries.map((entry) => [
        entry.name,
        entry.kind === 'folder' || entry.target_kind === 'folder' ? ('folder' as const) : ('file' as const),
      ]),
    )
    addUploads(cid, data.path, files, taken)
  }

  const canDrop = Boolean(data) && !readOnly && deep === null
  function onDrop(event: DragEvent) {
    if (!event.dataTransfer.types.includes('Files')) return
    event.preventDefault()
    setOver(false)
    if (!canDrop) return setRefused(readOnly ?? 'Open the folder first, then drop the files into it.')
    // A folder looks like a file here, but cannot be read.
    const items = [...event.dataTransfer.items].filter((item) => item.kind === 'file')
    const folders = items.filter((item) => item.webkitGetAsEntry()?.isDirectory).length
    const files = items.flatMap((item) => (item.webkitGetAsEntry()?.isDirectory ? [] : (item.getAsFile() ?? [])))
    setRefused(
      folders
        ? `${folders === 1 ? 'A folder was' : `${folders} folders were`} left out. Only files can be uploaded: pack a folder into one .tar.gz or .zip file first.`
        : null,
    )
    upload(files)
  }

  function leaveSearch() {
    setDeep(null)
    setQuery('')
    setTicked(NO_TICKS)
  }

  return (
    <>
      <Toolbar>
        <input
          type="search"
          value={query}
          onChange={(event) => {
            setQuery(event.target.value)
            setCount(STEP)
            if (deep !== null) setDeep(null)
          }}
          onKeyDown={(event) => {
            if (event.key === 'Escape') leaveSearch()
            if (event.key === 'Enter' && query.trim()) setDeep(query.trim())
          }}
          aria-label="Filter this folder by name"
          placeholder="Filter this folder"
          className={`${inputClass} h-7! w-44! max-md:w-0! max-md:flex-1`}
        />
        <Menu
          label="New"
          trigger={
            <>
              New
              <ChevronIcon />
            </>
          }
        >
          <MenuItem blocked={readOnly} onSelect={() => setAsk({ what: 'name', naming: { kind: 'folder' } })}>
            Folder
          </MenuItem>
          <MenuItem blocked={readOnly} onSelect={() => setAsk({ what: 'name', naming: { kind: 'file' } })}>
            File
          </MenuItem>
          <MenuLine />
          <MenuItem note="As root, in this folder" onSelect={() => void terminal(data?.path ?? path)}>
            Terminal here
          </MenuItem>
        </Menu>
        <Button
          size="sm"
          blocked={readOnly}
          disabled={!data}
          title="Or drop files on the list"
          onClick={() => picker.current?.click()}
        >
          Upload
        </Button>
        <input
          ref={picker}
          type="file"
          multiple
          tabIndex={-1}
          aria-hidden
          className="hidden"
          onChange={(event) => {
            upload([...(event.target.files ?? [])])
            event.target.value = '' // the same file can be chosen again
          }}
        />
        <Button
          size="sm"
          variant="quiet"
          busy={(folder.loading && Boolean(data)) || (search.loading && Boolean(search.found))}
          onClick={() => {
            void folder.reload()
            search.again()
          }}
        >
          Read again
        </Button>
      </Toolbar>

      <div
        className={cx(
          '@container min-h-0 flex-1 overflow-y-auto pb-8',
          over && 'outline-2 -outline-offset-2 outline-link outline-dashed',
        )}
        onDragOver={(event) => {
          if (!event.dataTransfer.types.includes('Files')) return
          event.preventDefault()
          event.dataTransfer.dropEffect = canDrop ? 'copy' : 'none'
          setOver(canDrop)
        }}
        onDragLeave={(event) => {
          if (!event.currentTarget.contains(event.relatedTarget as Node | null)) setOver(false)
        }}
        onDrop={onDrop}
      >
        <div className="grid gap-2 px-4 not-empty:py-2">
          {error && (
            <ErrorNote error={error} onRetry={() => void folder.reload()}>
              {path !== '/' && (
                <Button size="sm" onClick={() => navigate({ ...route, path: parentOf(path) })}>
                  Go to {parentOf(path)}
                </Button>
              )}
            </ErrorNote>
          )}
          {action.error && <ErrorNote error={action.error} />}
          {readOnly && <Notice>This folder can only be read. {readOnly}</Notice>}
          {refused && (
            <Notice
              tone="action"
              action={
                <Button size="sm" variant="quiet" onClick={() => setRefused(null)}>
                  Close
                </Button>
              }
            >
              {refused}
            </Notice>
          )}
          {data?.truncated && deep === null && (
            <Notice tone="action">
              This folder has more than the {data.entries.length.toLocaleString()} items shown. Search by name to find
              the others.
            </Notice>
          )}
          {over && <p className="font-medium">Drop to upload into {path}</p>}
        </div>

        {!data && !error && (
          <p className="flex items-center gap-2 p-4 text-muted">
            <Working /> Reading the folder
          </p>
        )}

        {(query.trim() || deep !== null) && data && (
          <div className="flex min-h-9 flex-wrap items-center gap-x-3 gap-y-1 px-4 pb-1">
            {deep === null ? (
              <>
                <p className="text-ink-2" aria-live="polite">
                  {shown.length.toLocaleString()} of {data.entries.length.toLocaleString()} in this folder
                </p>
                <Button size="sm" onClick={() => setDeep(query.trim())}>
                  Search in all folders below
                </Button>
              </>
            ) : (
              <>
                <p className="flex items-center gap-2 text-ink-2" aria-live="polite">
                  {search.loading && !search.found ? (
                    <>
                      <Working /> Looking for “{deep}” in all folders below
                    </>
                  ) : (
                    search.found &&
                    `${plural(search.found.matches.length, 'match', 'matches')} for “${deep}” in this folder and all below.${
                      search.found.truncated ? ' There can be more: the search stopped early.' : ''
                    }`
                  )}
                </p>
                <Button size="sm" onClick={leaveSearch}>
                  Back to the folder
                </Button>
              </>
            )}
          </div>
        )}
        {search.error && <ErrorNote className="mx-4 my-2" error={search.error} onRetry={search.again} />}

        {shown.length > 0 && (
          <div role="table" aria-label={deep === null ? `Files in ${path}` : 'Files found'} aria-rowcount={shown.length + 1}>
            <div
              role="row"
              className={cx(
                'grid h-8 items-center border-b border-ink px-4 text-xs text-muted @max-3xl:flex @max-3xl:gap-3',
                entryCols,
              )}
            >
              <span role="columnheader" className="flex @max-3xl:w-5">
                <Checkbox
                  aria-label="Select all"
                  checked={on > 0 && on === usable.length}
                  indeterminate={on > 0 && on < usable.length}
                  onChange={(event) =>
                    setTicked(event.target.checked ? new Set(usable.map((entry) => entry.path)) : NO_TICKS)
                  }
                />
              </span>
              <SortHead by="name" label="Name" sort={sort} onSort={onSort} />
              <SortHead by="size" label="Size" sort={sort} onSort={onSort} className="@min-3xl:justify-self-end" />
              <SortHead by="date" label="Changed" sort={sort} onSort={onSort} />
              <span role="columnheader" className="@max-3xl:hidden">
                Owner and group
              </span>
              <span role="columnheader" className="@max-3xl:hidden">
                Permissions
              </span>
              <span role="columnheader" className="sr-only">
                Actions
              </span>
            </div>
            {shown.slice(0, count).map((entry) => (
              <EntryRow
                key={entry.path}
                entry={entry}
                link={linkOf(entry)}
                where={deep === null ? undefined : parentOf(entry.path)}
                readOnly={readOnly}
                noDownload={noDownload}
                cid={cid}
                ticked={ticked.has(entry.path)}
                onTick={tick}
                onAction={act}
              />
            ))}
          </div>
        )}
        {shown.length > count && <More key={count} onSeen={() => setCount(count + STEP * 2)} />}

        {data && !data.entries.length && deep === null && (
          <p className="px-4 py-6 text-muted">
            This folder is empty.{!readOnly && ' Drop files here to upload them, or make one with New.'}
          </p>
        )}
        {data && data.entries.length > 0 && deep === null && !shown.length && (
          <p className="px-4 py-6 text-muted">
            Nothing in this folder matches “{query}”.{' '}
            <button
              type="button"
              className="font-medium text-link underline underline-offset-2"
              onClick={() => setQuery('')}
            >
              Clear the filter
            </button>
          </p>
        )}

        {data && deep === null && (
          <p className="flex flex-wrap gap-x-4 gap-y-1 px-4 pt-3 text-xs text-muted">
            <span>
              {plural(data.entries.length, 'item')}
              {data.truncated && ' shown'}
            </span>
            <span>
              Folder of {data.owner}:{data.group}
            </span>
            {data.free_bytes !== null && <span>{fileSize(data.free_bytes)} free on this disk</span>}
            <a
              href={href({ ...route, file: null, view: 'trash' })}
              className="text-link underline decoration-transparent underline-offset-2 hover:decoration-current"
            >
              Trash
            </a>
            <HelpLink to="files">About files</HelpLink>
          </p>
        )}
      </div>

      {chosen.length > 0 && (
        <SelectionBar label="Selected items" count={plural(chosen.length, 'item')} onClear={() => setTicked(NO_TICKS)}>
          <Button onClick={() => setAsk({ what: 'copy', entries: chosen })}>Copy to</Button>
          <Button blocked={stuck} onClick={() => setAsk({ what: 'move', entries: movable })}>
            Move {movable.length > 0 && movable.length < chosen.length && `${movable.length} `}to
          </Button>
          <Button blocked={stuck} onClick={() => setAsk({ what: 'delete', entries: movable })}>
            Delete{movable.length > 0 && movable.length < chosen.length && ` ${movable.length}`}
          </Button>
        </SelectionBar>
      )}

      {ask?.what === 'name' && (
        <NameDialog
          connection={connection}
          folder={data?.path ?? path}
          // Of a found file, the names next to it are not known here. The server checks again anyway.
          entries={deep === null ? (data?.entries ?? []) : []}
          naming={ask.naming}
          onFile={(file) => navigate({ ...route, path, file, view: 'new' })}
          onDone={() => {
            setTicked(NO_TICKS)
            search.again()
          }}
          onClose={() => setAsk(null)}
        />
      )}
      {(ask?.what === 'copy' || ask?.what === 'move') && (
        <TransferDialog
          connection={connection}
          action={ask.what}
          entries={ask.entries}
          from={data?.path ?? path}
          onDone={after}
          onClose={() => setAsk(null)}
        />
      )}
      {ask?.what === 'delete' && (
        <DeleteDialog connection={connection} entries={ask.entries} onDone={after} onClose={() => setAsk(null)} />
      )}
      {ask?.what === 'permissions' && (
        <PermissionsDialog
          connection={connection}
          entry={ask.entry}
          onDone={search.again}
          onClose={() => setAsk(null)}
        />
      )}
    </>
  )
}

/** Files by name in a folder and everything below it. Null: no search. */
function useSearch(cid: string, path: string, name: string | null, changes: number) {
  const [answer, setAnswer] = useState<{ name: string; found?: FileSearch; error?: ErrorInfo } | null>(null)
  const [round, setRound] = useState(0)
  const [answered, setAnswered] = useState('')
  const asked = `${name}\n${changes}\n${round}`

  useEffect(() => {
    if (name === null) return
    let current = true
    api.searchFiles(cid, path, name).then(
      (found) => {
        if (!current) return
        setAnswer({ name, found })
        setAnswered(asked)
      },
      (error: unknown) => {
        if (!current) return
        setAnswer({ name, error: toErrorInfo(error) })
        setAnswered(asked)
      },
    )
    return () => {
      current = false
    }
  }, [cid, path, name, asked])

  // An answer to another question is not shown, an older one to this question is.
  const own = name !== null && answer?.name === name ? answer : null
  return {
    found: own?.found,
    error: own?.error,
    loading: name !== null && answered !== asked,
    again: () => setRound((value) => value + 1),
  }
}

function SortHead({
  by,
  label,
  sort,
  onSort,
  className,
}: {
  by: SortBy
  label: string
  sort: Sort
  onSort: (sort: Sort) => void
  className?: string
}) {
  const active = sort.by === by
  return (
    <span role="columnheader" aria-sort={active ? (sort.down ? 'descending' : 'ascending') : 'none'} className={className}>
      <button
        type="button"
        // Largest and newest first is what people look for.
        onClick={() => onSort({ by, down: active ? !sort.down : by !== 'name' })}
        className={cx(
          '-mx-1 flex h-6 items-center gap-1 rounded px-1 hover:bg-hover hover:text-ink',
          active && 'font-medium text-ink',
        )}
      >
        {label}
        {active && <ChevronIcon className={sort.down ? undefined : 'rotate-180'} />}
      </button>
    </span>
  )
}

/** Draws the next rows shortly before someone scrolls to them. */
function More({ onSeen }: { onSeen: () => void }) {
  const box = useRef<HTMLDivElement>(null)
  const seen = useRef(onSeen)
  useEffect(() => {
    seen.current = onSeen
  })
  useEffect(() => {
    if (!box.current) return
    const observer = new IntersectionObserver(
      (entries) => {
        if (entries.some((entry) => entry.isIntersecting)) seen.current()
      },
      { root: box.current.closest('.overflow-y-auto'), rootMargin: '800px' },
    )
    observer.observe(box.current)
    return () => observer.disconnect()
  }, [])
  return (
    <div ref={box} className="px-4 py-3">
      <Button size="sm" onClick={onSeen}>
        Show more
      </Button>
    </div>
  )
}
