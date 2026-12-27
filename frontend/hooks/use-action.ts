import { useCallback, useState } from 'react'
import { toErrorInfo } from '@/lib/api'
import type { ErrorInfo } from '@/lib/types'

/** Runs one request at a time and keeps its busy and error state for the button that started it. */
export function useAction() {
  const [busy, setBusy] = useState<string | null>(null)
  const [error, setError] = useState<ErrorInfo | null>(null)
  const run = useCallback(async <R>(name: string, work: () => Promise<R>): Promise<R | undefined> => {
    setBusy(name)
    setError(null)
    try {
      return await work()
    } catch (caught) {
      setError(toErrorInfo(caught))
      return undefined
    } finally {
      setBusy(null)
    }
  }, [])
  return { busy, error, run, clear: useCallback(() => setError(null), []) }
}
