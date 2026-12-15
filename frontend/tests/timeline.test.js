import { test } from 'node:test'
import assert from 'node:assert/strict'
import { buildTimeline } from '../src/event_desk/trades/timeline.js'

test('buildTimeline maps 3 FAZ legs with found, unfound, and missing decisions', () => {
  const legs = [
    {
      order_ref: 'ord_faz_1',
      research_id: 'res_1',
      action: 'BUY',
      role: 'entry',
      qty: 139,
      price: '36.65',
      first_fill_utc: '2026-12-11T17:40:00+00:00',
      last_fill_utc: '2026-12-11T17:40:12+00:00',
    },
    {
      order_ref: 'ord_faz_2',
      research_id: 'res_2',
      action: 'BUY',
      role: 'add',
      qty: 139,
      price: '36.58',
      first_fill_utc: '2026-12-11T18:27:00+00:00',
      last_fill_utc: '2026-12-11T18:27:00+00:00',
    },
    {
      order_ref: 'ord_faz_3',
      research_id: 'res_3',
      action: 'SELL',
      role: 'exit',
      qty: 278,
      price: '38.20',
      first_fill_utc: '2026-12-14T18:25:00+00:00',
      last_fill_utc: '2026-12-14T18:25:18+00:00',
    },
  ]
  const decisions = [
    { research_id: 'res_1', found: true, action: 'BUY', size_pct: '4', rationale: 'x' },
    { research_id: 'res_2', found: false },
  ]

  const rows = buildTimeline(legs, decisions)
  assert.equal(rows.length, 3)
  assert.deepEqual(rows.map((r) => r.roleLabel), ['進場', '加碼', '出場'])
  assert.deepEqual(rows.map((r) => r.arrow), ['▲', '▲', '▼'])
  assert.deepEqual(rows.map((r) => r.linkable), [true, false, false])
  assert.equal(rows[0].text, '買 139 @ 36.65')
  assert.equal(rows[0].decisionLine, 'BUY 4% · x')
  assert.equal(rows[0].researchId, 'res_1')
  assert.equal(rows[0].timeUtc, '2026-12-11T17:40:00+00:00')
  assert.equal(rows[1].decisionLine, null)
  assert.equal(rows[2].text, '賣 278 @ 38.20')
  assert.equal(rows[2].decisionLine, null)
  assert.equal(new Set(rows.map((r) => r.key)).size, 3)
})

test('buildTimeline formats reduce role and partial decision fields without trailing separators', () => {
  const legs = [
    {
      order_ref: 'ord_tna_1',
      research_id: 'res_a',
      action: 'BUY',
      role: 'entry',
      qty: 1000,
      price: '47.4800',
      first_fill_utc: '2026-12-11T16:07:00+00:00',
    },
    {
      order_ref: 'ord_tna_2',
      research_id: 'res_b',
      action: 'SELL',
      role: 'reduce',
      qty: 400,
      price: '48.1000',
      first_fill_utc: '2026-12-12T15:00:00+00:00',
    },
    {
      order_ref: 'ord_tna_3',
      research_id: 'res_c',
      action: 'SELL',
      role: 'exit',
      qty: 600,
      price: '46.0000',
      first_fill_utc: '2026-12-14T18:24:00+00:00',
    },
  ]
  const decisions = [
    { research_id: 'res_a', found: true, action: 'BUY', size_pct: '5.0', rationale: '' },
    { research_id: 'res_b', found: true, action: 'SELL', size_pct: null, rationale: '部分獲利了結' },
    { research_id: 'res_c', found: true, action: null, size_pct: null, rationale: null },
  ]

  const rows = buildTimeline(legs, decisions)
  assert.equal(rows[0].text, '買 1,000 @ 47.4800')
  assert.equal(rows[0].decisionLine, 'BUY 5.0%')
  assert.equal(rows[1].roleLabel, '減碼')
  assert.equal(rows[1].arrow, '▼')
  assert.equal(rows[1].decisionLine, 'SELL · 部分獲利了結')
  assert.equal(rows[2].linkable, true)
  assert.equal(rows[2].decisionLine, null)
})

test('buildTimeline handles empty inputs, missing ids, and duplicate order_ref safely', () => {
  assert.deepEqual(buildTimeline(null, null), [])
  assert.deepEqual(buildTimeline([], undefined), [])

  const rows = buildTimeline(
    [
      { order_ref: 'dup', action: 'BUY', role: 'entry', qty: 10, price: '20.00', first_fill_utc: '2026-12-10T15:00:00Z' },
      { order_ref: 'dup', action: 'SELL', role: 'exit', qty: 10, price: '21.00', last_fill_utc: '2026-12-10T16:00:00Z' },
    ],
    [{ research_id: '', found: true, action: 'BUY', size_pct: '3', rationale: 'ignored' }],
  )
  assert.equal(rows.length, 2)
  assert.notEqual(rows[0].key, rows[1].key)
  assert.equal(rows[0].researchId, null)
  assert.equal(rows[0].linkable, false)
  assert.equal(rows[1].timeUtc, '2026-12-10T16:00:00Z')
})
