'use client'

import { useState } from 'react'
import { crumbsOf, homeOf, nameOf, parentOf, visitsOf } from '@/lib/files'
import { href, navigate, type Route } from '@/lib/route'
import type { Connection, ErrorInfo, Project } from '@/lib/types'
import { Button } from '../ui/button'
import { ErrorNote } from '../ui/error-note'
import { inputClass } from '../ui/field'
import { ChevronIcon } from '../ui/icons'
import { Menu, MenuItem, MenuLine } from '../ui/menu'

/** The server says "not there any more", which fits a list but not a path that someone typed. */
const NOT_THERE: ErrorInfo = {
  code: 'not_found',
  message: 'There is no file or folder with this path.',
  hint: 'Check the spelling, also capital letters.',
}

/** Where this is, as links to every folder above. Can also be typed into. */
export function PathLine({
  connection,
  project,
  route,
  path,
  isFile,
  busy,
  error,
  onGo,
}: {
  connection: Connection
  project?: Project
  route: Route
  path: string
  isFile: boolean
  busy: boolean
  /** Why the typed path could not be opened. */
  error: ErrorInfo | null
  /** A typed path. Answers whether it could be opened. */
  onGo: (typed: string) => Promise<boolean>
}) {
  const [typing, setTyping] = useState(false)
  const [tried, setTried] = useState(false)
  const crumbs = crumbsOf(path)
  const folderLink = (folder: string) => href({ ...route, path: folder, file: null, view: null })

  if (typing) {
    return (
      <form
        className="flex min-h-11 shrink-0 flex-wrap items-center gap-2 border-b px-4 py-1.5"
        onSubmit={async (event) => {
          event.preventDefault()
          const typed = new FormData(event.currentTarget).get('path')
          if (typeof typed !== 'string' || !typed.trim() || busy) return
          setTried(true)
          if (await onGo(typed)) setTyping(false)
        }}
      >
        <input
          name="path"
          defaultValue={path}
          autoFocus
          autoComplete="off"
          autoCapitalize="none"
          autoCorrect="off"
          spellCheck={false}
          aria-label="Path of a folder or file"
          onFocus={(event) => event.target.select()}
          onKeyDown={(event) => event.key === 'Escape' && setTyping(false)}
          className={`${inputClass} h-7! w-0! flex-1 font-mono`}
        />
        <Button size="sm" type="submit" busy={busy}>
          Open
        </Button>
        <Button size="sm" variant="quiet" onClick={() => setTyping(false)}>
          Cancel
        </Button>
        {tried && error && <ErrorNote error={error.code === 'not_found' ? NOT_THERE : error} className="basis-full" />}
      </form>
    )
  }

  return (
    <div className="flex min-h-11 shrink-0 items-center gap-2 border-b px-4 py-1.5">
      <h2 tabIndex={-1} className="sr-only">
        {isFile ? 'File' : 'Folder'} {path}
      </h2>
      <nav aria-label="Path" className="min-w-0 flex-1">
        <ol className="flex flex-wrap items-center font-mono">
          {crumbs.map((crumb, index) => {
            const last = index === crumbs.length - 1
            return (
              <li key={crumb.path} className="flex max-w-full min-w-0 items-center">
                {index > 1 && (
                  <span aria-hidden className="text-muted">
                    /
                  </span>
                )}
                {last ? (
                  <span aria-current="page" className="min-w-0 truncate px-0.5 font-medium">
                    {crumb.name}
                  </span>
                ) : (
                  <a
                    href={folderLink(crumb.path)}
                    aria-label={index ? undefined : 'Top folder'}
                    className="min-w-0 truncate rounded px-0.5 text-link hover:bg-hover hover:underline hover:underline-offset-2"
                  >
                    {crumb.name}
                  </a>
                )}
              </li>
            )
          })}
        </ol>
      </nav>
      <Button size="sm" variant="quiet" title="Type or paste the path of a folder or file" onClick={() => {
          setTried(false)
          setTyping(true)
        }}>
        Type a path
      </Button>
      <Menu
        label="Go to"
        trigger={
          <>
            Go to
            <ChevronIcon />
          </>
        }
      >
        <Places connection={connection} project={project} route={route} />
      </Menu>
    </div>
  )
}

/** Only drawn while the menu is open, so the recent folders are up to date. */
function Places({ connection, project, route }: { connection: Connection; project?: Project; route: Route }) {
  const [{ recent }] = useState(() => visitsOf(connection))
  const toFolder = (path: string) => navigate({ ...route, path, file: null, view: null })
  const toFile = (file: string) => navigate({ ...route, path: parentOf(file), file, view: null })
  const files = project ? [...new Set([...project.config_files, project.env_path])].filter((file) => file.startsWith('/')) : []
  const fixed = [homeOf(connection), '/etc', '/var/log', ...(project ? [project.working_dir] : [])]
  const others = recent.filter((path) => !fixed.includes(path) && path !== route.path).slice(0, 5)

  return (
    <>
      <MenuItem note={homeOf(connection)} onSelect={() => toFolder(homeOf(connection))}>
        Your home folder
      </MenuItem>
      {project && (
        <>
          <MenuItem note={project.working_dir} onSelect={() => toFolder(project.working_dir)}>
            Folder of {project.name}
          </MenuItem>
          {files.map((file) => (
            <MenuItem key={file} note={parentOf(file) === project.working_dir ? undefined : parentOf(file)} onSelect={() => toFile(file)}>
              {nameOf(file)}
            </MenuItem>
          ))}
        </>
      )}
      <MenuLine />
      <MenuItem note="Settings of the system and its services" onSelect={() => toFolder('/etc')}>
        /etc
      </MenuItem>
      <MenuItem note="Log files" onSelect={() => toFolder('/var/log')}>
        /var/log
      </MenuItem>
      {others.length > 0 && (
        <>
          <MenuLine />
          <p className="px-2.5 pt-1 pb-0.5 text-xs text-muted">Recent</p>
          {others.map((path) => (
            <MenuItem key={path} onSelect={() => toFolder(path)}>
              <span className="font-mono text-xs wrap-anywhere">{path}</span>
            </MenuItem>
          ))}
        </>
      )}
      <MenuLine />
      <MenuItem note="What was deleted here and can be put back" onSelect={() => navigate({ ...route, file: null, view: 'trash' })}>
        Trash
      </MenuItem>
    </>
  )
}
