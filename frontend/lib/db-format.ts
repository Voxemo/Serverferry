import type { DbEngine } from './types'

const FORMULA_PREFIX = /^[=+\-@\t\r]/

export function quoteIdent(name: string, engine: DbEngine = 'postgres'): string {
  if (engine === 'mysql' || engine === 'mariadb' || engine === 'clickhouse') {
    return `\`${name.replaceAll('`', '``')}\``
  }
  return `"${name.replaceAll('"', '""')}"`
}

export function quoteTable(schema: string, table: string, engine: DbEngine = 'postgres'): string {
  if (engine === 'sqlite' && !schema) return quoteIdent(table, engine)
  return `${quoteIdent(schema, engine)}.${quoteIdent(table, engine)}`
}

export function formatSqlLiteral(value: unknown, engine: DbEngine = 'postgres'): string {
  if (value === null || value === undefined) return 'NULL'
  if (typeof value === 'boolean') return value ? 'TRUE' : 'FALSE'
  if (typeof value === 'number') {
    if (Number.isNaN(value)) return engine === 'postgres' ? "'NaN'::float8" : 'NULL'
    if (!Number.isFinite(value)) return engine === 'postgres' ? `'${value < 0 ? '-' : ''}Infinity'::float8` : 'NULL'
    return String(value)
  }
  if (typeof value === 'object') {
    return quoteSqlString(JSON.stringify(value), engine)
  }
  const text = String(value)
  if (engine === 'postgres' && /^\\x[0-9a-fA-F]*$/.test(text)) {
    return `'${text}'::bytea`
  }
  return quoteSqlString(text, engine)
}

function quoteSqlString(text: string, engine: DbEngine): string {
  const clean = text.replaceAll('\0', '')
  if (engine === 'postgres') {
    if (clean.includes('\\') || clean.includes('\n') || clean.includes('\r')) {
      const escaped = clean
        .replaceAll('\\', '\\\\')
        .replaceAll("'", "''")
        .replaceAll('\r', '\\r')
        .replaceAll('\n', '\\n')
      return `E'${escaped}'`
    }
    return `'${clean.replaceAll("'", "''")}'`
  }
  if (engine === 'mysql' || engine === 'mariadb' || engine === 'clickhouse') {
    const escaped = clean
      .replaceAll('\\', '\\\\')
      .replaceAll("'", "''")
      .replaceAll('\r', '\\r')
      .replaceAll('\n', '\\n')
    return `'${escaped}'`
  }
  return `'${clean.replaceAll("'", "''")}'`
}

export function formatInsertSql(
  schema: string,
  table: string,
  columns: string[],
  rows: unknown[][],
  options: { engine?: DbEngine; batchSize?: number; onConflictNothing?: boolean; excludeColumns?: string[] } = {},
): string {
  const engine = options.engine ?? 'postgres'
  const excluded = new Set(options.excludeColumns ?? [])
  const indices = columns.map((name, idx) => (excluded.has(name) ? -1 : idx)).filter((idx) => idx >= 0)
  const keptCols = indices.map((idx) => columns[idx] ?? '')
  if (!keptCols.length || !rows.length) return ''

  const target = quoteTable(schema, table, engine)
  const colList = keptCols.map((col) => quoteIdent(col, engine)).join(', ')
  const size = Math.max(1, Math.min(options.batchSize ?? 1, 500))
  const prefix =
    options.onConflictNothing && (engine === 'mysql' || engine === 'mariadb') ? 'INSERT IGNORE INTO' : 'INSERT INTO'
  const suffix =
    options.onConflictNothing && (engine === 'postgres' || engine === 'sqlite') ? ' ON CONFLICT DO NOTHING' : ''

  const statements: string[] = []
  for (let start = 0; start < rows.length; start += size) {
    const chunk = rows.slice(start, start + size)
    const values = chunk
      .map((row) => `(${indices.map((i) => formatSqlLiteral(row[i], engine)).join(', ')})`)
      .join(', ')
    statements.push(`${prefix} ${target} (${colList}) VALUES ${values}${suffix};`)
  }
  return statements.join('\n')
}

