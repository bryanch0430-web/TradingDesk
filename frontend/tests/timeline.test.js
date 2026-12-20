import { test } from 'node:test'
import assert from 'node:assert/strict'
import { buildTimeline, ACTIVE_ORDER_STATUSES, isActiveOrderStatus } from '../src/event_desk/trades/timeline.js'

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

const SIM_LEGS = [
  { order_ref: 'a', action: 'BUY', role: 'entry', qty: 79, price: '40.21', first_fill_utc: '2026-12-15T16:43:00+00:00' },
  { order_ref: 'b', action: 'SELL', role: 'exit', qty: 79, price: '39.99', simulated: true, research_id: 'r9', first_fill_utc: '2026-12-15T20:50:00+00:00' },
]

test('buildTimeline marks simulated exit', () => {
  const rows = buildTimeline(SIM_LEGS, [{ research_id: 'r9', found: true, action: 'SELL' }], { uncounted: [], still_held_qty: '0' })
  assert.equal(rows[0].badge, undefined)
  assert.equal(rows[1].badge, '系統關閉 · AI 模擬補登')
  assert.equal(rows[1].linkText, '決策詳情（模擬）')
  assert.equal(rows.length, 2)
})

test('buildTimeline adds uncounted real sell row', () => {
  const bf = { uncounted: [{ fill_id: 'f1', qty: 79, price: '40.30', fill_utc: '2026-12-16T14:30:00+00:00' }], still_held_qty: '0' }
  const rows = buildTimeline(SIM_LEGS, [], bf)
  assert.equal(rows.length, 3)
  assert.equal(rows[2].roleLabel, '實際平倉（系統恢復後）· 不計入損益')
  assert.equal(rows[2].counted, false)
  assert.equal(rows[2].text, '賣 79 @ 40.30')
})

test('buildTimeline still-held row', () => {
  const rows = buildTimeline(SIM_LEGS, [], { uncounted: [], still_held_qty: '79', close_status: 'SUBMITTED' })
  const last = rows[rows.length - 1]
  assert.equal(last.roleLabel, '實際仍持有 79 股，待平倉')
  assert.equal(last.note, '已排程於下次開盤平倉')
  const rows2 = buildTimeline(SIM_LEGS, [], { uncounted: [], still_held_qty: '79' })
  assert.equal(rows2[rows2.length - 1].note, undefined)
})

test('buildTimeline without backfill unchanged', () => {
  const rows = buildTimeline(SIM_LEGS.slice(0, 1), [])
  assert.equal(rows.length, 1)
  assert.equal(rows[0].badge, undefined)
})

const bfBase = { uncounted: [], still_held_qty: '0' }

test('buildTimeline orders rows, missing time last, still-held final', () => {
  const legs = [
    { order_ref: 'x', action: 'SELL', role: 'exit', qty: 1, price: '2', simulated: true, first_fill_utc: '2026-12-15T20:00:00+00:00' },
    { order_ref: 'n', action: 'BUY', role: 'entry', qty: 1, price: '1' },
    { order_ref: 'e', action: 'BUY', role: 'entry', qty: 1, price: '1', first_fill_utc: '2026-12-15T15:00:00+00:00' },
  ]
  const bf = { ...bfBase, still_held_qty: '5', uncounted: [{ fill_id: 'u', qty: 1, price: '3', fill_utc: '2026-12-15T18:00:00+00:00' }] }
  const rows = buildTimeline(legs, [], bf)
  assert.deepEqual(rows.map((r) => r.key), ['e', 'uncounted|u', 'x', 'n', 'backfill|still_held'])
  assert.equal(rows[4].stillHeld, true)
  assert.equal(rows[4].arrow, '')
})

test('buildTimeline still_held_qty guard', () => {
  for (const v of ['0', '0.00', null, 'N/A', '-3', '']) {
    const rows = buildTimeline(SIM_LEGS, [], { ...bfBase, still_held_qty: v })
    assert.equal(rows.length, 2, String(v))
  }
  const rows = buildTimeline(SIM_LEGS, [], { ...bfBase, still_held_qty: ' 79 ' })
  assert.equal(rows[2].roleLabel, '實際仍持有 79 股，待平倉')
})

test('buildTimeline scheduled note only for active order status', () => {
  for (const st of ['PENDING_SEND', 'PRE_SUBMITTED', 'SUBMITTED', 'PARTIALLY_FILLED']) {
    const r = buildTimeline(SIM_LEGS, [], { ...bfBase, still_held_qty: '3', close_status: st })
    assert.equal(r[2].note, '已排程於下次開盤平倉', st)
  }
  for (const st of ['FILLED', 'CANCELLED', null]) {
    const r = buildTimeline(SIM_LEGS, [], { ...bfBase, still_held_qty: '3', close_status: st })
    assert.equal(r[2].note, undefined, String(st))
  }
})

