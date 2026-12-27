'use client'

import { api } from '@/lib/api'
import { plural } from '@/lib/format'
import { keys, useResource } from '@/lib/resource'
import type { Connection, Unit } from '@/lib/types'
import { unitName } from '@/lib/units'
import { Button } from '../ui/button'
import { CopyButton } from '../ui/copy-button'
import { Dialog } from '../ui/dialog'
import { ErrorNote, Notice } from '../ui/error-note'
import { Working } from '../ui/status'

/** `systemctl cat`, to read only. The backend replaces what looks secret before it sends the text. */
export function UnitFileDialog({
  connection,
  unit,
  onClose,
}: {
  connection: Connection
  unit: Unit
  onClose: () => void
}) {
  const cid = connection.id
  const file = useResource(keys.unitFile(cid, unit.name), () => api.unitFile(cid, unit.name))
  const { data, error } = file

  return (
    <Dialog
      wide
      title={`Service file of ${unitName(unit)}`}
      onClose={onClose}
      footer={
        <>
          {data && <CopyButton text={() => data.text} />}
          <Button onClick={onClose}>Close</Button>
        </>
      }
    >
      <div className="grid grid-cols-[minmax(0,1fr)] gap-3">
        {unit.needs_daemon_reload && (
          <Notice tone="action">
            This file was changed, but systemd still uses the old one until someone runs{' '}
            <code className="font-mono text-xs">systemctl daemon-reload</code>.
          </Notice>
        )}
        {error && <ErrorNote error={error} onRetry={() => void file.reload()} />}
        {!data && !error && (
          <p className="flex items-center gap-2 text-muted">
            <Working /> Reading the file
          </p>
        )}
        {data && (
          <>
            <pre
              tabIndex={0}
              aria-label={`Service file of ${unitName(unit)}`}
              className="overflow-x-auto rounded border bg-sunken px-3 py-2 font-mono text-xs leading-5"
            >
              {data.text}
            </pre>
            <p className="text-xs text-muted">
              {data.hidden > 0
                ? `${plural(data.hidden, 'value')} that can be secret ${data.hidden === 1 ? 'is' : 'are'} shown as dots.`
                : 'Values that look secret would be shown as dots.'}{' '}
              A password written in an unusual way could still be visible, so look before you share this.
            </p>
          </>
        )}
      </div>
    </Dialog>
  )
}
