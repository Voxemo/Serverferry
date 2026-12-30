import assert from 'node:assert/strict'
import { describe, it } from 'node:test'
import { compare, parseUnified } from '../lib/diff'

describe('diff', () => {
  it('parses unified diff rows, line numbers, gaps, and no-newline notes', () => {
    const patch = [
      '@@ -10,3 +12,3 @@ function run()',
      ' const a = 1',
      '-const b = 2',
      '+const b = 3',
      '\\ No newline at end of file',
      '',
    ].join('\n')
    const diff = parseUnified(patch)
    assert.equal(diff.added, 1)
    assert.equal(diff.removed, 1)
    assert.deepEqual(diff.rows, [
      { kind: 'gap', text: 'function run()' },
      { kind: 'same', before: 10, after: 12, text: 'const a = 1' },
      { kind: 'removed', before: 11, text: 'const b = 2' },
      { kind: 'added', after: 13, text: 'const b = 3' },
      { kind: 'note', text: 'No line break at the end' },
    ])
  })

  it('compares two texts into a structured diff', () => {
    const diff = compare('a\nb\nc\n', 'a\nB\nc\n')
    assert.ok(diff)
    assert.equal(diff.added, 1)
    assert.equal(diff.removed, 1)
    assert.ok(diff.rows.some((row) => row.kind === 'removed' && row.text === 'b'))
    assert.ok(diff.rows.some((row) => row.kind === 'added' && row.text === 'B'))
  })

  it('returns empty diff for identical texts', () => {
    const diff = compare('same\n', 'same\n')
    assert.ok(diff)
    assert.deepEqual(diff, { rows: [], added: 0, removed: 0 })
  })
})
