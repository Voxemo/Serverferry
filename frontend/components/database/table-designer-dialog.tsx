'use client'

import { useState } from 'react'
import { api } from '@/lib/api'
import type {
  DbEngine,
  DbObjectKind,
  DbTableActionKind,
  DbTableActionRequest,
  DbTableStructure,
} from '@/lib/types'
import { useAction } from '@/hooks/use-action'
import { Button } from '../ui/button'
import { Dialog } from '../ui/dialog'
import { ErrorNote, Notice } from '../ui/error-note'
import { Checkbox, Field, Select } from '../ui/field'

export function TableDesignerDialog({
  connectionId,
  dbId,
  engine,
  schema,
  name,
  kind,
  structure,
  readOnly,
  initialMode = 'designer',
  onClose,
  onDone,
}: {
  connectionId: string
  dbId: string
  engine: DbEngine
  schema: string
  name: string
  kind: DbObjectKind
  structure: DbTableStructure | null
  readOnly: boolean
  initialMode?: 'designer' | 'action'
  onClose: () => void
  onDone: (message: string) => void
}) {
  const defaultAction: DbTableActionKind =
    kind === 'sequence'
      ? 'reset_sequence'
      : kind === 'materialized_view'
        ? 'refresh_mv'
        : initialMode === 'designer'
          ? 'add_column'
          : 'truncate'

  const [act, setAct] = useState<DbTableActionKind>(defaultAction)
  const [colName, setColName] = useState('')
  const [newName, setNewName] = useState('')
  const [dataType, setDataType] = useState(engine === 'postgres' ? 'text' : 'VARCHAR(255)')
  const [nullable, setNullable] = useState(true)
  const [defaultExpr, setDefaultExpr] = useState('')
  const [idxName, setIdxName] = useState('')
  const [idxCols, setIdxCols] = useState<string[]>([])
  const [idxUnique, setIdxUnique] = useState(false)
  const [cascade, setCascade] = useState(false)
  const [seqVal, setSeqVal] = useState('1')
  const [previewSql, setPreviewSql] = useState<string[] | null>(null)
  const action = useAction()

  const cols = structure?.columns.map((c) => c.name) ?? []
  const indexes = structure?.indexes.filter((i) => !i.primary).map((i) => i.name) ?? []

  function buildPayload(dryRun: boolean): DbTableActionRequest {
    return {
      action: act,
      schema_name: schema,
      name,
      dry_run: dryRun,
      column_name: colName || null,
      new_name: newName || null,
      data_type: dataType || null,
      nullable,
      default_expr: defaultExpr || null,
      index_name: idxName || null,
      index_columns: idxCols,
      index_unique: idxUnique,
      cascade,
      sequence_value: Number(seqVal) || 1,
    }
  }

  async function runPreview() {
    const res = await action.run('preview', () => api.dbTableAction(connectionId, dbId, buildPayload(true)))
    if (res) setPreviewSql(res.statements)
  }

  async function execute() {
    const res = await action.run('exec', () => api.dbTableAction(connectionId, dbId, buildPayload(false)))
    if (!res) return
    onDone(res.message)
    onClose()
  }

  const options: { id: DbTableActionKind; label: string }[] =
    kind === 'sequence'
      ? [{ id: 'reset_sequence', label: 'Reset sequence value' }]
      : kind === 'materialized_view'
        ? [{ id: 'refresh_mv', label: 'Refresh materialized view' }]
        : initialMode === 'designer'
          ? [
              { id: 'add_column', label: 'Add column' },
              { id: 'rename_column', label: 'Rename column' },
              ...(engine !== 'sqlite' ? [{ id: 'drop_column' as const, label: 'Drop column' }] : []),
              { id: 'add_index', label: 'Create index' },
              { id: 'drop_index', label: 'Drop index' },
            ]
          : [
              { id: 'truncate', label: 'Truncate table (remove all rows)' },
              { id: 'vacuum_analyze', label: engine === 'postgres' ? 'VACUUM ANALYZE' : 'ANALYZE TABLE' },
            ]

  return (
    <Dialog
      title={`${initialMode === 'designer' ? 'Modify' : 'Actions for'} ${schema}.${name}`}
      onClose={onClose}
      footer={
        <>
          <Button onClick={onClose}>Cancel</Button>
          <Button busy={action.busy === 'preview'} onClick={() => void runPreview()}>
            Preview SQL
          </Button>
          <Button
            variant={act === 'truncate' || act === 'drop_column' || act === 'drop_index' ? 'danger' : 'primary'}
            blocked={readOnly ? 'switch to Read/Write mode first' : null}
            busy={action.busy === 'exec'}
            onClick={() => void execute()}
          >
            Execute
          </Button>
        </>
      }
    >
      <div className="grid gap-3">
        {action.error && <ErrorNote error={action.error} />}
        <div>
          <label htmlFor="ddl-action" className="mb-1 block font-medium">
            Action
          </label>
          <Select
            id="ddl-action"
            tall
            value={act}
            onChange={(e) => {
              setAct(e.target.value as DbTableActionKind)
              setPreviewSql(null)
            }}
            className="w-full"
          >
            {options.map((o) => (
              <option key={o.id} value={o.id}>
                {o.label}
              </option>
            ))}
          </Select>
        </div>

        {act === 'add_column' && (
          <div className="grid gap-3 sm:grid-cols-2">
            <Field label="Column name" mono value={colName} onChange={(e) => setColName(e.target.value)} />
            <Field label="Data type" mono value={dataType} onChange={(e) => setDataType(e.target.value)} />
            <Field
              label="Default expression (optional)"
              mono
              value={defaultExpr}
              onChange={(e) => setDefaultExpr(e.target.value)}
              placeholder="'active' or 0"
            />
            <label className="flex items-end gap-2 pb-2 text-xs">
              <Checkbox checked={nullable} onChange={(e) => setNullable(e.target.checked)} />
              Nullable
            </label>
          </div>
        )}

        {(act === 'rename_column' || act === 'drop_column') && (
          <div className="grid gap-3 sm:grid-cols-2">
            <div>
              <label htmlFor="ddl-col" className="mb-1 block font-medium">
                Column
              </label>
              <Select id="ddl-col" tall value={colName} onChange={(e) => setColName(e.target.value)} className="w-full">
                <option value="">Pick column…</option>
                {cols.map((c) => (
                  <option key={c} value={c}>{c}</option>
                ))}
              </Select>
            </div>
            {act === 'rename_column' && (
              <Field label="New name" mono value={newName} onChange={(e) => setNewName(e.target.value)} />
            )}
          </div>
        )}

        {act === 'add_index' && (
          <div className="grid gap-3">
            <Field
              label="Index name (optional)"
              mono
              value={idxName}
              onChange={(e) => setIdxName(e.target.value)}
              placeholder={`idx_${name}_...`}
            />
            <div>
              <span className="mb-1 block text-xs font-medium">Columns</span>
              <div className="flex flex-wrap gap-2">
                {cols.map((c) => (
                  <label key={c} className="inline-flex items-center gap-1 font-mono text-xs">
                    <Checkbox
                      checked={idxCols.includes(c)}
                      onChange={() =>
                        setIdxCols((prev) => (prev.includes(c) ? prev.filter((x) => x !== c) : [...prev, c]))
                      }
                    />
                    {c}
                  </label>
                ))}
              </div>
            </div>
            <label className="flex items-center gap-2 text-xs">
              <Checkbox checked={idxUnique} onChange={(e) => setIdxUnique(e.target.checked)} />
              Unique index
            </label>
          </div>
        )}

        {act === 'drop_index' && (
          <div>
            <label htmlFor="ddl-idx" className="mb-1 block font-medium">
              Index
            </label>
            <Select id="ddl-idx" tall value={idxName} onChange={(e) => setIdxName(e.target.value)} className="w-full">
              <option value="">Pick index…</option>
              {indexes.map((idx) => (
                <option key={idx} value={idx}>{idx}</option>
              ))}
            </Select>
          </div>
        )}

        {act === 'reset_sequence' && (
          <Field
            label="Next value"
            mono
            inputMode="numeric"
            value={seqVal}
            onChange={(e) => setSeqVal(e.target.value)}
          />
        )}

        {(act === 'truncate' || act === 'drop_column') && engine === 'postgres' && (
          <label className="flex items-center gap-2 text-xs">
            <Checkbox checked={cascade} onChange={(e) => setCascade(e.target.checked)} />
            CASCADE dependent objects
          </label>
        )}

        {previewSql && (
          <div>
            <span className="mb-1 block text-xs font-medium text-muted">SQL to execute</span>
            <pre className="overflow-auto whitespace-pre-wrap rounded border bg-surface p-2 font-mono text-xs">
              {previewSql.join('\n')}
            </pre>
          </div>
        )}

        {readOnly && (
          <Notice>Preview works in Read-only mode. Switch to Read/Write to execute.</Notice>
        )}
      </div>
    </Dialog>
  )
}
