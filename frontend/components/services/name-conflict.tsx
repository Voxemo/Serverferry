'use client'

import { api } from '@/lib/api'
import type { Connection, NameConflict, Project } from '@/lib/types'
import { useAction } from '@/hooks/use-action'
import { Button } from '../ui/button'
import { ErrorNote, Notice } from '../ui/error-note'
import { Checkbox } from '../ui/field'
import { HelpLink } from '../ui/help-link'

/** This folder has containers under another project name. Offers that name, and asks for a yes before a second copy. */
export function NameConflictNotice({
  connection,
  project,
  conflict,
  onUse,
  accepted,
  onAccept,
}: {
  connection: Connection
  project: Project
  conflict: NameConflict
  onUse: (project: Project) => void
  /** With `onAccept`: a box to tick, where a deploy is about to start. */
  accepted?: boolean
  onAccept?: (accepted: boolean) => void
}) {
  const action = useAction()

  async function use() {
    const next = await action.run('use', () =>
      api.openProject(connection.id, {
        path: project.working_dir,
        env_path: project.env_path,
        compose_file: project.config_files.join(',') || null,
        project_name: conflict.name,
        no_project_name: false,
      }),
    )
    if (next) onUse(next)
  }

  return (
    <>
      <Notice
        tone="action"
        action={
          <Button size="sm" busy={Boolean(action.busy)} onClick={() => void use()}>
            Use {conflict.name}
          </Button>
        }
      >
        <p>
          {conflict.message} <HelpLink to="project-name">Why?</HelpLink>
        </p>
        {onAccept && conflict.second_copy && (
          <label className="mt-2 flex gap-2.5 text-ink">
            <Checkbox
              className="mt-[3px]"
              checked={Boolean(accepted)}
              onChange={(event) => onAccept(event.target.checked)}
            />
            Start a second copy as {project.name}
          </label>
        )}
      </Notice>
      {action.error && <ErrorNote error={action.error} />}
    </>
  )
}
