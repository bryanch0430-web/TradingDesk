import { test } from 'node:test'
import assert from 'node:assert/strict'
import {
  FINAL_ORDER_STATUSES,
  ORDER_STATUS_LABELS,
  CROWDING_LABELS,
  BIAS_LABELS,
  TRIGGER_LABELS,
  OUTCOME_LABELS,
  MARKER_META,
  TRADE_STATUS,
  LEG_ROLE,
  reasonText,
  detailPollMs,
  countArrivals,
  watchTargetText,
} from '../src/labels.js'

test('FINAL_ORDER_STATUSES contains expected terminal statuses', () => {
  for (const status of [
    'FILLED',
    'CANCELLED',
    'INACTIVE',
    'REJECTED',
    'EXPIRED',
    'RECONCILE_NOT_FOUND',
    'BLOCKED',
  ]) {
    assert.equal(FINAL_ORDER_STATUSES.has(status), true)
  }
  assert.equal(FINAL_ORDER_STATUSES.has('PENDING_RECONCILE'), false)
  assert.equal(FINAL_ORDER_STATUSES.has('SUBMITTED'), false)
})

test('detailPollMs returns 4000 for RUNNING detail', () => {
  assert.equal(detailPollMs({ status: 'RUNNING', orders: [] }), 4000)
  assert.equal(detailPollMs({ status: 'running', orders: [{ status: 'FILLED' }] }), 4000)
})

test('detailPollMs returns 4000 for SUBMITTED order', () => {
  assert.equal(detailPollMs({ status: 'OK', orders: [{ status: 'SUBMITTED' }] }), 4000)
  assert.equal(
    detailPollMs({ status: 'OK', orders: [{ status: 'PENDING_RECONCILE' }, { status: 'SUBMITTED' }] }),
    4000,
  )
})

test('detailPollMs returns 30000 for PENDING_RECONCILE only', () => {
  assert.equal(detailPollMs({ status: 'OK', orders: [{ status: 'PENDING_RECONCILE' }] }), 30000)
  assert.equal(detailPollMs({ status: 'OK', orders: [{ status: 'pending_reconcile' }] }), 30000)
  assert.equal(
    detailPollMs({ status: 'OK', orders: [{ status: 'FILLED' }, { status: 'PENDING_RECONCILE' }] }),
    30000,
  )
})

test('detailPollMs returns 0 for blocked (lower case) and other final orders', () => {
  assert.equal(detailPollMs({ status: 'OK', orders: [{ status: 'blocked' }] }), 0)
  assert.equal(
    detailPollMs({
      status: 'OK',
      orders: [
        { status: 'FILLED' },
        { status: 'CANCELLED' },
        { status: 'INACTIVE' },
        { status: 'REJECTED' },
        { status: 'EXPIRED' },
        { status: 'RECONCILE_NOT_FOUND' },
        { status: 'BLOCKED' },
      ],
    }),
    0,
  )
  assert.equal(detailPollMs({ status: 'OK', orders: [] }), 0)
})

test('detailPollMs returns 0 for null or missing detail', () => {
  assert.equal(detailPollMs(null), 0)
  assert.equal(detailPollMs(undefined), 0)
})

test('countArrivals handles top, third, absent, and null', () => {
  const items = [
    { research_id: 'r-3' },
    { research_id: 'r-2' },
    { research_id: 'r-1' },
  ]
  assert.equal(countArrivals(items, 'r-3'), 0)
  assert.equal(countArrivals(items, 'r-1'), 2)
  assert.equal(countArrivals(items, 'r-999'), 0)
  assert.equal(countArrivals(items, null), 0)
  assert.equal(countArrivals(null, 'r-3'), 0)
  assert.equal(countArrivals([], 'r-3'), 0)
})

test('watchTargetText formats target price and target pct', () => {
  assert.equal(
    watchTargetText({ symbol: 'TNA', timeframe: '5m', condition: 'ABOVE', target_price: '47.5' }),
    'TNA [5m] ABOVE 47.5',
  )
  assert.equal(
    watchTargetText({ symbol: 'TNA', timeframe: '5m', condition: 'ABOVE', target_pct: '2' }),
    'TNA [5m] ABOVE 2%',
  )
  assert.equal(
    watchTargetText({ symbol: 'FAZ', timeframe: '1h', condition: 'BREAKOUT' }),
    'FAZ [1h] BREAKOUT',
  )
  assert.equal(
    watchTargetText({ timeframe: '5m', condition: 'BELOW', target_price: '1200.5' }),
    '[5m] BELOW 1,200.5',
  )
  assert.equal(watchTargetText(null), '—')
})

