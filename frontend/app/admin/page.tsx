import type { Metadata } from 'next'
import { AdminApp } from '@/components/admin/admin-app'

export const metadata: Metadata = { title: 'Admin · Serverferry' }

export default function Page() {
  return <AdminApp />
}