export function formatUpdateSql(
  schema: string,
  table: string,
  columns: string[],
  pkColumns: string[],
  rows: unknown[][],
  engine: DbEngine = 'postgres',
): string {
  if (!rows.length || !pkColumns.length) return ''
  const target = quoteTable(schema, table, engine)
  const pkSet = new Set(pkColumns)
  const colIndex = new Map(columns.map((c, i) => [c, i]))
  const setCols = columns.filter((c) => !pkSet.has(c))
  if (!setCols.length) return ''

  return rows
    .map((row) => {
      const sets = setCols
        .map((col) => `${quoteIdent(col, engine)} = ${formatSqlLiteral(row[colIndex.get(col) ?? -1], engine)}`)
        .join(', ')
      const wheres = pkColumns
        .map((col) => {
          const val = row[colIndex.get(col) ?? -1]
          return val === null || val === undefined
            ? `${quoteIdent(col, engine)} IS NULL`
            : `${quoteIdent(col, engine)} = ${formatSqlLiteral(val, engine)}`
        })
        .join(' AND ')
      return `UPDATE ${target} SET ${sets} WHERE ${wheres};`
    })
    .join('\n')
}

export function formatDeleteSql(
  schema: string,
  table: string,
  columns: string[],
  pkColumns: string[],
  rows: unknown[][],
  engine: DbEngine = 'postgres',
): string {
  if (!rows.length || !pkColumns.length) return ''
  const target = quoteTable(schema, table, engine)
  const colIndex = new Map(columns.map((c, i) => [c, i]))
  return rows
    .map((row) => {
      const wheres = pkColumns
        .map((col) => {
          const val = row[colIndex.get(col) ?? -1]
          return val === null || val === undefined
            ? `${quoteIdent(col, engine)} IS NULL`
            : `${quoteIdent(col, engine)} = ${formatSqlLiteral(val, engine)}`
        })
        .join(' AND ')
      return `DELETE FROM ${target} WHERE ${wheres};`
    })
    .join('\n')
}

export function formatSelectInSql(
  schema: string,
  table: string,
  column: string,
  values: unknown[],
  engine: DbEngine = 'postgres',
): string {
  const target = quoteTable(schema, table, engine)
  const col = quoteIdent(column, engine)
  const seen = new Set<string>()
  const uniqueNonNull: unknown[] = []
  let hasNull = false
  for (const val of values) {
    if (val === null || val === undefined) {
      hasNull = true
      continue
    }
    const key = typeof val === 'object' ? JSON.stringify(val) : `${typeof val}:${String(val)}`
    if (seen.has(key)) continue
    seen.add(key)
    uniqueNonNull.push(val)
  }
  const parts: string[] = []
  if (uniqueNonNull.length) {
    parts.push(`${col} IN (${uniqueNonNull.map((v) => formatSqlLiteral(v, engine)).join(', ')})`)
  }
  if (hasNull) parts.push(`${col} IS NULL`)
  return `SELECT * FROM ${target} WHERE ${parts.length ? parts.join(' OR ') : '1 = 0'};`
}

export function formatDelimited(
  columns: string[],
  rows: unknown[][],
  options: { delimiter?: ',' | '\t'; neutralizeFormulas?: boolean } = {},
): string {
  const delim = options.delimiter ?? ','
  const neutralize = options.neutralizeFormulas ?? true
  const escapeCell = (raw: unknown): string => {
    let text = raw === null || raw === undefined ? '' : typeof raw === 'object' ? JSON.stringify(raw) : String(raw)
    if (neutralize && FORMULA_PREFIX.test(text)) text = `'${text}`
    if (text.includes(delim) || text.includes('"') || text.includes('\n') || text.includes('\r')) {
      return `"${text.replaceAll('"', '""')}"`
    }
    return text
  }
  return [columns.map(escapeCell).join(delim), ...rows.map((r) => r.map(escapeCell).join(delim))].join('\n')
}

export function formatMarkdown(columns: string[], rows: unknown[][]): string {
  const esc = (raw: unknown): string => {
    if (raw === null || raw === undefined) return 'NULL'
    const text = typeof raw === 'object' ? JSON.stringify(raw) : String(raw)
    return text.replaceAll('|', '\\|').replaceAll('\r\n', '<br>').replaceAll('\n', '<br>')
  }
  return [
    `| ${columns.map(esc).join(' | ')} |`,
    `| ${columns.map(() => '---').join(' | ')} |`,
    ...rows.map((row) => `| ${row.map(esc).join(' | ')} |`),
  ].join('\n')
}

export function formatJson(columns: string[], rows: unknown[][], jsonLines = false): string {
  const objects = rows.map((row) => Object.fromEntries(columns.map((c, i) => [c, row[i] ?? null])))
  return jsonLines ? objects.map((o) => JSON.stringify(o)).join('\n') : JSON.stringify(objects, null, 2)
}

