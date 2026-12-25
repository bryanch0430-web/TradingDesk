import { test } from 'node:test'
import assert from 'node:assert/strict'
import { checkRows, deskVerdict, durationText, isWorkerDown, marketText, oldBrokerBadge, shortTaipei } from '../src/deskStatus.js'

const UP = { downSince: null, lastOkAt: 1 }
const check = (id, state, code, extra = {}) => ({ id, state, code, ...extra })
const healthy = [
  check('database', 'ok', 'READABLE'),
  check('worker', 'ok', 'RUNNING', { age_seconds: 6, loop_age_seconds: 9 }),
  check('broker', 'ok', 'CONNECTED', { age_seconds: 9 }),
  check('reconcile', 'ok', 'MATCHED', { age_seconds: 9 }),
  check('prices', 'idle', 'MARKET_CLOSED'),
  check('ai', 'ok', 'LAST_RUN_OK', { age_seconds: 7200 }),
]
const swap = (...rows) => healthy.map((c) => rows.find((r) => r.id === c.id) || c)
const verdict = (checks, res = {}, health = UP, nowMs = 0) => deskVerdict({ res: { data: checks ? { checks } : null, ...res }, health, nowMs })

test('durations', () => {
  assert.deepEqual([0, 59, 60, 3599, 7200, 200000].map(durationText), ['0 秒', '59 秒', '1 分鐘', '59 分鐘', '2 小時', '2 天'])
  assert.deepEqual([null, undefined, -1, NaN, '5'].map(durationText), [null, null, null, null, null])
  assert.equal(shortTaipei('2026-12-28T14:30:00+00:00'), '12-28 22:30')
  assert.equal(shortTaipei(null), null)
})

test('a healthy desk on a closed market is ok, not a warning', () => {
  assert.deepEqual(verdict(healthy), { kind: 'ok', tone: 'ok', text: '系統正常' })
  assert.equal(checkRows({ checks: healthy }).find((r) => r.id === 'prices').text, '非盤中時段，不需更新')
})

test('API down, API up with a dead worker, and an old API are three different messages', () => {
  const dead = swap(check('worker', 'bad', 'NO_HEARTBEAT', { age_seconds: 7300 }), check('broker', 'unknown', 'SNAPSHOT_OLD', { age_seconds: 7300 }))
  assert.deepEqual(verdict(dead), { kind: 'worker-down', tone: 'bad', text: '後台程式沒有在運作，最後心跳 2 小時前' })
  assert.equal(isWorkerDown({ checks: dead }), true)
  assert.equal(isWorkerDown(null), false)

  const down = { downSince: 1000, lastOkAt: 500 }
  assert.equal(verdict(healthy, { error: 'HTTP 500', errorStatus: 500 }, down, 5000).kind, 'ok') // one missed answer
  assert.equal(verdict(healthy, { error: 'HTTP 500', errorStatus: 500 }, down, 11000).kind, 'api-down')
  assert.equal(verdict(null, { error: 'Failed to fetch' }, down, 1000).text, '連不上交易台 API') // nothing loaded yet: say so at once
  assert.equal(verdict(null, { error: 'HTTP 404', errorStatus: 404 }).kind, 'api-old')
  assert.equal(verdict(null).kind, 'loading')
})

test('other problems: one is spelled out, several are counted, the worst sets the tone', () => {
  const one = verdict(swap(check('ai', 'warn', 'LAST_RUN_FAILED', { last_status: 'TIMEOUT', age_seconds: 60, failures_in_a_row: 1, last_error: 'no answer' })))
  assert.deepEqual([one.tone, one.text], ['caution', 'AI 研究：上次研究沒有完成：研究逾時（1 分鐘前）。no answer'])
  const two = verdict(swap(check('broker', 'bad', 'DISCONNECTED', { age_seconds: 5 }), check('prices', 'bad', 'STALE', { age_seconds: 1000 })))
  assert.deepEqual([two.tone, two.text], ['bad', '2 項需要注意：券商連線、行情資料'])
  assert.equal(verdict([check('database', 'bad', 'UNREADABLE')]).text, '資料庫：讀不到資料庫')
})

test('an unknown code or a failed check never crashes a row', () => {
  const rows = checkRows({ checks: [check('ai', 'warn', 'BRAND_NEW'), check('prices', 'unknown', 'CHECK_FAILED', { error: 'KeyError' }), check('future', 'ok', 'X'), null] })
  assert.deepEqual(rows.map((r) => [r.id, r.tone, r.text]), [['ai', 'caution', 'BRAND_NEW'], ['prices', 'caution', '檢查失敗（KeyError）']])
  assert.deepEqual(checkRows(null), [])
})

test('market line', () => {
  assert.equal(marketText({ session: 'CLOSED', next_rth_open_utc: '2026-12-28T14:30:00+00:00' }), '休市，12-28 22:30 開盤')
  assert.equal(marketText({ session: 'RTH', rth_close_utc: '2026-12-28T21:00:00+00:00' }), '盤中，12-29 05:00 收盤')
  assert.equal(marketText(null), null)
})

test('the broker badge does not claim a connection from an old snapshot', () => {
  const o = { connection_status: 'CONNECTED', checked_utc: '2026-12-24T21:30:00+00:00', snapshot_taken_utc: '2026-12-24T19:11:34+00:00' }
  assert.equal(oldBrokerBadge(o), 'IBKR Paper 連線狀態不明（最後紀錄 2 小時前）')
  assert.equal(oldBrokerBadge({ ...o, snapshot_taken_utc: '2026-12-24T21:29:40+00:00' }), null)
  assert.equal(oldBrokerBadge({ ...o, snapshot_taken_utc: null }), null)
  assert.equal(oldBrokerBadge(null), null)
})
