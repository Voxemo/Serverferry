import type { Metadata } from 'next'
import { HelpPage } from '@/components/help/help-page'
import '@/components/help/help.css'

export const metadata: Metadata = {
  title: 'Help · Serverferry',
  description: 'How to connect to a server, deploy, roll back, manage services and containers, and read logs.',
}

export default function Page() {
  return <HelpPage />
}
