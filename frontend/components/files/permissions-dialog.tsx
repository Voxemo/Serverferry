'use client'

import { useState } from 'react'
import { api } from '@/lib/api'
import { announce } from '@/lib/app'
import { hasRight, MAY, parentOf, specialRights, WHO, withRight } from '@/lib/files'
import { serverName } from '@/lib/format'
import { invalidateExactly, keys, useResource } from '@/lib/resource'
import type { Connection, FileEntry } from '@/lib/types'
import { useAction } from '@/hooks/use-action'
import { Button } from '../ui/button'
import { Dialog } from '../ui/dialog'
import { ErrorNote } from '../ui/error-note'
import { Checkbox, Field, Select } from '../ui/field'
import { ServerMark } from './parts'

/** Who may do what with one file or folder, and whose it is. */
export function PermissionsDialog({
  connection,
  entry,
  onDone,
  onClose,
}: {
  connection: Connection
  entry: FileEntry
  onDone: () => void
  onClose: () => void
}) {
  const cid = connection.id
  const owners = useResource(keys.fileOwners(cid), () => api.fileOwners(cid))
  const [mode, setMode] = useState(entry.mode)
  const [owner, setOwner] = useState(entry.owner)
  const [group, setGroup] = useState(entry.group)
  const request = useAction()
  const folder = entry.kind === 'folder'
  const valid = /^[0-7]{3,4}$/.test(mode)
  const full = mode.padStart(4, '0')
  const special = valid && specialRights(full, folder)
  const same = full === entry.mode && owner === entry.owner && group === entry.group

  async function save() {
    if (!valid) return
    const saved = await request.run('save', () =>
      api.setFilePermissions(cid, { path: entry.path, mode: full, owner, group }),
    )
    if (!saved) return
    invalidateExactly(keys.folder(cid, parentOf(entry.path)))
    announce(`Permissions of ${entry.name} saved.`)
    onDone()
    onClose()
  }

  return (
    <Dialog
      mark={<ServerMark connection={connection} />}
      title={`Permissions of ${entry.name} on ${serverName(connection)}`}
      onClose={onClose}
      footer={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button
            variant="primary"
            busy={Boolean(request.busy)}
            blocked={!valid ? 'The number needs 3 or 4 digits from 0 to 7' : same && 'Nothing was changed yet'}
            onClick={() => void save()}
          >
            Save permissions
          </Button>
        </>
      }
    >
      <div className="grid grid-cols-[minmax(0,1fr)] gap-4">
        <table className="w-full">
          <thead>
            <tr className="border-b border-ink text-left">
              <td />
              {MAY.map((right) => (
                <th key={right.bit} scope="col" className="w-16 py-1.5 text-center font-medium">
                  {right.label}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {WHO.map((who, index) => (
              <tr key={who} className="border-b">
                <th scope="row" className="py-1.5 pr-3 text-left font-normal">
                  <span className="font-medium">{who}</span>{' '}
                  <span className="text-muted">{[owner, group, 'everyone else'][index]}</span>
                </th>
                {MAY.map((right) => (
                  <td key={right.bit} className="text-center">
                    <label className="flex h-8 items-center justify-center">
                      <Checkbox
                        aria-label={`${who}: ${right.label}`}
                        disabled={!valid}
                        checked={valid && hasRight(full, index, right.bit)}
                        onChange={(event) => setMode(withRight(full, index, right.bit, event.target.checked))}
                      />
                    </label>
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
        <p className="text-ink-2">
          {folder
            ? 'For a folder, Read shows the names in it, Write adds and deletes files in it, and Run lets someone open it. This changes only the folder itself, not what is inside.'
            : 'Run is only needed for programs and scripts.'}
          {' root can always read and change everything.'}
        </p>
        <div className="grid grid-cols-[minmax(0,1fr)_minmax(0,1fr)_88px] items-start gap-3 max-sm:grid-cols-2">
          <Owner label="Owner" value={owner} all={owners.data?.users} onChange={setOwner} />
          <Owner label="Group" value={group} all={owners.data?.groups} onChange={setGroup} />
          <Field
            label="As number"
            mono
            inputMode="numeric"
            maxLength={4}
            value={mode}
            onChange={(event) => setMode(event.target.value.replace(/[^0-7]/g, ''))}
            aria-invalid={!valid || undefined}
          />
        </div>
        {special && <p className="text-ink-2">{special}</p>}
        {valid && hasRight(full, 2, 2) && !(folder && Number(full[0]) & 1) && (
          <p className="text-amber">Everyone with a login on this server can change it.</p>
        )}
        {owners.error && <ErrorNote error={owners.error} onRetry={() => void owners.reload()} />}
        {request.error && <ErrorNote error={request.error} />}
      </div>
    </Dialog>
  )
}

function Owner({
  label,
  value,
  all = [],
  onChange,
}: {
  label: string
  value: string
  all?: string[]
  onChange: (value: string) => void
}) {
  return (
    <label className="block min-w-0">
      <span className="mb-1 block font-medium">{label}</span>
      <Select tall className="w-full" value={value} onChange={(event) => onChange(event.target.value)}>
        {(all.includes(value) ? all : [value, ...all]).map((name) => (
          <option key={name} value={name}>
            {name}
          </option>
        ))}
      </Select>
    </label>
  )
}
