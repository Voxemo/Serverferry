'use client'

import { useLayoutEffect } from 'react'
import { applyTheme, useThemeChoice } from '@/lib/theme'
import { Button } from './button'

/** Instead of the framework's own page, which knows nothing of our theme. */
export function Crash({ error }: { error: Error }) {
  useThemeChoice() // keeps following the choice made in another tab, or the system's
  useLayoutEffect(applyTheme, []) // the element with the theme may be a new one
  return (
    <main className="mx-auto max-w-md px-6 pt-[18vh]">
      <h1 className="font-display text-xl font-semibold">This page stopped working</h1>
      <p className="mt-2 text-muted">
        The fault is in this app, not on your server. Deployments that are running continue there, and you stay connected.
      </p>
      <div className="mt-5 flex items-center gap-4">
        <Button variant="primary" onClick={() => location.reload()}>
          Reload
        </Button>
        {/* A full load on purpose: it leaves the place that failed. */}
        {/* eslint-disable-next-line @next/next/no-html-link-for-pages */}
        <a className="font-medium text-link underline underline-offset-2" href="/">
          Open the start page
        </a>
      </div>
      <p className="mt-8 text-xs text-muted">If it happens again, pass this on to whoever runs Serverferry:</p>
      <p className="mt-1 font-mono text-xs break-words text-ink-2">{error.message || error.name}</p>
    </main>
  )
}