test('ORDER_STATUS_LABELS covers every FINAL_ORDER_STATUSES key and PENDING_RECONCILE', () => {
  for (const status of [...FINAL_ORDER_STATUSES, 'PENDING_RECONCILE']) {
    const entry = ORDER_STATUS_LABELS[status]
    assert.ok(entry, `Missing ORDER_STATUS_LABELS entry for ${status}`)
    assert.equal(typeof entry.label, 'string')
    assert.ok(entry.label.length > 0)
    assert.equal(typeof entry.tone, 'string')
  }
})

test('shared label maps expose expected entries', () => {
  for (const key of ['CROWDED_LONG', 'ELEVATED_LONG', 'WASHED_OUT', 'LIGHT_LONG', 'NEUTRAL']) {
    assert.ok(CROWDING_LABELS[key]?.label)
    assert.ok(CROWDING_LABELS[key]?.tone)
  }
  for (const key of ['BULL', 'UP', 'BEAR', 'DOWN', 'NEUTRAL', 'MIXED', 'UNKNOWN']) {
    assert.ok(BIAS_LABELS[key]?.tone)
  }
  assert.equal(TRIGGER_LABELS.NEWS, '新聞即時觸發')
  assert.equal(OUTCOME_LABELS.RUNNING.tone, 'waiting')
  assert.equal(MARKER_META.AI_DECISION.glyph, '■')
  assert.deepEqual(MARKER_META.FILL_BUY, { label: '買進成交', color: 'var(--up)', glyph: '▲' })
  assert.deepEqual(MARKER_META.FILL_SELL, { label: '賣出成交', color: 'var(--down)', glyph: '▼' })
})

test('TRADE_STATUS and LEG_ROLE expose expected labels', () => {
  assert.deepEqual(TRADE_STATUS, {
    OPEN: '持倉中',
    CLOSED: '已平倉',
    INCOMPLETE: '紀錄不完整',
  })
  assert.deepEqual(LEG_ROLE, {
    entry: '進場',
    add: '加碼',
    reduce: '減碼',
    exit: '出場',
  })
})

test('reasonText translates known codes, NO_CLOSE/STALE_MARK patterns, and preserves unknown codes', () => {
  assert.equal(reasonText('NO_MARK'), '缺少即時價格')
  assert.equal(reasonText('SELL_EXCEEDS_POSITION'), '賣出數量超過持倉（成交紀錄不完整）')
  assert.equal(reasonText('NO_CLOSE:TNA:2026-12-11'), 'TNA 2026-12-11 缺少收盤價')
  assert.equal(reasonText('NO_CACHED_BARS'), '沒有快取的 K 線資料')
  assert.equal(reasonText('STALE_MARK:TNA'), 'TNA 今日價格尚未更新')
  assert.equal(reasonText('QTY_MISMATCH'), '持倉數量與券商紀錄不符')
  assert.equal(reasonText('BAD_FILL_TIME'), '有成交時間無法解析，已略過')
  assert.equal(reasonText('UNKNOWN_CODE'), 'UNKNOWN_CODE')
})

test('labels export exact backfill copy', async () => {
  const m = await import('../src/labels.js')
  assert.equal(m.BACKFILL_LABEL, '系統關閉 · AI 模擬補登')
  assert.equal(m.BACKFILL_UNCOUNTED, '實際平倉（系統恢復後）· 不計入損益')
  assert.equal(m.backfillStillHeld('79'), '實際仍持有 79 股，待平倉')
  assert.equal(m.BACKFILL_CLOSE_SCHEDULED, '已排程於下次開盤平倉')
  assert.equal(m.BACKFILL_CLOSE_SENT, '平倉單已送出')
  assert.equal(m.BACKFILL_NOTE, '含 AI 模擬補登；與 IBKR 帳戶淨值不同')
  assert.equal(m.DECISION_SIM, '決策詳情（模擬）')
})

test('labels export the trades ledger switch copy and API values', async () => {
  const m = await import('../src/labels.js')
  assert.equal(m.LEDGER_OBSERVED, 'OBSERVED_STRATEGY_LEDGER')
  assert.equal(m.LEDGER_COUNTERFACTUAL, 'COUNTERFACTUAL_LEDGER')
  assert.deepEqual(m.LEDGER_OPTIONS.map((o) => [o.value, o.label]), [
    ['OBSERVED_STRATEGY_LEDGER', '實際成交'],
    ['COUNTERFACTUAL_LEDGER', '含 AI 模擬'],
  ])
  assert.deepEqual(Object.keys(m.SIMULATED_EXCLUSION_LABELS).sort(), [
    'BAD_SIMULATED_ROW_VALUES',
    'DECISION_UTC_AFTER_FILL_UTC',
    'DECISION_UTC_MISSING',
  ])
})

