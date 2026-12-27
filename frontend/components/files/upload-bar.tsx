'use client'

import { cx } from '@/lib/cx'
import { fileSize } from '@/lib/files'
import { errorText, plural } from '@/lib/format'
import { tip } from '@/lib/tip'
import {
  answerUpload,
  cancelUpload,
  clearUploads,
  isMoving,
  isOpen,
  retryUpload,
  uploads,
  type Upload,
} from '@/lib/upload'
import { Button } from '../ui/button'
import { Mark, Working } from '../ui/status'

/** Files on their way to the server, and what became of them. */
export function UploadBar({ cid }: { cid: string }) {
  const items = uploads.use((state) => state[cid])
  if (!items?.length) return null

  const asks = items.filter((item) => item.state === 'exists')
  const open = items.filter(isOpen)
  const moving = items.some((item) => item.state === 'waiting' || isMoving(item))
  const done = items.filter((item) => item.state === 'done').length
  const failed = items.filter((item) => item.state === 'failed').length
  const title = moving
    ? `Uploading, ${done} of ${items.length} done`
    : [`${plural(done, 'file')} uploaded`, failed && `${failed} failed`].filter(Boolean).join(', ')

  return (
    <section aria-label="Uploads" className="enter-up shrink-0 border-t border-ink bg-surface">
      <div className="flex min-h-10 flex-wrap items-center gap-2 px-4 py-1">
        <h2 className="min-w-0 flex-1 font-semibold">{title}</h2>
        {asks.length > 1 && (
          <>
            <Button size="sm" onClick={() => asks.forEach((item) => answerUpload(cid, item.id, true))}>
              Replace all {asks.length}
            </Button>
            <Button size="sm" onClick={() => asks.forEach((item) => answerUpload(cid, item.id, false))}>
              Skip all {asks.length}
            </Button>
          </>
        )}
        {open.length > 0 ? (
          <Button
            size="sm"
            variant="quiet"
            onClick={() => {
              // The waiting ones first, or the next one would start.
              open.filter((item) => !isMoving(item)).forEach((item) => cancelUpload(cid, item.id))
              open.filter((item) => item.state === 'sending').forEach((item) => cancelUpload(cid, item.id))
            }}
          >
            Cancel all
          </Button>
        ) : (
          <Button size="sm" variant="quiet" onClick={() => clearUploads(cid)}>
            Close
          </Button>
        )}
      </div>
      <ul className="max-h-44 overflow-y-auto border-t">
        {items.map((item) => (
          <Row key={item.id} cid={cid} item={item} />
        ))}
      </ul>
    </section>
  )
}

function Row({ cid, item }: { cid: string; item: Upload }) {
  const { id, name, size, sent, state, error } = item
  const share = size ? Math.floor((sent / size) * 100) : 0
  return (
    <li className="flex min-h-9 flex-wrap items-center gap-x-3 gap-y-0.5 border-b px-4 py-1 last:border-b-0">
      <span className="min-w-0 flex-1 basis-48 truncate" {...tip(`${name}, to ${item.folder}`)}>
        <span className="font-medium">{name}</span>{' '}
        <span className="text-xs text-muted">
          {fileSize(size)} to <span className="font-mono">{item.folder}</span>
        </span>
      </span>
      {state === 'sending' && (
        <>
          <span
            role="progressbar"
            aria-label={`Upload of ${name}`}
            aria-valuenow={share}
            className="h-1.5 w-28 overflow-hidden rounded-sm bg-sunken"
          >
            <span className="block h-full bg-ink-2" style={{ width: `${share}%` }} />
          </span>
          <span className="w-9 text-right text-xs text-muted tabular-nums">{share}%</span>
        </>
      )}
      {state !== 'sending' && (
        <span
          className={cx(
            'flex min-w-0 items-center gap-2',
            state === 'failed' ? 'text-red' : state === 'exists' ? 'text-amber' : 'text-muted',
          )}
        >
          {state === 'checking' && <Working />}
          {state === 'done' && <Mark tone="ok" />}
          {state === 'exists' && <Mark tone="action" />}
          {state === 'failed' && <Mark tone="bad" />}
          <span className="min-w-0 wrap-anywhere">
            {state === 'failed' && error
              ? errorText(error)
              : {
                  waiting: 'Waiting',
                  exists: 'Already in this folder',
                  checking: 'The server checks it',
                  done: 'Uploaded',
                  failed: 'Failed',
                  cancelled: 'Not uploaded',
                }[state]}
          </span>
        </span>
      )}
      {state === 'exists' && (
        <span className="flex gap-1">
          <Button size="sm" onClick={() => answerUpload(cid, id, true)}>
            Replace<span className="sr-only"> {name}</span>
          </Button>
          <Button size="sm" onClick={() => answerUpload(cid, id, false)}>
            Skip<span className="sr-only"> {name}</span>
          </Button>
        </span>
      )}
      {(state === 'sending' || state === 'waiting') && (
        <Button size="sm" variant="quiet" onClick={() => cancelUpload(cid, id)}>
          Cancel<span className="sr-only"> the upload of {name}</span>
        </Button>
      )}
      {state === 'failed' && error?.code !== 'file_exists' && error?.code !== 'invalid_request' && (
        <Button size="sm" variant="quiet" onClick={() => retryUpload(cid, id)}>
          Try again<span className="sr-only"> to upload {name}</span>
        </Button>
      )}
    </li>
  )
}
