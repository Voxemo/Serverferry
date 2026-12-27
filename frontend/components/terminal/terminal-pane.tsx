'use client'

import '@xterm/xterm/css/xterm.css'
import type { ITheme, Terminal } from '@xterm/xterm'
import type { FitAddon } from '@xterm/addon-fit'
import { useEffect, useRef, useState } from 'react'
import { wsUrl } from '@/lib/api'
import { copyText } from '@/lib/clipboard'
import { terminalNote } from '@/lib/terminals'
import { useResolvedTheme } from '@/lib/theme'
import type { Connection, TerminalInfo } from '@/lib/types'
import { Button } from '../ui/button'
import { Mark, Working } from '../ui/status'
import { TerminalPlace } from './terminal-kind'
import { TerminalTools, type TerminalParts } from './terminal-tools'

type PaneState = 'opening' | 'open' | 'reconnecting' | 'ended' | 'full'

/** One shell. The process lives on the server, so a reload attaches to it again and replays its output. */
export function TerminalPane({
  connection,
  terminal,
  visible,
  onEnded,
  onReopen,
  onClose,
}: {
  connection: Connection
  terminal: TerminalInfo
  visible: boolean
  onEnded: () => void
  onReopen: () => void
  onClose: () => void
}) {
  const cid = connection.id
  const tid = terminal.id
  const box = useRef<HTMLDivElement>(null)
  const instance = useRef<{ term: Terminal; fit: FitAddon } | null>(null)
  const [parts, setParts] = useState<TerminalParts | null>(null)
  const [finding, setFinding] = useState(false)
  const [state, setState] = useState<PaneState>('opening')
  const [attempt, setAttempt] = useState(0)
  const theme = useResolvedTheme()
  const ended = useRef(onEnded)
  useEffect(() => {
    ended.current = onEnded
  })

  useEffect(() => {
    let disposed = false
    let cleanUp = () => {}

    void (async () => {
      const [{ Terminal }, { FitAddon }, { WebLinksAddon }, { SearchAddon }] = await Promise.all([
        import('@xterm/xterm'),
        import('@xterm/addon-fit'),
        import('@xterm/addon-web-links'),
        import('@xterm/addon-search'),
        // The canvas measures the font once, so it has to be there first.
        document.fonts.load('13px "IBM Plex Mono"').catch(() => null),
        document.fonts.load('600 13px "IBM Plex Mono"').catch(() => null),
      ])
      if (disposed || !box.current) return
      const term = new Terminal({
        fontFamily: "'IBM Plex Mono', monospace",
        fontSize: 13,
        lineHeight: 1.25,
        fontWeightBold: 600,
        scrollback: 10_000,
        cursorBlink: !matchMedia('(prefers-reduced-motion: reduce)').matches,
        // Marking search results needs it.
        allowProposedApi: true,
        minimumContrastRatio: 4.5,
        theme: readTheme(),
      })
      const fit = new FitAddon()
      term.loadAddon(fit)
      term.loadAddon(new WebLinksAddon((_, uri) => window.open(uri, '_blank', 'noopener,noreferrer')))
      const search = new SearchAddon({ highlightLimit: 5000 })
      term.loadAddon(search)
      term.open(box.current)
      instance.current = { term, fit }
      setParts({ term, search })
      const disconnect = attach(
        term,
        cid,
        tid,
        (next) => {
          if (disposed) return
          setState(next)
          if (next === 'ended') ended.current()
        },
        () => setFinding(true),
      )
      const resize = () => box.current?.offsetParent && fit.fit()
      const observer = new ResizeObserver(resize)
      observer.observe(box.current)
      resize()
      term.focus()
      cleanUp = () => {
        observer.disconnect()
        disconnect()
        term.dispose()
        instance.current = null
        setParts(null)
      }
    })()

    return () => {
      disposed = true
      cleanUp()
    }
  }, [cid, tid, attempt])

  useEffect(() => {
    if (instance.current) instance.current.term.options.theme = readTheme()
  }, [theme])

  useEffect(() => {
    if (!visible || !instance.current) return
    instance.current.fit.fit()
    instance.current.term.focus()
  }, [visible])

  return (
    <div className={visible ? 'flex min-h-0 flex-1 flex-col bg-sunken' : 'hidden'}>
      <div className="flex min-h-9 shrink-0 flex-wrap items-center gap-x-4 gap-y-1 border-b bg-surface px-4 py-1">
        <TerminalPlace terminal={terminal} note={terminalNote(tid)} connection={connection} />
        <TerminalTools parts={parts} title={terminal.title} finding={finding} onFind={setFinding} />
      </div>
      <div className="min-h-0 flex-1 py-2 pl-4">
        <div ref={box} className="h-full" />
      </div>
      {state !== 'open' && (
        <div role="status" className="flex shrink-0 flex-wrap items-center gap-2.5 border-t bg-surface px-4 py-2">
          {(state === 'opening' || state === 'reconnecting') && (
            <>
              <Working className="text-muted" />
              <p className="flex-1">
                {state === 'opening' ? 'Opening' : 'Connection lost, attaching again. What runs in it keeps running.'}
              </p>
            </>
          )}
          {state === 'ended' && (
            <>
              <Mark tone="idle" />
              <p className="flex-1">
                {terminal.kind === 'psql' ? 'This psql session has ended.' : 'This shell has ended.'}
              </p>
              <Button size="sm" variant="quiet" onClick={onClose}>
                Close tab
              </Button>
              <Button size="sm" onClick={onReopen}>
                Open again
              </Button>
            </>
          )}
          {state === 'full' && (
            <>
              <Mark tone="action" />
              <p className="flex-1">Too many terminals and logs are open on this server. Close one, then try again.</p>
              <Button
                size="sm"
                onClick={() => {
                  setState('opening')
                  setAttempt(attempt + 1)
                }}
              >
                Try again
              </Button>
            </>
          )}
        </div>
      )}
    </div>
  )
}

