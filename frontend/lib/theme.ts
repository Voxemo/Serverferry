import { useSyncExternalStore } from 'react'
import { remembered } from './store'

export type ThemeChoice = 'system' | 'light' | 'dark'

const listeners = new Set<() => void>()
const dark = () => window.matchMedia('(prefers-color-scheme: dark)')

const readChoice = (): ThemeChoice => {
  const choice = remembered.get('theme')
  return choice === 'light' || choice === 'dark' ? choice : 'system'
}

export function applyTheme() {
  const choice = readChoice()
  document.documentElement.dataset.theme = choice === 'system' ? (dark().matches ? 'dark' : 'light') : choice
  listeners.forEach((listener) => listener())
}

function subscribe(listener: () => void) {
  if (!listeners.size) {
    dark().addEventListener('change', applyTheme)
    window.addEventListener('storage', applyTheme)
  }
  listeners.add(listener)
  return () => {
    listeners.delete(listener)
    if (listeners.size) return
    dark().removeEventListener('change', applyTheme)
    window.removeEventListener('storage', applyTheme)
  }
}

export function setTheme(choice: ThemeChoice) {
  remembered.set('theme', choice === 'system' ? null : choice)
  applyTheme()
}

export const useThemeChoice = () => useSyncExternalStore(subscribe, readChoice, () => 'system' as ThemeChoice)

/** The theme in effect, for things CSS cannot reach such as the terminal canvas. */
export const useResolvedTheme = () =>
  useSyncExternalStore(
    subscribe,
    () => document.documentElement.dataset.theme ?? 'light',
    () => 'light',
  )
