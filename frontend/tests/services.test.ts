import assert from 'node:assert/strict'
import { describe, it } from 'node:test'
import {
  canChangeTag,
  groupServices,
  groupSuggestion,
  groupTagLine,
  isUp,
  mainContainer,
  sortServices,
  STATUS,
  statusOf,
  suggestion,
  tagLine,
} from '../lib/services'
import type { ContainerSummary, Service, ServiceStatus, ServiceStatusInfo } from '../lib/types'

function container(overrides: Partial<ContainerSummary> = {}): ContainerSummary {
  return {
    id: 'c1',
    name: 'app-1',
    state: 'running',
    health: 'healthy',
    status_text: 'Up 10m',
    running_tag: 'v1.0.0',
    ...overrides,
  }
}

function service(overrides: Partial<Service> = {}): Service {
  return {
    name: 'api',
    display_name: 'API',
    repo: 'registry.example/team/api',
    tag_source: 'env',
    env_var: 'API_TAG',
    tag: 'v1.0.0',
    running_tag: 'v1.0.0',
    shares_tag_with: [],
    image_line: 'registry.example/team/api:${API_TAG}',
    found_repo: 'registry.example/team/api',
    mapping: 'compose',
    containers: [container()],
    ...overrides,
  }
}

function status(name: string, value: ServiceStatus): ServiceStatusInfo {
  return {
    service: name,
    status: value,
    remote_digest: null,
    local_digest: null,
    message: null,
    checked_at: '2026-12-30T00:00:00Z',
  }
}

describe('services', () => {
  it('infers status when registry check has not finished yet', () => {
    assert.equal(statusOf(service(), undefined).label, 'Checking')
    assert.equal(statusOf(service({ containers: [] }), undefined), STATUS.not_running)
    assert.equal(statusOf(service({ tag: 'v2.0.0', running_tag: 'v1.0.0' }), undefined), STATUS.saved_not_deployed)
  })

  it('lets broken containers override healthy registry status, except stopped/finished', () => {
    const unhealthy = service({ containers: [container({ health: 'unhealthy' })] })
    assert.deepEqual(statusOf(unhealthy, status('api', 'up_to_date')), { label: 'Unhealthy', tone: 'bad', rank: 0 })

    const restarting = service({ containers: [container({ state: 'restarting', health: null })] })
    assert.equal(statusOf(restarting, status('api', 'up_to_date')).label, 'Keeps restarting')

    const exited = service({ containers: [container({ state: 'exited', health: null })] })
    assert.equal(statusOf(exited, status('api', 'stopped')), STATUS.stopped)
    assert.equal(statusOf(exited, status('api', 'finished')), STATUS.finished)
    assert.equal(statusOf(exited, status('api', 'up_to_date')).label, 'Exited')
  })

  it('reports saved_not_deployed immediately after saving a new tag', () => {
    const saved = service({ tag: 'v2.0.0', running_tag: 'v1.0.0' })
    assert.equal(statusOf(saved, status('api', 'up_to_date')), STATUS.saved_not_deployed)
  })

  it('groups shared-tag services together and sorts groups by highest urgency', () => {
    const web = service({ name: 'web', env_var: 'APP_TAG', shares_tag_with: ['worker'] })
    const worker = service({ name: 'worker', env_var: 'APP_TAG', shares_tag_with: ['web'] })
    const db = service({ name: 'db', env_var: 'DB_TAG', shares_tag_with: [] })

    const groups = groupServices([db, web, worker])
    assert.deepEqual(
      groups.map((group) => group.map((item) => item.name)),
      [['db'], ['web', 'worker']],
    )

    const sorted = sortServices([db, web, worker], [status('db', 'up_to_date'), status('web', 'up_to_date'), status('worker', 'not_running')])
    assert.deepEqual(
      sorted.map((item) => item.name),
      ['web', 'worker', 'db'],
    )
  })

  it('computes tag lines for single and shared-tag groups', () => {
    const a = service({ name: 'a', env_var: 'APP_TAG', tag: 'v2', running_tag: 'v1', shares_tag_with: ['b'] })
    const b = service({ name: 'b', env_var: 'APP_TAG', tag: 'v2', running_tag: 'v1', shares_tag_with: ['a'] })
    const c = service({ name: 'c', env_var: 'APP_TAG', tag: 'v2', running_tag: 'v2', shares_tag_with: ['a'] })

    assert.deepEqual(tagLine(a, undefined), { from: 'v1', to: 'v2' })
    assert.deepEqual(tagLine(a, 'v3'), { from: 'v1', to: 'v3' })
    assert.deepEqual(groupTagLine([a, b], undefined), { line: { from: 'v1', to: 'v2' }, same: true })
    assert.deepEqual(groupTagLine([a, c], undefined), { line: { to: 'v2' }, same: false })
    assert.deepEqual(groupTagLine([a, c], 'v3'), { line: { from: 'v2', to: 'v3' }, same: false })
  })

  it('selects main container, checks running/editable state, and prioritizes actions', () => {
    const stopped = container({ id: 'c-old', state: 'exited' })
    const running = container({ id: 'c-live', state: 'running' })
    const s = service({ containers: [stopped, running] })
    assert.equal(mainContainer(s)?.id, 'c-live')
    assert.equal(isUp(s), true)
    assert.equal(isUp(service({ containers: [stopped] })), false)
    assert.equal(canChangeTag(service({ tag_source: 'env' })), true)
    assert.equal(canChangeTag(service({ tag_source: 'fixed' })), false)
    assert.equal(canChangeTag(service({ tag_source: 'build' })), false)

    assert.equal(suggestion(s, status('api', 'up_to_date'), true), 'deploy')
    assert.equal(suggestion(s, status('api', 'update_available'), false), 'pull')
    assert.equal(suggestion(s, status('api', 'stopped'), false), 'start')
    assert.equal(suggestion(s, status('api', 'built_locally'), false), 'rebuild')

    const web = service({ name: 'web', env_var: 'APP_TAG', shares_tag_with: ['worker'] })
    const worker = service({ name: 'worker', env_var: 'APP_TAG', shares_tag_with: ['web'] })
    const map = new Map<string, ServiceStatusInfo>([
      ['web', status('web', 'update_available')],
      ['worker', status('worker', 'login_required')],
    ])
    assert.deepEqual(groupSuggestion([web, worker], (item) => map.get(item.name), false), {
      service: worker,
      action: 'login',
    })
    assert.equal(
      groupSuggestion([web], () => status('web', 'stopped'), false),
      null,
    )
  })
})
