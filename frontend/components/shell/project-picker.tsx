'use client'

import { useEffect, useRef, useState } from 'react'
import { cx } from '@/lib/cx'
import type { Connection, Project } from '@/lib/types'
import { ChevronIcon } from '../ui/icons'
import { OpenFolderForm, ProjectRows } from './project-chooser'

export function ProjectPicker({
  connection,
  project,
  projects,
  onChoose,
}: {
  connection: Connection
  project?: Project
  projects: Project[]
  onChoose: (project: Project) => void
}) {
  const [open, setOpen] = useState(false)
  const root = useRef<HTMLDivElement>(null)
  const trigger = useRef<HTMLButtonElement>(null)

  useEffect(() => {
    if (!open) return
    const outside = (event: PointerEvent) => !root.current?.contains(event.target as Node) && setOpen(false)
    document.addEventListener('pointerdown', outside)
    return () => document.removeEventListener('pointerdown', outside)
  }, [open])

  if (!project && !projects.length) return null
  const choose = (next: Project) => {
    setOpen(false)
    trigger.current?.focus()
    onChoose(next)
  }

  return (
    <div
      ref={root}
      className="relative min-w-0"
      onKeyDown={(event) => {
        if (event.key !== 'Escape' || !open) return
        event.stopPropagation()
        setOpen(false)
        trigger.current?.focus()
      }}
      onBlur={(event) => event.relatedTarget && !event.currentTarget.contains(event.relatedTarget) && setOpen(false)}
    >
      <button
        ref={trigger}
        type="button"
        aria-expanded={open}
        onClick={() => setOpen(!open)}
        className={cx(
          '-mx-1.5 flex h-8 max-w-[calc(100%+12px)] items-center gap-2 rounded px-1.5 hover:bg-hover',
          open && 'bg-hover',
        )}
      >
        <span className="sr-only">Project: </span>
        {project ? (
          <>
            <span className="truncate font-medium">{project.name}</span>
            <span className="truncate font-mono text-xs text-muted max-lg:hidden">{project.working_dir}</span>
          </>
        ) : (
          <span className="text-muted">Choose a project</span>
        )}
        <ChevronIcon className="shrink-0 text-muted" />
      </button>
      {open && (
        <div className="enter-up absolute top-full left-0 z-30 mt-1 w-[360px] max-w-[calc(100vw-32px)] rounded bg-raised shadow-float max-sm:fixed max-sm:top-12 max-sm:right-4 max-sm:left-4 max-sm:w-auto">
          <div className="max-h-[50vh] overflow-y-auto p-1">
            <ProjectRows projects={projects} current={project} onChoose={choose} />
          </div>
          <div className="border-t p-3">
            <OpenFolderForm connection={connection} onOpen={choose} />
          </div>
        </div>
      )}
    </div>
  )
}
