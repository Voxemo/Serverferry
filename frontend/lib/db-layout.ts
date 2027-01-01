'use client'

import { useCallback, useSyncExternalStore } from 'react'
import { remembered } from './store'

export type SidebarKey = 'sql' | 'mongo' | 'redis'

export interface SidebarConfig {
  defaultWidth: number
  minWidth: number
  maxWidth: number
  collapseThreshold: number
}

export interface SidebarState {
  width: number
  collapsed: boolean
}

export const SIDEBAR_CONFIG: Record<SidebarKey, SidebarConfig> = {
  sql: { defaultWidth: 272, minWidth: 180, maxWidth: 560, collapseThreshold: 110 },
  mongo: { defaultWidth: 240, minWidth: 168, maxWidth: 480, collapseThreshold: 100 },
  redis: { defaultWidth: 320, minWidth: 200, maxWidth: 560, collapseThreshold: 120 },
}

const MAX_CONTAINER_RATIO = 0.55

export function storageKeyForSidebar(key: SidebarKey): string {
  return `sf.db.sidebar.${key}`
}

export function clampSidebarWidth(
  width: number,
  minWidth: number,
  maxWidth: number,
  containerWidth?: number,
): number {
  const dynamicMax =
    typeof containerWidth === 'number' && Number.isFinite(containerWidth) && containerWidth > 0
      ? Math.max(minWidth, Math.min(maxWidth, Math.floor(containerWidth * MAX_CONTAINER_RATIO)))
      : maxWidth
  if (!Number.isFinite(width)) return minWidth
  return Math.round(Math.max(minWidth, Math.min(dynamicMax, width)))
}

export function parseSidebarState(raw: string | null, config: SidebarConfig): SidebarState {
  const fallback: SidebarState = { width: config.defaultWidth, collapsed: false }
  if (!raw) return fallback
  try {
    const parsed = JSON.parse(raw) as unknown
    if (!parsed || typeof parsed !== 'object') return fallback
    const obj = parsed as Record<string, unknown>
    const width =
      typeof obj.width === 'number'
        ? clampSidebarWidth(obj.width, config.minWidth, config.maxWidth)
        : config.defaultWidth
    const collapsed = typeof obj.collapsed === 'boolean' ? obj.collapsed : false
    return { width, collapsed }
  } catch {
    return fallback
  }
}

export function serializeSidebarState(state: SidebarState): string {
  return JSON.stringify({ width: state.width, collapsed: state.collapsed })
}

const defaultCache: Record<SidebarKey, SidebarState> = {
  sql: { width: SIDEBAR_CONFIG.sql.defaultWidth, collapsed: false },
  mongo: { width: SIDEBAR_CONFIG.mongo.defaultWidth, collapsed: false },
  redis: { width: SIDEBAR_CONFIG.redis.defaultWidth, collapsed: false },
}

const cache: Record<SidebarKey, SidebarState | null> = {
  sql: null,
  mongo: null,
  redis: null,
}

const listeners: Record<SidebarKey, Set<() => void>> = {
  sql: new Set(),
  mongo: new Set(),
  redis: new Set(),
}

function readState(key: SidebarKey): SidebarState {
  if (!cache[key]) {
    cache[key] = parseSidebarState(remembered.get(storageKeyForSidebar(key)), SIDEBAR_CONFIG[key])
  }
  return cache[key]!
}

function updateState(key: SidebarKey, patch: Partial<SidebarState>) {
  const config = SIDEBAR_CONFIG[key]
  const current = readState(key)
  const next: SidebarState = {
    width: patch.width !== undefined ? clampSidebarWidth(patch.width, config.minWidth, config.maxWidth) : current.width,
    collapsed: patch.collapsed !== undefined ? patch.collapsed : current.collapsed,
  }
  if (next.width === current.width && next.collapsed === current.collapsed) return
  cache[key] = next
  remembered.set(storageKeyForSidebar(key), serializeSidebarState(next))
  listeners[key].forEach((fn) => fn())
}

export function useSidebarLayout(key: SidebarKey) {
  const config = SIDEBAR_CONFIG[key]
  const state = useSyncExternalStore(
    (listener) => {
      listeners[key].add(listener)
      return () => void listeners[key].delete(listener)
    },
    () => readState(key),
    () => defaultCache[key],
  )

  const setWidth = useCallback(
    (width: number, containerWidth?: number) => {
      const clamped = clampSidebarWidth(width, config.minWidth, config.maxWidth, containerWidth)
      updateState(key, { width: clamped })
    },
    [key, config.minWidth, config.maxWidth],
  )

  const setCollapsed = useCallback((collapsed: boolean) => updateState(key, { collapsed }), [key])

  const toggleCollapsed = useCallback(() => {
    updateState(key, { collapsed: !readState(key).collapsed })
  }, [key])

  const resetWidth = useCallback(() => {
    updateState(key, { width: config.defaultWidth, collapsed: false })
  }, [key, config.defaultWidth])

  return {
    width: state.width,
    collapsed: state.collapsed,
    config,
    setWidth,
    setCollapsed,
    toggleCollapsed,
    resetWidth,
  }
}
