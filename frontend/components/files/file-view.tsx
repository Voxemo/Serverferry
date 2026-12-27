'use client'

import type { Text } from '@codemirror/state'
import { useEffect, useRef, useState } from 'react'
import { api } from '@/lib/api'
import { announce } from '@/lib/app'
import { dropDraft, findDraft, keepDraft, NOTHING, serverOf, type Base } from '@/lib/file-drafts'
import { fileSize, holdsPasswords, nameOf, parentOf } from '@/lib/files'
import { fullTime, when } from '@/lib/format'
import { invalidate, invalidateExactly, keys } from '@/lib/resource'
import { navigate, parseRoute, type Route } from '@/lib/route'
import { remembered } from '@/lib/store'
import { tip } from '@/lib/tip'
import type { Connection, FileContent, SavedFile } from '@/lib/types'
import { useAction } from '@/hooks/use-action'
import { useLock } from '@/hooks/use-lock'
import { Toolbar } from '../shell/toolbar'
import { Button } from '../ui/button'
import { CopyButton } from '../ui/copy-button'
import { Dialog } from '../ui/dialog'
import { ErrorNote, Notice } from '../ui/error-note'
import { Checkbox } from '../ui/field'
import { Segmented } from '../ui/segmented'
import { Status, Working } from '../ui/status'
import { CodeView, type CodeHandle } from './code-view'
import { DownloadButton } from './parts'
import { SaveDialog, TOOL } from './save-dialog'
import { useLeaveGuard } from './use-leave-guard'
import { VersionsDialog } from './versions-dialog'

const PARTS = [
  { id: 'start', label: 'Beginning' },
  { id: 'end', label: 'End' },
] as const

const baseOf = (content: FileContent): Base => ({
  content,
  text: content.text ?? '',
  sha256: content.sha256,
  eol: content.eol,
})

