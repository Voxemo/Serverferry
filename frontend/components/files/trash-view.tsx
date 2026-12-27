'use client'

import { useState } from 'react'
import { api } from '@/lib/api'
import { fileSize, inBatches, nameAll, nameOf, parentOf } from '@/lib/files'
import { fullTime, plural, serverName, when } from '@/lib/format'
import { keys, useResource } from '@/lib/resource'
import { href, type Route } from '@/lib/route'
import { tip } from '@/lib/tip'
import type { Connection, TrashItem } from '@/lib/types'
import { useAction } from '@/hooks/use-action'
import { Toolbar } from '../shell/toolbar'
import { Button } from '../ui/button'
import { Dialog } from '../ui/dialog'
import { ErrorNote } from '../ui/error-note'
import { Checkbox } from '../ui/field'
import { Working } from '../ui/status'
import type { Outcome } from './outcome'
import { KindIcon, PathList, SelectionBar, ServerMark } from './parts'

/** The ids go to the server, but people know the paths. */
export async function restore(cid: string, items: Pick<TrashItem, 'id' | 'path'>[]): Promise<Outcome> {
  const paths = items.map((item) => item.path)
  const results = await inBatches(
    items.map((item) => item.id),
    (ids) => api.restoreFromTrash(cid, ids),
  )
  const what = nameAll(paths)
  return {
    results: results.map((result, index) => ({ ...result, path: paths[index] ?? result.path })),
    title: `Put back ${what}`,
    done: `${what} ${items.length === 1 ? 'is' : 'are'} back in the old place.`,
  }
}

const cols =
  'gap-x-4 grid-cols-[20px_minmax(0,1fr)_80px_minmax(120px,190px)_200px] @max-3xl:gap-x-2 @max-3xl:grid-cols-[24px_minmax(0,1fr)_auto]'

/** What was deleted with this app on this server. */
export function TrashView({
  connection,
  route,
  onOutcome,
}: {
  connection: Connection
  route: Route
  onOutcome: (outcome: Outcome) => void
}) {
  const cid = connection.id
  const trash = useResource(keys.trash(cid), () => api.trash(cid))
  const { data, error } = trash
  const action = useAction()
  const [ticked, setTicked] = useState<string[]>([])
  const [emptying, setEmptying] = useState<TrashItem[] | null>(null)
  const chosen = (data ?? []).filter((item) => ticked.includes(item.id))
  const known = (data ?? []).flatMap((item) => item.size ?? [])
  const total = known.reduce((sum, size) => sum + size, 0)

  async function putBack(items: TrashItem[]) {
    const outcome = await action.run(items.length === 1 ? items[0]!.id : 'restore', () => restore(cid, items))
    if (!outcome) return
    setTicked([])
    onOutcome(outcome)
  }

  return (
    <>
      <Toolbar>
        <Button size="sm" disabled={!data?.length} onClick={() => setEmptying(data ?? null)}>
          Empty the trash
        </Button>
        <Button size="sm" variant="quiet" busy={trash.loading && Boolean(data)} onClick={() => void trash.reload()}>
          Read again
        </Button>
      </Toolbar>
      <div className="@container min-h-0 flex-1 overflow-y-auto pb-8">
        <div className="flex min-h-11 flex-wrap items-center gap-x-3 px-4 py-1.5">
          <h2 tabIndex={-1} className="font-semibold">
            Trash
          </h2>
          <p className="min-w-0 flex-1 text-muted">
            {data &&
              (data.length
                ? `${plural(data.length, 'item')}, ${known.length < data.length ? 'at least ' : ''}${fileSize(total)}. Kept until someone empties it.`
                : 'What you delete in Files comes here.')}
          </p>
          <a
            href={href({ ...route, view: null, file: null })}
            className="font-medium text-link underline underline-offset-2"
          >
            Back to the files
          </a>
        </div>
        <div className="grid gap-2 px-4 not-empty:pb-2">
          {error && <ErrorNote error={error} onRetry={() => void trash.reload()} />}
          {action.error && <ErrorNote error={action.error} />}
        </div>
        {!data && !error && (
          <p className="flex items-center gap-2 p-4 text-muted">
            <Working /> Reading the trash
          </p>
        )}
        {data && !data.length && <p className="px-4 py-6 text-muted">The trash is empty.</p>}
        {data && data.length > 0 && (
          <div role="table" aria-label="Trash">
            <div role="row" className={`grid h-8 items-center border-b border-ink px-4 text-xs text-muted ${cols}`}>
              <span role="columnheader" className="flex">
                <Checkbox
                  aria-label="Select all"
                  checked={chosen.length === data.length}
                  indeterminate={chosen.length > 0 && chosen.length < data.length}
                  onChange={(event) => setTicked(event.target.checked ? data.map((item) => item.id) : [])}
                />
              </span>
              <span role="columnheader">Name and old place</span>
              <span role="columnheader" className="text-right @max-3xl:hidden">
                Size
              </span>
              <span role="columnheader" className="@max-3xl:hidden">
                Deleted
              </span>
              <span role="columnheader" className="sr-only">
                Actions
              </span>
            </div>
            {data.map((item) => {
              const name = nameOf(item.path)
              const size = item.size === null ? 'Size not known' : fileSize(item.size)
              return (
                <div
                  key={item.id}
                  role="row"
                  className={`grid min-h-9 items-center border-b px-4 py-1 hover:bg-hover [content-visibility:auto] [contain-intrinsic-size:auto_45px] ${cols} ${ticked.includes(item.id) ? 'bg-accent-wash' : ''}`}
                >
                  <div role="cell" className="flex">
                    <Checkbox
                      aria-label={`Select ${name}`}
                      checked={ticked.includes(item.id)}
                      onChange={(event) =>
                        setTicked(
                          event.target.checked ? [...ticked, item.id] : ticked.filter((other) => other !== item.id),
                        )
                      }
                    />
                  </div>
                  <div role="rowheader" className="flex min-w-0 items-center gap-2" {...tip(item.path)}>
                    <KindIcon kind={item.kind} />
                    <span className="min-w-0">
                      <span className="block truncate font-medium">{name}</span>
                      <span className="block truncate font-mono text-xs text-muted">{parentOf(item.path)}</span>
                      <span className="block truncate text-xs text-muted @min-3xl:hidden">
                        {size}, {when(item.deleted_at)} by {item.deleted_by}
                      </span>
                    </span>
                  </div>
                  <div role="cell" className="text-right text-muted tabular-nums @max-3xl:hidden">
                    {item.size === null ? <span {...tip(size)}>?</span> : size}
                  </div>
                  <div role="cell" className="min-w-0 text-muted @max-3xl:hidden" {...tip(fullTime(item.deleted_at))}>
                    <span className="block truncate">{when(item.deleted_at)}</span>
                    <span className="block truncate text-xs">by {item.deleted_by}</span>
                  </div>
                  <div role="cell" className="flex justify-end @max-3xl:flex-col @max-3xl:items-end">
                    <Button
                      size="sm"
                      variant="quiet"
                      busy={action.busy === item.id}
                      blocked={action.busy && action.busy !== item.id && 'Wait until the other one is back'}
                      onClick={() => void putBack([item])}
                    >
                      Put back<span className="sr-only"> {name}</span>
                    </Button>
                    <Button size="sm" variant="quiet" onClick={() => setEmptying([item])}>
                      Delete for good<span className="sr-only">: {name}</span>
                    </Button>
                  </div>
                </div>
              )
            })}
          </div>
        )}
      </div>
      {chosen.length > 0 && (
        <SelectionBar label="Selected items" count={plural(chosen.length, 'item')} onClear={() => setTicked([])}>
          <Button busy={action.busy === 'restore'} onClick={() => void putBack(chosen)}>
            Put back
          </Button>
          <Button onClick={() => setEmptying(chosen)}>Delete for good</Button>
        </SelectionBar>
      )}
      {emptying && (
        <EmptyDialog
          connection={connection}
          items={emptying}
          onDone={(outcome) => {
            setTicked([])
            onOutcome(outcome)
          }}
          onClose={() => setEmptying(null)}
        />
      )}
    </>
  )
}

