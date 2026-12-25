import { test } from 'node:test'
import assert from 'node:assert/strict'
import {
  heldGroups, leadText, newTriggerIds, outcomeChip, parseSeen, reviewText, seenMarker, tradeLines,
  watchConditionText, watchDistance, watchLevelText, watchPausedText,
} from '../src/triggers.js'
import { symbolsText } from '../src/labels.js'

const w = (condition, distance_pct, extra = {}) => ({ condition, last_price: '40.00', distance_pct, ...extra })

test('watch condition in words', () => {
  assert.equal(watchConditionText({ condition: 'CLOSE_ABOVE', target_price: '1041.5' }), '收盤站上 1,041.5')
  assert.equal(watchConditionText({ condition: 'PCT_MOVE', target_pct: '3' }), '單根漲跌幅 +3%')
  assert.equal(watchConditionText({ condition: 'RECLAIM_VWAP' }), '站回 VWAP')
  assert.equal(watchConditionText({ condition: 'NEW_ONE' }), 'NEW_ONE')
})

test('distance to firing', () => {
  assert.deepEqual(watchDistance(w('CLOSE_ABOVE', '2.50')), { text: '還差 +2.50%', near: false })
  assert.deepEqual(watchDistance(w('CLOSE_BELOW', '-0.50')), { text: '還差 −0.50%', near: true })
  assert.equal(watchDistance(w('BREAK_HIGH', '0.00')).text, '已到價，等下一次檢查')
  assert.equal(watchDistance(w('BREAK_LOW', '1.00')).text, '已到價，等下一次檢查')
  // a reclaim fires on coming back above the line, so a price already above it is not "reached"
  assert.equal(watchDistance(w('RECLAIM_VWAP', '-1.20')).text, '已在線上方 1.20%，要先回落再站回')
  assert.equal(watchDistance(w('RECLAIM_SMA20', '0.30')).near, true)
  assert.equal(watchDistance(w('PCT_MOVE', null, { move_pct: '2.56' })).text, '最近一根 +2.56%')
  assert.equal(watchDistance(w('SQUEEZE_BREAKOUT', null)).text, '看形態，沒有固定價位')
  assert.equal(watchDistance({ condition: 'RECLAIM_VWAP', last_price: null }).text, '還沒有價格')
  assert.equal(watchDistance(undefined).text, '還沒有價格')
  assert.equal(watchLevelText({ level_kind: 'VWAP', level_price: '99.20' }), 'VWAP 99.20')
  assert.equal(watchLevelText({ level_kind: 'VWAP', level_price: null }), null)
})

test('paused watches', () => {
  assert.equal(watchPausedText({ paused: false }), null)
  assert.equal(watchPausedText({ paused: true, expires_before_open: false }), '非盤中，開盤後才檢查')
  assert.equal(watchPausedText({ paused: true, expires_before_open: true }), '開盤前就會到期，不會再檢查')
})

test('next review', () => {
  const review = { due_utc: '2026-12-28T15:00:00+00:00', due_now: false, will_run: true }
  assert.equal(reviewText({ policy_on: true, review }), '下次總覽：12-28 23:00（台北）')
  assert.match(reviewText({ policy_on: true, review: { ...review, will_run: false } }), /有待審訊號或持倉才會執行/)
  assert.match(reviewText({ policy_on: true, review: { ...review, due_now: true } }), /總覽時間已到/)
  assert.match(reviewText({ policy_on: false }), /觸發分級已關閉/)
  assert.equal(reviewText(null), '無法讀取下次總覽')
  assert.deepEqual(heldGroups([{ type: 'NEWS' }, { type: 'KLINE_ALERT' }, { type: 'KLINE_ALERT' }]), [['日線形態警示', 2], ['一般媒體新聞', 1]])
})

test('lead sentence says plainly when nothing is active and when the market is closed', () => {
  const closed = { session: 'CLOSED', next_rth_open_utc: '2026-12-28T14:30:00+00:00' }
  assert.equal(leadText({ watches: [], running: [], held_back: { count: 0 }, market: closed }), '現在不是盤中時段，12-28 22:30（台北）開盤。目前沒有生效中的觸發。')
  assert.equal(leadText({ watches: [], running: [], held_back: { count: 0 }, market: { session: 'RTH' } }), '目前沒有生效中的觸發。')
  const busy = { watches: [{ paused: false }], running: [{ suspect: false }], held_back: { count: 3 }, market: { session: 'RTH' } }
  assert.equal(leadText(busy), 'AI 正在研究，1 個追蹤器監看中，3 則訊號等待下次總覽。')
  assert.match(leadText(busy, { workerDown: true }), /1 個追蹤器等待中/)
  assert.doesNotMatch(leadText({ ...busy, running: [{ suspect: true }] }), /正在研究/)
  assert.equal(leadText({ watches: [], running: [], held_back: { count: 2 }, market: { session: 'RTH' } }), '沒有生效中的追蹤器，2 則訊號等待下次總覽。')
  assert.equal(leadText(null), '')
})

test('outcomes', () => {
  const bought = { code: 'ORDERED', trades: [{ symbol: 'SOXL', action: 'BUY', state: 'ORDERED', order_status: 'FILLED', reason: null }] }
  assert.deepEqual(outcomeChip(bought), { label: '已下單：買入', tone: 'ok' })
  assert.deepEqual(tradeLines(bought), [{ text: '買入 SOXL：完全成交', reason: null }])
  const veto = { code: 'REFUSED', trades: [{ symbol: 'SOXS', action: 'HOLD', state: 'REFUSED', reason: 'risk review veto: x' }] }
  assert.equal(outcomeChip(veto).label, '提案被擋下')
  assert.deepEqual(tradeLines(veto), [{ text: 'SOXS 的交易提案被擋下', reason: 'risk review veto: x' }])
  assert.equal(tradeLines({ trades: [{ symbol: 'TNA', action: 'SELL', state: 'REFUSED', reason: 'r' }] })[0].text, '想賣出 TNA，被擋下')
  assert.equal(outcomeChip({ code: 'FAILED', status: 'TIMEOUT' }).label, '研究逾時')
  assert.equal(outcomeChip({ code: 'FAILED' }).label, '研究失敗')
  assert.equal(outcomeChip(undefined).label, '—')
  assert.deepEqual(tradeLines(undefined), [])
})

const t = (id, at) => ({ event_id: id, received_utc: `2026-12-24T17:0${at}:00+00:00` })

test('what is new since the last time it was marked read', () => {
  const data = { checked_utc: '2026-12-24T17:09:00+00:00', latest: [t('b', 2), t('a', 1)] }
  assert.deepEqual(newTriggerIds(data.latest, null), []) // first visit
  const seen = seenMarker(data)
  assert.deepEqual(newTriggerIds(data.latest, seen), [])
  assert.deepEqual(newTriggerIds([t('d', 3), t('c', 2), ...data.latest], seen), ['d', 'c']) // c came in the same second as b
  assert.deepEqual(newTriggerIds([t('e', 8)], seenMarker({ ...data, latest: [] })), []) // empty list: read up to the server clock
  assert.equal(seenMarker({}), null)
  assert.deepEqual(parseSeen(JSON.stringify(seen)), seen)
  for (const bad of [null, '', '{', '1', '{"at":"x"}']) assert.equal(parseSeen(bad), null)
})

test('a long list of funds is cut', () => {
  assert.equal(symbolsText(['SOXL', 'SOXS']), 'SOXL、SOXS')
  assert.equal(symbolsText(['A', 'B', 'C', 'D', 'E']), 'A、B、C 等 5 檔')
  assert.equal(symbolsText([]), '—')
})
