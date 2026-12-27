import { cx } from '@/lib/cx'
import { href, TABS, type Route } from '@/lib/route'
import type { Project } from '@/lib/types'

/** On a phone the row of tabs scrolls, and the current one may be outside of it. */
function showTab(node: HTMLElement | null) {
  const row = node?.parentElement
  if (!row) return
  const { left, right } = node.getBoundingClientRect()
  const box = row.getBoundingClientRect()
  if (left < box.left || right > box.right) row.scrollLeft += left - box.left - (box.width - (right - left)) / 2
}

export function Tabs({
  route,
  project,
  slot,
}: {
  route: Route
  project?: Project
  slot: (node: HTMLElement | null) => void
}) {
  return (
    <div className="flex shrink-0 flex-wrap items-center gap-x-6 border-b px-4">
      <nav aria-label="Sections" className="-mx-2 flex max-w-[calc(100%+16px)] overflow-x-auto overscroll-x-contain [scrollbar-width:none]">
        {TABS.map((tab) => {
          const current = tab.id === route.tab
          return (
            <a
              key={tab.id}
              href={href({ server: route.server, tab: tab.id, project: project?.id ?? route.project })}
              aria-current={current ? 'page' : undefined}
              ref={current ? showTab : undefined}
              className={cx(
                'relative flex h-10 shrink-0 items-center px-2 transition-colors duration-100',
                current
                  ? 'font-semibold text-ink after:absolute after:inset-x-2 after:bottom-0 after:h-0.5 after:bg-link'
                  : 'font-medium text-muted hover:text-ink',
              )}
            >
              {tab.label}
            </a>
          )
        })}
      </nav>
      {/* flex-auto: if it does not fit next to the tabs, it goes below them as a whole. */}
      <section
        ref={slot}
        aria-label="Tools of this section"
        className="flex min-w-0 flex-auto flex-wrap items-center justify-end gap-2 py-1 empty:hidden max-md:basis-full max-md:pt-0 max-md:pb-2"
      />
    </div>
  )
}
