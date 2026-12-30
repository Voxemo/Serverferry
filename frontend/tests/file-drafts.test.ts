import assert from 'node:assert/strict'
import { afterEach, beforeEach, describe, it } from 'node:test'
import type { Text } from '@codemirror/state'
import { drafts, dropDraft, findDraft, keepDraft, NOTHING, serverOf, type Draft } from '../lib/file-drafts'

function makeDraft(server: string, path: string, content: string): Draft {
  return { server, path, doc: { toString: () => content } as unknown as Text, base: NOTHING }
}

describe('file-drafts', () => {
  const events: string[] = []
  const originalWindow = globalThis.window

  beforeEach(() => {
    events.length = 0
    drafts.set({ all: [] })
    const fakeWindow = {
      addEventListener(type: string) {
        events.push(`add:${type}`)
      },
      removeEventListener(type: string) {
        events.push(`remove:${type}`)
      },
    }
    Object.defineProperty(globalThis, 'window', { value: fakeWindow, configurable: true, writable: true })
  })

  afterEach(() => {
    if (originalWindow === undefined) {
      delete (globalThis as { window?: Window }).window
    } else {
      Object.defineProperty(globalThis, 'window', { value: originalWindow, configurable: true, writable: true })
    }
  })

  it('formats server keys with host and port', () => {
    assert.equal(serverOf({ host: '10.0.0.5', port: 2222 }), '10.0.0.5:2222')
  })

  it('stores, updates, separates by server/path, and removes drafts', () => {
    const a1 = makeDraft('10.0.0.1:22', '/etc/nginx/nginx.conf', 'v1')
    const a2 = makeDraft('10.0.0.1:22', '/etc/nginx/nginx.conf', 'v2')
    const b = makeDraft('10.0.0.2:22', '/etc/nginx/nginx.conf', 'other')

    keepDraft(a1)
    assert.equal(findDraft('10.0.0.1:22', '/etc/nginx/nginx.conf')?.doc.toString(), 'v1')
    assert.equal(events.at(-1), 'add:beforeunload')

    keepDraft(a2)
    keepDraft(b)
    assert.equal(drafts.get().all.length, 2)
    assert.equal(findDraft('10.0.0.1:22', '/etc/nginx/nginx.conf')?.doc.toString(), 'v2')
    assert.equal(findDraft('10.0.0.2:22', '/etc/nginx/nginx.conf')?.doc.toString(), 'other')

    dropDraft('10.0.0.1:22', '/etc/nginx/nginx.conf')
    assert.equal(findDraft('10.0.0.1:22', '/etc/nginx/nginx.conf'), undefined)
    assert.equal(events.at(-1), 'add:beforeunload')

    dropDraft('10.0.0.2:22', '/etc/nginx/nginx.conf')
    assert.equal(drafts.get().all.length, 0)
    assert.equal(events.at(-1), 'remove:beforeunload')
  })

  it('ignores dropping a draft that does not exist', () => {
    dropDraft('10.0.0.9:22', '/missing')
    assert.deepEqual(events, [])
  })
})
