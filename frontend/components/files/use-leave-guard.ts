import { useCallback, useEffect, useRef, useState } from 'react'
import { parseRoute } from '@/lib/route'

/**
 * Holds back everything in the app that would close the open file while `active`: links, tabs and the back button. The
 * place in the app is the address, so one check covers them all. For closing the page itself see lib/file-drafts.ts.
 */
export function useLeaveGuard(active: boolean, server: string | null, path: string) {
  const [held, setHeld] = useState<{ go: () => void } | null>(null)
  const passing = useRef(false)

  useEffect(() => {
    if (!active) return
    let here = location.hash

    const leaves = (hash: string) => {
      const next = parseRoute(hash)
      return hash !== here && (next.server !== server || next.tab !== 'files' || next.file !== path)
    }

    /** Before anything happens. Older browsers do not have it, and it may not stop every use of the back button. */
    const onNavigate = (event: NavigateEvent) => {
      if (passing.current || !event.cancelable || !event.destination.sameDocument) return
      const { hash } = new URL(event.destination.url)
      if (!leaves(hash)) return
      event.preventDefault()
      const steps = event.destination.index - (window.navigation.currentEntry?.index ?? 0)
      setHeld({
        go: () => {
          if (event.navigationType === 'traverse') history.go(steps)
          else location.hash = hash
        },
      })
    }

    /** The address has changed already: put it back before the app sees it. It listens later than this. */
    const onHash = (event: HashChangeEvent) => {
      const { hash } = location
      if (passing.current || !leaves(hash)) {
        here = hash
        return
      }
      event.stopImmediatePropagation()
      history.replaceState(null, '', here)
      setHeld({
        go: () => {
          history.replaceState(null, '', hash)
          window.dispatchEvent(new HashChangeEvent('hashchange'))
        },
      })
    }

    const { navigation } = window as { navigation?: Navigation }
    navigation?.addEventListener('navigate', onNavigate)
    window.addEventListener('hashchange', onHash, true)
    return () => {
      navigation?.removeEventListener('navigate', onNavigate)
      window.removeEventListener('hashchange', onHash, true)
    }
  }, [active, server, path])

  const leave = useCallback(() => {
    passing.current = true
    held?.go()
    setHeld(null)
    setTimeout(() => (passing.current = false), 1000) // if this screen is still there after all
  }, [held])

  return { held: Boolean(held), stay: useCallback(() => setHeld(null), []), leave }
}
