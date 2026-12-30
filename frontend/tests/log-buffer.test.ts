import assert from 'node:assert/strict'
import { describe, it } from 'node:test'
import { appendLog, EMPTY_LOG } from '../lib/log-buffer'

describe('log-buffer', () => {
  it('appends sequential chunks and tracks byte offset', () => {
    const first = appendLog(EMPTY_LOG, 0, 'hello ')
    assert.ok(first)
    assert.deepEqual(first, { text: 'hello ', end: 6 })
    const second = appendLog(first, 6, 'world')
    assert.deepEqual(second, { text: 'hello world', end: 11 })
  })

  it('returns null when bytes are missing before the chunk', () => {
    const first = appendLog(EMPTY_LOG, 0, 'abc')
    assert.ok(first)
    assert.equal(appendLog(first, 5, 'fg'), null)
  })

  it('deduplicates overlapping replayed chunks using UTF-8 byte offsets', () => {
    const first = appendLog(EMPTY_LOG, 0, 'aé')
    assert.ok(first)
    assert.equal(first.end, 3) // 'a' = 1 byte, 'é' = 2 bytes
    const next = appendLog(first, 1, 'éok')
    assert.deepEqual(next, { text: 'aéok', end: 5 })
  })

  it('ignores chunks that end at or before the current offset', () => {
    const first = appendLog(EMPTY_LOG, 0, 'hello')
    assert.ok(first)
    assert.equal(appendLog(first, 0, 'he'), first)
    assert.equal(appendLog(first, 0, 'hello'), first)
  })

  it('respects an explicit endOffset and caps retained text at 2M characters', () => {
    const explicit = appendLog(EMPTY_LOG, 0, 'hi', 10)
    assert.deepEqual(explicit, { text: 'hi', end: 10 })
    const huge = appendLog(EMPTY_LOG, 0, 'a'.repeat(2_000_005))
    assert.ok(huge)
    assert.equal(huge.text.length, 2_000_000)
    assert.equal(huge.end, 2_000_005)
  })
})
