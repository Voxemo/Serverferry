import { app } from '@/lib/app'
import { isRunning, VERBS, who } from '@/lib/format'
import type { Connection } from '@/lib/types'

/** Why nothing can be deployed right now, or null. One deployment runs per server at a time. */
export function useLock(connection: Connection): string | null {
  const running = app.use((state) => state.deployments[connection.id])
  if (!running || !isRunning(running)) return null
  const name = who(running, connection)
  return `${name === 'You' ? 'you are' : `${name} is`} ${VERBS[running.kind].now} ${running.project}. Wait until it finishes.`
}
