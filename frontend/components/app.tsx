'use client'

import { useEffect } from 'react'
import { app, boot, start } from '@/lib/app'
import { serverName } from '@/lib/format'
import { findConnection, navigate, serverKey, useRoute } from '@/lib/route'
import { ForcePasswordChange } from './auth/change-password'
import { LoginScreen } from './auth/login-screen'
import { ConnectPage } from './connect/connect-page'
import { ConnectionPending } from './connect/connection-pending'
import { KeptText } from './files/kept-text'
import { IdleBanner } from './shell/idle-banner'
import { LinkBanner } from './shell/link-banner'
import { Rail } from './shell/rail'
import { ServerView } from './shell/server-view'
import { TopBar } from './shell/top-bar'
import { ErrorNote } from './ui/error-note'
import { Working } from './ui/status'

export function App() {
  const state = app.use((current) => current.boot)
  const bootError = app.use((current) => current.bootError)
  const user = app.use((current) => current.user)
  const announcement = app.use((current) => current.announcement)

  useEffect(() => void start(), [])

  return (
    <>
      {state === 'ready' ? (
        !user ? (
          <LoginScreen />
        ) : user.must_change_password ? (
          <ForcePasswordChange user={user} />
        ) : (
          <Console />
        )
      ) : (
        <div className="flex h-dvh flex-col">
          <TopBar />
          <main className="mx-auto w-full max-w-md px-4 pt-[14vh]">
            <h1 className="sr-only">Serverferry</h1>
            {state === 'failed' && bootError ? (
              <ErrorNote error={bootError} onRetry={() => void boot()} />
            ) : (
              <p className="flex items-center gap-2 text-muted">
                <Working /> Opening Serverferry
              </p>
            )}
          </main>
        </div>
      )}
      <div aria-live="polite" className="sr-only">
        {announcement}
      </div>
    </>
  )
}

function Console() {
  const route = useRoute()
  const connections = app.use((state) => state.connections)
  const connection = findConnection(route.server, connections)

  // Opening the bare address goes to the server that is already connected.
  useEffect(() => {
    const first = connections.find((item) => item.state === 'ready')
    if (first && !location.hash) navigate({ server: serverKey(first, connections) }, { replace: true })
  }, [connections])

  useEffect(() => {
    document.title = connection ? `${serverName(connection)} · Serverferry` : 'Serverferry'
  }, [connection])

  if (!connections.length) {
    return (
      <div className="flex h-dvh flex-col">
        <LinkBanner />
        <TopBar />
        <KeptText />
        <ConnectPage key={route.server} server={route.server} />
      </div>
    )
  }

  return (
    <div className="flex h-dvh flex-col">
      <LinkBanner />
      <IdleBanner />
      <div className="flex min-h-0 flex-1">
        <Rail current={connection?.id} className="hidden w-52 lg:flex" />
        <div className="flex min-w-0 flex-1 flex-col">
          {connection?.state === 'ready' ? (
            <ServerView key={connection.id} connection={connection} route={route} />
          ) : (
            <>
              <TopBar menu />
              <KeptText />
              {connection ? (
                <ConnectionPending key={connection.id} connection={connection} />
              ) : (
                <ConnectPage key={route.server} server={route.server} />
              )}
            </>
          )}
        </div>
      </div>
    </div>
  )
}
