import { test } from 'node:test'
import assert from 'node:assert/strict'
import { positionLines } from '../src/event_desk/chart/positionLines.js'

test('positionLines returns empty array for missing position', () => {
  assert.deepEqual(positionLines(null), [])
  assert.deepEqual(positionLines(undefined), [])
})

test('positionLines formats valid levels and percentages', () => {
  const lines = positionLines({
    avg_cost: '42.50',
    stop_level: '40.38',
    stop_pct: '5',
    trailing_stop_level: '41.20',
    take_profit_level: '46.96',
    take_profit_pct: '10.5',
  })
  assert.deepEqual(
    lines.map((ln) => ({ key: ln.key, price: ln.price, label: ln.label })),
    [
      { key: 'cost', price: '42.50', label: '持倉成本' },
      { key: 'stop', price: '40.38', label: '停損 -5%' },
      { key: 'trail', price: '41.20', label: '移動停損' },
      { key: 'tp', price: '46.96', label: '停利 +10.5%' },
    ],
  )
})

test('positionLines omits levels with missing price and strips leading plus', () => {
  const lines = positionLines({
    avg_cost: 50,
    stop_level: 47.5,
    stop_pct: '+5',
    take_profit_level: 55,
    take_profit_pct: '+10',
  })
  assert.deepEqual(
    lines.map((ln) => ({ key: ln.key, label: ln.label })),
    [
      { key: 'cost', label: '持倉成本' },
      { key: 'stop', label: '停損 -5%' },
      { key: 'tp', label: '停利 +10%' },
    ],
  )
})

test('positionLines guards negative, zero, and non-numeric stop_pct / take_profit_pct', () => {
  for (const bad of [-5, '-5', 0, '0', 'abc', NaN, Infinity, '', null, undefined, '1e400']) {
    const lines = positionLines({
      stop_level: '40.00',
      stop_pct: bad,
      take_profit_level: '50.00',
      take_profit_pct: bad,
    })
    assert.equal(lines.length, 2)
    assert.equal(lines[0].label, '停損')
    assert.equal(lines[1].label, '停利')
  }
})
