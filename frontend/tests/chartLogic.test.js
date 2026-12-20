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

test('linePath restarts with M after a missing point instead of bridging the gap', async () => {
  const { linePath } = await import('../src/chartLogic.js')
  assert.equal(linePath([[0, 10], [5, 12], null, [15, 8], [20, 9]]), 'M0.0,10.0 L5.0,12.0 M15.0,8.0 L20.0,9.0')
  assert.equal(linePath([null, [1, 2], null]), 'M1.0,2.0')
  assert.equal(linePath([[1, NaN], [2, 3]]), 'M2.0,3.0')
  assert.equal(linePath([]), '')
  assert.equal(linePath(null), '')
})

test('badgeClusterXs keeps a cluster inside the plot by starting it further left', async () => {
  const { badgeClusterXs } = await import('../src/chartLogic.js')
  assert.deepEqual(badgeClusterXs(100, 3, { spacing: 17, minX: 0, maxX: 500 }), [100, 117, 134])
  // Near the right edge: the last badge lands exactly on maxX, spacing kept, no overlap.
  assert.deepEqual(badgeClusterXs(490, 3, { spacing: 17, minX: 0, maxX: 500 }), [466, 483, 500])
  assert.deepEqual(badgeClusterXs(500, 1, { spacing: 17, minX: 0, maxX: 500 }), [500])
  // Never left of minX.
  assert.deepEqual(badgeClusterXs(10, 2, { spacing: 17, minX: 20, maxX: 30 }), [20, 37])
  assert.deepEqual(badgeClusterXs(10, 0), [])
})

test('markerStackYs stacks upward and shifts a tall stack down out of the badge row', async () => {
  const { markerStackYs } = await import('../src/chartLogic.js')
  assert.deepEqual(markerStackYs(80, 3, { bandTop: 29, rowH: 15 }), [80, 65, 50])
  // Top would be 20 (< 29): the whole stack moves down by 9, spacing kept.
  assert.deepEqual(markerStackYs(50, 3, { bandTop: 29, rowH: 15 }), [59, 44, 29])
  for (const y of markerStackYs(29, 4, { bandTop: 29, rowH: 15 })) assert.ok(y >= 29)
  assert.deepEqual(markerStackYs(50, 0), [])
})
