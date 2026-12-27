import { fileUpload } from './api'
import { announce } from './app'
import { joinPath } from './files'
import { plural } from './format'
import { invalidateExactly, keys } from './resource'
import { createStore } from './store'
import type { ErrorInfo } from './types'

/** `exists`: waits for an answer whether the one on the server may be replaced. `checking`: sent, the server compares it. */
export type UploadState = 'waiting' | 'exists' | 'sending' | 'checking' | 'done' | 'failed' | 'cancelled'

export interface Upload {
  id: number
  folder: string
  name: string
  size: number
  state: UploadState
  sent: number
  error: ErrorInfo | null
}

/** By connection id. It goes on when another tab of the app is opened. */
export const uploads = createStore<Record<string, Upload[]>>({})

const LIMIT = 2 * 1024 ** 3

interface Job {
  file: File
  overwrite: boolean
  request?: XMLHttpRequest
}
const jobs = new Map<number, Job>()
let last = 0

export const isOpen = (item: Upload) => ['waiting', 'exists', 'sending', 'checking'].includes(item.state)
export const isMoving = (item: Upload) => item.state === 'sending' || item.state === 'checking'

const items = (cid: string) => uploads.get()[cid] ?? []

function change(cid: string, id: number, part: Partial<Upload>) {
  uploads.set({ [cid]: items(cid).map((item) => (item.id === id ? { ...item, ...part } : item)) })
}

/** Leaving the page would stop them. */
function warn(event: BeforeUnloadEvent) {
  event.preventDefault()
}

/** `taken`: names that are already in the folder, so they are asked about before anything is sent. */
export function addUploads(cid: string, folder: string, files: File[], taken: Map<string, 'folder' | 'file'>) {
  const added = files.map((file): Upload => {
    const id = ++last
    const there = taken.get(file.name)
    const error: ErrorInfo | null =
      there === 'folder'
        ? { code: 'file_exists', message: 'A folder with this name is already there, and it is not replaced.' }
        : file.size > LIMIT
          ? { code: 'invalid_request', message: 'It is larger than 2 GB. Copy it with scp instead.' }
          : null
    jobs.set(id, { file, overwrite: false })
    return {
      id,
      folder,
      name: file.name,
      size: file.size,
      state: error ? 'failed' : there ? 'exists' : 'waiting',
      sent: 0,
      error,
    }
  })
  // What is over makes room for the new ones.
  clearUploads(cid)
  uploads.set({ [cid]: [...items(cid), ...added] })
  next(cid)
}

/** The answer for one that is already there. */
export function answerUpload(cid: string, id: number, replace: boolean) {
  const job = jobs.get(id)
  if (!job) return
  job.overwrite = replace
  change(cid, id, { state: replace ? 'waiting' : 'cancelled', sent: 0, error: null })
  next(cid)
}

export function retryUpload(cid: string, id: number) {
  change(cid, id, { state: 'waiting', sent: 0, error: null })
  next(cid)
}

export function cancelUpload(cid: string, id: number) {
  const request = jobs.get(id)?.request
  if (request) return request.abort()
  change(cid, id, { state: 'cancelled' })
  next(cid)
}

/** Takes everything that is over off the list. */
export function clearUploads(cid: string) {
  const rest = items(cid).filter(isOpen)
  items(cid).forEach((item) => !isOpen(item) && jobs.delete(item.id))
  uploads.set({ [cid]: rest })
}

/** One at a time: the server takes no more for one connection. */
function next(cid: string) {
  const all = items(cid)
  const item = all.find((other) => other.state === 'waiting')
  if (!all.some(isMoving) && item) send(cid, item)
  const busy = Object.values(uploads.get()).some((list) => list.some((other) => isOpen(other)))
  if (busy) window.addEventListener('beforeunload', warn)
  else window.removeEventListener('beforeunload', warn)
}

function send(cid: string, item: Upload) {
  const job = jobs.get(item.id)
  if (!job) return
  // Not fetch: it cannot tell how much was sent.
  const request = new XMLHttpRequest()
  job.request = request

  const end = (part: Partial<Upload>) => {
    job.request = undefined
    change(cid, item.id, part)
    if (part.state === 'done') {
      jobs.delete(item.id)
      invalidateExactly(keys.folder(cid, item.folder))
    }
    next(cid)
    report(cid)
  }

  request.upload.onprogress = (event) => change(cid, item.id, { sent: Math.min(event.loaded, item.size) })
  request.upload.onload = () => change(cid, item.id, { state: 'checking', sent: item.size })
  request.onload = () => {
    if (request.status >= 200 && request.status < 300) return end({ state: 'done', sent: item.size })
    const error = errorOf(request)
    end(error.code === 'file_exists' && !job.overwrite ? { state: 'exists', error: null } : { state: 'failed', error })
  }
  request.onabort = () => end({ state: 'cancelled' })
  request.onerror = () =>
    end({
      state: 'failed',
      error: {
        code: 'internal',
        message: 'The upload broke off.',
        hint: 'Check that your VPN is connected and that the file can still be read on your computer, then try again.',
      },
    })

  change(cid, item.id, { state: 'sending', sent: 0, error: null })
  request.open('POST', fileUpload(cid, joinPath(item.folder, item.name), job.overwrite))
  request.setRequestHeader('Content-Type', 'application/octet-stream')
  request.send(job.file)
}

function errorOf(request: XMLHttpRequest): ErrorInfo {
  try {
    const { error } = JSON.parse(request.responseText) as { error?: ErrorInfo }
    if (error) return error
  } catch {}
  return {
    code: 'internal',
    message: request.status === 413 ? 'The file is too large.' : 'Serverferry is not responding properly.',
    detail: `HTTP ${request.status}`,
  }
}

function report(cid: string) {
  const all = items(cid)
  const asks = all.filter((item) => item.state === 'exists').length
  if (all.some((item) => item.state === 'waiting' || isMoving(item))) return
  const done = all.filter((item) => item.state === 'done').length
  const failed = all.filter((item) => item.state === 'failed').length
  announce(
    [
      done && `${plural(done, 'file')} uploaded.`,
      failed && `${plural(failed, 'file')} could not be uploaded.`,
      asks && `${plural(asks, 'file')} already there. Choose whether to replace.`,
    ]
      .filter(Boolean)
      .join(' '),
  )
}
