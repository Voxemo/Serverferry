'use client'

import { useEffect, useRef, useState } from 'react'
import { api, ApiError } from '@/lib/api'
import { announce } from '@/lib/app'
import { serverOf } from '@/lib/file-drafts'
import { cleanPath, homeOf, nameAll, parentOf, visitsOf, type Sort } from '@/lib/files'
import { invalidate, invalidateExactly, keys, useResource } from '@/lib/resource'
import { navigate, type Route } from '@/lib/route'
import type { Connection, FileResult, Project } from '@/lib/types'
import { useAction } from '@/hooks/use-action'
import { Button } from '../ui/button'
import { ErrorNote, Notice } from '../ui/error-note'
import { Working } from '../ui/status'
import { FileView } from './file-view'
import { FolderView } from './folder-view'
import { KeptLinks } from './kept-text'
import type { Outcome } from './outcome'
import { ResultsDialog } from './parts'
import { PathLine } from './path-line'
import { restore, TrashView } from './trash-view'
import { UploadBar } from './upload-bar'

/** The files of the server. The address says which folder is open, or which file. */
export function FilesTab({ connection, project, route }: { connection: Connection; project?: Project; route: Route }) {
  const cid = connection.id
  const projects = useResource(keys.projects(cid), () => api.projects(cid))
  const settled = Boolean(projects.data || projects.error)
  const [sort, setSort] = useState<Sort>({ by: 'name', down: false })
  const [changes, setChanges] = useState(0)
  const [note, setNote] = useState<{ text: string; undo: { id: string; path: string }[] } | null>(null)
  const [failed, setFailed] = useState<{ title: string; results: FileResult[] } | null>(null)
  const going = useAction()
  const undoing = useAction()
  const box = useRef<HTMLDivElement>(null)

  const { file } = route
  const trash = !file && route.view === 'trash'
  const folder = route.path ?? (file ? parentOf(file) : null)

  // Without a folder in the address: the last one, or the one of the project that was chosen since.
  useEffect(() => {
    if (folder || trash || !settled) return
    const { last, project: before } = visitsOf(connection)
    const start = last && (!project || project.id === before) ? last : (project?.working_dir ?? '/')
    navigate({ ...route, path: start }, { replace: true })
  }, [folder, trash, settled, connection, project, route])

  // The link that was pressed is gone, so reading would start at the top of the page again.
  const place = `${folder}\n${file}\n${trash}`
  const shown = useRef(place)
  useEffect(() => {
    if (shown.current === place) return
    shown.current = place
    if (document.activeElement === document.body) box.current?.querySelector('h2')?.focus({ preventScroll: true })
  }, [place])

  function report({ results, title, done, undo }: Outcome) {
    const worked = results.filter((result) => result.ok)
    const touched = results.flatMap((result) => [result.path, result.entry?.path ?? result.path]).map(parentOf)
    new Set(touched).forEach((path) => invalidateExactly(keys.folder(cid, path)))
    invalidate(keys.trash(cid))
    setChanges((count) => count + 1)

    const back = undo ? worked.flatMap(({ trash_id: id, path }) => (id ? [{ id, path }] : [])) : []
    if (worked.length === results.length) {
      announce(done)
      setNote({ text: done, undo: back })
    } else {
      const some = `${nameAll(back.map((item) => item.path))} ${back.length === 1 ? 'is' : 'are'} in the trash.`
      setNote(back.length ? { text: some, undo: back } : null)
      setFailed({ title, results })
    }
  }

  async function undo() {
    if (!note) return
    const outcome = await undoing.run('undo', () => restore(cid, note.undo))
    if (outcome) report(outcome)
  }

  /** The server says whether a typed path is a folder. If not, it can still be a file. */
  async function go(typed: string) {
    const target = cleanPath(typed, folder ?? '/', homeOf(connection))
    const found = await going.run('go', async () => {
      try {
        return { path: (await api.folder(cid, target)).path, file: null }
      } catch (error) {
        if (error instanceof ApiError && error.info.code === 'not_connected') throw error
        const isFile = await api.file(cid, target).then(
          () => true,
          () => false,
        )
        if (!isFile) throw error
        return { path: parentOf(target), file: target }
      }
    })
    if (found) navigate({ ...route, ...found, view: null })
    return Boolean(found)
  }

  return (
    <div
      ref={box}
      className="flex min-h-0 flex-1 flex-col"
      // A file that misses the list would otherwise be opened by the browser in place of this app.
      onDragOver={(event) => event.dataTransfer.types.includes('Files') && event.preventDefault()}
      onDrop={(event) => event.dataTransfer.types.includes('Files') && event.preventDefault()}
    >
      {!trash && folder && (
        <PathLine
          key={`path ${file ?? folder}`} // not the key of the view below, which is next to it
          connection={connection}
          project={project}
          route={route}
          path={file ?? folder}
          isFile={Boolean(file)}
          busy={going.busy !== null}
          error={going.error}
          onGo={go}
        />
      )}
      <div className="grid shrink-0 grid-cols-[minmax(0,1fr)] gap-2 px-4 not-empty:py-2">
        {undoing.error && <ErrorNote error={undoing.error} />}
        {note && !file && (
          <Notice
            action={
              <span className="flex gap-1">
                {note.undo.length > 0 && (
                  <Button size="sm" busy={undoing.busy !== null} onClick={() => void undo()}>
                    Undo
                  </Button>
                )}
                <Button size="sm" variant="quiet" onClick={() => setNote(null)}>
                  Close
                </Button>
              </span>
            }
          >
            <span className="wrap-anywhere">{note.text}</span>
          </Notice>
        )}
      </div>
      <KeptLinks server={serverOf(connection)} route={route} />

      {trash ? (
        <TrashView connection={connection} route={route} onOutcome={report} />
      ) : file ? (
        <FileView key={file} connection={connection} route={route} path={file} />
      ) : folder ? (
        <FolderView
          key={folder}
          connection={connection}
          project={project}
          route={route}
          path={folder}
          sort={sort}
          changes={changes}
          onSort={setSort}
          onOutcome={report}
        />
      ) : (
        <p className="flex items-center gap-2 p-4 text-muted">
          <Working /> Opening the files
        </p>
      )}

      <UploadBar cid={cid} />

      {failed && <ResultsDialog connection={connection} {...failed} onClose={() => setFailed(null)} />}
    </div>
  )
}
