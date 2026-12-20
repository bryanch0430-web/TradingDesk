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
  assert.equal(m.LEDGER_BROKER_PAPER, 'BROKER_PAPER_LEDGER')
  assert.deepEqual(m.LEDGER_OPTIONS.map((o) => [o.value, o.label]), [
    ['OBSERVED_STRATEGY_LEDGER', '實際成交'],
    ['BROKER_PAPER_LEDGER', '券商 Paper 帳'],
    ['COUNTERFACTUAL_LEDGER', '含 AI 模擬'],
  ])
  for (const o of m.LEDGER_OPTIONS) assert.equal(typeof o.title, 'string', o.value)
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

// ---- backend vocabulary coverage (event_desk orders / risk / ledgers / exits / commissions / tools) ----

const CHIP_TONES = new Set(['ok', 'bad', 'caution', 'waiting', 'neutral', 'up', 'down'])
const assertLabelTone = (map, keys, name) => {
  assert.deepEqual(Object.keys(map).sort(), [...keys].sort(), name)
  for (const k of keys) {
    assert.equal(typeof map[k].label, 'string', `${name}.${k}.label`)
    assert.ok(map[k].label.length > 0, `${name}.${k}.label`)
    assert.ok(CHIP_TONES.has(map[k].tone), `${name}.${k}.tone=${map[k].tone}`)
  }
}

test('every backend order status has a label with a chip tone', async () => {
  const m = await import('../src/labels.js')
  const backend = [
    'PENDING_SEND', 'PRE_SUBMITTED', 'SUBMITTED', 'PARTIALLY_FILLED', 'PENDING_RECONCILE', 'CANCEL_REQUESTED',
    'FILLED', 'CANCELLED', 'REJECTED', 'RECONCILE_NOT_FOUND', 'BLOCKED', 'EXPIRED',
  ]
  for (const st of backend) {
    const meta = m.ORDER_STATUS_LABELS[st]
    assert.ok(meta, st)
    assert.ok(CHIP_TONES.has(meta.tone), st)
  }
  assert.deepEqual(m.ORDER_STATUS_LABELS.CANCEL_REQUESTED, { label: '撤單處理中', tone: 'waiting' })
  // CANCEL_REQUESTED is still working: the detail keeps polling
  assert.equal(m.FINAL_ORDER_STATUSES.has('CANCEL_REQUESTED'), false)
  assert.equal(m.detailPollMs({ status: 'OK', orders: [{ status: 'CANCEL_REQUESTED' }] }), 4000)
  assert.equal(m.orderStatusText('CANCEL_REQUESTED'), '撤單處理中')
  assert.equal(m.orderStatusText('SOMETHING_NEW'), 'SOMETHING_NEW')
  assert.equal(m.orderStatusText(null), '—')
})

test('risk decision statuses and execution policies have labels', async () => {
  const m = await import('../src/labels.js')
  for (const st of ['APPROVED', 'HOLD_NO_ORDER', 'DEFERRED', 'EXPIRED', 'REJECTED', 'BLOCKED', 'DUPLICATE',
    'REJECTED_DUPLICATE_INTENT', 'REPLAY_LOG_ONLY']) {
    assert.ok(m.RISK_STATUS_META[st], st)
    assert.ok(CHIP_TONES.has(m.RISK_STATUS_META[st].tone), st)
  }
  for (const p of ['INTRADAY_LMT', 'EXTENDED_LMT', 'NEXT_SESSION_MOO', 'DEFER_TO_RTH', 'NONE']) {
    assert.equal(typeof m.RISK_POLICY_META[p], 'string', p)
  }
  const r = m.resolveRiskMeta({ action: 'BUY', decision_status: 'REJECTED_DUPLICATE_INTENT', execution_policy: 'DEFER_TO_RTH' }, new Set())
  assert.equal(r.st.label, m.RISK_STATUS_META.REJECTED_DUPLICATE_INTENT.label)
  assert.equal(r.policy, m.RISK_POLICY_META.DEFER_TO_RTH)
})

test('exit incident, reason, resolution, plan source and commission labels', async () => {
  const m = await import('../src/labels.js')
  assertLabelTone(m.EXIT_INCIDENT_STATE_LABELS, [
    'TRIGGERED', 'UNDER_REVIEW', 'ORDER_WORKING', 'PARTIALLY_FILLED', 'HOLD_REASSESS', 'ESCALATED', 'RESOLVED',
  ], 'EXIT_INCIDENT_STATE_LABELS')
  assert.equal(m.EXIT_INCIDENT_STATE_LABELS.ESCALATED.tone, 'bad')
  assert.equal(m.EXIT_INCIDENT_STATE_LABELS.RESOLVED.tone, 'neutral')
  assert.deepEqual(m.EXIT_REASON_LABELS, {
    STOP_LOSS: '停損', TRAILING_STOP: '移動停損', TAKE_PROFIT: '停利', TIME_STOP: '持有期滿', EOD_EXIT: '收盤前出場',
  })
  assert.deepEqual(Object.keys(m.EXIT_RESOLUTION_LABELS).sort(), ['CONDITION_CLEARED', 'POSITION_CLOSED'])
  for (const v of Object.values(m.EXIT_RESOLUTION_LABELS)) assert.equal(typeof v, 'string')
  assert.deepEqual(m.PLAN_SOURCE_LABELS, { entry: '進場計畫', update: '計畫已更新' })
  assertLabelTone(m.COMMISSION_STATUS_LABELS, ['REPORTED', 'ESTIMATED', 'UNAVAILABLE'], 'COMMISSION_STATUS_LABELS')
})

