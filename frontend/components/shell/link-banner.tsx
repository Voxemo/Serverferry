'use client'

import { useEffect, useState } from 'react'
import { app, reconnectNow } from '@/lib/app'
import { Button } from '../ui/button'
import { Working } from '../ui/status'

/** Shown when live updates stop, but not for a blip that repairs itself. */
export function LinkBanner() {
  const lost = app.use((state) => state.link === 'lost')
  return lost ? <LostBanner /> : null
}

function LostBanner() {
  const [visible, setVisible] = useState(false)
  useEffect(() => {
    const timer = setTimeout(() => setVisible(true), 1200)
    return () => clearTimeout(timer)
  }, [])
  if (!visible) return null
  return (
    <div role="status" className="flex flex-wrap items-center gap-x-3 gap-y-1 border-b bg-amber-wash px-4 py-1.5">
      <Working className="text-amber" />
      <p className="flex-1">
        <span className="font-medium">Reconnecting to Serverferry.</span>{' '}
        <span className="text-ink-2">What you see may be out of date. A running deploy continues on the server.</span>
      </p>
      <Button size="sm" onClick={reconnectNow}>
        Try now
      </Button>
    </div>
  )
}
