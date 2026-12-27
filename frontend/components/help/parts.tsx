import type { ReactNode } from 'react'
import { cx } from '@/lib/cx'
import { api } from '@/lib/api'
import { keys, useResource } from '@/lib/resource'

/** Something that is written on the screen exactly like this. */
export const B = ({ children }: { children: ReactNode }) => (
  <strong className="font-semibold text-ink">{children}</strong>
)

export const C = ({ children }: { children: ReactNode }) => (
  <code className="rounded-sm bg-sunken px-1 py-px font-mono text-[0.9em] break-words">{children}</code>
)

export const A = ({ to, children }: { to: string; children: ReactNode }) => (
  <a href={`#${to}`} className="text-link underline underline-offset-2">
    {children}
  </a>
)

export const Key = ({ children }: { children: ReactNode }) => (
  <kbd className="rounded-sm border border-line-strong px-1.5 py-px font-mono text-xs whitespace-nowrap">
    {children}
  </kbd>
)

export const Steps = ({ children }: { children: ReactNode }) => <ol className="steps">{children}</ol>
export const Bullets = ({ children }: { children: ReactNode }) => <ul className="bullets">{children}</ul>

export const Shell = ({ children }: { children: string }) => (
  <pre tabIndex={0} className="mt-2.5 max-w-[700px] overflow-x-auto rounded border bg-sunken px-3 py-2 font-mono text-xs leading-5">
    {children}
  </pre>
)

/** Rows can be found one by one by the search. */
export function Table({ heads, rows, widths }: { heads: string[]; rows: ReactNode[][]; widths?: string[] }) {
  return (
    <table className="help-table">
      {widths && (
        <colgroup className="max-sm:hidden">
          {widths.map((width, index) => (
            <col key={index} style={{ width }} />
          ))}
        </colgroup>
      )}
      <thead>
        <tr>
          {heads.map((head) => (
            <th key={head} scope="col">
              {head}
            </th>
          ))}
        </tr>
      </thead>
      <tbody>
        {rows.map((cells, row) => (
          <tr key={row} data-find>
            {cells.map((cell, index) =>
              index === 0 ? (
                <th key={index} scope="row">
                  {cell}
                </th>
              ) : (
                <td key={index} data-head={cells.length > 2 ? heads[index] : undefined}>
                  {cell}
                </td>
              ),
            )}
          </tr>
        ))}
      </tbody>
    </table>
  )
}

/** A piece of the real interface with example data. It cannot be clicked or focused. */
export function Figure({ caption, children, className }: { caption: string; children: ReactNode; className?: string }) {
  return (
    <figure className="mt-5 mb-1">
      <div
        inert
        className={cx('@container overflow-hidden rounded border bg-surface text-[13px] leading-5 select-none', className)}
      >
        {children}
      </div>
      <figcaption className="mt-1.5 text-xs text-muted">{caption}</figcaption>
    </figure>
  )
}

/** The limits in force here. An administrator can change them, so the usual ones are only the fallback. */
export function Minutes({ of }: { of: 'idle' | 'grace' }) {
  const settings = useResource(keys.settings, api.settings)
  const { data } = settings
  return <>{of === 'idle' ? (data?.idle_timeout_minutes ?? 30) : (data?.session_grace_minutes ?? 10)} minutes</>
}
