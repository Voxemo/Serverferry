'use client'

import { useState } from 'react'
import { app } from '@/lib/app'
import { cx } from '@/lib/cx'
import { ProfileDialog } from '../auth/profile-dialog'
import { Button } from '../ui/button'
import { RailMenu } from './rail'
import { ShellLinks } from './shell-links'
import { ThemeSwitch } from './theme-switch'

/** Header for the screens without a connected server. Maroon when there is no sidebar beside it. */
export function TopBar({ menu }: { menu?: boolean }) {
  const user = app.use((state) => state.user)
  const [profile, setProfile] = useState(false)
  return (
    <header className={cx('flex h-12 shrink-0 items-center gap-2 px-4', menu ? 'border-b' : 'side')}>
      {menu && <RailMenu />}
      {/* The rail already shows the name on wide screens. */}
      <span className="flex-1 font-display text-lg font-semibold">
        <span className={menu ? 'lg:hidden' : undefined}>Serverferry</span>
      </span>
      {!menu && <ShellLinks />}
      {!menu && user && (
        <Button size="sm" variant="quiet" onClick={() => setProfile(true)}>
          {user.display_name || user.user_id}
        </Button>
      )}
      <ThemeSwitch className={menu ? 'max-sm:hidden' : undefined} />
      {profile && <ProfileDialog onClose={() => setProfile(false)} />}
    </header>
  )
}