test('buildTimeline close note follows the close order tif (R36)', () => {
  for (const st of ['PENDING_SEND', 'SUBMITTED', 'PARTIALLY_FILLED']) {
    const day = buildTimeline(SIM_LEGS, [], { ...bfBase, still_held_qty: '3', close_status: st, close_tif: 'DAY' })
    assert.equal(day[2].note, '平倉單已送出', st)
    const opg = buildTimeline(SIM_LEGS, [], { ...bfBase, still_held_qty: '3', close_status: st, close_tif: 'OPG' })
    assert.equal(opg[2].note, '已排程於下次開盤平倉', st)
  }
  const old = buildTimeline(SIM_LEGS, [], { ...bfBase, still_held_qty: '3', close_status: 'SUBMITTED' })
  assert.equal(old[2].note, '已排程於下次開盤平倉')
  const done = buildTimeline(SIM_LEGS, [], { ...bfBase, still_held_qty: '3', close_status: 'CANCELLED', close_tif: 'DAY' })
  assert.equal(done[2].note, undefined)
})

test('buildTimeline reason line on simulated exit', () => {
  const rows = buildTimeline(SIM_LEGS, [], {
    ...bfBase, reason_code: 'EOD_EXIT',
    gap_start_utc: '2026-12-15T18:10:53+00:00', gap_end_utc: '2026-12-16T04:54:07+00:00',
  })
  assert.match(rows[1].reasonLine, /^原因：收盤前出場（EOD_EXIT），系統 .+ 至 .+ 關閉$/)
  assert.equal(rows[0].reasonLine, undefined)
})

test('buildTimeline empty legs with backfill still returns backfill rows', () => {
  const rows = buildTimeline([], [], { ...bfBase, still_held_qty: '2' })
  assert.equal(rows.length, 1)
  assert.equal(rows[0].stillHeld, true)
  assert.deepEqual(buildTimeline([], [], null), [])
})

test('buildTimeline uncounted keys fall back to index and are unique', () => {
  const u = { qty: 1, price: '1', fill_utc: '2026-12-16T14:30:00+00:00' }
  const rows = buildTimeline(SIM_LEGS, [], { ...bfBase, uncounted: [u, u, { ...u, fill_id: 'same' }, { ...u, fill_id: 'same' }] })
  const keys = rows.map((r) => r.key)
  assert.equal(new Set(keys).size, keys.length)
})

test('buildTimeline non-backfill rows have exact legacy shape', () => {
  const rows = buildTimeline([SIM_LEGS[0]], [])
  assert.deepEqual(rows, [{
    key: 'a', timeUtc: '2026-12-15T16:43:00+00:00', roleLabel: '進場', arrow: '▲',
    text: '買 79 @ 40.21', decisionLine: null, researchId: null, linkable: false,
  }])
})

test('buildTimeline simulated leg without matching decision is not linkable', () => {
  const rows = buildTimeline(SIM_LEGS, [], bfBase)
  assert.equal(rows[1].linkable, false)
  assert.equal(rows[1].badge, '系統關閉 · AI 模擬補登')
})

test('ACTIVE_ORDER_STATUSES is the backend active set (PENDING_RECONCILE and CANCEL_REQUESTED included)', () => {
  assert.deepEqual([...ACTIVE_ORDER_STATUSES].sort(), [
    'CANCEL_REQUESTED', 'PARTIALLY_FILLED', 'PENDING_RECONCILE', 'PENDING_SEND', 'PRE_SUBMITTED', 'SUBMITTED',
  ])
  for (const st of ['FILLED', 'CANCELLED', 'REJECTED', 'RECONCILE_NOT_FOUND', 'BLOCKED', 'EXPIRED', null, undefined, '']) {
    assert.equal(isActiveOrderStatus(st), false, String(st))
  }
  assert.equal(isActiveOrderStatus('CANCEL_REQUESTED'), true)
  assert.equal(isActiveOrderStatus('PENDING_RECONCILE'), true)
})

test('buildTimeline close note also shows for PENDING_RECONCILE and CANCEL_REQUESTED', () => {
  for (const st of ['PENDING_RECONCILE', 'CANCEL_REQUESTED']) {
    const day = buildTimeline(SIM_LEGS, [], { ...bfBase, still_held_qty: '3', close_status: st, close_tif: 'DAY' })
    assert.equal(day[2].note, '平倉單已送出', st)
    const opg = buildTimeline(SIM_LEGS, [], { ...bfBase, still_held_qty: '3', close_status: st, close_tif: 'OPG' })
    assert.equal(opg[2].note, '已排程於下次開盤平倉', st)
  }
})
