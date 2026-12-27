import { toErrorInfo } from './api'
import { capital, errorText, plural } from './format'
import type { Connection, FileEntry, FileResult } from './types'

// --- paths

export const parentOf = (path: string) => path.slice(0, path.lastIndexOf('/')) || '/'
export const nameOf = (path: string) => path.slice(path.lastIndexOf('/') + 1) || '/'
export const joinPath = (folder: string, name: string) => `${folder === '/' ? '' : folder}/${name}`

/** Whether `path` is `folder` or something below it. */
export const isInside = (path: string, folder: string) => path === folder || path.startsWith(joinPath(folder, ''))

/** Where Linux puts it, unless someone chose another place. */
export const homeOf = (connection: Connection) =>
  connection.username === 'root' ? '/root' : `/home/${connection.username}`

/** What was typed or pasted, as the server wants it: from the top, without "." and "..". */
export function cleanPath(typed: string, from: string, home: string): string {
  const text = typed.trim()
  const full = /^~(?=\/|$)/.test(text) ? home + text.slice(1) : text.startsWith('/') ? text : `${from}/${text}`
  const parts: string[] = []
  for (const part of full.split('/')) {
    if (part === '..') parts.pop()
    else if (part && part !== '.') parts.push(part)
  }
  return `/${parts.join('/')}`
}

/** Every folder on the way to `path`, and `path` itself. */
export function crumbsOf(path: string): { name: string; path: string }[] {
  const names = path.split('/').filter(Boolean)
  return [
    { name: '/', path: '/' },
    ...names.map((name, index) => ({ name, path: `/${names.slice(0, index + 1).join('/')}` })),
  ]
}

/** Why something cannot have this name, or null. */
export function nameProblem(name: string, taken: FileEntry[] = []): string | null {
  if (!name) return 'Type a name.'
  if (name.includes('/')) return 'A name cannot contain a slash.'
  if (name === '.' || name === '..') return 'This name is reserved.'
  if (/[\x00-\x1f\x7f]/.test(name)) return 'A name cannot contain line breaks or tabs.'
  if (new TextEncoder().encode(name).length > 255) return 'This name is too long.'
  const same = taken.find((entry) => entry.name === name)
  return same ? `There is already a ${kindWord(same.kind)} with this name here.` : null
}

// --- entries

const KIND: Record<FileEntry['kind'], string> = {
  file: 'file',
  folder: 'folder',
  link: 'link',
  other: 'device or socket',
}
export const kindWord = (kind: FileEntry['kind']) => KIND[kind]

/** What opens when it is clicked. Null: nothing. */
export function opensAs(entry: FileEntry): 'file' | 'folder' | null {
  const kind = entry.kind === 'link' ? entry.target_kind : entry.kind
  return entry.usable && (kind === 'file' || kind === 'folder') ? kind : null
}

/** "app.conf", or "3 items". */
export const nameAll = (paths: string[]) => (paths.length === 1 ? nameOf(paths[0]!) : plural(paths.length, 'item'))

export type SortBy = 'name' | 'size' | 'date'
export interface Sort {
  by: SortBy
  /** Largest, or newest, first. */
  down: boolean
}

const names = new Intl.Collator(undefined, { numeric: true, sensitivity: 'base' })
const isFolder = (entry: FileEntry) => entry.kind === 'folder' || (entry.kind === 'link' && entry.target_kind === 'folder')

/** Folders always come first. */
export function sortEntries(entries: FileEntry[], { by, down }: Sort): FileEntry[] {
  const sign = down ? -1 : 1
  return [...entries].sort((a, b) => {
    const folders = Number(isFolder(b)) - Number(isFolder(a))
    if (folders) return folders
    const order =
      by === 'size'
        ? (a.size ?? 0) - (b.size ?? 0)
        : by === 'date'
          ? Date.parse(a.modified_at) - Date.parse(b.modified_at)
          : 0
    return sign * (order || names.compare(a.name, b.name))
  })
}

