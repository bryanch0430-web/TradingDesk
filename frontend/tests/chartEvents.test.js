import { test } from 'node:test'
import assert from 'node:assert/strict'
import {
  buildEvents,
  placeEvents,
  eventText,
  eventStatusMeta,
  eventTypeMeta,
  registerEventType,
  splitEventRows,
} from '../src/event_desk/chart/events.js'
import { watchStatusMeta, WATCH_RELATION } from '../src/labels.js'

const NOTE = 'RTH re-check: NEWS_MOMENTUM needs live 5m VWAP and bias; preloaded 5m bar is from 2026-12-16 20:55 UTC (stale)'
const WATCHES = [
  {
    watch_id: 'kw_2', symbol: 'SOXL', timeframe: '5m', condition: 'RECLAIM_VWAP', target_price: null, target_pct: null,
    note: NOTE, status: 'ACTIVE', effective_status: 'ACTIVE', source_research_id: 'res_9',
    created_utc: '2026-12-17T14:40:00+00:00', expires_utc: '2026-12-17T20:40:00+00:00',
  },
  {
    watch_id: 'kw_1', symbol: 'SOXL', timeframe: '5m', condition: 'CLOSE_ABOVE', target_price: '31.5', note: '',
    status: 'TRIGGERED', effective_status: 'TRIGGERED', created_utc: '2026-12-17T14:32:00+00:00',
    expires_utc: '2026-12-17T20:32:00+00:00', triggered_utc: '2026-12-17T15:01:00+00:00', trigger_price: '31.62',
  },
  { watch_id: 'kw_0', symbol: 'SOXL', timeframe: '1h', condition: 'CLOSE_BELOW', target_pct: '2', status: 'ACTIVE', effective_status: 'EXPIRED', created_utc: '2026-12-10T14:00:00+00:00' },
]

test('buildEvents maps a KLINE_WATCH to the generic shape, oldest first, numbered', () => {
  const evs = buildEvents({ KLINE_WATCH: WATCHES })
  assert.deepEqual(evs.map((e) => [e.n, e.id, e.status, e.active]), [
    [1, 'KLINE_WATCH:kw_0', 'EXPIRED', false],
    [2, 'KLINE_WATCH:kw_1', 'TRIGGERED', false],
    [3, 'KLINE_WATCH:kw_2', 'ACTIVE', true],
  ])
  const e = evs[2]
  assert.equal(e.type, 'KLINE_WATCH')
  assert.equal(e.timeframe, '5m')
  assert.equal(e.label, 'RECLAIM_VWAP')
  assert.equal(e.detail, NOTE)
  assert.equal(e.timeUtc, '2026-12-17T14:40:00+00:00')
  assert.equal(e.researchId, 'res_9')
  assert.equal(eventText(e), `[5m] RECLAIM_VWAP · ${NOTE}`)
  assert.equal(eventText(evs[1]), '[5m] CLOSE_ABOVE 31.5')
  assert.equal(eventText(evs[0]), '[1h] CLOSE_BELOW 2%')
  assert.deepEqual(evs[1].extras.map((x) => x.label), ['觸發', '觸發價', '到期'])
})

test('buildEvents ignores unknown types, bad rows and missing sources', () => {
  assert.deepEqual(buildEvents(null), [])
  assert.deepEqual(buildEvents({ NOPE: [{ a: 1 }], KLINE_WATCH: [null, {}, 'x'] }), [])
  assert.deepEqual(buildEvents({ KLINE_WATCH: null }), [])
})

test('status falls back to the stored status and unknown statuses are shown as is', () => {
  const [e] = buildEvents({ KLINE_WATCH: [{ watch_id: 'w', status: 'ACTIVE', created_utc: '2026-12-17T14:40:00+00:00' }] })
  assert.equal(e.active, true)
  assert.deepEqual(eventStatusMeta(e), { label: '追蹤中', tone: 'waiting' })
  assert.deepEqual(watchStatusMeta('TRIGGERED'), { label: '已觸發', tone: 'ok' })
  assert.deepEqual(watchStatusMeta('CANCELLED'), { label: '已取消', tone: 'neutral' })
  assert.deepEqual(watchStatusMeta('EXPIRED'), { label: '已到期', tone: 'neutral' })
  assert.deepEqual(watchStatusMeta('PAUSED'), { label: 'PAUSED', tone: 'neutral' })
  assert.deepEqual(watchStatusMeta(null), { label: '—', tone: 'neutral' })
  assert.deepEqual(Object.keys(WATCH_RELATION), ['SET', 'CANCEL', 'TRIGGERED_THIS'])
})

const BARS = [
  { time: '2026-12-17T14:30:00+00:00' },
  { time: '2026-12-17T14:35:00+00:00' },
  { time: '2026-12-17T14:40:00+00:00' },
]

test('placeEvents puts each event on its bar, -1 when outside the bars', () => {
  const placed = placeEvents(buildEvents({ KLINE_WATCH: WATCHES }), BARS, '5m', 'America/New_York')
  assert.deepEqual(placed.map((p) => [p.event.n, p.index]), [[1, -1], [2, 0], [3, 2]])
  assert.deepEqual(placeEvents(null, BARS, '5m', 'America/New_York'), [])
})

test('splitEventRows: active first then newest; ended events outside the chart are hidden', () => {
  const placed = placeEvents(buildEvents({ KLINE_WATCH: WATCHES }), BARS, '5m', 'America/New_York')
  const { shown, hidden } = splitEventRows(placed)
  assert.deepEqual(shown.map((r) => r.event.n), [3, 2])
  assert.deepEqual(hidden.map((r) => r.event.n), [1])
  assert.deepEqual(splitEventRows(null), { shown: [], hidden: [] })
})

test('a new event type only needs a registry entry', () => {
  registerEventType('TEST_NOTE', {
    label: '測試事件',
    color: 'var(--ev-line)',
    toEvent: (r) => ({ id: `TEST_NOTE:${r.id}`, type: 'TEST_NOTE', timeframe: null, label: r.title, detail: '', timeUtc: r.at, status: 'DONE', active: false, extras: [] }),
  })
  const evs = buildEvents({ TEST_NOTE: [{ id: 1, title: 'hello', at: '2026-12-17T14:36:00+00:00' }], KLINE_WATCH: WATCHES })
  const mine = evs.find((e) => e.type === 'TEST_NOTE')
  assert.equal(mine.n, 3)
  assert.equal(eventText(mine), 'hello')
  assert.equal(eventTypeMeta('TEST_NOTE').label, '測試事件')
  assert.deepEqual(eventStatusMeta(mine), { label: 'DONE', tone: 'neutral' })
  assert.equal(placeEvents([mine], BARS, '5m', 'America/New_York')[0].index, 1)
  assert.equal(eventTypeMeta('UNKNOWN').label, 'UNKNOWN')
})
