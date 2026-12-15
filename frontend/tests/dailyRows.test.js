import { test } from 'node:test'
import assert from 'node:assert/strict'
import { mergeDailyRows, buildDailyChartBars } from '../src/event_desk/positions/dailyRows.js'

test('mergeDailyRows joins matching dates and fills null for missing trade side, newest first', () => {
  const rows = mergeDailyRows(
    [
      {
        date: '2026-12-15',
        pnl_usd: '214.07',
        pnl_pct: '0.17',
        cum_pnl_usd: '510.00',
        cum_pnl_pct: '0.40',
        fills_count: 3,
        reasons: [],
      },
    ],
    [
      {
        trade_date: '2026-12-15',
        daily_pnl_usd: '250.10',
        nlv_usd: '129000.00',
        fills_count: 2,
        updated_utc: '2026-12-15T21:15:00Z',
      },
      {
        trade_date: '2026-12-12',
        daily_pnl_usd: '-50.00',
        nlv_usd: '128749.90',
        fills_count: 0,
        updated_utc: '2026-12-12T21:15:00Z',
      },
    ],
  )

  assert.equal(rows.length, 2)
  assert.deepEqual(rows[0], {
    date: '2026-12-15',
    nlvUsd: '129000.00',
    tradePnlUsd: '214.07',
    tradePnlPct: '0.17',
    tradeCumUsd: '510.00',
    tradeCumPct: '0.40',
    nlvChangeUsd: '250.10',
    fillsCount: 3,
    updatedUtc: '2026-12-15T21:15:00Z',
    reasons: [],
  })
  assert.deepEqual(rows[1], {
    date: '2026-12-12',
    nlvUsd: '128749.90',
    tradePnlUsd: null,
    tradePnlPct: null,
    tradeCumUsd: null,
    tradeCumPct: null,
    nlvChangeUsd: '-50.00',
    fillsCount: 0,
    updatedUtc: '2026-12-12T21:15:00Z',
    reasons: [],
  })
})

test('mergeDailyRows populates null NLV fields for trade-only dates and preserves reasons', () => {
  const rows = mergeDailyRows(
    [
      {
        date: '2026-12-15',
        pnl_usd: '62.40',
        pnl_pct: '0.06',
        cum_pnl_usd: null,
        cum_pnl_pct: null,
        fills_count: 1,
        reasons: [],
      },
      {
        date: '2026-12-11',
        pnl_usd: null,
        pnl_pct: null,
        cum_pnl_usd: null,
        cum_pnl_pct: null,
        fills_count: 4,
        reasons: ['NO_CLOSE:TNA:2026-12-11'],
      },
    ],
    [
      {
        trade_date: '2026-12-11',
        nlv_usd: '125087.10',
        daily_pnl_usd: '791.09',
        fills_count: 3,
        updated_utc: '2026-12-11T21:15:00Z',
      },
    ],
  )

  assert.equal(rows.length, 2)
  assert.deepEqual(rows[0], {
    date: '2026-12-15',
    nlvUsd: null,
    tradePnlUsd: '62.40',
    tradePnlPct: '0.06',
    tradeCumUsd: null,
    tradeCumPct: null,
    nlvChangeUsd: null,
    fillsCount: 1,
    updatedUtc: null,
    reasons: [],
  })
  assert.deepEqual(rows[1], {
    date: '2026-12-11',
    nlvUsd: '125087.10',
    tradePnlUsd: null,
    tradePnlPct: null,
    tradeCumUsd: null,
    tradeCumPct: null,
    nlvChangeUsd: '791.09',
    fillsCount: 4,
    updatedUtc: '2026-12-11T21:15:00Z',
    reasons: ['NO_CLOSE:TNA:2026-12-11'],
  })
})

test('mergeDailyRows sorts newest first regardless of input order', () => {
  const rows = mergeDailyRows(
    [
      { date: '2026-12-08', pnl_usd: '-42.10' },
      { date: '2026-12-14', pnl_usd: '233.47' },
    ],
    [
      { trade_date: '2026-12-07', nlv_usd: '124220.65', daily_pnl_usd: '-418.49' },
      { trade_date: '2026-12-10', nlv_usd: '124296.01', daily_pnl_usd: '0.00' },
    ],
  )

  assert.deepEqual(rows.map((r) => r.date), [
    '2026-12-14',
    '2026-12-10',
    '2026-12-08',
    '2026-12-07',
  ])
})

