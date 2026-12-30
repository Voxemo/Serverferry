import assert from 'node:assert/strict'
import { describe, it } from 'node:test'
import { parseLine, PLAIN, stripAnsi } from '../lib/ansi'

describe('ansi', () => {
  it('parses plain text without classes', () => {
    const result = parseLine('hello world', PLAIN)
    assert.deepEqual(result.spans, [{ text: 'hello world', className: '' }])
    assert.deepEqual(result.end, PLAIN)
  })

  it('applies colors, bold, dim, and resets', () => {
    const result = parseLine('\x1b[1;31merr\x1b[22m\x1b[2mdim\x1b[0mok', PLAIN)
    assert.deepEqual(result.spans, [
      { text: 'err', className: 'ansi-red font-semibold' },
      { text: 'dim', className: 'ansi-red text-muted' },
      { text: 'ok', className: '' },
    ])
    assert.deepEqual(result.end, PLAIN)
  })

  it('carries style across lines until reset', () => {
    const first = parseLine('\x1b[32mgreen line', PLAIN)
    assert.equal(first.end.color, 'green')
    const second = parseLine('still green\x1b[39m plain', first.end)
    assert.deepEqual(second.spans, [
      { text: 'still green', className: 'ansi-green' },
      { text: ' plain', className: '' },
    ])
    assert.equal(second.end.color, null)
  })

  it('maps bright colors and 16-color extended codes, skips 256/truecolor values', () => {
    const bright = parseLine('\x1b[94mhi\x1b[38;5;10mten\x1b[38;5;196mskip\x1b[38;2;1;2;3mrgb', PLAIN)
    assert.deepEqual(bright.spans, [
      { text: 'hi', className: 'ansi-blue' },
      { text: 'ten', className: 'ansi-green' },
      { text: 'skip', className: '' },
      { text: 'rgb', className: '' },
    ])
  })

  it('keeps only the final state after carriage returns and trims trailing \\r', () => {
    const result = parseLine('10%\r50%\r100%\r\r', PLAIN)
    assert.deepEqual(result.spans, [{ text: '100%', className: '' }])
  })

  it('strips CSI, OSC, and charset sequences', () => {
    const raw = '\x1b]0;title\x07\x1b[31mred\x1b(B\x1b[0m'
    assert.equal(stripAnsi(raw), 'red')
  })
})
