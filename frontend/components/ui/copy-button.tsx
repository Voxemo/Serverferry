'use client'

import { useState } from 'react'
import { copyText } from '@/lib/clipboard'
import { Button } from './button'

export function CopyButton({ text, label = 'Copy' }: { text: () => string; label?: string }) {
  const [state, setState] = useState<'idle' | 'copied' | 'failed'>('idle')
  return (
    <Button
      size="sm"
      variant="quiet"
      onClick={async () => {
        setState((await copyText(text())) ? 'copied' : 'failed')
        setTimeout(() => setState('idle'), 1600)
      }}
    >
      <span aria-live="polite">{state === 'copied' ? 'Copied' : state === 'failed' ? 'Copy failed' : label}</span>
    </Button>
  )
}
