import assert from 'node:assert/strict'
import { describe, it } from 'node:test'
import {
  clampSidebarWidth,
  parseSidebarState,
  serializeSidebarState,
  SIDEBAR_CONFIG,
} from '../lib/db-layout'

describe('db-layout sidebar helpers', () => {
  it('clamps widths inside min, max, and dynamic container ratio', () => {
    assert.equal(clampSidebarWidth(50, 180, 560), 180)
    assert.equal(clampSidebarWidth(900, 180, 560), 560)
    assert.equal(clampSidebarWidth(312.6, 180, 560), 313)
    assert.equal(clampSidebarWidth(Number.NaN, 180, 560), 180)
    assert.equal(clampSidebarWidth(Number.POSITIVE_INFINITY, 180, 560), 180)
    // 55% of 600 = 330px cap
    assert.equal(clampSidebarWidth(500, 180, 560, 600), 330)
    // Very narrow container still honors minWidth
    assert.equal(clampSidebarWidth(220, 180, 560, 200), 180)
  })

  it('parses valid, missing, malformed, and out-of-range stored states safely', () => {
    const cfg = SIDEBAR_CONFIG.sql
    assert.deepEqual(parseSidebarState(null, cfg), { width: cfg.defaultWidth, collapsed: false })
    assert.deepEqual(parseSidebarState('{bad json', cfg), { width: cfg.defaultWidth, collapsed: false })
    assert.deepEqual(parseSidebarState('null', cfg), { width: cfg.defaultWidth, collapsed: false })
    assert.deepEqual(parseSidebarState('{"width":9999,"collapsed":true}', cfg), {
      width: cfg.maxWidth,
      collapsed: true,
    })
    assert.deepEqual(parseSidebarState('{"width":10,"collapsed":"yes"}', cfg), {
      width: cfg.minWidth,
      collapsed: false,
    })
    assert.deepEqual(parseSidebarState('{"width":340,"collapsed":true}', cfg), {
      width: 340,
      collapsed: true,
    })
  })

  it('keeps sidebar configs strictly ordered for every engine', () => {
    for (const [engine, cfg] of Object.entries(SIDEBAR_CONFIG)) {
      assert.ok(cfg.collapseThreshold > 0, `${engine} collapseThreshold > 0`)
      assert.ok(cfg.collapseThreshold < cfg.minWidth, `${engine} collapseThreshold < minWidth`)
      assert.ok(cfg.minWidth < cfg.defaultWidth, `${engine} minWidth < defaultWidth`)
      assert.ok(cfg.defaultWidth < cfg.maxWidth, `${engine} defaultWidth < maxWidth`)
    }
  })

  it('handles zero/negative widths and wrong field types safely', () => {
    assert.equal(clampSidebarWidth(-20, 180, 560, 0), 180)
    assert.equal(clampSidebarWidth(300, 180, 560, -100), 300)
    assert.equal(clampSidebarWidth(Number.NEGATIVE_INFINITY, 180, 560), 180)
    assert.deepEqual(
      parseSidebarState('{"width":"300","collapsed":1,"extra":true}', SIDEBAR_CONFIG.mongo),
      { width: SIDEBAR_CONFIG.mongo.defaultWidth, collapsed: false },
    )
    assert.deepEqual(
      parseSidebarState('{"width":250,"collapsed":false}', SIDEBAR_CONFIG.redis),
      { width: 250, collapsed: false },
    )
  })

  it('round-trips serialized sidebar state', () => {
    const original = { width: 310, collapsed: true }
    const raw = serializeSidebarState(original)
    assert.deepEqual(parseSidebarState(raw, SIDEBAR_CONFIG.sql), original)
  })
})
