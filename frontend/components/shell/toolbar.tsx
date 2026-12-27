'use client'

import { createContext, useContext, type ReactNode } from 'react'
import { createPortal } from 'react-dom'

const Slot = createContext<HTMLElement | null>(null)

export const ToolbarSlot = Slot.Provider

/** Puts a tab's own controls on the line of the tabs. */
export function Toolbar({ children }: { children: ReactNode }) {
  const slot = useContext(Slot)
  return slot && createPortal(children, slot)
}
