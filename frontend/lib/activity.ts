const EVERY_MS = 60_000

/**
 * Reports real use of the page (mouse, keyboard, touch), at most once a minute. The backend closes SSH
 * connections nobody uses; open sockets and background refreshes do not count.
 */
export function watchActivity(needed: () => boolean, report: () => Promise<void>) {
  let last = 0
  const onUse = () => {
    const now = Date.now()
    if (now - last < EVERY_MS || !needed()) return
    last = now
    // After a failure the next use tries again.
    report().catch(() => (last = 0))
  }
  for (const type of ['pointerdown', 'pointermove', 'keydown', 'wheel', 'touchstart'] as const) {
    window.addEventListener(type, onUse, { passive: true, capture: true })
  }
}
