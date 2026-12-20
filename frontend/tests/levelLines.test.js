import { test } from 'node:test'
import assert from 'node:assert/strict'
import {
  tradeLevelLines,
  placeLevelLines,
  levelLegend,
  levelPlacement,
} from '../src/event_desk/chart/levelLines.js'

const LEVELS = {
  basis_price: '40.0000',
  stop: { price: '38.00', pct: 5, source: 'decision' },
  take_profit: { price: '44.80', pct: 12, source: 'default' },
  exits: [
    { price: '42.5000', time_utc: '2026-12-14T18:25:00+00:00', qty: 100, simulated: false },
    { price: '41.1000', time_utc: '2026-12-15T15:00:00+00:00', qty: 20, simulated: true },
  ],
}

test('tradeLevelLines maps stop, take-profit and each exit, keeping the API prices', () => {
  const lines = tradeLevelLines(LEVELS)
  assert.deepEqual(
    lines.map((ln) => ({ key: ln.key, kind: ln.kind, price: ln.price, label: ln.label, simulated: ln.simulated })),
    [
      { key: 'stop', kind: 'stop', price: '38.00', label: '停損 -5%', simulated: false },
      { key: 'tp', kind: 'tp', price: '44.80', label: '停利 +12%', simulated: false },
      { key: 'exit-0', kind: 'exit', price: '42.5000', label: '賣出價', simulated: false },
      { key: 'exit-1', kind: 'exit_sim', price: '41.1000', label: '賣出價（系統關閉 · AI 模擬補登）', simulated: true },
    ],
  )
  assert.notEqual(lines[2].dash, lines[3].dash)
  assert.notEqual(lines[2].color, lines[3].color)
})

test('tradeLevelLines draws nothing for absent or unusable levels', () => {
  assert.deepEqual(tradeLevelLines(null), [])
  assert.deepEqual(tradeLevelLines({}), [])
  assert.deepEqual(tradeLevelLines({ stop: null, take_profit: { price: null, pct: 12 }, exits: [{ price: '' }, null] }), [])
  assert.deepEqual(tradeLevelLines({ stop: { price: 'abc' } }), [])
  const noPct = tradeLevelLines({ stop: { price: '38.00' }, take_profit: { price: '44', pct: 0 } })
  assert.deepEqual(noPct.map((ln) => ln.label), ['停損', '停利'])
})

test('tradeLevelLines options: plan off keeps only exits; keyPrefix keeps keys unique per trade', () => {
  const lines = tradeLevelLines(LEVELS, { plan: false, keyPrefix: 'T1:' })
  assert.deepEqual(lines.map((ln) => ln.key), ['T1:exit-0', 'T1:exit-1'])
  assert.deepEqual(tradeLevelLines(LEVELS, { exits: false }).map((ln) => ln.key), ['stop', 'tp'])
})

const BARS_5M = [
  { time: '2026-12-14T15:00:00+00:00' },
  { time: '2026-12-14T15:05:00+00:00' },
  { time: '2026-12-14T15:10:00+00:00' },
  { time: '2026-12-14T15:15:00+00:00' },
]

test('placeLevelLines limits lines to the bars between open and close', () => {
  const lines = tradeLevelLines(LEVELS, { exits: false })
  const placed = placeLevelLines(lines, BARS_5M, '5m', 'America/New_York', '2026-12-14T15:06:00+00:00', '2026-12-14T15:12:00+00:00')
  assert.deepEqual(placed.map((ln) => [ln.key, ln.fromIdx, ln.toIdx]), [['stop', 1, 2], ['tp', 1, 2]])
})

test('placeLevelLines: opened before the first bar starts at 0; still open runs to the last bar', () => {
  const lines = tradeLevelLines(LEVELS, { exits: false })
  const placed = placeLevelLines(lines, BARS_5M, '5m', 'America/New_York', '2026-12-10T15:00:00+00:00', null)
  assert.deepEqual([placed[0].fromIdx, placed[0].toIdx], [0, 3])
})

test('placeLevelLines: a trade closed before the first bar, or no bars, yields no lines', () => {
  const lines = tradeLevelLines(LEVELS)
  assert.deepEqual(placeLevelLines(lines, BARS_5M, '5m', 'America/New_York', '2026-12-10T15:00:00+00:00', '2026-12-11T15:00:00+00:00'), [])
  assert.deepEqual(placeLevelLines(lines, [], '5m', 'America/New_York', null, null), [])
  assert.deepEqual(placeLevelLines([], BARS_5M, '5m', 'America/New_York', null, null), [])
})

test('placeLevelLines on daily bars uses the New York trading date and skips over a weekend', () => {
  const bars = [{ time: '2026-12-10' }, { time: '2026-12-11' }, { time: '2026-12-14' }, { time: '2026-12-15' }]
  const lines = tradeLevelLines(LEVELS, { exits: false })
  // opened Fri 12-11 17:40 UTC, closed Sat 12-12 (no bar): the span ends on Friday's bar
  const placed = placeLevelLines(lines, bars, '1d', 'America/New_York', '2026-12-11T17:40:00+00:00', '2026-12-12T18:00:00+00:00')
  assert.deepEqual([placed[0].fromIdx, placed[0].toIdx], [1, 1])
  assert.deepEqual(placeLevelLines(lines, bars, '1d', 'America/New_York', '2026-12-01T17:40:00+00:00', '2026-12-02T18:00:00+00:00'), [])
})

