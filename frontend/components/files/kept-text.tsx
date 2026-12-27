'use client'

import { drafts, dropDraft, type Draft } from '@/lib/file-drafts'
import { nameOf, parentOf } from '@/lib/files'
import { href, type Route } from '@/lib/route'
import { Button } from '../ui/button'
import { CopyButton } from '../ui/copy-button'
import { Notice } from '../ui/error-note'

/**
 * For the pages that take the place of a server when its connection ended: what was typed and not saved stays readable
 * and can be copied. After the next login it is in the editor again.
 */
export function KeptText() {
  const all = drafts.use((state) => state.all)
  if (!all.length) return null
  return (
    <section
      aria-label="Text that is not saved"
      className="max-h-[45vh] shrink-0 overflow-y-auto border-b border-ink bg-surface"
    >
      {all.map((draft) => (
        <Kept key={`${draft.server} ${draft.path}`} draft={draft} />
      ))}
    </section>
  )
}

function Kept({ draft }: { draft: Draft }) {
  const { server, path, doc } = draft
  const name = nameOf(path)
  return (
    <div className="grid grid-cols-[minmax(0,1fr)] gap-2 border-b px-4 py-3 last:border-b-0">
      <div className="flex flex-wrap items-start gap-x-4 gap-y-2">
        <div className="min-w-0 flex-1 basis-72">
          <h2 className="font-semibold wrap-anywhere">{name} is not saved</h2>
          <p className="wrap-anywhere text-ink-2">
            This is what you typed in <span className="font-mono text-xs">{path}</span> on {server}. Log in there again
            and open the file to go on with it. It is lost if you close or reload this page.
          </p>
        </div>
        <span className="flex gap-1">
          <CopyButton text={() => doc.toString()} label="Copy the text" />
          <Button size="sm" variant="quiet" onClick={() => dropDraft(server, path)}>
            Throw away
          </Button>
        </span>
      </div>
      <pre
        tabIndex={0}
        aria-label={`Text of ${name}`}
        className="max-h-56 overflow-auto rounded border bg-sunken px-3 py-2 font-mono text-xs leading-5"
      >
        {doc.toString()}
      </pre>
    </div>
  )
}

/** In the Files tab: other files than the one on screen that have text which is not saved. */
export function KeptLinks({ server, route }: { server: string; route: Route }) {
  const all = drafts.use((state) => state.all)
  const own = all.filter((draft) => draft.server === server && draft.path !== route.file)
  if (!own.length) return null
  return (
    <div className="grid shrink-0 grid-cols-[minmax(0,1fr)] gap-2 px-4 pt-2">
      {own.map(({ path }) => (
        <Notice
          key={path}
          tone="action"
          action={
            <span className="flex items-center gap-3">
              <a
                href={href({ ...route, path: parentOf(path), file: path, view: null })}
                className="font-medium text-link underline underline-offset-2"
              >
                Open it
              </a>
              <Button size="sm" variant="quiet" onClick={() => dropDraft(server, path)}>
                Throw away
              </Button>
            </span>
          }
        >
          What you typed in <span className="font-mono text-xs wrap-anywhere">{path}</span> is not saved.
        </Notice>
      ))}
    </div>
  )
}
