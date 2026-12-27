'use client'

import { Crash } from '@/components/ui/crash'
import './globals.css'
import './controls.css'

/** For a fault in the layout itself, which this replaces. */
export default function GlobalError({ error }: { error: Error }) {
  return (
    <html lang="en" suppressHydrationWarning>
      <head>
        <title>Serverferry</title>
      </head>
      <body>
        <Crash error={error} />
      </body>
    </html>
  )
}
