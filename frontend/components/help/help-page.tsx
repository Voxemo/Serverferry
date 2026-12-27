'use client'

import { memo, useEffect, useRef, useState } from 'react'
import { cx } from '@/lib/cx'
import { plural } from '@/lib/format'
import { PageLink } from '../admin/page-link'
import { ThemeSwitch } from '../shell/theme-switch'
import { inputClass } from '../ui/field'
import { GUIDE } from './content'

const SECTIONS = GUIDE.flatMap((group) => group.sections)
const words = (query: string) => query.toLowerCase().split(/\s+/).filter(Boolean)
const has = (element: Element | null, wanted: string[]) => {
  const text = element?.textContent?.toLowerCase() ?? ''
  return wanted.every((word) => text.includes(word))
}

export function HelpPage() {
  const article = useRef<HTMLElement>(null)
  const input = useRef<HTMLInputElement>(null)
  const [query, setQuery] = useState('')
  // null = everything
  const [found, setFound] = useState<string[] | null>(null)
  const current = useCurrentSection()

  function search(text: string) {
    setQuery(text)
    const wanted = words(text)
    const next = wanted.length
      ? SECTIONS.filter((section) => has(document.getElementById(section.id), wanted)).map((section) => section.id)
      : null
    setFound(next)
    if (wanted.length) window.scrollTo({ top: 0 })
  }

  // Table rows are shown one by one when some of them match, and all of them when none does.
  useEffect(() => {
    const root = article.current
    if (!root) return
    const wanted = words(query)
    for (const section of root.querySelectorAll('section')) {
      const rows = [...section.querySelectorAll<HTMLElement>('[data-find]')]
      const matching = wanted.length ? rows.filter((row) => has(row, wanted)) : []
      for (const row of rows) row.hidden = matching.length > 0 && !matching.includes(row)
      // A table without a row left goes, together with its heading.
      for (const table of section.querySelectorAll('table')) {
        table.hidden = rows.length > 0 && !table.querySelector('[data-find]:not([hidden])')
        const heading = table.previousElementSibling
        if (heading instanceof HTMLElement && heading.tagName === 'H3') heading.hidden = table.hidden
      }
    }
    highlight(root, wanted)
  }, [query])

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      const target = event.target as HTMLElement
      if (event.key !== '/' || event.ctrlKey || event.metaKey || target.tagName === 'INPUT') return
      event.preventDefault()
      input.current?.focus()
    }
    // A link to a section that the search hides shows everything again.
    const onHash = () => {
      const id = location.hash.slice(1)
      if (!document.getElementById(id)?.hidden) return
      setQuery('')
      setFound(null)
      requestAnimationFrame(() => document.getElementById(id)?.scrollIntoView())
    }
    // The fonts change the height of everything above the section that a link opened.
    if (location.hash) {
      const from = performance.getEntriesByType('navigation')[0] as PerformanceNavigationTiming | undefined
      if (from?.type === 'navigate')
        void document.fonts.ready.then(() => document.getElementById(location.hash.slice(1))?.scrollIntoView())
    }
    document.addEventListener('keydown', onKey)
    window.addEventListener('hashchange', onHash)
    return () => {
      document.removeEventListener('keydown', onKey)
      window.removeEventListener('hashchange', onHash)
    }
  }, [])

  return (
    <div className="min-h-dvh">
      <header className="side help-screen sticky top-0 z-20 flex h-12 items-center gap-3 px-4">
        <p className="shrink-0 font-display text-lg font-semibold lg:w-[208px]">
          <span className="max-sm:hidden">Serverferry </span>
          <span className="ml-1 font-sans text-[13px] font-normal text-muted max-sm:ml-0 max-sm:font-display max-sm:text-lg max-sm:font-semibold max-sm:text-ink">Help</span>
        </p>
        <input
          ref={input}
          type="search"
          value={query}
          onChange={(event) => search(event.target.value)}
          onKeyDown={(event) => event.key === 'Escape' && search('')}
          aria-label="Search the help"
          aria-keyshortcuts="/"
          placeholder="Search the help"
          autoComplete="off"
          spellCheck={false}
          className={cx(inputClass, 'page min-w-0 max-w-[340px] flex-1 max-sm:max-w-none')}
        />
        <span role="status" className="text-muted max-sm:sr-only">
          {found && (found.length ? `in ${plural(found.length, 'section')}` : 'Nothing found')}
        </span>
        <span className="flex-1 max-sm:hidden" />
        <PageLink to="/" className="text-ink-2 hover:text-ink hover:underline hover:underline-offset-2 max-md:hidden">
          Open Serverferry
        </PageLink>
        <ThemeSwitch className="max-md:hidden" />
      </header>

      <div className="mx-auto flex max-w-[1180px] lg:mx-0">
        <nav
          aria-label="Contents"
          className="help-screen sticky top-12 hidden h-[calc(100dvh-48px)] w-[224px] shrink-0 overflow-y-auto border-r bg-surface px-2 py-3 lg:block"
        >
          <Contents found={found} current={current} />
        </nav>
        <main className="min-w-0 flex-1 px-4 pb-24 sm:px-8 lg:pl-12">
          <article ref={article} className="help-text max-w-[880px]">
            <h1 className="pt-8 font-display text-xl font-semibold">How to use Serverferry</h1>
            <p className="mt-1 text-ink-2">
              In plain words, with one example all the way through: a web shop that gets a new version.
            </p>
            <details className="help-screen mt-4 rounded border bg-surface text-[13px] lg:hidden">
              <summary className="px-3 py-2 font-medium">Contents</summary>
              <div className="px-1 pb-2">
                <Contents found={found} />
              </div>
            </details>
            {found?.length === 0 && (
              <p className="py-10 text-ink-2">
                Nothing about “{query.trim()}”. Try one word, for example a part of the message you see, or{' '}
                <button
                  type="button"
                  className="font-medium text-link underline underline-offset-2"
                  onClick={() => search('')}
                >
                  show everything
                </button>
                .
              </p>
            )}
            <Guide found={found} />
          </article>
        </main>
      </div>
    </div>
  )
}

