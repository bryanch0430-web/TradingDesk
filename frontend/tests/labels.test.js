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
  assert.equal(m.BACKFILL_NOTE, '含 AI 模擬補登；與 IBKR 帳戶淨值不同')
  assert.equal(m.DECISION_SIM, '決策詳情（模擬）')
})