/** Connects a terminal to its shell and keeps it connected. Returns the function that detaches it. */
function attach(term: Terminal, cid: string, tid: string, onState: (state: PaneState) => void, onFind: () => void) {
  const encoder = new TextEncoder()
  let socket: WebSocket
  let timer: ReturnType<typeof setTimeout> | undefined
  let tries = 0
  let detached = false
  // Replayed output can contain queries the terminal answers. Those answers must not reach the shell.
  let replaying = true

  const send = (data: string | Uint8Array<ArrayBuffer>) => {
    if (socket.readyState === WebSocket.OPEN) socket.send(data)
  }
  const sendSize = () => send(JSON.stringify({ type: 'resize', cols: term.cols, rows: term.rows }))

  const open = () => {
    replaying = true
    let first = true
    socket = new WebSocket(wsUrl(`/ws/terminal/${encodeURIComponent(cid)}/${encodeURIComponent(tid)}`))
    socket.binaryType = 'arraybuffer'
    socket.onopen = () => {
      if (tries) term.reset()
      tries = 0
      sendSize()
      onState('open')
    }
    socket.onmessage = (message: MessageEvent<ArrayBuffer>) => {
      const replay = first
      first = false
      term.write(new Uint8Array(message.data), () => {
        if (replay) replaying = false
      })
    }
    socket.onclose = (event) => {
      if (detached) return
      if (event.code === 1000 || event.code === 4404) return onState('ended')
      if (event.code === 4429) return onState('full')
      onState('reconnecting')
      timer = setTimeout(open, Math.min(10_000, 500 * 2 ** tries++))
    }
  }

  term.onData((data) => {
    if (!replaying) send(encoder.encode(data))
  })
  term.onBinary((data) => {
    if (!replaying) send(Uint8Array.from(data, (char) => char.charCodeAt(0)))
  })
  term.onResize(sendSize)

  // Ctrl+C copies while text is selected and interrupts otherwise. Ctrl+V pastes. Ctrl+F searches.
  term.attachCustomKeyEventHandler((event) => {
    if (event.type !== 'keydown' || !event.ctrlKey || event.altKey) return true
    const key = event.key.toLowerCase()
    if (key === 'c' && (term.hasSelection() || event.shiftKey)) {
      if (term.hasSelection()) {
        void copyText(term.getSelection()).then(() => term.focus())
        term.clearSelection()
      }
      event.preventDefault()
      return false
    }
    if (key === 'f' && !event.shiftKey) {
      event.preventDefault()
      onFind()
      return false
    }
    // The browser's own paste reaches xterm through its text area.
    return key !== 'v'
  })

  open()
  return () => {
    detached = true
    clearTimeout(timer)
    socket.close()
  }
}

/** The terminal draws on its own surface, so it gets its colours from the same tokens by value. */
function readTheme(): ITheme {
  const style = getComputedStyle(document.documentElement)
  const color = (name: string) => style.getPropertyValue(`--${name}`).trim()
  const theme: ITheme = {
    background: color('sunken'),
    foreground: color('ink'),
    cursor: color('ink'),
    cursorAccent: color('sunken'),
    selectionBackground: `${color('link')}44`,
  }
  for (const name of ['black', 'red', 'green', 'yellow', 'blue', 'magenta', 'cyan', 'white'] as const) {
    theme[name] = color(`ansi-${name}`)
    theme[`bright${name[0]!.toUpperCase()}${name.slice(1)}` as keyof ITheme & `bright${string}`] = color(`ansi-${name}`)
  }
  return theme
}
