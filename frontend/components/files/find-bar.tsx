'use client'

import type { EditorView } from '@codemirror/view'
import { useState } from 'react'
import { IconButton } from '../ui/button'
import { inputClass } from '../ui/field'
import { CloseIcon, DownIcon, UpIcon } from '../ui/icons'

/** Finds text in the open file. The tools come from the part that is loaded with the editor. */
export function FindBar({ view, tools }: { view: EditorView; tools: typeof import('./code-setup') }) {
  const [query, setQuery] = useState(() => tools.wanted(view))
  const [found, setFound] = useState(() => tools.countMatches(view))

  function step(back: boolean) {
    tools.step(view, back)
    setFound(tools.countMatches(view))
  }

  return (
    <div role="search" className="flex items-center justify-end gap-1 px-4 py-1.5 font-sans">
      {query && (
        <span className="mr-1 text-xs whitespace-nowrap text-muted tabular-nums" aria-live="polite">
          {!found.count
            ? 'No match'
            : `${found.at ? `${found.at} of ` : ''}${found.count.toLocaleString()}${found.more ? ' or more' : ''}`}
        </span>
      )}
      <input
        type="search"
        autoFocus
        value={query}
        aria-label="Search in this file"
        placeholder="Search in this file"
        onFocus={(event) => event.target.select()}
        onChange={(event) => {
          setQuery(event.target.value)
          tools.find(view, event.target.value)
          setFound(tools.countMatches(view))
        }}
        onKeyDown={(event) => {
          if (event.key === 'Enter') {
            event.preventDefault()
            step(event.shiftKey)
          }
          if (event.key === 'Escape') {
            event.preventDefault()
            tools.closeFind(view)
          }
        }}
        className={`${inputClass} h-7! w-56! max-sm:w-0! max-sm:flex-1`}
      />
      <IconButton label="Previous match" className="size-7!" onClick={() => step(true)}>
        <UpIcon />
      </IconButton>
      <IconButton label="Next match" className="size-7!" onClick={() => step(false)}>
        <DownIcon />
      </IconButton>
      <IconButton label="Close search" className="size-7!" onClick={() => tools.closeFind(view)}>
        <CloseIcon />
      </IconButton>
    </div>
  )
}
