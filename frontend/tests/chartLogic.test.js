import { test } from 'node:test'
import assert from 'node:assert/strict'
import { nyTradingDate, placeMarkers, focusIndex } from '../src/chartLogic.js'

const NY = 'America/New_York'
const bars5 = [
  { time: '2026-12-14T11:45:00' },
  { time: '2026-12-14T11:50:00' },
  { time: '2026-12-14T11:55:00' },
]
const daily = [{ time: '2026-12-10' }, { time: '2026-12-11' }, { time: '2026-12-14' }]

test('nyTradingDate converts UTC to the New York date', () => {
  assert.equal(nyTradingDate('2026-12-12T00:30:00Z'), '2026-12-11')
  assert.equal(nyTradingDate('2026-12-14T16:52:00Z'), '2026-12-14')
  assert.equal(nyTradingDate('2026-07-01T03:59:00Z'), '2026-06-30') // EDT
  assert.equal(nyTradingDate('2026-07-01T04:00:00Z'), '2026-07-01')
})

test('nyTradingDate returns null for junk', () => {
  for (const v of [undefined, null, '', 'nope', 12, {}]) assert.equal(nyTradingDate(v), null)
})

test('daily marker matches the NY trading date bar', () => {
  const r = placeMarkers(daily, [{ time_utc: '2026-12-12T00:30:00Z' }], '1d', NY)
  assert.equal(r.outside, 0)
  assert.equal(r.placed.length, 1)
  assert.equal(r.placed[0].index, 1)
})

test('daily bar_date wins over time_utc', () => {
  const m = { bar_date: '2026-12-14', time_utc: '2026-12-10T15:00:00Z' }
  assert.equal(placeMarkers(daily, [m], '1d', NY).placed[0].index, 2)
})

test('blank bar_date falls back to nyTradingDate(time_utc)', () => {
  const m1 = { bar_date: '', time_utc: '2026-12-12T00:30:00Z' }
  const m2 = { bar_date: '   ', time_utc: '2026-12-14T16:52:00Z' }
  const r = placeMarkers(daily, [m1, m2], '1d', NY)
  assert.equal(r.outside, 0)
  assert.equal(r.placed.length, 2)
  assert.equal(r.placed[0].index, 1)
  assert.equal(r.placed[1].index, 2)
})

test('daily marker before the window or on a non-bar day is outside, never pinned', () => {
  const r = placeMarkers(
    daily,
    [{ time_utc: '2026-11-01T15:00:00Z' }, { time_utc: '2026-12-13T15:00:00Z' }],
    '1d',
    NY,
  )
  assert.equal(r.placed.length, 0)
  assert.equal(r.outside, 2)
})

test('intraday marker lands on the last bar starting at or before it', () => {
  const r = placeMarkers(bars5, [{ time_utc: '2026-12-14T16:52:00Z' }], '5m', NY)
  assert.equal(r.placed[0].index, 1)
  assert.equal(placeMarkers(bars5, [{ time_utc: '2026-12-14T16:50:00Z' }], '5m', NY).placed[0].index, 1)
  assert.equal(placeMarkers(bars5, [{ time_utc: '2026-12-14T16:59:00Z' }], '5m', NY).placed[0].index, 2)
})

test('intraday marker before the first bar is outside, not pinned to the last bar', () => {
  const r = placeMarkers(bars5, [{ time_utc: '2026-12-14T16:44:00Z' }], '5m', NY)
  assert.equal(r.outside, 1)
  assert.equal(r.placed.length, 0)
})

test('bars with an explicit offset or Z are parsed as instants', () => {
  const off = [{ time: '2026-12-14T11:45:00-05:00' }, { time: '2026-12-14T16:50:00Z' }]
  assert.equal(placeMarkers(off, [{ time_utc: '2026-12-14T16:47:00Z' }], '5m', NY).placed[0].index, 0)
  assert.equal(placeMarkers(off, [{ time_utc: '2026-12-14T16:51:00Z' }], '5m', NY).placed[0].index, 1)
})

test('empty bars, missing or empty markers, invalid marker times never throw', () => {
  assert.deepEqual(placeMarkers([], [{ time_utc: '2026-12-14T16:52:00Z' }], '5m', NY), {
    placed: [],
    outside: 1,
  })
  assert.deepEqual(placeMarkers(bars5, undefined, '5m', NY), { placed: [], outside: 0 })
  assert.deepEqual(placeMarkers(bars5, [], '5m', NY), { placed: [], outside: 0 })
  assert.deepEqual(placeMarkers(undefined, undefined, '5m', NY), { placed: [], outside: 0 })
  const r = placeMarkers(bars5, [{}, { time_utc: 'garbage' }, { time_utc: null }, null], '5m', NY)
  assert.equal(r.placed.length, 0)
  assert.equal(r.outside, 4)
  const d = placeMarkers(daily, [{}, { time_utc: 'garbage' }], '1d', NY)
  assert.equal(d.outside, 2)
})

test('bars with unparseable time are skipped', () => {
  const bad = [{ time: 'x' }, { time: '2026-12-14T11:50:00' }]
  assert.equal(placeMarkers(bad, [{ time_utc: '2026-12-14T16:52:00Z' }], '5m', NY).placed[0].index, 1)
})

test('focusIndex finds the bar, or -1 when outside or invalid', () => {
  assert.equal(focusIndex(bars5, '2026-12-14T16:52:00Z', '5m', NY), 1)
  assert.equal(focusIndex(bars5, '2026-12-14T16:00:00Z', '5m', NY), -1)
  assert.equal(focusIndex(daily, '2026-12-12T00:30:00Z', '1d', NY), 1)
  assert.equal(focusIndex(daily, '2026-11-01T15:00:00Z', '1d', NY), -1)
  assert.equal(focusIndex([], '2026-12-14T16:52:00Z', '5m', NY), -1)
  assert.equal(focusIndex(bars5, undefined, '5m', NY), -1)
  assert.equal(focusIndex(bars5, 'junk', '5m', NY), -1)
  assert.equal(focusIndex(undefined, '2026-12-14T16:52:00Z', '1d', NY), -1)
})
