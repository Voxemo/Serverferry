'use client'

import type { SearchAddon } from '@xterm/addon-search'
import type { Terminal } from '@xterm/xterm'
import { useEffect, useRef, useState } from 'react'
import { downloadText } from '@/lib/download'
import { stamp } from '@/lib/format'
import { Button, IconButton } from '../ui/button'
import { CopyButton } from '../ui/copy-button'
import { inputClass } from '../ui/field'
import { CloseIcon, DownIcon, UpIcon } from '../ui/icons'

export interface TerminalParts {
  term: Terminal
  search: SearchAddon
}

/** Everything in the scrollback as plain text, with wrapped lines joined again. */
export function scrollback(term: Terminal): string {
  const buffer = term.buffer.normal
  const lines: string[] = []
  for (let row = 0; row < buffer.length; row++) {
    const line = buffer.getLine(row)
    if (!line) continue
    const text = line.translateToString(!buffer.getLine(row + 1)?.isWrapped)
    if (line.isWrapped && lines.length) lines[lines.length - 1] += text
    else lines.push(text)
  }
  return lines.join('\n').trimEnd() + '\n'
}

/** Search uses its own colours, so a match is visible in both themes. */
function decorations() {
  const style = getComputedStyle(document.documentElement)
  const color = (name: string) => style.getPropertyValue(`--${name}`).trim()
  return {
    matchBackground: color('line-strong'),
    matchOverviewRuler: color('muted'),
    activeMatchBackground: color('accent-wash'),
    activeMatchBorder: color('link'),
    activeMatchColorOverviewRuler: color('link'),
  }
}

/** Search, copy, export and clear for the terminal in front. */
export function TerminalTools({
  parts,
  title,
  finding,
  onFind,
}: {
  parts: TerminalParts | null
  title: string
  finding: boolean
  onFind: (open: boolean) => void
}) {
  if (!parts) return null
  const { term } = parts
  if (finding) {
    return (
      <Find
        parts={parts}
        onClose={() => {
          onFind(false)
          term.focus()
        }}
      />
    )
  }
  return (
    <div className="flex items-center gap-0.5">
      <Button
        size="sm"
        variant="quiet"
        title="Search what this terminal has shown (Ctrl+F)"
        onClick={() => onFind(true)}
      >
        Search
      </Button>
      <CopyButton text={() => (term.hasSelection() ? term.getSelection() : scrollback(term))} />
      <Button size="sm" variant="quiet" onClick={() => downloadText(`${title}_${stamp()}`, scrollback(term))}>
        Export .txt
      </Button>
      <Button
        size="sm"
        variant="quiet"
        title="Empties this view. What runs in it is not touched."
        onClick={() => {
          term.clear()
          term.focus()
        }}
      >
        Clear
      </Button>
    </div>
  )
}

function Find({ parts: { term, search }, onClose }: { parts: TerminalParts; onClose: () => void }) {
  const [query, setQuery] = useState('')
  const [found, setFound] = useState({ at: -1, count: 0 })
  const input = useRef<HTMLInputElement>(null)

  useEffect(() => {
    input.current?.focus()
    const listener = search.onDidChangeResults(({ resultIndex, resultCount }) =>
      setFound({ at: resultIndex, count: resultCount }),
    )
    return () => {
      listener.dispose()
      search.clearDecorations()
      term.clearSelection()
    }
  }, [search, term])

  const step = (text: string, back: boolean, incremental = false) => {
    if (!text) return search.clearDecorations()
    if (back) search.findPrevious(text, { decorations: decorations() })
    else search.findNext(text, { decorations: decorations(), incremental })
  }

  return (
    <div role="search" className="flex min-w-0 items-center gap-1 max-sm:basis-full">
      {query && (
        <span className="mr-1 text-xs whitespace-nowrap text-muted tabular-nums" aria-live="polite">
          {found.count ? (found.at >= 0 ? `${found.at + 1} of ${found.count}` : `${found.count}+`) : 'No match'}
        </span>
      )}
      <input
        ref={input}
        type="search"
        value={query}
        aria-label="Search this terminal"
        placeholder="Search this terminal"
        onChange={(event) => {
          setQuery(event.target.value)
          setFound({ at: -1, count: 0 })
          step(event.target.value, false, true)
        }}
        onKeyDown={(event) => {
          if (event.key === 'Enter') step(query, event.shiftKey)
          if (event.key === 'Escape') {
            event.preventDefault()
            onClose()
          }
        }}
        className={`${inputClass} h-7! w-48! max-sm:w-0! max-sm:flex-1`}
      />
      <IconButton label="Previous match" className="size-7!" onClick={() => step(query, true)}>
        <UpIcon />
      </IconButton>
      <IconButton label="Next match" className="size-7!" onClick={() => step(query, false)}>
        <DownIcon />
      </IconButton>
      <IconButton label="Close search" className="size-7!" onClick={onClose}>
        <CloseIcon />
      </IconButton>
    </div>
  )
}
