import { defaultKeymap, history, historyKeymap, indentWithTab } from '@codemirror/commands'
import { bracketMatching, HighlightStyle, indentUnit, syntaxHighlighting } from '@codemirror/language'
import {
  closeSearchPanel,
  findNext,
  findPrevious,
  getSearchQuery,
  gotoLine,
  openSearchPanel,
  search,
  searchKeymap,
  SearchQuery,
  setSearchQuery,
} from '@codemirror/search'
import { Compartment, EditorState, Text, type Extension } from '@codemirror/state'
import {
  drawSelection,
  EditorView,
  highlightActiveLine,
  highlightActiveLineGutter,
  highlightSpecialChars,
  keymap,
  lineNumbers,
} from '@codemirror/view'
import { tags as t } from '@lezer/highlight'
import { loadLanguage } from '@/lib/code-language'

/** Everything of CodeMirror that every file needs. Only loaded when the first file is opened. */

const colors = HighlightStyle.define([
  { tag: t.comment, color: 'var(--muted)' },
  { tag: [t.string, t.special(t.string), t.quote], color: 'var(--ansi-green)' },
  { tag: [t.keyword, t.controlKeyword, t.tagName], color: 'var(--ansi-blue)' },
  { tag: [t.propertyName, t.attributeName, t.definition(t.variableName)], color: 'var(--ansi-blue)' },
  { tag: [t.number, t.bool, t.atom, t.null], color: 'var(--ansi-magenta)' },
  { tag: [t.heading, t.meta], color: 'var(--ansi-cyan)' },
])

const look = EditorView.theme({
  '&': { height: '100%', backgroundColor: 'var(--surface)', color: 'var(--ink)', fontSize: '13px' },
  '&.cm-focused': { outline: 'none' },
  '&.cm-focused .cm-gutters': { boxShadow: 'inset 2px 0 0 var(--link)' },
  '.cm-scroller': { fontFamily: "'IBM Plex Mono', ui-monospace, monospace", lineHeight: '20px', overscrollBehavior: 'contain' },
  '.cm-content': { padding: '8px 0', caretColor: 'var(--ink)' },
  '.cm-line': { padding: '0 12px 0 8px' },
  '.cm-gutters': { backgroundColor: 'var(--surface)', color: 'var(--muted)', border: 'none', fontSize: '12px' },
  '.cm-lineNumbers .cm-gutterElement': { padding: '0 6px 0 12px', minWidth: '40px' },
  '.cm-activeLine, .cm-activeLineGutter': { backgroundColor: 'transparent' },
  '&.cm-focused .cm-activeLineGutter': { backgroundColor: 'var(--hover)', color: 'var(--ink)' },
  // Not solid, because it would hide what is selected in it.
  '&.cm-focused .cm-activeLine': { backgroundColor: 'color-mix(in srgb, var(--hover) 60%, transparent)' },
  '.cm-cursor': { borderLeftColor: 'var(--ink)' },
  '&.cm-focused > .cm-scroller > .cm-selectionLayer .cm-selectionBackground, .cm-selectionBackground': {
    backgroundColor: 'color-mix(in srgb, var(--link) 26%, transparent)',
  },
  '.cm-searchMatch': { backgroundColor: 'var(--amber-wash)', outline: '1px solid var(--line-strong)' },
  '.cm-searchMatch-selected': { backgroundColor: 'var(--accent-wash)', outline: '2px solid var(--link)' },
  '.cm-matchingBracket, &.cm-focused .cm-matchingBracket': { backgroundColor: 'transparent', outline: '1px solid var(--control)' },
  '.cm-nonmatchingBracket, &.cm-focused .cm-nonmatchingBracket': { backgroundColor: 'transparent' },
  '.cm-specialChar': { color: 'var(--red)' },
  '.cm-panels': { backgroundColor: 'var(--bg)', color: 'var(--ink)' },
  '.cm-panels.cm-panels-top': { borderBottom: '1px solid var(--line)' },
})

/** What the file uses, so a new line fits the others. */
function indentOf(doc: Text): string {
  for (let number = 1; number <= Math.min(doc.lines, 500); number++) {
    const found = /^(\t| {2,8})\S/.exec(doc.line(number).text)
    if (found) return found[1]!
  }
  return '  '
}

