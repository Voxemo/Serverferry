import { useLayoutEffect, useRef } from 'react'

/** Moves rows to their new place instead of jumping when their order changes. */
export function useFlip(order: string[]) {
  const nodes = useRef(new Map<string, HTMLElement>())
  const tops = useRef(new Map<string, number>())
  const signature = order.join('\n')

  useLayoutEffect(() => {
    const still = matchMedia('(prefers-reduced-motion: reduce)').matches
    for (const [name, node] of nodes.current) {
      const before = tops.current.get(name)
      const top = node.offsetTop
      tops.current.set(name, top)
      if (still || before === undefined || before === top) continue
      node.animate([{ transform: `translateY(${before - top}px)` }, { transform: 'none' }], {
        duration: 180,
        easing: 'cubic-bezier(0.2, 0.7, 0.3, 1)',
      })
    }
  }, [signature])

  return (name: string) => (node: HTMLElement | null) => {
    if (node) nodes.current.set(name, node)
    else nodes.current.delete(name)
  }
}
