'use client'

import { setTheme, useThemeChoice, type ThemeChoice } from '@/lib/theme'
import { Segmented } from '../ui/segmented'

const choices: { id: ThemeChoice; label: string }[] = [
  { id: 'system', label: 'System' },
  { id: 'light', label: 'Light' },
  { id: 'dark', label: 'Dark' },
]

export function ThemeSwitch({ className }: { className?: string }) {
  const choice = useThemeChoice()
  return (
    <Segmented label="Theme" name="theme" value={choice} options={choices} onChange={setTheme} className={className} />
  )
}
