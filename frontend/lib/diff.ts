import { structuredPatch } from 'diff'

export interface DiffRow {
  kind: 'same' | 'added' | 'removed' | 'gap' | 'note'
  /** Line numbers. A gap has none. */
  before?: number
  after?: number
  text: string
}

export interface Diff {
  rows: DiffRow[]
  added: number
  removed: number
}

/** What git prints for one file: only the parts that start with @@. */
export function parseUnified(text: string): Diff {
  const rows: DiffRow[] = []
  let before = 0
  let after = 0
  let added = 0
  let removed = 0
  const lines = text.split('\n')
  if (lines.at(-1) === '') lines.pop()
  for (const line of lines) {
    const hunk = /^@@+ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@+(.*)$/.exec(line)
    const rest = line.slice(1)
    if (hunk) {
      before = Number(hunk[1])
      after = Number(hunk[2])
      if (rows.length || before > 1) rows.push({ kind: 'gap', text: hunk[3]?.trim() ?? '' })
    } else if (line.startsWith('+')) {
      rows.push({ kind: 'added', after: after++, text: rest })
      added++
    } else if (line.startsWith('-')) {
      rows.push({ kind: 'removed', before: before++, text: rest })
      removed++
    } else if (line.startsWith('\\')) {
      rows.push({ kind: 'note', text: 'No line break at the end' })
    } else {
      rows.push({ kind: 'same', before: before++, after: after++, text: rest })
    }
  }
  return { rows, added, removed }
}

/** Null if the two are too different to compare in the browser in a reasonable time. */
export function compare(before: string, after: string): Diff | null {
  const patch = structuredPatch('', '', before, after, '', '', { context: 3, timeout: 3000 })
  if (!patch) return null
  return parseUnified(
    patch.hunks
      .flatMap((hunk) => [
        `@@ -${hunk.oldStart},${hunk.oldLines} +${hunk.newStart},${hunk.newLines} @@`,
        ...hunk.lines,
      ])
      .join('\n'),
  )
}
