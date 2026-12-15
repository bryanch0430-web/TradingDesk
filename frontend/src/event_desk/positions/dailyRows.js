// Pure join of trade-only day series (/api/desk/trades -> days) with account NLV
// history (/api/desk/daily-pnl -> items) by NY trading date. No money arithmetic.

function validDate(v) {
  if (typeof v !== 'string') return null
  const s = v.trim()
  return s === '' ? null : s
}

/**
 * Join trade day rows (`days.date`) and NLV daily rows (`nlvItems.trade_date`)
 * by date, newest first. Missing side populates scalar fields with null and
 * `reasons` with []. Performs no arithmetic.
 */
export function mergeDailyRows(days, nlvItems) {
  const dayByDate = new Map()
  if (Array.isArray(days)) {
    for (const d of days) {
      if (!d || typeof d !== 'object') continue
      const date = validDate(d.date)
      if (date && !dayByDate.has(date)) dayByDate.set(date, d)
    }
  }

  const nlvByDate = new Map()
  if (Array.isArray(nlvItems)) {
    for (const item of nlvItems) {
      if (!item || typeof item !== 'object') continue
      const date = validDate(item.trade_date)
      if (date && !nlvByDate.has(date)) nlvByDate.set(date, item)
    }
  }

  const dates = new Set([...dayByDate.keys(), ...nlvByDate.keys()])
  const sortedDates = [...dates].sort((a, b) => (a < b ? 1 : a > b ? -1 : 0))

  return sortedDates.map((date) => {
    const day = dayByDate.get(date) || null
    const nlv = nlvByDate.get(date) || null
    return {
      date,
      nlvUsd: nlv?.nlv_usd ?? null,
      tradePnlUsd: day?.pnl_usd ?? null,
      tradePnlPct: day?.pnl_pct ?? null,
      tradeCumUsd: day?.cum_pnl_usd ?? null,
      tradeCumPct: day?.cum_pnl_pct ?? null,
      nlvChangeUsd: nlv?.daily_pnl_usd ?? null,
      fillsCount: day?.fills_count ?? nlv?.fills_count ?? null,
      updatedUtc: nlv?.updated_utc ?? null,
      reasons: Array.isArray(day?.reasons)
        ? day.reasons.filter((r) => typeof r === 'string' && r !== '')
        : [],
    }
  })
}
