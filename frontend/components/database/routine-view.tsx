'use client'

import { useEffect, useState } from 'react'
import { api, toErrorInfo } from '@/lib/api'
import type { DbObjectKind, DbRoutineDetail, ErrorInfo } from '@/lib/types'
import { CopyButton } from '../ui/copy-button'
import { ErrorNote } from '../ui/error-note'

export function RoutineView({
  connectionId,
  dbId,
  schema,
  name,
  kind,
  signature,
}: {
  connectionId: string
  dbId: string
  schema: string
  name: string
  kind: DbObjectKind
  signature?: string | null
}) {
  const [detail, setDetail] = useState<DbRoutineDetail | null>(null)
  const [error, setError] = useState<ErrorInfo | null>(null)

  useEffect(() => {
    let active = true
    api
      .dbRoutine(connectionId, dbId, schema, name, kind, signature)
      .then((res) => {
        if (!active) return
        setDetail(res)
        setError(null)
      })
      .catch((err: unknown) => {
        if (active) setError(toErrorInfo(err))
      })
    return () => {
      active = false
    }
  }, [connectionId, dbId, schema, name, kind, signature])

  if (error) return <ErrorNote error={error} className="m-4" />
  if (!detail) return <p className="p-6 text-muted">Loading {kind} definition…</p>

  return (
    <div className="min-h-0 flex-1 overflow-auto p-4">
      <div className="mb-3 flex flex-wrap items-center gap-3">
        <div>
          <h3 className="font-mono text-sm font-semibold">
            {detail.schema_name}.{detail.name}
          </h3>
          <p className="text-xs text-muted">
            {detail.kind}
            {detail.language ? ` · ${detail.language}` : ''}
            {detail.return_type ? ` → ${detail.return_type}` : ''}
            {detail.table_name ? ` · on ${detail.table_name}` : ''}
          </p>
        </div>
        <span className="flex-1" />
        <CopyButton text={() => detail.ddl} label="Copy DDL" />
      </div>
      <pre className="overflow-auto whitespace-pre-wrap rounded border bg-surface p-4 font-mono text-xs">
        {detail.ddl || '-- Definition not available'}
      </pre>
    </div>
  )
}
