'use client'

import { useId, useState } from 'react'
import { cx } from '@/lib/cx'
import { capital, fullTime, serverName } from '@/lib/format'
import { repoName, whenInside } from '@/lib/git'
import { tip } from '@/lib/tip'
import type { ErrorInfo, GitDetail, GitEarlier, GitGoBackRequest } from '@/lib/types'
import { EnvironmentMark } from '../shell/environment'
import { Button } from '../ui/button'
import { Dialog } from '../ui/dialog'
import { Notice } from '../ui/error-note'
import { CommitLine, GitError, Heading, type Place } from './parts'

/** The same commit can be in the list more than once. */
const keyOf = (item: GitEarlier) => `${item.commit.sha}-${item.left_at}`

/** The commits this server was on before, as git there remembers them. */
export function GoBackDialog({
  place,
  detail,
  blocked,
  busy,
  error,
  onGoBack,
  onClose,
}: {
  place: Place
  detail: GitDetail
  blocked: string | null
  busy: boolean
  error: ErrorInfo | null
  onGoBack: (request: GitGoBackRequest) => void
  onClose: () => void
}) {
  const id = useId()
  const { connection, path } = place
  const { repo, earlier } = detail
  const [picked, setPicked] = useState<string | null>(null)
  const chosen = earlier.find((item) => keyOf(item) === picked && !item.refused)
  const head = repo.head

  return (
    <Dialog
      wide
      mark={<EnvironmentMark environment={connection.environment} className="h-6 text-xs" />}
      title={
        <span className="wrap-anywhere">
          Go back in {repoName(path)} on {serverName(connection)}
        </span>
      }
      onClose={onClose}
      footer={
        <>
          <Button onClick={onClose}>{busy ? 'Close' : 'Cancel'}</Button>
          <Button
            variant="primary"
            busy={busy}
            blocked={blocked || (!chosen && 'First choose where to go back to')}
            onClick={() => chosen && head && onGoBack({ path, expected_head: head.sha, to: chosen.commit.sha })}
          >
            {chosen ? `Go back to ${chosen.commit.short}` : 'Go back'}
          </Button>
        </>
      }
    >
      <div className="grid grid-cols-[minmax(0,1fr)] gap-3">
        {error && <GitError error={error} place={place} />}
        {blocked && <Notice>Going back is not possible now. {capital(blocked)}</Notice>}
        <p className="text-ink-2">
          The files become those of a commit this server was on before.
          {repo.branch && repo.upstream && ' A later pull brings the newer commits again.'} Files with changes of their
          own are never overwritten: if one is in the way, nothing happens.
          {repo.projects.length > 0 && ' Running containers are not changed.'}
        </p>
        {head && (
          <section>
            <Heading>Now</Heading>
            <CommitLine commit={head} />
          </section>
        )}
        {earlier.length ? (
          <div role="radiogroup" aria-labelledby={`${id}-title`}>
            <h3 id={`${id}-title`} className="mb-1.5 font-semibold">
              Where this server was before
            </h3>
            <div className="border-t">
              {earlier.map((item) => {
                const key = keyOf(item)
                const own = `${id}-${key}`
                const on = key === picked && !item.refused
                return (
                  <div key={key} className={cx('flex items-start gap-2.5 border-b py-2', on && 'bg-accent-wash')}>
                    <input
                      type="radio"
                      name={id}
                      id={own}
                      checked={on}
                      // Not `disabled`: the reason must stay reachable with the keyboard.
                      aria-disabled={Boolean(item.refused) || undefined}
                      aria-describedby={`${own}-more`}
                      onChange={() => !item.refused && setPicked(key)}
                      className={cx('mt-[3px] ml-1 size-3.5 shrink-0 accent-accent', item.refused && 'opacity-50')}
                    />
                    <div className="min-w-0 flex-1">
                      <label
                        htmlFor={own}
                        className={cx('block font-medium wrap-anywhere', item.refused && 'text-muted')}
                        {...tip(fullTime(item.left_at))}
                      >
                        {item.how}, {whenInside(item.left_at)}
                      </label>
                      <div id={`${own}-more`}>
                        <CommitLine commit={item.commit} />
                        {item.refused && <p className="text-xs text-ink-2">Not possible: {item.refused}</p>}
                      </div>
                    </div>
                  </div>
                )
              })}
            </div>
          </div>
        ) : (
          <p className="text-muted">Git on this server remembers no other commit it was on before.</p>
        )}
        {chosen && !busy && <p className="text-ink-2">The files that changed are listed afterwards.</p>}
        {busy && (
          <p role="status" className="text-ink-2">
            Going back. It goes on when you close this, and the result is shown here.
          </p>
        )}
      </div>
    </Dialog>
  )
}
