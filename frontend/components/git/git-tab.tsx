'use client'

import type { Route } from '@/lib/route'
import type { Connection, Project } from '@/lib/types'
import { RepoList } from './repo-list'
import { RepoPage } from './repo-page'

/** The git repositories on this server. The URL holds which one is open, and which part of it. */
export function GitTab({ connection, route }: { connection: Connection; project?: Project; route: Route }) {
  return route.path ? (
    <RepoPage key={route.path} connection={connection} path={route.path} route={route} />
  ) : (
    <RepoList connection={connection} route={route} />
  )
}