export function formatMongoInsert(collection: string, docs: Record<string, unknown>[]): string {
  if (!docs.length) return ''
  const name = JSON.stringify(collection)
  if (docs.length === 1) {
    return `db.getCollection(${name}).insertOne(${JSON.stringify(docs[0], null, 2)})`
  }
  return `db.getCollection(${name}).insertMany(${JSON.stringify(docs, null, 2)})`
}

export function formatHtmlTable(columns: string[], rows: unknown[][]): string {
  const esc = (raw: unknown): string => {
    const text = raw === null || raw === undefined ? '' : typeof raw === 'object' ? JSON.stringify(raw) : String(raw)
    return text
      .replaceAll('&', '&amp;')
      .replaceAll('<', '&lt;')
      .replaceAll('>', '&gt;')
      .replaceAll('"', '&quot;')
  }
  const head = columns.map((c) => `<th>${esc(c)}</th>`).join('')
  const body = rows
    .map(
      (row) =>
        `<tr>${row.map((cell) => `<td>${cell === null || cell === undefined ? '<em>NULL</em>' : esc(cell)}</td>`).join('')}</tr>`,
    )
    .join('\n')
  return `<table>\n<thead><tr>${head}</tr></thead>\n<tbody>\n${body}\n</tbody>\n</table>`
}

export function formatAsciiTable(columns: string[], rows: unknown[][]): string {
  const strOf = (raw: unknown): string => {
    if (raw === null || raw === undefined) return 'NULL'
    const text = typeof raw === 'object' ? JSON.stringify(raw) : String(raw)
    return text.replaceAll('\r\n', ' ').replaceAll('\n', ' ')
  }
  const grid = rows.map((row) => row.map(strOf))
  const widths = columns.map((c, idx) =>
    Math.min(
      60,
      Math.max(c.length, ...grid.map((r) => (r[idx] ?? '').length)),
    ),
  )
  const sep = `+${widths.map((w) => '-'.repeat(w + 2)).join('+')}+`
  const render = (vals: string[]) =>
    `|${widths
      .map((w, i) => {
        const raw = vals[i] ?? ''
        const clipped = raw.length > w ? `${raw.slice(0, Math.max(0, w - 1))}…` : raw
        return ` ${clipped.padEnd(w)} `
      })
      .join('|')}|`
  return [sep, render(columns), sep, ...grid.map(render), sep].join('\n')
}

export interface CellAggregates {
  count: number
  nonNull: number
  nulls: number
  distinct: number
  numericCount: number
  sum: number | null
  avg: number | null
  min: number | null
  max: number | null
}

export function computeAggregates(values: unknown[]): CellAggregates {
  let nonNull = 0
  let nulls = 0
  const distinctSet = new Set<string>()
  const nums: number[] = []
  for (const raw of values) {
    if (raw === null || raw === undefined) {
      nulls++
      continue
    }
    nonNull++
    distinctSet.add(typeof raw === 'object' ? JSON.stringify(raw) : `${typeof raw}:${String(raw)}`)
    if (typeof raw === 'number' && Number.isFinite(raw)) {
      nums.push(raw)
    } else if (typeof raw === 'string' && raw.trim() !== '' && /^-?\d+(?:\.\d+)?$/.test(raw.trim())) {
      const parsed = Number(raw)
      if (Number.isFinite(parsed)) nums.push(parsed)
    }
  }
  if (!nums.length) {
    return { count: values.length, nonNull, nulls, distinct: distinctSet.size, numericCount: 0, sum: null, avg: null, min: null, max: null }
  }
  let sum = 0
  let min = nums[0]!
  let max = nums[0]!
  for (const n of nums) {
    sum += n
    if (n < min) min = n
    if (n > max) max = n
  }
  return {
    count: values.length,
    nonNull,
    nulls,
    distinct: distinctSet.size,
    numericCount: nums.length,
    sum: Number(sum.toFixed(6)),
    avg: Number((sum / nums.length).toFixed(6)),
    min,
    max,
  }
}

export function formatBytes(bytes: number | null | undefined): string {
  if (bytes === null || bytes === undefined) return '—'
  if (bytes < 1024) return `${bytes} B`
  const units = ['KB', 'MB', 'GB', 'TB']
  let val = bytes / 1024
  let idx = 0
  while (val >= 1024 && idx < units.length - 1) {
    val /= 1024
    idx++
  }
  return `${val < 10 ? val.toFixed(1) : Math.round(val)} ${units[idx]}`
}
