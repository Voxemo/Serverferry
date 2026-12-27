'use client'

import { downloadText } from '@/lib/download'
import { plural, stamp } from '@/lib/format'
import { logQuery, type LogOptions } from '@/lib/log-options'
import { ChevronIcon } from '../ui/icons'
import { Menu, MenuDownload, MenuItem, MenuLine } from '../ui/menu'

/** Saves a log as .txt: what is on screen from here, more than that from the server. */
export function LogExport({
  name,
  source,
  options,
  search,
  matches,
  text,
}: {
  /** Start of the file's name. */
  name: string
  /** Address of the download. */
  source: string
  options: LogOptions
  search: string
  matches: number
  text: () => string
}) {
  const file = (extra: string) => `${name}${extra}_${stamp()}`
  const url = (filter: string) => {
    const query = logQuery({ ...options, mode: 'tail', since: '', search: filter })
    query.delete('follow')
    query.set('lines', '0')
    return `${source}?${query}`
  }
  const needle = search.toLowerCase()

  return (
    <Menu
      label="Export as .txt"
      trigger={
        <>
          Export .txt
          <ChevronIcon />
        </>
      }
    >
      <MenuItem onSelect={() => downloadText(file(''), text())}>The lines shown</MenuItem>
      {search && (
        <MenuItem
          blocked={!matches && 'Nothing here matches the search'}
          onSelect={() =>
            downloadText(
              file('_matches'),
              text()
                .split('\n')
                .filter((line) => line.toLowerCase().includes(needle))
                .join('\n'),
            )
          }
        >
          Only the {plural(matches, 'matching line')}
        </MenuItem>
      )}
      <MenuLine />
      {search && <MenuDownload href={url(search)}>Every line in the whole log with “{search}”</MenuDownload>}
      <MenuDownload href={url('')} note="Can be large. Stops at 100 MB.">
        The whole log
      </MenuDownload>
    </Menu>
  )
}
