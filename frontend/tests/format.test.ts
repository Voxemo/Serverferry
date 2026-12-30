import assert from 'node:assert/strict'
import { describe, it } from 'node:test'
import {
  ago,
  containerTrouble,
  duration,
  isCancelled,
  list,
  plural,
  registryOf,
  serverName,
  shortRepo,
  splitImage,
} from '../lib/format'

describe('format', () => {
  it('formats plurals and lists', () => {
    assert.equal(plural(1, 'service'), '1 service')
    assert.equal(plural(3, 'service'), '3 services')
    assert.equal(plural(2, 'box', 'boxes'), '2 boxes')
    assert.equal(list([]), '')
    assert.equal(list(['api']), 'api')
    assert.equal(list(['api', 'web']), 'api and web')
    assert.equal(list(['api', 'web', 'worker']), 'api, web and worker')
  })

  it('formats server names with optional label and non-default port', () => {
    assert.equal(serverName({ label: 'Prod', host: '10.0.0.1', port: 2222 }), 'Prod')
    assert.equal(serverName({ label: null, host: '10.0.0.1', port: 22 }), '10.0.0.1')
    assert.equal(serverName({ label: null, host: '10.0.0.1', port: 2222 }), '10.0.0.1:2222')
  })

  it('formats durations and relative times', () => {
    assert.equal(duration(4200), '4s')
    assert.equal(duration(65_000), '1m 05s')
    assert.equal(duration(3_665_000), '1h 01m')
    assert.equal(ago(10_000, 15_000), 'just now')
    assert.equal(ago(0, 30_000), '30s ago')
    assert.equal(ago(0, 180_000), '3 min ago')
    assert.equal(ago(0, 7_200_000), '2 h ago')
    assert.equal(ago(0, 2 * 86_400_000), '2 days ago')
  })

  it('splits images, detects registries, and shortens repos', () => {
    assert.deepEqual(splitImage('ghcr.io/org/app:v1.2.3'), { repo: 'ghcr.io/org/app', tag: 'v1.2.3' })
    assert.deepEqual(splitImage('localhost:5000/app:dev'), { repo: 'localhost:5000/app', tag: 'dev' })
    assert.deepEqual(splitImage('localhost:5000/app'), { repo: 'localhost:5000/app', tag: null })
    assert.deepEqual(splitImage('app@sha256:abcdef'), { repo: 'app', tag: null })
    assert.deepEqual(splitImage('sha256:0123456789ab'), { repo: 'untagged 0123456789ab', tag: null })
    assert.equal(registryOf('library/nginx'), null)
    assert.equal(registryOf('ghcr.io/org/app'), 'ghcr.io')
    assert.equal(registryOf('localhost:5000/app'), 'localhost:5000')
    assert.equal(shortRepo('ghcr.io/org/app'), 'org/app')
    assert.equal(shortRepo('library/nginx'), 'library/nginx')
  })

  it('detects cancelled deployments and troubled containers', () => {
    assert.equal(isCancelled({ state: 'failed', error: 'Cancelled by Asha.' }), true)
    assert.equal(isCancelled({ state: 'failed', error: 'Image pull failed' }), false)
    assert.equal(isCancelled({ state: 'succeeded', error: 'Cancelled by Asha.' }), false)
    assert.equal(containerTrouble({ state: 'running', health: 'unhealthy' }), true)
    assert.equal(containerTrouble({ state: 'restarting', health: null }), true)
    assert.equal(containerTrouble({ state: 'exited', health: null }), true)
    assert.equal(containerTrouble({ state: 'running', health: 'healthy' }), false)
  })
})