/** One file: read, search, edit, save, and go back to what it was. */
export function FileView({ connection, route, path }: { connection: Connection; route: Route; path: string }) {
  const cid = connection.id
  const server = serverOf(connection)
  const name = nameOf(path)
  const editor = useRef<CodeHandle>(null)
  // Typed before the connection ended.
  const [kept] = useState(() => findDraft(server, path))
  const [base, setBase] = useState<Base | null>(() => kept?.base ?? (route.view === 'new' ? NOTHING : null))
  const [dirty, setDirty] = useState(Boolean(kept))
  const [returned, setReturned] = useState(Boolean(kept))
  /** Text that was typed and that something else took the place of. */
  const [aside, setAside] = useState<Text | null>(null)
  const [overtaken, setOvertaken] = useState(false)
  const [done, setDone] = useState<SavedFile | null>(null)
  const [saving, setSaving] = useState<string | null>(null)
  const [versions, setVersions] = useState(false)
  const [wrap, setWrap] = useState(
    () => (remembered.get('files.wrap') ?? String(matchMedia('(max-width: 639px)').matches)) === 'true',
  )
  const reading = useAction()
  const request = useAction()
  const lock = useLock(connection)
  const guard = useLeaveGuard(dirty, route.server, path)

  const content = base?.content ?? null
  const isNew = base !== null && content === null
  const editable = isNew || Boolean(content?.editable)
  const readOnly = editable ? null : (content?.reason ?? 'This file can only be read here.')
  // Its compose file or .env must not change under a deployment.
  const locked = (content?.project && lock) || null
  const blocked = locked ?? (!dirty && !isNew && 'Nothing was changed yet')

  /** Compares what is in the editor with what is saved. Only a difference is kept, and only in memory. */
  function track(doc: Text | null, against: Base) {
    // The length is known at once. Only when it is the same, the text itself has to be compared.
    const changed = doc !== null && (doc.length !== against.text.length || doc.toString() !== against.text)
    setDirty(changed)
    if (changed) keepDraft({ server, path, doc, base: against })
    else dropDraft(server, path)
  }

  /** Puts another text into the editor. What was typed is kept aside, so this never loses anything. */
  function replace(text: string | Text, against: Base) {
    const before = dirty ? (editor.current?.doc() ?? null) : null
    setBase(against)
    editor.current?.replace(text)
    track(editor.current?.doc() ?? null, against)
    if (before) setAside(before)
    setReturned(false)
    setDone(null)
  }

  async function read(part?: 'start' | 'end') {
    const found = await reading.run('read', () => api.file(cid, path, { part }))
    if (!found) return false
    const next = baseOf(found)
    replace(next.text, next)
    setOvertaken(false)
    return true
  }

  const first = useRef(read)
  const loaded = useRef(base !== null)
  useEffect(() => {
    if (!loaded.current) void first.current()
  }, [])

  function openSave() {
    const doc = editor.current?.doc()
    if (!doc || !editable || blocked) return
    request.clear()
    setSaving(doc.toString())
  }

  async function save(ignoreCheck: boolean) {
    if (saving === null || !base) return
    const { sha256, eol } = base
    const saved = await request.run('save', () =>
      api.saveFile(cid, { path, text: saving, eol, expected_sha256: sha256, ignore_check: ignoreCheck }),
    )
    if (!saved) return announce(`${name} was not saved.`)
    const next = baseOf(saved.content)
    setBase(next)
    // Someone can go on typing after closing the question. That part is not saved then.
    track(editor.current?.doc() ?? null, next)
    setSaving(null)
    setOvertaken(false)
    setReturned(false)
    setAside(null)
    setDone(saved)
    announce(`${name} is saved. ${saved.next_step ?? ''}`)
    invalidate(keys.fileVersions(cid, path))
    invalidateExactly(keys.folder(cid, parentOf(path)))
    const here = parseRoute(location.hash)
    if (here.file === path && here.view === 'new') navigate({ ...here, view: null }, { replace: true })
  }

  async function compare() {
    const found = await request.run('compare', () => api.file(cid, path))
    if (!found) return
    const next = baseOf(found)
    setBase(next)
    track(editor.current?.doc() ?? null, next)
    setOvertaken(true)
    if (!found.editable) setSaving(null) // The page says why, and the text stays in the editor.
  }

  async function load() {
    if (await read()) setSaving(null)
  }

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (!(event.ctrlKey || event.metaKey) || event.altKey || event.shiftKey) return
      const key = event.key.toLowerCase()
      const asking = document.querySelector('dialog[open]')
      if (key === 's' && editable) {
        event.preventDefault()
        if (!asking) openSave()
      } else if (key === 'f' && base && !asking) {
        event.preventDefault()
        editor.current?.find()
      }
    }
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  })

  // Also when it became something else on the server: what was typed must stay on screen.
  const showText = isNew || (content !== null && content.text !== null) || dirty
  const entry = content?.entry

  return (
    <div className="flex min-h-0 flex-1 flex-col overflow-y-auto">
      <Toolbar>
        {base && showText && (
          <>
            <label className="flex items-center gap-2 px-1">
              <Checkbox
                checked={wrap}
                onChange={(event) => {
                  setWrap(event.target.checked)
                  remembered.set('files.wrap', String(event.target.checked))
                }}
              />
              Wrap
            </label>
            <div className="flex flex-wrap items-center gap-0.5">
              <Button
                size="sm"
                variant="quiet"
                title="Search in this file (Ctrl+F)"
                onClick={() => editor.current?.find()}
              >
                Search
              </Button>
              <CopyButton text={() => editor.current?.doc()?.toString() ?? base.text} />
            </div>
          </>
        )}
        {content && (
          <div className="flex flex-wrap items-center gap-0.5">
            <Button size="sm" variant="quiet" onClick={() => setVersions(true)}>
              Older versions
            </Button>
            <DownloadButton cid={cid} path={path} />
            <Button
              size="sm"
              variant="quiet"
              busy={reading.busy !== null}
              title={dirty ? 'Loads the file from the server. Your text is kept aside.' : undefined}
              onClick={() => void read(content.part === 'end' ? 'end' : 'start')}
            >
              Read again
            </Button>
          </div>
        )}
        {base && editable && (
          <Button
            size="sm"
            variant="primary"
            title="Shows the changes first (Ctrl+S)"
            blocked={blocked}
            onClick={openSave}
          >
            Save
          </Button>
        )}
      </Toolbar>

      <div className="flex min-h-9 shrink-0 flex-wrap items-center gap-x-4 gap-y-1 px-4 py-1.5 text-muted">
        {entry && (
          <>
            {entry.size !== null && <span className="tabular-nums">{fileSize(entry.size)}</span>}
            <span {...tip(fullTime(entry.modified_at))}>Changed {when(entry.modified_at)}</span>
            <span className="min-w-0 truncate">
              {entry.owner}:{entry.group}
            </span>
            <span className="font-mono text-xs" {...tip(`As a number: ${entry.mode}`)}>
              {entry.permissions}
            </span>
            {entry.path !== path && (
              <span className="min-w-0 wrap-anywhere">
                The real file is <span className="font-mono text-xs">{entry.path}</span>
              </span>
            )}
          </>
        )}
        {isNew && <span>New file, not on the server yet</span>}
        {base && showText && holdsPasswords(entry?.path ?? path) && (
          <span>Passwords can be visible here. Mind who looks at your screen.</span>
        )}
        <span aria-live="polite" className="order-first empty:hidden">
          {dirty && (
            <Status tone="action">
              <span className="font-medium">Not saved</span>
            </Status>
          )}
        </span>
      </div>

      <div className="grid shrink-0 grid-cols-[minmax(0,1fr)] gap-2 px-4 not-empty:pb-2">
        {reading.error && <ErrorNote error={reading.error} onRetry={() => void read()} />}
        {request.error && saving === null && <ErrorNote error={request.error} />}
        {done && (
          <Notice
            action={
              <Button size="sm" variant="quiet" onClick={() => setDone(null)}>
                Close
              </Button>
            }
          >
            <span className="font-medium text-ink">Saved.</span>
            {done.check.tool &&
              (done.check.ok
                ? ` ${TOOL[done.check.tool]} found no mistakes.`
                : ` It was saved although ${TOOL[done.check.tool].replace(/^The/, 'the')} found a mistake.`)}
            {done.backup && ' The text before is under Older versions.'}
            {done.next_step && ` ${done.next_step}`}
          </Notice>
        )}
        {returned && dirty && (
          <Notice
            tone="action"
            action={
              <Button size="sm" busy={reading.busy !== null} onClick={() => void read()}>
                Load the one from the server
              </Button>
            }
          >
            This is what you typed before. It is not saved yet.
          </Notice>
        )}
        {aside && (
          <Notice
            tone="action"
            action={
              <span className="flex flex-wrap gap-1">
                <Button
                  size="sm"
                  onClick={() => {
                    if (!base) return
                    editor.current?.replace(aside)
                    track(editor.current?.doc() ?? null, base)
                    setAside(null)
                  }}
                >
                  Bring my text back
                </Button>
                <Button size="sm" variant="quiet" onClick={() => setAside(null)}>
                  Throw it away
                </Button>
              </span>
            }
          >
            What you typed was not saved. It is kept aside until you save or leave this file.
          </Notice>
        )}
        {content && readOnly && content.text !== null && (
          <Notice
            action={
              content.part !== 'all' && (
                <Segmented
                  label="Which part of the file"
                  name="file-part"
                  value={content.part}
                  options={PARTS}
                  onChange={(part) => void read(part)}
                />
              )
            }
          >
            {readOnly}
          </Notice>
        )}
      </div>

      {!base && !reading.error && (
        <p className="flex items-center gap-2 p-4 text-muted">
          <Working /> Reading the file
        </p>
      )}
      {content && !showText && (
        <div className="max-w-lg px-4 py-6">
          <p className="mb-2 text-ink-2">{content.reason ?? 'This file is not text, so it cannot be shown here.'}</p>
          <DownloadButton cid={cid} path={path} framed />
        </div>
      )}
      {base && showText && (
        <CodeView
          ref={editor}
          path={entry?.path ?? path}
          label={`Text of ${name}`}
          initial={findDraft(server, path)?.doc ?? base.text}
          numbers={content?.part !== 'end'}
          readOnly={!editable}
          wrap={wrap}
          onChange={(doc) => track(doc, base)}
        />
      )}

      {saving !== null && base && (
        <SaveDialog
          connection={connection}
          path={path}
          base={base}
          text={saving}
          overtaken={overtaken}
          lock={locked}
          busy={reading.busy ? 'load' : request.busy}
          error={request.error}
          onSave={(ignore) => void save(ignore)}
          onCompare={() => void compare()}
          onLoad={() => void load()}
          onCreate={() => {
            request.clear()
            setBase(NOTHING)
            setOvertaken(false)
            track(editor.current?.doc() ?? null, NOTHING)
          }}
          onClose={() => setSaving(null)}
        />
      )}
      {versions && base && (
        <VersionsDialog
          connection={connection}
          path={path}
          now={content?.part === 'all' && content.text !== null ? base.text : null}
          unsaved={dirty}
          readOnly={readOnly}
          onUse={(old, version) => {
            replace(old, base)
            setVersions(false)
            announce(`The version from before ${when(version.saved_at)} is in the editor. It is not saved yet.`)
          }}
          onClose={() => setVersions(false)}
        />
      )}
      {guard.held && (
        <Dialog
          title={`${name} is not saved`}
          onClose={guard.stay}
          footer={
            <>
              <Button
                onClick={() => {
                  dropDraft(server, path)
                  guard.leave()
                }}
              >
                Leave without saving
              </Button>
              <Button onClick={guard.stay}>Stay here</Button>
              {editable && (
                <Button
                  variant="primary"
                  autoFocus
                  blocked={blocked}
                  onClick={() => {
                    guard.stay()
                    openSave()
                  }}
                >
                  Save
                </Button>
              )}
            </>
          }
        >
          <p className="text-ink-2">If you leave now, what you changed in this file is lost.</p>
        </Dialog>
      )}
    </div>
  )
}
