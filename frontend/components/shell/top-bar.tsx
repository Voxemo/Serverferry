import { cx } from '@/lib/cx'
import { RailMenu } from './rail'
import { ShellLinks } from './shell-links'
import { ThemeSwitch } from './theme-switch'

/** Header for the screens without a connected server. Maroon when there is no sidebar beside it. */
export function TopBar({ menu }: { menu?: boolean }) {
  return (
    <header className={cx('flex h-12 shrink-0 items-center gap-2 px-4', menu ? 'border-b' : 'side')}>
      {menu && <RailMenu />}
      {/* The rail already shows the name on wide screens. */}
      <span className="flex-1 font-display text-lg font-semibold">
        <span className={menu ? 'lg:hidden' : undefined}>Serverferry</span>
      </span>
      {!menu && <ShellLinks />}
      <ThemeSwitch className={menu ? 'max-sm:hidden' : undefined} />
    </header>
  )
}
