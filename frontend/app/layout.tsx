import type { Metadata, Viewport } from 'next'
import type { ReactNode } from 'react'
import { themeScript } from '@/lib/theme-script'
import { Tooltips } from '@/components/ui/tooltips'
import './globals.css'
import './controls.css'

export const metadata: Metadata = {
  title: 'Serverferry',
  description: 'Deploy, manage services and containers, read logs and open a terminal on your Linux servers.',
  robots: { index: false, follow: false },
}

export const viewport: Viewport = { width: 'device-width', initialScale: 1 }

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="en" suppressHydrationWarning>
      <head>
        <script dangerouslySetInnerHTML={{ __html: themeScript }} />
      </head>
      <body>
        {children}
        <Tooltips />
      </body>
    </html>
  )
}
