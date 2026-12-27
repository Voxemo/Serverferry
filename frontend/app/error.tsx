'use client'

import { Crash } from '@/components/ui/crash'

export default function PageError({ error }: { error: Error }) {
  return <Crash error={error} />
}
