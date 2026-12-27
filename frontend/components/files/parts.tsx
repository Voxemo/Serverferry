import type { ReactNode } from 'react'
import { fileDownload } from '@/lib/api'
import { cx } from '@/lib/cx'
import { nameOf } from '@/lib/files'
import type { Connection, FileEntry, FileResult } from '@/lib/types'
import { uploads, isMoving } from '@/lib/upload'
import { EnvironmentMark } from '../shell/environment'
import { Button } from '../ui/button'
import { Dialog } from '../ui/dialog'
import { DeviceIcon, FileIcon, FileLinkIcon, FolderIcon } from '../ui/icons'
import { Mark } from '../ui/status'

const ICONS = { folder: FolderIcon, file: FileIcon, link: FileLinkIcon, other: DeviceIcon }
const WORDS = { folder: 'Folder', file: 'File', link: 'Link', other: 'Device or socket' }

export function KindIcon({ kind }: { kind: FileEntry['kind'] }) {
  const Icon = ICONS[kind]
  return (
    <span className={cx('flex shrink-0', kind === 'folder' ? 'text-ink-2' : 'text-muted')}>
      <Icon />
      <span className="sr-only">{WORDS[kind]}: </span>
    </span>
  )
}

/** In the title of everything that changes the server. */
export const ServerMark = ({ connection }: { connection: Connection }) => (
  <EnvironmentMark environment={connection.environment} className="h-6 text-xs" />
)

/** Why nothing can be downloaded now, or null. The server sends or takes one file at a time per connection. */
export function useDownloadBlock(cid: string): string | null {
  const busy = uploads.use((state) => Boolean(state[cid]?.some(isMoving)))
  return busy ? 'Wait until the upload is finished' : null
}

/** A real link, so the browser saves the file without holding it in memory. */
export function DownloadButton({ cid, path, framed }: { cid: string; path: string; framed?: boolean }) {
  const blocked = useDownloadBlock(cid)
  if (blocked) {
    return (
      <Button size="sm" variant={framed ? 'default' : 'quiet'} blocked={blocked}>
        Download
      </Button>
    )
  }
  return (
    <a
      href={fileDownload(cid, path)}
      download
      className={cx(
        'inline-flex h-7 shrink-0 items-center rounded px-2.5 text-[13px] font-medium transition-colors duration-100 hover:bg-hover',
        framed ? 'border border-line-strong bg-surface text-ink hover:border-control' : 'text-ink-2 hover:text-ink',
      )}
    >
      Download<span className="sr-only"> {nameOf(path)}</span>
    </a>
  )
}

/** What can be done with the ticked rows. */
export function SelectionBar({
  label,
  count,
  onClear,
  children,
}: {
  label: string
  count: string
  onClear: () => void
  children: ReactNode
}) {
  return (
    <div
      role="region"
      aria-label={label}
      className="enter-up z-10 flex shrink-0 flex-wrap items-center gap-2 border-t border-ink bg-surface px-4 py-2"
    >
      <p className="min-w-0 flex-1 font-semibold max-sm:basis-full">{count} selected</p>
      <Button variant="quiet" onClick={onClear}>
        Clear
      </Button>
      {children}
    </div>
  )
}

/** The names a question is about. All of them, because that is what is going to happen. */
export function PathList({ paths }: { paths: string[] }) {
  return (
    <ul
      tabIndex={paths.length > 8 ? 0 : undefined}
      aria-label="Chosen items"
      className="max-h-40 overflow-y-auto rounded border bg-sunken px-3 py-2 font-mono text-xs leading-5"
    >
      {paths.map((path) => (
        <li key={path} className="wrap-anywhere">
          {path}
        </li>
      ))}
    </ul>
  )
}

/** What became of each one, when not everything worked. */
export function ResultsDialog({
  connection,
  title,
  results,
  onClose,
}: {
  connection: Connection
  title: string
  results: FileResult[]
  onClose: () => void
}) {
  const failed = results.filter((result) => !result.ok)
  const worked = results.filter((result) => result.ok)
  return (
    <Dialog
      wide
      mark={<ServerMark connection={connection} />}
      title={results.length === 1 ? `${title}: it did not work` : `${title}: ${failed.length} of ${results.length} did not work`}
      onClose={onClose}
      footer={<Button onClick={onClose}>Close</Button>}
    >
      <ul className="grid grid-cols-[minmax(0,1fr)] gap-2">
        {[...failed, ...worked].map((result, index) => (
          <li key={index} className="flex items-start gap-2">
            <Mark tone={result.ok ? 'ok' : 'bad'} className="mt-1.5" />
            <p className="min-w-0 flex-1 wrap-anywhere">
              <span className="font-mono text-xs font-medium">{result.path}</span>
              <span className="block text-ink-2">{result.message}</span>
            </p>
          </li>
        ))}
      </ul>
    </Dialog>
  )
}
