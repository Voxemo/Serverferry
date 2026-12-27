import { useState } from 'react'
import { api, ApiError } from '@/lib/api'
import { forget, invalidate, keys, useResource } from '@/lib/resource'
import type { TagChange } from '@/lib/types'
import { useAction } from './use-action'

const previewPrefix = (cid: string, pid: string) => `c/${cid}/preview/${pid}/`

/** The exact .env lines a set of changes would touch, and the file version they are based on. */
export function useEnvPreview(cid: string, pid: string, changes: TagChange[]) {
  const key = changes.length ? previewPrefix(cid, pid) + JSON.stringify(changes) : null
  return useResource(key, () => api.previewEnv(cid, pid, changes))
}

/**
 * Runs something that writes .env. If the file was edited on the server in the meantime, nothing is
 * written: the page reloads what it shows, keeps the picks, and asks to look again.
 */
export function useEnvWrite(cid: string, pid: string) {
  const action = useAction()
  const [moved, setMoved] = useState(false)

  async function run<R>(name: string, work: () => Promise<R>): Promise<R | undefined> {
    setMoved(false)
    return action.run(name, async () => {
      try {
        const result = await work()
        forget(previewPrefix(cid, pid))
        return result
      } catch (error) {
        // Containers appeared under another project name since the page was loaded: show the warning.
        if (error instanceof ApiError && error.info.code === 'second_copy') invalidate(keys.services(cid, pid))
        if (!(error instanceof ApiError) || error.info.code !== 'env_changed') throw error
        setMoved(true)
        invalidate(previewPrefix(cid, pid))
        invalidate(keys.services(cid, pid))
        invalidate(keys.status(cid, pid))
        return undefined
      }
    })
  }
  return { ...action, run, moved }
}