export function fileSize(bytes: number): string {
  if (bytes < 1024) return plural(bytes, 'byte')
  let value = bytes
  let unit = -1
  do {
    value /= 1024
    unit++
  } while (value >= 1023.5 && unit < 4)
  return `${value < 9.95 ? value.toFixed(1) : Math.round(value)} ${['KB', 'MB', 'GB', 'TB', 'PB'][unit]}`
}

/** Files that usually hold a password or a key, by their name. */
export function holdsPasswords(path: string): boolean {
  const name = nameOf(path).toLowerCase()
  return (
    /(^|\.)env(\.|$)/.test(name) ||
    /\.(pem|key|p12|pfx|ppk|kdbx)$/.test(name) ||
    /passw|secret|credential|token/.test(name) ||
    /^(g?shadow-?|id_[a-z0-9]+|\.pgpass|\.my\.cnf|\.netrc|\.npmrc|\.git-credentials)$/.test(name) ||
    path.endsWith('/.docker/config.json')
  )
}

// --- several at once

/** The server takes at most this many in one request. */
const BATCH = 200

/** Every item gets an answer, also when the connection breaks between two requests. */
export async function inBatches(items: string[], work: (part: string[]) => Promise<FileResult[]>): Promise<FileResult[]> {
  const results: FileResult[] = []
  for (let at = 0; at < items.length; at += BATCH) {
    const part = items.slice(at, at + BATCH)
    try {
      results.push(...(await work(part)))
    } catch (error) {
      if (!at) throw error
      const why = errorText(toErrorInfo(error))
      const failed = (path: string, message: string) => ({ path, ok: false, message, entry: null, trash_id: null })
      results.push(...part.map((path) => failed(path, `No answer for this one. ${why}`)))
      results.push(...items.slice(at + BATCH).map((path) => failed(path, 'Not tried any more.')))
      break
    }
  }
  return results
}

// --- places visited, for this browser tab

interface Visits {
  /** The folder to come back to. */
  last?: string
  /** The project that was chosen then. */
  project?: string
  /** Newest first. */
  recent: string[]
}

const visitsKey = (connection: Connection) => `files.${connection.host}:${connection.port}`

export function visitsOf(connection: Connection): Visits {
  try {
    return { recent: [], ...(JSON.parse(sessionStorage.getItem(visitsKey(connection)) ?? '{}') as Partial<Visits>) }
  } catch {
    return { recent: [] }
  }
}

export function rememberFolder(connection: Connection, path: string, project?: string) {
  const recent = [path, ...visitsOf(connection).recent.filter((item) => item !== path)].slice(0, 8)
  try {
    sessionStorage.setItem(visitsKey(connection), JSON.stringify({ last: path, project, recent }))
  } catch {}
}

// --- permissions

export const WHO = ['Owner', 'Group', 'Others'] as const
export const MAY = [
  { bit: 4, label: 'Read' },
  { bit: 2, label: 'Write' },
  { bit: 1, label: 'Run' },
] as const

/** "0644" with one right of owner (0), group (1) or others (2) switched. */
export function withRight(mode: string, who: number, bit: number, on: boolean): string {
  const digits = [...mode].map(Number)
  digits[who + 1] = on ? digits[who + 1]! | bit : digits[who + 1]! & ~bit
  return digits.join('')
}

export const hasRight = (mode: string, who: number, bit: number) => (Number(mode[who + 1]) & bit) > 0

/** The first digit, which most files do not use. */
export function specialRights(mode: string, folder: boolean): string | null {
  const digit = Number(mode[0])
  const words = [
    digit & 4 && !folder && 'runs with the rights of its owner',
    digit & 2 && (folder ? 'new files in it get its group' : 'runs with the rights of its group'),
    digit & 1 && folder && 'only the owner of a file can delete it from here',
  ].filter(Boolean)
  return words.length ? `${capital(words.join(', '))}. This is the first of the four digits and stays as it is.` : null
}
