import { useSyncExternalStore } from 'react'

/** Minimal shared state: a value, and a hook that re-renders when the selected part changes. */
export function createStore<S>(initial: S) {
  let state = initial
  const listeners = new Set<() => void>()
  const subscribe = (listener: () => void) => {
    listeners.add(listener)
    return () => void listeners.delete(listener)
  }
  return {
    get: () => state,
    set(update: Partial<S> | ((current: S) => Partial<S>)) {
      state = { ...state, ...(typeof update === 'function' ? update(state) : update) }
      listeners.forEach((listener) => listener())
    },
    /** `select` must return the same reference while nothing changed. */
    use<R>(select: (state: S) => R): R {
      return useSyncExternalStore(
        subscribe,
        () => select(state),
        () => select(initial),
      )
    },
  }
}

/** localStorage that never throws (private windows, blocked storage). */
export const remembered = {
  get(key: string): string | null {
    try {
      return localStorage.getItem(key)
    } catch {
      return null
    }
  },
  set(key: string, value: string | null) {
    try {
      if (value === null) localStorage.removeItem(key)
      else localStorage.setItem(key, value)
    } catch {}
  },
}
