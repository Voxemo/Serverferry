'use client'

import { useState } from 'react'
import { api } from '@/lib/api'
import { announce, showDeployment, upsertConnection } from '@/lib/app'
import { serverName } from '@/lib/format'
import { picksKey, pickTag, tied, unpick } from '@/lib/picks'
import { invalidate, keys, useResource } from '@/lib/resource'
import type { Route } from '@/lib/route'
import { openRegistryLogin } from '@/lib/terminals'
import type { Connection, ErrorInfo, NameConflict, Project, Service } from '@/lib/types'
import { useAction } from '@/hooks/use-action'
import { useEnvPreview, useEnvWrite } from '@/hooks/use-env-write'
import { Button } from '../ui/button'
import { ErrorNote, Notice } from '../ui/error-note'
import { HelpLink } from '../ui/help-link'
import { EnvDiff } from './env-diff'
import { NameConflictNotice } from './name-conflict'
import { TagPicker } from './tag-picker'

/** Pick a tag, see the .env line it changes, then save it or deploy it. */
export function TagEditor({
  connection,
  project,
  route,
  service,
  conflict,
  lock,
  onUseProject,
  pick,
  onClose,
}: {
  connection: Connection
  project: Project
  route: Route
  service: Service
  conflict: NameConflict | null
  lock: string | null
  onUseProject: (project: Project) => void
  pick: string | undefined
  onClose: () => void
}) {
  const cid = connection.id
  const pid = project.id
  const key = picksKey(connection, pid)
  const repo = service.repo ?? ''
  const envVar = service.env_var!
  const listing = Boolean(connection.capabilities?.tag_listing)
  const tags = useResource(listing && repo ? keys.tags(cid, pid, repo) : null, (refresh) =>
    api.tags(cid, pid, repo, refresh),
  )
  const changes = pick ? [{ env_var: envVar, tag: pick }] : []
  const preview = useEnvPreview(cid, pid, changes)
  const write = useEnvWrite(cid, pid)
  const crane = useAction()
  const login = useAction()
  const [saved, setSaved] = useState(false)
  const [secondCopy, setSecondCopy] = useState(false)

  const goToLogin = () => void login.run('login', () => openRegistryLogin(cid, repo, project.working_dir, route))
  const loginButton = (error: ErrorInfo) =>
    error.code === 'registry_login_required' && (
      <Button size="sm" busy={Boolean(login.busy)} onClick={goToLogin}>
        Log in to registry
      </Button>
    )

  async function save() {
    const done = await write.run('save', () => api.saveTags(cid, pid, changes, preview.data!.sha256))
    if (!done) return
    unpick(key, [envVar], tied(service))
    invalidate(keys.services(cid, pid))
    invalidate(keys.status(cid, pid))
    setSaved(true)
    announce('Tag saved. Nothing was restarted.')
  }

  async function deploy() {
    const deployment = await write.run('deploy', () =>
      api.deploy(cid, pid, {
        kind: 'deploy',
        services: tied(service),
        changes,
        recreate: false,
        expected_sha256: preview.data!.sha256,
        second_copy: secondCopy,
      }),
    )
    if (!deployment) return
    showDeployment(cid, deployment)
    unpick(key, [envVar], tied(service))
    onClose()
  }

  async function installCrane() {
    const capabilities = await crane.run('install', () => api.installCrane(cid))
    if (capabilities) upsertConnection({ ...connection, capabilities })
  }

  return (
    <>
      {!listing && (
        <Notice tone="action">
          <p>
            crane is not installed. You can still deploy, type a tag by hand and check that it exists. You cannot browse
            available tags.
          </p>
          <div className="mt-2 flex flex-wrap items-center gap-3">
            <Button size="sm" busy={crane.busy === 'install'} onClick={() => void installCrane()}>
              {crane.busy ? 'Installing crane, up to a minute' : 'Install crane'}
            </Button>
            <HelpLink to="crane">What is crane?</HelpLink>
          </div>
        </Notice>
      )}
      {crane.error && <ErrorNote error={crane.error} />}
      {tags.error && !tags.data && (
        <ErrorNote error={tags.error} onRetry={() => void tags.reload()}>
          {loginButton(tags.error)}
        </ErrorNote>
      )}
      {login.error && <ErrorNote error={login.error} />}
      {saved && !pick && service.running_tag !== service.tag && (
        <Notice>Saved in .env. Nothing was restarted. The running version stays until you deploy.</Notice>
      )}

      <TagPicker
        cid={cid}
        pid={pid}
        repo={repo}
        service={service}
        pick={pick}
        tags={tags}
        listing={listing}
        onLogin={goToLogin}
        onPick={(tag) => {
          setSaved(false)
          pickTag(key, service, tag)
        }}
      />

      {pick && (
        <div className="enter-up grid shrink-0 grid-cols-[minmax(0,1fr)] gap-3">
          {write.moved && (
            <Notice tone="action">
              Someone edited .env on the server while you were here, so nothing was written. The lines below are up to
              date again. Check them, then try again.
            </Notice>
          )}
          {preview.data ? (
            <EnvDiff lines={preview.data.lines} />
          ) : preview.error ? (
            <ErrorNote error={preview.error} onRetry={() => void preview.reload()} />
          ) : (
            <p className="text-muted">Reading .env</p>
          )}
          {write.error && <ErrorNote error={write.error}>{loginButton(write.error)}</ErrorNote>}
          {conflict && (
            <NameConflictNotice
              connection={connection}
              project={project}
              conflict={conflict}
              onUse={onUseProject}
              accepted={secondCopy}
              onAccept={setSecondCopy}
            />
          )}
          {lock && <p className="text-amber first-letter:uppercase">{lock}</p>}
          <div className="flex gap-2">
            <Button busy={write.busy === 'save'} blocked={lock} disabled={!preview.data} onClick={() => void save()}>
              Save tag
            </Button>
            <Button
              variant="primary"
              className="min-w-0 flex-1"
              busy={write.busy === 'deploy'}
              blocked={lock}
              disabled={!preview.data || Boolean(conflict?.second_copy && !secondCopy)}
              onClick={() => void deploy()}
            >
              <span className="truncate">Deploy to {serverName(connection)}</span>
            </Button>
          </div>
          <p className="-mt-1 text-xs text-muted">
            Save tag only edits .env. Deploy also pulls the image and restarts.{' '}
            <HelpLink to="save-vs-deploy">Which one?</HelpLink>
          </p>
        </div>
      )}
    </>
  )
}