export interface CodeOptions {
  path: string
  label: string
  /** False for the end of a large file: nobody knows the numbers of its lines. */
  numbers: boolean
  readOnly: boolean
  wrap: boolean
}

export interface CodeEditor {
  view: EditorView
  configure: (options: CodeOptions) => void
}

/** Splits only at \n: a stray \r stays in the text, so nothing changes that nobody touched. */
export const toText = (text: string) => Text.of(text.split('\n'))

export function createEditor(
  parent: HTMLElement,
  doc: Text,
  options: CodeOptions,
  on: { change: (doc: Text) => void; panel: (box: HTMLElement | null) => void },
): CodeEditor {
  const language = new Compartment()
  const settings = new Compartment()

  const configured = ({ readOnly, wrap, numbers, label }: CodeOptions): Extension => [
    EditorState.readOnly.of(readOnly),
    numbers ? [lineNumbers(), highlightActiveLineGutter()] : [],
    wrap ? EditorView.lineWrapping : [],
    EditorView.contentAttributes.of({
      'aria-label': label,
      ...(readOnly
        ? { inputmode: 'none' } // no keyboard over half of a phone's screen
        : { 'aria-description': 'Tab indents. To leave the text with the keyboard, press Escape and then Tab.' }),
      spellcheck: 'false',
      autocorrect: 'off',
      autocapitalize: 'off',
    }),
  ]

  const view = new EditorView({
    parent,
    state: EditorState.create({
      doc,
      extensions: [
        settings.of(configured(options)),
        language.of([]),
        history(),
        drawSelection(),
        highlightActiveLine(),
        highlightSpecialChars(),
        bracketMatching(),
        indentUnit.of(indentOf(doc)),
        syntaxHighlighting(colors),
        look,
        search({
          top: true,
          // React fills it, see find-bar.tsx.
          createPanel: () => {
            const dom = document.createElement('div')
            return { dom, top: true, mount: () => on.panel(dom), destroy: () => on.panel(null) }
          },
        }),
        // The app has no place for CodeMirror's own small question for a line.
        keymap.of([
          ...searchKeymap.filter((key) => key.run !== gotoLine),
          ...defaultKeymap,
          ...historyKeymap,
          indentWithTab,
        ]),
        EditorView.updateListener.of((update) => {
          if (update.docChanged) on.change(update.state.doc)
        }),
      ],
    }),
  })

  void loadLanguage(options.path, doc.line(1).text)
    .then((extension) => view.dispatch({ effects: language.reconfigure(extension) }))
    .catch(() => {}) // Without colours it is as useful.

  return {
    view,
    configure: (next) => view.dispatch({ effects: settings.reconfigure(configured(next)) }),
  }
}

// --- search, for find-bar.tsx

export function openFind(view: EditorView) {
  openSearchPanel(view)
}

export function closeFind(view: EditorView) {
  closeSearchPanel(view)
  view.focus()
}

export const wanted = (view: EditorView) => getSearchQuery(view.state).search

/** While typing: marks every match and goes to the first one from the cursor on. */
export function find(view: EditorView, text: string) {
  view.dispatch({
    effects: setSearchQuery.of(new SearchQuery({ search: text, literal: true })),
    selection: { anchor: view.state.selection.main.from },
  })
  if (text) findNext(view)
}

export const step = (view: EditorView, back: boolean) => (back ? findPrevious(view) : findNext(view))

const MOST = 2000

export function countMatches(view: EditorView): { at: number; count: number; more: boolean } {
  const query = getSearchQuery(view.state)
  const { from, to } = view.state.selection.main
  let at = 0
  let count = 0
  if (!query.valid) return { at, count, more: false }
  const cursor = query.getCursor(view.state)
  for (let match = cursor.next(); !match.done; match = cursor.next()) {
    if (++count > MOST) return { at, count: MOST, more: true }
    if (match.value.from === from && match.value.to === to) at = count
  }
  return { at, count, more: false }
}

/** One step, so that undo brings the text before back. */
export function replaceAll(view: EditorView, doc: Text) {
  view.dispatch({
    changes: { from: 0, to: view.state.doc.length, insert: doc },
    selection: { anchor: Math.min(view.state.selection.main.anchor, doc.length) },
  })
}
