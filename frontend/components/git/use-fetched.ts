import { useCallback, useEffect, useState } from 'react'
import { api } from '@/lib/api'
import { refreshRepo } from '@/lib/git'
import { useAction } from '@/hooks/use-action'

/**
 * Fetches, then reads what a pull or push would do. Not a resource: the fetch itself sends `git.changed`, which would
 * start it again without end, and what is on screen must stay what gets confirmed.
 */
export function useFetched<R>(cid: string, path: string, read: (cid: string, path: string) => Promise<R>) {
  const { run, error } = useAction()
  const [data, setData] = useState<R | null>(null)

  const look = useCallback(async () => {
    setData(null)
    const found = await run('look', async () => {
      await api.gitFetch(cid, path)
      return read(cid, path)
    })
    refreshRepo(cid, path)
    if (found) setData(found)
  }, [run, cid, path, read])

  useEffect(() => {
    const timer = setTimeout(() => void look(), 0)
    return () => clearTimeout(timer)
  }, [look])

  return { data, error, look }
}
