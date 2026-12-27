import { cx } from '@/lib/cx'
import { list } from '@/lib/format'
import type { DiffLine, Service, TagChange } from '@/lib/types'

/** The exact lines of .env that change, with the changed characters marked. */
export function EnvDiff({ lines, className }: { lines: DiffLine[]; className?: string }) {
  return (
    <div className={cx('overflow-x-auto rounded border font-mono text-xs leading-5', className)}>
      {lines.map((line, index) => {
        const [start, end] = difference(line.before, line.after)
        return (
          <div key={line.line} className={cx('min-w-fit', index > 0 && 'border-t')}>
            <DiffRow kind="removed" number={line.line} text={line.before} from={start} to={line.before.length - end} />
            <DiffRow kind="added" number={line.line} text={line.after} from={start} to={line.after.length - end} />
          </div>
        )
      })}
    </div>
  )
}

/** Says when a line of .env sets the tag of more than one service. */
export function SharedLines({ changes, services }: { changes: TagChange[]; services: Service[] }) {
  const shared = changes
    .map(({ env_var }) => ({ env_var, users: services.filter((service) => service.env_var === env_var) }))
    .filter(({ users }) => users.length > 1)
  if (!shared.length) return null
  return (
    <ul className="mt-1.5 grid gap-0.5 text-ink-2">
      {shared.map(({ env_var, users }) => (
        <li key={env_var}>
          <span className="font-mono text-xs font-medium wrap-anywhere">{env_var}</span> is one tag for {users.length}{' '}
          services: {list(users.map((service) => service.display_name))}.
        </li>
      ))}
    </ul>
  )
}

function DiffRow({
  kind,
  number,
  text,
  from,
  to,
}: {
  kind: 'removed' | 'added'
  number: number
  text: string
  from: number
  to: number
}) {
  const removed = kind === 'removed'
  return (
    <div className={cx('flex whitespace-pre', removed ? 'bg-red-wash' : 'bg-green-wash')}>
      <span aria-hidden className="w-9 shrink-0 pr-2 text-right text-muted select-none">
        {removed ? number : ''}
      </span>
      <span className={cx('w-4 shrink-0 select-none', removed ? 'text-red' : 'text-green')}>
        <span aria-hidden>{removed ? '−' : '+'}</span>
        <span className="sr-only">{removed ? 'before' : 'after'} </span>
      </span>
      <span className="pr-3">
        {text.slice(0, from)}
        <span className={cx('font-semibold', removed ? 'text-red' : 'text-green')}>{text.slice(from, to)}</span>
        {text.slice(to)}
      </span>
    </div>
  )
}

/** Lengths of the unchanged start and end. The value is marked as a whole: "v2.1.0", not just "1". */
function difference(a: string, b: string): [number, number] {
  const limit = Math.min(a.length, b.length)
  let start = 0
  while (start < limit && a[start] === b[start]) start++
  start = Math.min(start, Math.max(a.lastIndexOf('=', start), a.lastIndexOf(':', start)) + 1)
  let end = 0
  const last = (text: string) => text[text.length - 1 - end] ?? ''
  while (end < limit - start && last(a) === last(b)) end++
  // Do not cut into the value: the unchanged end begins at a quote, a space or a comment.
  while (end > 0 && /[\w.-]/.test(a[a.length - end] ?? '')) end--
  return [start, end]
}
