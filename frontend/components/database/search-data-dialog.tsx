'use client'

import { useState, type FormEvent } from 'react'
import { api } from '@/lib/api'
import type { DbSearchDataResponse } from '@/lib/types'
import { useAction } from '@/hooks/use-action'
import { Button } from '../ui/button'
import { Dialog } from '../ui/dialog'
import { ErrorNote, Notice } from '../ui/error-note'
import { Checkbox, inputClass, Select } from '../ui/field'

export function SearchDataDialog({
  connectionId,
  dbId,
  schemas,
  defaultSchema,
  onJumpHit,
  onClose,
}: {
  connectionId: string
  dbId: string
  schemas: string[]
  defaultSchema: string
  onJumpHit: (schema: string, table: string, column: string, pk: Record<string, unknown>) => void
  onClose: () => void
}) {
  const [schema, setSchema] = useState(defaultSchema)
  const [query, setQuery] = useState('')
  const [caseSensitive, setCaseSensitive] = useState(false)
  const [result, setResult] = useState<DbSearchDataResponse | null>(null)
  const action = useAction()

  async function submit(event: FormEvent) {
    event.preventDefault()
    if (!query.trim()) return
    const res = await action.run('search', () =>
      api.dbSearchData(connectionId, dbId, {
        schema_name: schema,
        query: query.trim(),
        case_sensitive: caseSensitive,
      }),
    )
    if (res) setResult(res)
  }

  return (
    <Dialog
      wide
      title="Find text across database"
      onClose={onClose}
      footer={<Button onClick={onClose}>Close</Button>}
    >
      <div className="grid gap-3">
        <form onSubmit={submit} className="flex flex-wrap items-center gap-2">
          <Select aria-label="Schema" value={schema} onChange={(e) => setSchema(e.target.value)} className="w-36">
            {schemas.map((s) => (
              <option key={s} value={s}>{s}</option>
            ))}
          </Select>
          <input
            autoFocus
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Text to find in tables…"
            className={`${inputClass} min-w-48 flex-1 font-mono text-xs`}
          />
          <label className="inline-flex items-center gap-1.5 text-xs">
            <Checkbox checked={caseSensitive} onChange={(e) => setCaseSensitive(e.target.checked)} />
            Case sensitive
          </label>
          <Button type="submit" variant="primary" busy={Boolean(action.busy)}>
            Search
          </Button>
        </form>
        {action.error && <ErrorNote error={action.error} />}
        {result && (
          <div className="grid gap-2">
            <p className="text-xs text-muted">
              Found <strong>{result.hits.length}</strong> match{result.hits.length === 1 ? '' : 'es'} across{' '}
              {result.tables_scanned} table(s) in {result.duration_ms} ms.
              {result.truncated ? ' (Table scan limit reached.)' : ''}
            </p>
            {!result.hits.length ? (
              <Notice>No matching text found.</Notice>
            ) : (
              <ul className="max-h-72 overflow-y-auto rounded border bg-surface">
                {result.hits.map((hit, idx) => (
                  <li key={idx} className="border-b last:border-b-0">
                    <button
                      type="button"
                      onClick={() => {
                        onJumpHit(hit.schema_name, hit.table, hit.column, hit.pk)
                        onClose()
                      }}
                      className="grid w-full gap-0.5 px-3 py-2 text-left text-xs hover:bg-hover"
                    >
                      <span className="font-mono font-semibold text-link">
                        {hit.schema_name}.{hit.table}.{hit.column}
                      </span>
                      <span className="truncate font-mono text-[11px] text-ink-2">{hit.preview}</span>
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </div>
        )}
      </div>
    </Dialog>
  )
}
