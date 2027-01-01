'use client'

import { useState } from 'react'
import { api } from '@/lib/api'
import type { DbExportFormat, DbFilter, DbImportResult, DbSort } from '@/lib/types'
import { useAction } from '@/hooks/use-action'
import { Button } from '../ui/button'
import { Dialog } from '../ui/dialog'
import { ErrorNote, Notice } from '../ui/error-note'
import { Checkbox, Field, Select } from '../ui/field'

export function ExportDialog({
  connectionId,
  dbId,
  schema,
  table,
  filters,
  sorts,
  whereSql,
  canDump,
  onClose,
}: {
  connectionId: string
  dbId: string
  schema: string
  table: string
  filters: DbFilter[]
  sorts: DbSort[]
  whereSql: string
  canDump: boolean
  onClose: () => void
}) {
  const [format, setFormat] = useState<DbExportFormat>('csv')
  const [neutralize, setNeutralize] = useState(true)
  const [onConflict, setOnConflict] = useState(false)
  const [batchSize, setBatchSize] = useState('50')
  const [preview, setPreview] = useState<string | null>(null)
  const [previewing, setPreviewing] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  async function loadPreview() {
    setPreviewing(true)
    setError(null)
    try {
      const res = await fetch(api.dbExportUrl(connectionId, dbId), {
        method: 'POST',
        credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          schema_name: schema,
          table,
          filters,
          sorts,
          where_sql: whereSql || null,
          format,
          neutralize_formulas: neutralize,
          on_conflict_nothing: onConflict,
          batch_size: Math.max(1, Math.min(500, Number(batchSize) || 1)),
        }),
      })
      if (!res.ok) throw new Error(`Preview failed (HTTP ${res.status}).`)
      const text = await res.text()
      setPreview(text.length > 4000 ? `${text.slice(0, 4000)}\n… (preview truncated)` : text)
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
    } finally {
      setPreviewing(false)
    }
  }

  async function download() {
    setBusy(true)
    setError(null)
    try {
      const res = await fetch(api.dbExportUrl(connectionId, dbId), {
        method: 'POST',
        credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          schema_name: schema,
          table,
          filters,
          sorts,
          where_sql: whereSql || null,
          format,
          neutralize_formulas: neutralize,
          on_conflict_nothing: onConflict,
          batch_size: Math.max(1, Math.min(500, Number(batchSize) || 1)),
        }),
      })
      if (!res.ok) {
        const data = (await res.json().catch(() => null)) as { error?: { message?: string } } | null
        throw new Error(data?.error?.message ?? `Export failed (HTTP ${res.status}).`)
      }
      const blob = await res.blob()
      const url = URL.createObjectURL(blob)
      const a = document.createElement('a')
      a.href = url
      a.download = `${table}.${format}`
      a.click()
      URL.revokeObjectURL(url)
      onClose()
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
    } finally {
      setBusy(false)
    }
  }

  return (
    <Dialog
      title={`Export ${schema}.${table}`}
      onClose={onClose}
      footer={
        <>
          {canDump && (
            <a
              href={api.dbDumpUrl(connectionId, dbId, schema)}
              className="mr-auto text-xs text-link underline underline-offset-2"
            >
              Download pg_dump (.sql)
            </a>
          )}
          <Button onClick={onClose}>Cancel</Button>
          <Button busy={previewing} onClick={() => void loadPreview()}>
            Preview
          </Button>
          <Button variant="primary" busy={busy} onClick={() => void download()}>
            Download {format.toUpperCase()}
          </Button>
        </>
      }
    >
      <div className="grid gap-4">
        <p className="text-ink-2">
          Streamed straight from Postgres to your browser. Nothing is saved on the server disk or in Serverferry’s
          database.
        </p>
        <div>
          <label htmlFor="export-format" className="mb-1 block font-medium">
            Format
          </label>
          <Select
            id="export-format"
            tall
            value={format}
            onChange={(e) => setFormat(e.target.value as DbExportFormat)}
            className="w-full"
          >
            <option value="csv">CSV</option>
            <option value="tsv">TSV</option>
            <option value="sql">SQL INSERT statements</option>
            <option value="json">JSON array</option>
            <option value="jsonl">JSON Lines</option>
            <option value="html">HTML table</option>
            <option value="ascii">Pretty ASCII table</option>
          </Select>
        </div>
        {(format === 'csv' || format === 'tsv') && (
          <label className="flex gap-2.5">
            <Checkbox checked={neutralize} onChange={(e) => setNeutralize(e.target.checked)} className="mt-[3px]" />
            <span>
              Neutralise spreadsheet formulas
              <span className="block text-xs text-muted">
                Prefixes cells starting with =, +, -, @ with an apostrophe so Excel cannot run them.
              </span>
            </span>
          </label>
        )}
        {format === 'sql' && (
          <div className="grid gap-3 sm:grid-cols-2">
            <Field
              label="Rows per INSERT"
              mono
              inputMode="numeric"
              value={batchSize}
              onChange={(e) => setBatchSize(e.target.value)}
            />
            <label className="flex items-end gap-2 pb-2">
              <Checkbox checked={onConflict} onChange={(e) => setOnConflict(e.target.checked)} />
              <span className="text-xs">ON CONFLICT DO NOTHING</span>
            </label>
          </div>
        )}
        {preview !== null && (
          <pre className="max-h-52 overflow-auto whitespace-pre rounded border bg-surface p-2 font-mono text-[11px]">
            {preview}
          </pre>
        )}
        {error && <Notice tone="action">{error}</Notice>}
      </div>
    </Dialog>
  )
}

