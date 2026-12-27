import { memo } from 'react'
import { fileDownload } from '@/lib/api'
import { announce } from '@/lib/app'
import { copyText } from '@/lib/clipboard'
import { cx } from '@/lib/cx'
import { fileSize, opensAs } from '@/lib/files'
import { fullTime, when } from '@/lib/format'
import { tip } from '@/lib/tip'
import type { FileEntry } from '@/lib/types'
import { Checkbox } from '../ui/field'
import { Menu, MenuDownload, MenuItem, MenuLine } from '../ui/menu'
import { Mark } from '../ui/status'
import { KindIcon } from './parts'

// Under 768px of table width: the name on the first line, size and date on the second.
export const entryCols =
  'gap-x-4 grid-cols-[20px_minmax(160px,1fr)_80px_124px_minmax(90px,150px)_84px_28px] @max-3xl:gap-x-2 @max-3xl:grid-cols-[24px_auto_minmax(0,1fr)_28px]'

export type EntryAction = 'rename' | 'copy' | 'move' | 'delete' | 'permissions' | 'terminal'

/** Remembered, because a folder can have thousands of them and one tick must not draw all again. */
export const EntryRow = memo(function EntryRow({
  entry,
  link,
  where,
  readOnly,
  noDownload,
  cid,
  ticked,
  onTick,
  onAction,
}: {
  entry: FileEntry
  /** Where a click leads. Null: it cannot be opened. */
  link: string | null
  /** Its folder, in the results of a search. */
  where?: string
  /** Why nothing in this folder can be changed. */
  readOnly: string | null
  noDownload: string | null
  cid: string
  ticked: boolean
  onTick: (path: string, on: boolean) => void
  onAction: (entry: FileEntry, action: EntryAction) => void
}) {
  const { name, kind } = entry
  const fixed = entry.locked ?? readOnly
  const opens = opensAs(entry)
  const broken = kind === 'link' && entry.target_kind === 'missing'

  return (
    <div
      role="row"
      className={cx(
        'grid min-h-9 items-center border-b px-4 hover:bg-hover @max-3xl:py-1.5 [content-visibility:auto] [contain-intrinsic-size:auto_37px]',
        entryCols,
        ticked && 'bg-accent-wash',
      )}
    >
      <div role="cell" className="flex">
        {entry.usable && (
          <Checkbox aria-label={`Select ${name}`} checked={ticked} onChange={(event) => onTick(entry.path, event.target.checked)} />
        )}
      </div>
      <div role="rowheader" className="flex min-w-0 items-center gap-2 py-1 @max-3xl:col-span-2 @max-3xl:py-0">
        <KindIcon kind={kind} />
        <span className="min-w-0">
          <span className="flex min-w-0 items-baseline gap-2">
            {link ? (
              <a
                href={link}
                {...tip(name.length > 30 && name)}
                className="min-w-0 truncate font-medium hover:underline hover:underline-offset-2"
              >
                {name}
              </a>
            ) : (
              <span
                className="min-w-0 truncate font-medium"
                {...tip(!entry.usable && 'Its name has characters that this app cannot handle. Use the terminal for it.')}
              >
                {name}
              </span>
            )}
            {kind === 'link' && entry.target && (
              <span className="min-w-0 shrink-9999 truncate text-xs text-muted" {...tip(entry.target)}>
                <span aria-hidden>→</span>
                <span className="sr-only">points to</span> {entry.target}
              </span>
            )}
            {broken && (
              <span className="inline-flex shrink-0 items-center gap-1.5 text-xs text-amber">
                <Mark tone="action" />
                Broken link
              </span>
            )}
            {entry.project && (
              <span className="min-w-0 shrink-9999 truncate text-xs text-muted">Docker project {entry.project}</span>
            )}
          </span>
          {where !== undefined && <span className="block truncate font-mono text-xs text-muted">{where}</span>}
        </span>
      </div>
      <div
        role="cell"
        // The padding and margin on phones put this line under the name, with or without a size.
        className="text-right text-muted tabular-nums @max-3xl:col-start-2 @max-3xl:row-start-2 @max-3xl:pl-4 @max-3xl:text-xs"
      >
        {entry.size !== null && kind === 'file' && <span className="@max-3xl:ml-2">{fileSize(entry.size)}</span>}
      </div>
      <div
        role="cell"
        className="truncate text-muted tabular-nums @max-3xl:col-start-3 @max-3xl:row-start-2 @max-3xl:text-xs"
        {...tip(fullTime(entry.modified_at))}
      >
        <time dateTime={entry.modified_at}>{when(entry.modified_at)}</time>
      </div>
      <div role="cell" className="truncate text-muted @max-3xl:hidden" {...tip(`${entry.owner}:${entry.group}`)}>
        {entry.owner}:{entry.group}
      </div>
      <div role="cell" className="font-mono text-xs text-muted @max-3xl:hidden" {...tip(`As a number: ${entry.mode}`)}>
        {entry.permissions}
      </div>
      <div role="cell" className="@max-3xl:col-start-4 @max-3xl:row-start-1">
        {entry.usable && (
          <Menu label={`More for ${name}`}>
            {(kind === 'file' || kind === 'folder' || opens) &&
              (noDownload ? (
                <MenuItem blocked={noDownload} onSelect={() => {}}>
                  Download
                </MenuItem>
              ) : (
                <MenuDownload
                  href={fileDownload(cid, entry.path)}
                  note={opens === 'folder' ? 'Everything in it, as one .tar.gz file' : undefined}
                >
                  Download
                </MenuDownload>
              ))}
            <MenuItem
              onSelect={async () => announce((await copyText(entry.path)) ? 'Path copied.' : 'The path could not be copied.')}
            >
              Copy the path
            </MenuItem>
            {opens === 'folder' && <MenuItem onSelect={() => onAction(entry, 'terminal')}>Open a terminal here</MenuItem>}
            <MenuLine />
            <MenuItem blocked={fixed} onSelect={() => onAction(entry, 'rename')}>
              Rename
            </MenuItem>
            <MenuItem onSelect={() => onAction(entry, 'copy')}>Copy to</MenuItem>
            <MenuItem blocked={fixed} onSelect={() => onAction(entry, 'move')}>
              Move to
            </MenuItem>
            <MenuItem
              blocked={readOnly ?? (kind === 'link' && 'A link has none of its own. Change what it points to.')}
              onSelect={() => onAction(entry, 'permissions')}
            >
              Permissions
            </MenuItem>
            <MenuLine />
            <MenuItem blocked={fixed} onSelect={() => onAction(entry, 'delete')}>
              Delete
            </MenuItem>
          </Menu>
        )}
      </div>
    </div>
  )
})