// ---- final review R30: downtime backfill shown distinctly outside 交易紀錄 ----

test('exitReasonText maps exit rule codes to Chinese and keeps the code', async () => {
  const { exitReasonText } = await import('../src/labels.js')
  assert.equal(exitReasonText('EOD_EXIT'), '收盤前出場（EOD_EXIT）')
  assert.equal(exitReasonText('STOP_LOSS'), '停損（STOP_LOSS）')
  assert.equal(exitReasonText('TRAILING_STOP'), '移動停損（TRAILING_STOP）')
  assert.equal(exitReasonText('TAKE_PROFIT'), '停利（TAKE_PROFIT）')
  assert.equal(exitReasonText('TIME_STOP'), '持有期滿（TIME_STOP）')
  assert.equal(exitReasonText('STOP'), 'STOP')
  assert.equal(exitReasonText(''), '')
  assert.equal(exitReasonText(null), '')
  assert.equal(exitReasonText('toString'), 'toString')
})

test('isBackfillDecision uses trigger_source or is_backfill', async () => {
  const { isBackfillDecision } = await import('../src/labels.js')
  assert.equal(isBackfillDecision({ trigger_source: 'downtime_backfill' }), true)
  assert.equal(isBackfillDecision({ trigger_source: 'exit_monitor', is_backfill: true }), true)
  assert.equal(isBackfillDecision({ trigger_source: 'exit_monitor', is_replay: true }), false)
  assert.equal(isBackfillDecision(null), false)
})

test('markerMeta draws backfill AI decisions, simulated and uncounted SELLs distinctly', async () => {
  const { markerMeta, markerVariant, BACKFILL_LABEL, BACKFILL_UNCOUNTED } = await import('../src/labels.js')
  assert.equal(markerVariant({ kind: 'AI_DECISION' }), 'AI_DECISION')
  assert.deepEqual(markerMeta({ kind: 'AI_DECISION' }), MARKER_META.AI_DECISION)
  const bf = markerMeta({ kind: 'AI_DECISION', is_backfill: true })
  assert.equal(markerVariant({ kind: 'AI_DECISION', is_backfill: true }), 'AI_DECISION_BACKFILL')
  assert.ok(bf.label.startsWith(BACKFILL_LABEL))
  assert.notEqual(bf.glyph, MARKER_META.AI_DECISION.glyph)
  assert.notEqual(bf.color, MARKER_META.AI_DECISION.color)
  const sim = markerMeta({ kind: 'FILL_SELL', simulated: true })
  assert.ok(sim.label.startsWith(BACKFILL_LABEL))
  assert.notEqual(sim.glyph, MARKER_META.FILL_SELL.glyph)
  const unc = markerMeta({ kind: 'FILL_SELL', counted: false })
  assert.equal(unc.label, BACKFILL_UNCOUNTED)
  assert.notEqual(unc.color, MARKER_META.FILL_SELL.color)
  assert.deepEqual(markerMeta({ kind: 'FILL_SELL' }), MARKER_META.FILL_SELL)
  assert.deepEqual(markerMeta({ kind: 'NOPE' }), { label: 'NOPE', color: 'var(--text-dim)', glyph: '●' })
  // the chart's kind filters stay the live kinds only
  assert.equal(Object.hasOwn(MARKER_META, 'AI_DECISION_BACKFILL'), false)
})

test('tradeStatusView: an open trade under a running downtime backfill reads AI 模擬補登中', async () => {
  const { tradeStatusView, BACKFILL_RUNNING } = await import('../src/labels.js')
  assert.equal(BACKFILL_RUNNING, 'AI 模擬補登中')
  assert.deepEqual(tradeStatusView({ status: 'OPEN', backfill_running: true }), { label: 'AI 模擬補登中', tone: 'waiting', running: true })
  assert.deepEqual(tradeStatusView({ status: 'OPEN' }), { label: '持倉中', tone: 'waiting', running: false })
  assert.deepEqual(tradeStatusView({ status: 'OPEN', backfill_running: false }), { label: '持倉中', tone: 'waiting', running: false })
  // only an open trade can still be backfilled: a closed one keeps its own status
  assert.deepEqual(tradeStatusView({ status: 'CLOSED', backfill_running: true }), { label: '已平倉', tone: 'neutral', running: false })
  assert.deepEqual(tradeStatusView({ status: 'INCOMPLETE' }), { label: '紀錄不完整', tone: 'caution', running: false })
  assert.deepEqual(tradeStatusView({ status: 'WEIRD' }), { label: 'WEIRD', tone: 'neutral', running: false })
  assert.deepEqual(tradeStatusView(null), { label: '—', tone: 'neutral', running: false })
})