test('mergeDailyRows handles missing, empty, or malformed inputs without throwing', () => {
  assert.deepEqual(mergeDailyRows(null, null), [])
  assert.deepEqual(mergeDailyRows(undefined, undefined), [])

  const nlvOnly = mergeDailyRows(null, [
    null,
    { trade_date: '' },
    { trade_date: '2026-12-14', nlv_usd: '123345.99', daily_pnl_usd: '-1741.11', fills_count: 2 },
  ])
  assert.equal(nlvOnly.length, 1)
  assert.equal(nlvOnly[0].date, '2026-12-14')
  assert.equal(nlvOnly[0].nlvUsd, '123345.99')
  assert.equal(nlvOnly[0].tradePnlUsd, null)
  assert.equal(nlvOnly[0].fillsCount, 2)
  assert.deepEqual(nlvOnly[0].reasons, [])

  const tradesOnly = mergeDailyRows(
    [null, { date: '   ' }, { date: '2026-12-15', pnl_usd: '10.00', fills_count: 0 }],
    undefined,
  )
  assert.equal(tradesOnly.length, 1)
  assert.equal(tradesOnly[0].date, '2026-12-15')
  assert.equal(tradesOnly[0].tradePnlUsd, '10.00')
  assert.equal(tradesOnly[0].nlvUsd, null)
  assert.equal(tradesOnly[0].fillsCount, 0)
})

test('mergeDailyRows preserves zero fills_count from days and falls back to nlv fills_count when absent', () => {
  const rows = mergeDailyRows(
    [
      { date: '2026-12-15', pnl_usd: '0.00', fills_count: 0 },
      { date: '2026-12-14', pnl_usd: '12.50' },
    ],
    [
      { trade_date: '2026-12-15', nlv_usd: '100000.00', fills_count: 5 },
      { trade_date: '2026-12-14', nlv_usd: '100000.00', fills_count: 2 },
    ],
  )

  assert.equal(rows[0].fillsCount, 0)
  assert.equal(rows[1].fillsCount, 2)
})

test('buildDailyChartBars omits null days as gaps while keeping real zero bars and oldest-first indices', () => {
  const newestFirst = [
    { date: '2026-12-15', tradePnlUsd: null, reasons: ['STALE_MARK:TNA'] },
    { date: '2026-12-14', tradePnlUsd: '233.47', reasons: [] },
    { date: '2026-12-11', tradePnlUsd: null, reasons: ['NO_CLOSE:TNA:2026-12-11'] },
    { date: '2026-12-10', tradePnlUsd: '0.00', reasons: [] },
    { date: '2026-12-09', tradePnlUsd: '-42.10', reasons: [] },
  ]
  const chart = buildDailyChartBars(newestFirst)
  assert.equal(chart.count, 5)
  assert.equal(chart.maxAbs, 233.47)
  assert.deepEqual(
    chart.bars.map(({ index, value, row }) => ({ index, value, date: row.date })),
    [
      { index: 0, value: -42.1, date: '2026-12-09' },
      { index: 1, value: 0, date: '2026-12-10' },
      { index: 3, value: 233.47, date: '2026-12-14' },
    ],
  )
})

test('buildDailyChartBars handles empty, all-null, and malformed inputs', () => {
  assert.deepEqual(buildDailyChartBars(null), { count: 0, maxAbs: 1, bars: [] })
  assert.deepEqual(buildDailyChartBars([]), { count: 0, maxAbs: 1, bars: [] })

  const allNull = buildDailyChartBars([
    { date: '2026-12-15', tradePnlUsd: null },
    { date: '2026-12-14', tradePnlUsd: '' },
    { date: '2026-12-11', tradePnlUsd: 'NaN' },
  ])
  assert.equal(allNull.count, 3)
  assert.equal(allNull.maxAbs, 1)
  assert.deepEqual(allNull.bars, [])
})
