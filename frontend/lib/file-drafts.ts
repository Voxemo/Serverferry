import type { Text } from '@codemirror/state'
import { createStore } from './store'
import type { Connection, FileContent } from './types'

/** The file as it was read or saved last. What is in the editor is compared with this. */
export interface Base {
  /** Null: not on the server yet. */
  content: FileContent | null
  text: string
  sha256: string | null
  eol: 'lf' | 'crlf'
}

export const NOTHING: Base = { content: null, text: '', sha256: null, eol: 'lf' }

/** Text that was typed and not saved. */
export interface Draft {
  server: string
  path: string
  doc: Text
  base: Base
}

/**
 * Only in memory, because it can contain passwords. It outlives the screen of the file, so nothing is lost when the
 * connection ends while someone types.
 */
export const drafts = createStore<{ all: Draft[] }>({ all: [] })

export const serverOf = (connection: Pick<Connection, 'host' | 'port'>) => `${connection.host}:${connection.port}`

const isOther = (server: string, path: string) => (draft: Draft) => draft.server !== server || draft.path !== path

export const findDraft = (server: string, path: string) =>
  drafts.get().all.find((draft) => draft.server === server && draft.path === path)

export const keepDraft = (draft: Draft) => write([...drafts.get().all.filter(isOther(draft.server, draft.path)), draft])

export function dropDraft(server: string, path: string) {
  if (findDraft(server, path)) write(drafts.get().all.filter(isOther(server, path)))
}

/** Closing or reloading the page would lose them. Only the browser itself may ask about that, in its own words. */
const warn = (event: BeforeUnloadEvent) => event.preventDefault()

function write(all: Draft[]) {
  drafts.set({ all })
  if (all.length) window.addEventListener('beforeunload', warn)
  else window.removeEventListener('beforeunload', warn)
}