test('levelLegend lists each kind once', () => {
  const lines = [...tradeLevelLines(LEVELS, { keyPrefix: 'A:' }), ...tradeLevelLines(LEVELS, { keyPrefix: 'B:' })]
  assert.deepEqual(levelLegend(lines).map((x) => [x.key, x.label]), [
    ['stop', '停損'],
    ['tp', '停利'],
    ['exit', '賣出價'],
    ['exit_sim', '賣出價（系統關閉 · AI 模擬補登）'],
  ])
  assert.deepEqual(levelLegend(null), [])
})

test('levelPlacement: in range at its price; off scale pinned to the edge only when asked', () => {
  assert.deepEqual(levelPlacement('41', 40, 42, false), { at: 41, off: null })
  assert.equal(levelPlacement('45', 40, 42, false), null)
  assert.deepEqual(levelPlacement('45', 40, 42, true), { at: 42, off: 'above' })
  assert.deepEqual(levelPlacement('38', 40, 42, true), { at: 40, off: 'below' })
  assert.equal(levelPlacement(null, 40, 42, true), null)
  assert.equal(levelPlacement('x', 40, 42, true), null)
})

const GEOM = {
  yPrice: (p) => 10 + (50 - Number(p)) * 10, // 50 -> y 10, 40 -> y 110
  xCenter: (i) => 60 + i * 10 + 5,
  lo: 40,
  hi: 50,
  xLeft: 60,
  xRight: 560,
  step: 10,
  top: 10,
}

test('watchLine maps an active watch; none without a target price', async () => {
  const { watchLine } = await import('../src/event_desk/chart/levelLines.js')
  const w = watchLine({ watch_id: 7, timeframe: '5m', condition: '向上突破', target_price: '45.10' })
  assert.equal(w.key, 'watch:7')
  assert.equal(w.price, '45.10')
  assert.equal(w.label, 'AI追蹤 [5m] 向上突破')
  assert.equal(w.labelSide, 'end')
  assert.equal(watchLine({ watch_id: 8, target_price: null }), null)
  assert.equal(watchLine(null), null)
})

test('layoutLevelLines: labels of position lines, trade levels and watches share one collision pass', async () => {
  const { layoutLevelLines, watchLine } = await import('../src/event_desk/chart/levelLines.js')
  const lines = [
    { key: 'pos:stop', price: '45.00', label: '停損', color: 'c', dash: '', labelSide: 'end' },
    { key: 't1:exit-0', price: '45.02', label: '賣出價', color: 'c', dash: '', labelSide: 'end' },
    watchLine({ watch_id: 1, timeframe: '1d', condition: '跌破', target_price: '45.01' }),
  ]
  const out = layoutLevelLines(lines, GEOM)
  assert.equal(out.length, 3)
  const ys = out.map((o) => o.textY)
  for (let i = 0; i < ys.length; i += 1) {
    for (let j = i + 1; j < ys.length; j += 1) assert.ok(Math.abs(ys[i] - ys[j]) >= 12, `labels ${i} and ${j} overlap`)
  }
  // Lines stay at their own price; only labels move.
  assert.equal(out[0].y, GEOM.yPrice('45.00'))
  assert.equal(out[2].line.kind, 'watch')
})

test('layoutLevelLines pins an off-scale watch at the edge with 圖外 instead of dropping it', async () => {
  const { layoutLevelLines, watchLine } = await import('../src/event_desk/chart/levelLines.js')
  const out = layoutLevelLines([
    watchLine({ watch_id: 1, timeframe: '1d', condition: '突破', target_price: '55' }),
    watchLine({ watch_id: 2, timeframe: '1d', condition: '跌破', target_price: '30' }),
  ], GEOM)
  assert.equal(out.length, 2)
  assert.equal(out[0].off, 'above')
  assert.equal(out[0].suffix, ' ↑ 圖外')
  assert.equal(out[0].y, GEOM.yPrice(50))
  assert.ok(out[0].textY > out[0].y, 'label of a line pinned at the top prints below it')
  assert.equal(out[1].off, 'below')
  assert.equal(out[1].suffix, ' ↓ 圖外')
  assert.equal(out[1].y, GEOM.yPrice(40))
  // pin: false still drops off-scale lines.
  assert.equal(layoutLevelLines([{ key: 'x', price: '55' }], { ...GEOM, pin: false }).length, 0)
})

test('layoutLevelLines: span narrower than its label keeps the line, drops the label, and frees the row', async () => {
  const { layoutLevelLines } = await import('../src/event_desk/chart/levelLines.js')
  const out = layoutLevelLines([
    { key: 'narrow', price: '45', label: 'a', fromIdx: 3, toIdx: 4, labelSide: 'end' },
    { key: 'full', price: '45', label: 'b', labelSide: 'start' },
  ], GEOM)
  assert.equal(out[0].showLabel, false)
  assert.equal(out[1].showLabel, true)
  assert.equal(out[1].textY, GEOM.yPrice(45) - 4)
  assert.equal(out[1].anchor, 'start')
})
