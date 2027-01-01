'use client'

import type { DbErGraph } from '@/lib/types'
import { Button } from '../ui/button'
import { CopyButton } from '../ui/copy-button'

export function ErDiagramView({
  graph,
  onJumpTable,
}: {
  graph: DbErGraph
  onJumpTable: (schema: string, table: string) => void
}) {
  return (
    <div className="flex min-h-0 flex-1 flex-col overflow-auto p-4">
      <div className="mb-4 flex flex-wrap items-center gap-3">
        <h3 className="font-display text-base font-semibold">Schema {graph.schema_name}</h3>
        <span className="text-xs text-muted">
          {graph.tables.length} table{graph.tables.length === 1 ? '' : 's'}, {graph.edges.length} relationship
          {graph.edges.length === 1 ? '' : 's'}
        </span>
        <span className="flex-1" />
        <CopyButton text={() => graph.mermaid} label="Copy Mermaid ER" />
      </div>

      {graph.edges.length > 0 && (
        <section className="mb-5">
          <h4 className="mb-2 text-xs font-medium text-muted">Relationships</h4>
          <ul className="grid gap-1.5 rounded border bg-surface p-3">
            {graph.edges.map((edge) => (
              <li key={`${edge.name}-${edge.from_table}-${edge.from_column}`} className="flex flex-wrap items-center gap-2 font-mono text-xs">
                <Button size="sm" variant="quiet" onClick={() => onJumpTable(edge.from_schema, edge.from_table)}>
                  {edge.from_table}.{edge.from_column}
                </Button>
                <span className="text-muted">→</span>
                <Button size="sm" variant="quiet" onClick={() => onJumpTable(edge.to_schema, edge.to_table)}>
                  {edge.to_table}.{edge.to_column}
                </Button>
              </li>
            ))}
          </ul>
        </section>
      )}

      <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
        {graph.tables.map((table) => (
          <div key={`${table.schema_name}.${table.name}`} className="rounded border bg-surface">
            <button
              type="button"
              onClick={() => onJumpTable(table.schema_name, table.name)}
              className="flex w-full items-center justify-between border-b bg-raised px-3 py-2 text-left font-mono text-xs font-semibold hover:bg-hover"
            >
              <span className="truncate">{table.name}</span>
              <span className="text-muted">{table.columns.length}</span>
            </button>
            <ul className="divide-y px-3 py-1">
              {table.columns.map((col) => (
                <li key={col.name} className="flex items-center gap-2 py-1 font-mono text-[11px]">
                  <span className="truncate font-medium">{col.name}</span>
                  {col.is_pk && <span className="rounded bg-accent-wash px-1 text-[10px]">PK</span>}
                  <span className="ml-auto shrink-0 text-muted">{col.data_type}</span>
                </li>
              ))}
            </ul>
          </div>
        ))}
      </div>

      <details className="mt-5">
        <summary className="w-fit cursor-pointer text-xs text-muted underline underline-offset-2">
          Mermaid source
        </summary>
        <pre className="mt-2 overflow-auto rounded border bg-surface p-3 font-mono text-xs leading-5">
          {graph.mermaid}
        </pre>
      </details>
    </div>
  )
}
