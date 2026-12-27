import type { Tone } from '@/components/ui/status'
import { capital, plural, when } from './format'
import { invalidate, keys } from './resource'
import { createStore, remembered } from './store'
import type { Connection, GitAction, GitBranch, GitChange, GitRepo } from './types'

/** The buttons of a repository, in the order they are shown. A commit is made in its changes. */
export const GIT_ACTIONS: { id: Exclude<GitAction, 'commit'>; label: string }[] = [
  { id: 'fetch', label: 'Check for new commits' },
  { id: 'pull', label: 'Pull' },
  { id: 'push', label: 'Push' },
  { id: 'switch', label: 'Switch branch or tag' },
  { id: 'go_back', label: 'Go back' },
]

/** The last folder of its path, which is how people call it. */
export const repoName = (path: string) => path.split('/').filter(Boolean).at(-1) ?? '/'

/** Read it again: the list, and everything about this repository. */
export function refreshRepo(cid: string, path: string) {
  invalidate(keys.gitRepos(cid))
  invalidate(keys.gitRepo(cid, path))
}

// --- state in words

export interface Described {
  tone: Tone
  text: string
  /** For the hover text, and below the state where there is room. */
  more?: string
}

const commits = (count: number) => plural(count, 'commit')

/** Against its branch at the remote, as of the last fetch. */
function compared(item: Pick<GitRepo | GitBranch, 'upstream' | 'ahead' | 'behind'>): Described {
  const { upstream, ahead, behind } = item
  if (!upstream) return { tone: 'idle', text: 'Follows no remote branch', more: 'So there is nothing to pull from' }
  if (ahead === null || behind === null) return { tone: 'idle', text: `Not compared with ${upstream}` }
  if (ahead && behind) {
    return {
      tone: 'action',
      text: 'Both sides have new commits',
      more: `${commits(behind)} to pull, and ${commits(ahead)} only on this server`,
    }
  }
  if (behind) return { tone: 'action', text: `${commits(behind)} to pull`, more: `From ${upstream}` }
  if (ahead) return { tone: 'idle', text: `${commits(ahead)} only here`, more: `A push sends ${ahead === 1 ? 'it' : 'them'} to ${upstream}` }
  return { tone: 'ok', text: 'Up to date', more: `The same as ${upstream} at the last check` }
}

export function describeRepo(repo: GitRepo): Described {
  if (repo.problem) return { tone: 'bad', text: 'Could not be read', more: repo.problem }
  if (repo.busy) return { tone: 'action', text: capital(repo.busy), more: capital(repo.busy) }
  if (!repo.head) return { tone: 'idle', text: 'No commits yet' }
  if (!repo.branch) {
    return { tone: 'idle', text: 'Not on a branch', more: 'A tag or commit is checked out, so there is nothing to pull' }
  }
  if (!repo.remote && !repo.upstream) return { tone: 'idle', text: 'Has no remote address', more: 'It is only on this server' }
  const state = compared(repo)
  // Without a fetch, "up to date" would only mean "nobody asked".
  return state.tone === 'ok' && !repo.fetched_at
    ? { tone: 'idle', text: 'Not checked yet', more: 'Nobody checked for new commits since it was cloned' }
    : state
}

export const describeBranch = (branch: GitBranch): Described => {
  if (!branch.local) return { tone: 'idle', text: 'Only at the remote' }
  const state = compared(branch)
  return state.tone === 'ok' ? { ...state, tone: 'idle', text: `Same as ${branch.upstream}` } : state
}

/** "4 changed files", or null when there are none. */
export function describeChanges(repo: GitRepo): string | null {
  if (repo.changed === null) return repo.problem ? null : 'Changed files not counted'
  return repo.changed > 0 ? plural(repo.changed, 'changed file') : null
}

/** What is checked out when it is not a branch. A name that looks like a version says more than a branch at the same commit. */
export function checkedOut(repo: GitRepo, tags?: string[]): string {
  if (repo.branch) return repo.branch
  if (!repo.head) return 'Nothing'
  const { names, short } = repo.head
  const tag = tags && names.find((name) => tags.includes(name))
  if (tag) return `At tag ${tag}`
  const name = tags ? null : (names.find((item) => /\d/.test(item)) ?? names[0])
  return name ? `At ${name}` : `At commit ${short}`
}

export const CHANGE: Record<GitChange['state'], string> = {
  changed: 'Changed',
  added: 'New',
  deleted: 'Deleted',
  renamed: 'Renamed',
  conflict: 'Conflict',
  untracked: 'Not in git',
}

/** "yesterday 14:03", inside a sentence. */
export const whenInside = (iso: string) => when(iso).replace(/^(Today|Yesterday)/, (day) => day.toLowerCase())

/** For a root terminal: the same command as the same user, so that no file ends up belonging to root. */
export function asOwner(owner: string, command: string): string {
  return owner !== 'root' && /^[A-Za-z_][\w.-]*$/.test(owner) ? `sudo -u ${owner} -H ${command}` : command
}

/** Starts a merge with the branch at the remote. A name with anything unusual in it is not put into a command. */
export const mergeCommand = (upstream: string | null) =>
  upstream && /^[\w./-]+$/.test(upstream) && !upstream.startsWith('-') ? `git merge ${upstream}` : 'git status'

// --- a commit that is not made yet

export interface CommitDraft {
  ticked: string[]
  message: string
  name: string
  email: string
  remember: boolean
  /** The files with a secret that someone agreed to commit. Any other choice asks again. */
  confirmed: string
}

const NO_DRAFT: CommitDraft = { ticked: [], message: '', name: '', email: '', remember: false, confirmed: '' }

/** Until the page is reloaded, so that a look at another tab does not cost the message. */
const drafts = createStore<Record<string, CommitDraft>>({})
const draftKey = (cid: string, path: string) => `${cid}\n${path}`

export const useDraft = (cid: string, path: string) => drafts.use((state) => state[draftKey(cid, path)] ?? NO_DRAFT)

export function changeDraft(cid: string, path: string, change: Partial<CommitDraft>) {
  const key = draftKey(cid, path)
  drafts.set((state) => ({ [key]: { ...(state[key] ?? NO_DRAFT), ...change } }))
}

/** The same for the same files, in any order. */
export const secretsKey = (files: Pick<GitChange, 'path'>[]) =>
  files
    .map((file) => file.path)
    .sort()
    .join('\n')

// --- folders someone added, per server, in this browser

const foldersKey = (connection: Connection) => `git.${connection.host}:${connection.port}`

export function addedFolders(connection: Connection): string[] {
  try {
    const found: unknown = JSON.parse(remembered.get(foldersKey(connection)) ?? '[]')
    return Array.isArray(found) ? found.filter((item) => typeof item === 'string') : []
  } catch {
    return []
  }
}

export function rememberFolders(connection: Connection, folders: string[]) {
  remembered.set(foldersKey(connection), folders.length ? JSON.stringify(folders) : null)
}

/** As the server writes it, or null if it is not a full path. */
export function plainFolder(text: string): string | null {
  const path = text.trim()
  const parts = path.split('/').filter(Boolean)
  if (!path.startsWith('/') || path.length > 1024 || /[\x00-\x1f\x7f]/.test(path)) return null
  return parts.some((part) => part === '.' || part === '..') ? null : `/${parts.join('/')}`
}
