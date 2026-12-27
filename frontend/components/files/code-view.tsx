'use client'

import type { Text } from '@codemirror/state'
import { useEffect, useImperativeHandle, useRef, useState, type Ref } from 'react'
import { createPortal } from 'react-dom'
import { ErrorNote } from '../ui/error-note'
import { Working } from '../ui/status'
import type { CodeEditor, CodeOptions } from './code-setup'
import { FindBar } from './find-bar'

export interface CodeHandle {
  /** Null while the editor is loading. */
  doc: () => Text | null
  replace: (text: string | Text) => void
  find: () => void
}

type Tools = typeof import('./code-setup')

/** The text of a file, to read or to edit. CodeMirror is only loaded when this is on screen. */
export function CodeView({
  ref,
  initial,
  onChange,
  ...options
}: CodeOptions & {
  ref: Ref<CodeHandle>
  /** Only read once. Later texts go through `replace`. */
  initial: string | Text
  onChange: (doc: Text) => void
}) {
  const { path, label, numbers, readOnly, wrap } = options
  const box = useRef<HTMLDivElement>(null)
  const editor = useRef<(CodeEditor & { tools: Tools }) | null>(null)
  const latest = useRef({ text: initial, options, onChange })
  const [opened, setOpened] = useState<{ view: CodeEditor['view']; tools: Tools } | null>(null)
  const [panel, setPanel] = useState<HTMLElement | null>(null)
  const [failed, setFailed] = useState(false)
  const [attempt, setAttempt] = useState(0)

  useEffect(() => {
    latest.current.options = options
    latest.current.onChange = onChange
  })

  useEffect(() => {
    let disposed = false
    let view: CodeEditor['view'] | undefined
    const now = latest.current
    import('./code-setup').then(
      (tools) => {
        if (disposed || !box.current) return
        const { text } = now
        const made = tools.createEditor(
          box.current,
          typeof text === 'string' ? tools.toText(text) : text,
          now.options,
          { change: (doc) => now.onChange(doc), panel: setPanel },
        )
        view = made.view
        editor.current = { ...made, tools }
        setOpened({ view: made.view, tools })
      },
      () => !disposed && setFailed(true),
    )
    return () => {
      disposed = true
      // For the next mount, which React does twice in development.
      if (view) now.text = view.state.doc
      view?.destroy()
      editor.current = null
      setPanel(null)
    }
  }, [attempt])

  useEffect(() => {
    editor.current?.configure({ path, label, numbers, readOnly, wrap })
  }, [path, label, numbers, readOnly, wrap])

  useImperativeHandle(
    ref,
    () => ({
      doc: () => editor.current?.view.state.doc ?? null,
      replace(text) {
        latest.current.text = text
        const { view, tools } = editor.current ?? {}
        if (view && tools) tools.replaceAll(view, typeof text === 'string' ? tools.toText(text) : text)
      },
      find() {
        const { view, tools } = editor.current ?? {}
        if (view && tools) tools.openFind(view)
        view?.dom.querySelector<HTMLInputElement>('.cm-panels input')?.focus()
      },
    }),
    [],
  )

  return (
    <div className="relative min-h-60 flex-1 bg-surface">
      <div ref={box} className="absolute inset-0" />
      {failed ? (
        <ErrorNote
          className="absolute inset-x-4 top-3"
          error={{
            code: 'internal',
            message: 'The part of this app that shows files could not be loaded.',
            hint: 'Check that your VPN is connected. If it stays like this, reload the page.',
          }}
          onRetry={() => {
            setFailed(false)
            setAttempt(attempt + 1)
          }}
        />
      ) : (
        !opened && (
          <p className="flex items-center gap-2 p-4 text-muted">
            <Working /> Opening the file
          </p>
        )
      )}
      {opened && panel && createPortal(<FindBar view={opened.view} tools={opened.tools} />, panel)}
    </div>
  )
}