function EmptyDialog({
  connection,
  items,
  onDone,
  onClose,
}: {
  connection: Connection
  items: TrashItem[]
  onDone: (outcome: Outcome) => void
  onClose: () => void
}) {
  const request = useAction()
  const paths = items.map((item) => item.path)
  const one = items.length === 1
  const what = nameAll(paths)

  async function run() {
    const results = await request.run('empty', () =>
      inBatches(
        items.map((item) => item.id),
        (ids) => api.emptyTrash(connection.id, ids),
      ),
    )
    if (!results) return
    onDone({
      results: results.map((result, index) => ({ ...result, path: paths[index] ?? result.path })),
      title: `Delete ${what} for good`,
      done: `${what} ${one ? 'is' : 'are'} deleted for good.`,
    })
    onClose()
  }

  return (
    <Dialog
      mark={<ServerMark connection={connection} />}
      title={`Delete ${what} for good on ${serverName(connection)}`}
      onClose={onClose}
      footer={
        <>
          <Button autoFocus onClick={onClose}>
            {request.busy ? 'Close' : 'Cancel'}
          </Button>
          <Button variant="danger" busy={Boolean(request.busy)} onClick={() => void run()}>
            Delete for good
          </Button>
        </>
      }
    >
      <div className="grid grid-cols-[minmax(0,1fr)] gap-3 text-ink-2">
        <PathList paths={paths} />
        <p>
          <span className="font-medium text-ink">This cannot be undone.</span> {one ? 'It is' : 'They are'} removed from
          the disk{items.some((item) => item.kind === 'folder') && ', with everything inside'}. Nobody can put{' '}
          {one ? 'it' : 'them'} back, also not with this app.
        </p>
        {request.busy && <p aria-live="polite">Waiting for the server.</p>}
        {request.error && <ErrorNote error={request.error} />}
      </div>
    </Dialog>
  )
}