const Guide = memo(function Guide({ found }: { found: string[] | null }) {
  return SECTIONS.map((section) => (
    <section
      key={section.id}
      id={section.id}
      hidden={found !== null && !found.includes(section.id)}
      aria-labelledby={`${section.id}-title`}
      className="scroll-mt-12 pt-10"
    >
      <h2 id={`${section.id}-title`} className="group mb-3 font-display text-[21px] leading-7 font-semibold">
        {section.title}
        <a
          href={`#${section.id}`}
          aria-label={`Link to ${section.title}`}
          className="help-screen ml-2 font-sans text-base font-normal text-muted opacity-0 group-hover:opacity-100 focus-visible:opacity-100"
        >
          #
        </a>
      </h2>
      {section.body}
    </section>
  ))
})

function Contents({ found, current }: { found: string[] | null; current?: string }) {
  return GUIDE.map((group) => {
    const shown = group.sections.filter((section) => !found || found.includes(section.id))
    if (!shown.length) return null
    return (
      <div key={group.title} className="mb-4 last:mb-0">
        <p className="px-2 pb-1 text-xs text-muted">{group.title}</p>
        <ul>
          {shown.map((section) => {
            const here = section.id === current
            return (
              <li key={section.id}>
                <a
                  href={`#${section.id}`}
                  aria-current={here ? 'location' : undefined}
                  className={cx(
                    'block rounded px-2 py-1 leading-5 max-lg:py-2',
                    here
                      ? 'bg-accent-wash font-semibold text-link'
                      : 'text-ink-2 hover:bg-hover hover:text-ink',
                  )}
                >
                  {section.title}
                </a>
              </li>
            )
          })}
        </ul>
      </div>
    )
  })
}

/** The section being read: the last one whose start has passed the top of the page. */
function useCurrentSection() {
  const [current, setCurrent] = useState(SECTIONS[0]!.id)
  useEffect(() => {
    let frame = 0
    const look = () => {
      frame = 0
      const end = window.innerHeight + window.scrollY >= document.documentElement.scrollHeight - 2
      let last = ''
      for (const { id } of SECTIONS) {
        const element = document.getElementById(id)
        if (!element || element.hidden) continue
        if (!last || end || element.getBoundingClientRect().top < 120) last = id
      }
      if (last) setCurrent(last)
    }
    const onScroll = () => {
      frame ||= requestAnimationFrame(look)
    }
    onScroll()
    window.addEventListener('scroll', onScroll, { passive: true })
    window.addEventListener('resize', onScroll)
    return () => {
      cancelAnimationFrame(frame)
      window.removeEventListener('scroll', onScroll)
      window.removeEventListener('resize', onScroll)
    }
  }, [])
  return current
}

/** Marks the words without touching the document. Browsers that cannot do it only filter. */
function highlight(root: HTMLElement, wanted: string[]) {
  if (!('highlights' in CSS)) return
  CSS.highlights.delete('help-search')
  if (!wanted.length) return
  const ranges: Range[] = []
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT)
  while (walker.nextNode()) {
    const node = walker.currentNode
    const text = node.textContent!.toLowerCase()
    for (const word of wanted) {
      for (let at = text.indexOf(word); at >= 0; at = text.indexOf(word, at + word.length)) {
        const range = new Range()
        range.setStart(node, at)
        range.setEnd(node, at + word.length)
        ranges.push(range)
      }
    }
  }
  CSS.highlights.set('help-search', new Highlight(...ranges))
}