export function ImportDialog({
  connectionId,
  dbId,
  schema,
  table,
  onClose,
  onImported,
}: {
  connectionId: string
  dbId: string
  schema: string
  table: string
  onClose: () => void
  onImported: () => void
}) {
  const [format, setFormat] = useState<'csv' | 'json'>('csv')
  const [content, setContent] = useState('')
  const [emptyAsNull, setEmptyAsNull] = useState(true)
  const [result, setResult] = useState<DbImportResult | null>(null)
  const action = useAction()

  async function run(dryRun: boolean) {
    const res = await action.run(dryRun ? 'preview' : 'import', () =>
      api.dbImport(connectionId, dbId, {
        schema_name: schema,
        table,
        format,
        content,
        dry_run: dryRun,
        empty_as_null: emptyAsNull,
      }),
    )
    if (!res) return
    setResult(res)
    if (!dryRun && res.ok) {
      onImported()
      onClose()
    }
  }

  return (
    <Dialog
      wide
      title={`Import into ${schema}.${table}`}
      onClose={onClose}
      footer={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button disabled={!content.trim()} busy={action.busy === 'preview'} onClick={() => void run(true)}>
            Validate &amp; preview
          </Button>
          <Button
            variant="primary"
            disabled={!result?.ok || !result.dry_run}
            busy={action.busy === 'import'}
            onClick={() => void run(false)}
          >
            Import {result?.row_count ?? 0} rows
          </Button>
        </>
      }
    >
      <div className="grid gap-3">
        <Select
          aria-label="Import format"
          value={format}
          onChange={(e) => setFormat(e.target.value as 'csv' | 'json')}
          className="w-32"
        >
          <option value="csv">CSV</option>
          <option value="json">JSON array</option>
        </Select>
        <textarea
          rows={7}
          value={content}
          onChange={(e) => {
            setContent(e.target.value)
            setResult(null)
          }}
          placeholder={format === 'csv' ? 'name,email\nAsha,asha@example.test' : '[{"name":"Asha","email":"asha@example.test"}]'}
          className="w-full rounded border border-control bg-surface p-2 font-mono text-xs focus:border-link"
        />
        <label className="flex items-center gap-2 text-xs">
          <Checkbox checked={emptyAsNull} onChange={(e) => setEmptyAsNull(e.target.checked)} />
          Treat empty values as NULL
        </label>
        {result && result.errors.length > 0 && (
          <Notice tone="action">
            <ul className="list-disc pl-4">
              {result.errors.map((err, i) => (
                <li key={i}>{err}</li>
              ))}
            </ul>
          </Notice>
        )}
        {result && result.ok && (
          <Notice>
            Validated {result.row_count} row{result.row_count === 1 ? '' : 's'} into columns:{' '}
            <span className="font-mono">{result.columns.join(', ')}</span>. Runs atomically in one transaction.
          </Notice>
        )}
        {action.error && <ErrorNote error={action.error} />}
      </div>
    </Dialog>
  )
}
