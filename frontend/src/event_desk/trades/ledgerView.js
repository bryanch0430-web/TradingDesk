// Pure helpers for the 交易紀錄 ledger switch: request URLs, simulated-row labels and the excluded-simulation line.
// No arithmetic on money: every figure shown comes from the API as is.
import {
  BACKFILL_LABEL,
  LEDGER_OBSERVED,
  LEDGER_OPTIONS,
  SIMULATED_EXCLUSION_LABELS,
  simulatedExcludedNote,
} from '../../labels.js'

const KNOWN = new Set(LEDGER_OPTIONS.map((o) => o.value))

/** A switch value the trades tab may request; anything else falls back to the default (actual fills only). */
export function normalizeLedger(ledger) {
  return typeof ledger === 'string' && KNOWN.has(ledger) ? ledger : LEDGER_OBSERVED
}

/** GET url of the trades list for one ledger. */
export function tradesListUrl(ledger, limit = 200) {
  return `/api/desk/trades?limit=${limit}&ledger=${normalizeLedger(ledger)}`
}

/** GET url of one trade's detail, in the same ledger as the list it was opened from; null without an id. */
export function tradeDetailUrl(tradeId, ledger) {
  if (!tradeId) return null
  return `/api/desk/trades/${encodeURIComponent(tradeId)}?ledger=${normalizeLedger(ledger)}`
}

/** The chip text of a simulated trade row (the API's simulated_label), or null for a row of real fills only. */
export function simulatedRowLabel(row) {
  if (!row || row.simulated !== true) return null
  return typeof row.simulated_label === 'string' && row.simulated_label ? row.simulated_label : BACKFILL_LABEL
}

/**
 * The line saying how many simulated exits the API left out of COUNTERFACTUAL_LEDGER, and why; null when none.
 * Only the simulated-exit reasons are counted here (excluded_counts also holds real-fill exclusions).
 * Each part reads 「缺少決策時間 7（DECISION_UTC_MISSING）」, in the API's order.
 */
export function simulatedExcludedLine(excludedCounts) {
  if (!excludedCounts || typeof excludedCounts !== 'object') return null
  let total = 0
  const parts = []
  for (const [code, raw] of Object.entries(excludedCounts)) {
    if (!Object.hasOwn(SIMULATED_EXCLUSION_LABELS, code)) continue
    const n = Number(raw)
    if (!Number.isInteger(n) || n <= 0) continue
    total += n
    parts.push(`${SIMULATED_EXCLUSION_LABELS[code]} ${n}（${code}）`)
  }
  return total > 0 ? simulatedExcludedNote(total, parts.join('；')) : null
}
