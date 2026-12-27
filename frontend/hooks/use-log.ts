import { useCallback, useEffect, useState } from 'react'
import { wsUrl } from '@/lib/api'
import { MAX_LINES } from '@/lib/log-options'

export type LogState = 'opening' | 'live' | 'done' | 'reconnecting' | 'full' | 'gone' | 'invalid'

/** Cut in large steps, so a long live log is not laid out again for every new line. */
const SLACK = 2000

/**
 * One log, for one set of options (`query`).
 * `address` is a WebSocket path, see LogSource.
 * The server sends the wanted lines on every connection, so a reconnect starts from an empty buffer.
 */
export function useLog(address: string | undefined, query: string) {
  const key = `${address}?${query}`
  const [shown, setShown] = useState({ key, text: '', state: 'opening' as LogState })
  const [attempt, setAttempt] = useState(0)

  useEffect(() => {
    if (!address) return
    let socket: WebSocket
    let retry: ReturnType<typeof setTimeout> | undefined
    let flush: ReturnType<typeof setTimeout> | undefined
    let tries = 0
    let closed = false
    let buffer = ''
    let lines = 0
    let state: LogState = 'opening'

    const show = () => {
      clearTimeout(flush)
      flush = undefined
      setShown({ key, text: buffer, state })
    }
    const open = () => {
      socket = new WebSocket(wsUrl(key))
      let first = true
      socket.onopen = () => {
        tries = 0
        state = 'live'
        flush ??= setTimeout(show, 120)
      }
      socket.onmessage = (message: MessageEvent<string>) => {
        if (first) {
          buffer = ''
          lines = 0
        }
        first = false
        buffer += message.data
        lines += message.data.split('\n').length - 1
        if (lines > MAX_LINES + SLACK) {
          buffer = buffer
            .split('\n')
            .slice(lines - MAX_LINES)
            .join('\n')
          lines = MAX_LINES
        }
        flush ??= setTimeout(show, 120)
      }
      socket.onclose = (event) => {
        if (closed) return
        // 1000 is the end of the output: a fixed part of the log, or the container stopped.
        state =
          event.code === 1000
            ? 'done'
            : event.code === 4429
              ? 'full'
              : event.code === 4404
                ? 'gone'
                : event.code === 1008
                  ? 'invalid'
                  : 'reconnecting'
        if (first && state === 'done') buffer = ''
        show()
        if (state === 'reconnecting') retry = setTimeout(open, Math.min(10_000, 500 * 2 ** tries++))
      }
    }
    open()
    return () => {
      closed = true
      clearTimeout(retry)
      clearTimeout(flush)
      socket.close()
    }
  }, [address, key, attempt])

  const retry = useCallback(() => {
    setShown((before) => ({ ...before, state: 'opening' }))
    setAttempt((count) => count + 1)
  }, [])

  // Text of other options is not shown under the new ones.
  const current = shown.key === key ? shown : { text: '', state: 'opening' as LogState }
  return { text: current.text, state: current.state, retry }
}
