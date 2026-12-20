import { test } from 'node:test'
import assert from 'node:assert/strict'
import {
  normalizeLedger,
  tradesListUrl,
  tradeDetailUrl,
  simulatedRowLabel,
  simulatedExcludedLine,
} from '../src/event_desk/trades/ledgerView.js'
import { LEDGER_OPTIONS } from '../src/labels.js'

test('normalizeLedger keeps every switch option and falls back to actual fills', () => {
  // the switch has three segments: actual fills, the broker paper account, actual fills + AI simulation
  assert.deepEqual(LEDGER_OPTIONS.map((o) => o.value), [
    'OBSERVED_STRATEGY_LEDGER',
    'BROKER_PAPER_LEDGER',
    'COUNTERFACTUAL_LEDGER',
  ])
  for (const o of LEDGER_OPTIONS) assert.equal(normalizeLedger(o.value), o.value)
  // a stored value that is not an option (old, mistyped, other case, not a string) -> the default
  assert.equal(normalizeLedger(undefined), 'OBSERVED_STRATEGY_LEDGER')
  assert.equal(normalizeLedger(null), 'OBSERVED_STRATEGY_LEDGER')
  assert.equal(normalizeLedger(''), 'OBSERVED_STRATEGY_LEDGER')
  assert.equal(normalizeLedger('counterfactual_ledger'), 'OBSERVED_STRATEGY_LEDGER')
  assert.equal(normalizeLedger('SOME_OLD_LEDGER'), 'OBSERVED_STRATEGY_LEDGER')
  assert.equal(normalizeLedger(42), 'OBSERVED_STRATEGY_LEDGER')
})

test('tradesListUrl carries the ledger', () => {
  assert.equal(tradesListUrl('OBSERVED_STRATEGY_LEDGER', 200), '/api/desk/trades?limit=200&ledger=OBSERVED_STRATEGY_LEDGER')
  assert.equal(tradesListUrl('COUNTERFACTUAL_LEDGER', 200), '/api/desk/trades?limit=200&ledger=COUNTERFACTUAL_LEDGER')
  assert.equal(tradesListUrl('BROKER_PAPER_LEDGER', 200), '/api/desk/trades?limit=200&ledger=BROKER_PAPER_LEDGER')
  assert.equal(tradesListUrl(null), '/api/desk/trades?limit=200&ledger=OBSERVED_STRATEGY_LEDGER')
})

test('tradeDetailUrl requests the same ledger as the list and encodes the id', () => {
  assert.equal(
    tradeDetailUrl('TECL-20261218T184245Z', 'COUNTERFACTUAL_LEDGER'),
    '/api/desk/trades/TECL-20261218T184245Z?ledger=COUNTERFACTUAL_LEDGER',
  )
  assert.equal(tradeDetailUrl('A/B C', undefined), '/api/desk/trades/A%2FB%20C?ledger=OBSERVED_STRATEGY_LEDGER')
  assert.equal(tradeDetailUrl(null, 'COUNTERFACTUAL_LEDGER'), null)
  assert.equal(tradeDetailUrl('', 'COUNTERFACTUAL_LEDGER'), null)
})

test('simulatedRowLabel uses the row simulated_label, only for simulated rows', () => {
  assert.equal(simulatedRowLabel({ simulated: true, simulated_label: '系統關閉 · AI 模擬補登' }), '系統關閉 · AI 模擬補登')
  assert.equal(simulatedRowLabel({ simulated: true, simulated_label: 'X' }), 'X')
  assert.equal(simulatedRowLabel({ simulated: true }), '系統關閉 · AI 模擬補登')
  assert.equal(simulatedRowLabel({ simulated: false, simulated_label: 'X' }), null)
  assert.equal(simulatedRowLabel({ simulated: 'true' }), null)
  assert.equal(simulatedRowLabel({}), null)
  assert.equal(simulatedRowLabel(null), null)
})

test('simulatedExcludedLine counts simulated-exit exclusions with their codes', () => {
  // the live COUNTERFACTUAL_LEDGER payload of 2026-12-20
  assert.equal(
    simulatedExcludedLine({ DECISION_UTC_MISSING: 7, SIMULATED_EXIT_NOT_APPLIED: 9 }),
    '另有 7 筆 AI 模擬平倉未計入：缺少決策時間 7（DECISION_UTC_MISSING）',
  )
  assert.equal(
    simulatedExcludedLine({ DECISION_UTC_AFTER_FILL_UTC: 1, BAD_SIMULATED_ROW_VALUES: 2 }),
    '另有 3 筆 AI 模擬平倉未計入：決策時間晚於成交時間 1（DECISION_UTC_AFTER_FILL_UTC）；模擬資料不完整 2（BAD_SIMULATED_ROW_VALUES）',
  )
})

test('simulatedExcludedLine ignores real-fill exclusions and empty input', () => {
  assert.equal(simulatedExcludedLine({ SUPERSEDED_REVISION: 3, ORDER_NOT_FOUND: 1 }), null)
  assert.equal(
    simulatedExcludedLine({ SUPERSEDED_REVISION: 3, DECISION_UTC_MISSING: 2 }),
    '另有 2 筆 AI 模擬平倉未計入：缺少決策時間 2（DECISION_UTC_MISSING）',
  )
  assert.equal(simulatedExcludedLine({}), null)
  assert.equal(simulatedExcludedLine(null), null)
  assert.equal(simulatedExcludedLine({ DECISION_UTC_MISSING: 0 }), null)
  assert.equal(simulatedExcludedLine({ DECISION_UTC_MISSING: 'x' }), null)
})