test('labelOf reads string and object maps and falls back to the raw key', async () => {
  const { labelOf, EXIT_REASON_LABELS, COMMISSION_STATUS_LABELS } = await import('../src/labels.js')
  assert.deepEqual(labelOf(EXIT_REASON_LABELS, 'STOP_LOSS'), { label: '停損', tone: 'neutral' })
  assert.deepEqual(labelOf(COMMISSION_STATUS_LABELS, 'ESTIMATED'), COMMISSION_STATUS_LABELS.ESTIMATED)
  assert.deepEqual(labelOf(EXIT_REASON_LABELS, 'NEW_CODE'), { label: 'NEW_CODE', tone: 'neutral' })
  assert.deepEqual(labelOf(EXIT_REASON_LABELS, 'toString'), { label: 'toString', tone: 'neutral' })
  assert.deepEqual(labelOf(EXIT_REASON_LABELS, null), { label: '—', tone: 'neutral' })
  assert.deepEqual(labelOf(null, 'X'), { label: 'X', tone: 'neutral' })
})

test('the five new research tools have TOOL_META entries', async () => {
  const { TOOL_META } = await import('../src/labels.js')
  for (const name of ['get_portfolio_risk', 'get_implied_move', 'get_rebalance_flow', 'get_liquidity', 'get_etf_nav']) {
    assert.equal(typeof TOOL_META[name]?.title, 'string', name)
    assert.equal(typeof TOOL_META[name]?.short, 'string', name)
  }
})

test('liquidity flag and session labels cover the backend values', async () => {
  const { LIQUIDITY_FLAG_LABELS, LIQUIDITY_SESSION_LABELS } = await import('../src/labels.js')
  for (const f of ['WIDE_SPREAD', 'THIN_TOUCH', 'LARGE_VS_ADV', 'NO_ADV', 'NO_LIVE_QUOTE']) {
    assert.equal(typeof LIQUIDITY_FLAG_LABELS[f], 'string', f)
  }
  for (const s of ['PRE', 'RTH', 'POST', 'CLOSED', 'UNKNOWN']) assert.equal(typeof LIQUIDITY_SESSION_LABELS[s], 'string', s)
})

test('runSymbols lists decision symbols then target symbols, deduplicated', async () => {
  const { runSymbols } = await import('../src/labels.js')
  assert.deepEqual(runSymbols({ decisions: [{ symbol: 'SOXL' }, { symbol: 'tna' }, { symbol: 'SOXL' }], target_symbols: ['TNA', 'FAS'] }),
    ['SOXL', 'TNA', 'FAS'])
  assert.deepEqual(runSymbols({ status: 'RUNNING', target_symbols: ['UPRO'] }), ['UPRO'])
  assert.deepEqual(runSymbols({ decisions: [{ symbol: '' }, {}], target_symbols: null }), [])
  assert.deepEqual(runSymbols(null), [])
})

test('planUpdateView shows a HOLD plan request; invalid and null values are explicit', async () => {
  const { planUpdateView } = await import('../src/labels.js')
  assert.equal(planUpdateView({ action: 'HOLD' }), null)
  assert.equal(planUpdateView({ action: 'HOLD', new_holding_days: null, new_stop_pct: null }), null)
  assert.equal(planUpdateView({ action: 'BUY', new_holding_days: 3, new_stop_pct: 2 }), null)
  assert.deepEqual(planUpdateView({ action: 'HOLD', new_holding_days: 3, new_stop_pct: 2.5 }),
    { holdingDays: '3 交易日', stopPct: '2.5%' })
  assert.deepEqual(planUpdateView({ action: 'HOLD', new_holding_days: '<invalid>', new_stop_pct: null }),
    { holdingDays: '無效值（已忽略）', stopPct: '—' })
  assert.deepEqual(planUpdateView({ action: 'HOLD', new_stop_pct: '5' }),
    { holdingDays: '—', stopPct: '無效值（已忽略）' })
  assert.deepEqual(planUpdateView({ action: 'HOLD', new_holding_days: true }),
    { holdingDays: '無效值（已忽略）', stopPct: '—' })
})
