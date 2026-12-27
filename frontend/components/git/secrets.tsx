'use client'

import { list, plural } from '@/lib/format'
import type { GitChange } from '@/lib/types'
import { Notice } from '../ui/error-note'
import { Checkbox } from '../ui/field'

/** Asks on its own before a file that looks like a password or key goes into a commit, or out of the server. */
export function SecretsConfirm({
  what,
  files,
  remote,
  checked,
  onChange,
}: {
  what: 'commit' | 'push'
  files: Pick<GitChange, 'path' | 'secret'>[]
  /** The address, without a login. */
  remote: string | null
  checked: boolean
  onChange: (checked: boolean) => void
}) {
  const one = files.length === 1
  const names = files.slice(0, 5).map((file) => file.path)
  if (files.length > 5) names.push(plural(files.length - 5, 'more file'))
  return (
    <Notice tone="action">
      <p className="font-medium wrap-anywhere text-ink">
        {list(names)} probably {one ? 'holds' : 'hold'} a password or key.
      </p>
      <p className="mt-0.5 wrap-anywhere">
        {what === 'commit' ? 'A push would send' : 'This push sends'} {one ? 'it' : 'them'} to{' '}
        {remote ?? 'the remote repository'}, where others can read {one ? 'it' : 'them'}. Deleting{' '}
        {one ? 'the file' : 'the files'} later does not remove {one ? 'it' : 'them'} from the history.
      </p>
      <label className="mt-2 flex items-start gap-2 font-medium text-ink">
        <Checkbox checked={checked} onChange={(event) => onChange(event.target.checked)} className="mt-[3px]" />
        {what === 'commit' ? 'Commit' : 'Push'} {one ? 'this file' : 'these files'} anyway
      </label>
    </Notice>
  )
}
