// Pure joins for the 出場事件與 Position Epochs panel (/api/desk/exit-incidents). No labels, no money arithmetic:
// codes are returned as the API gives them and mapped to text in the JSX.

const RESOLVED = 'RESOLVED'

function list(v) {
  return Array.isArray(v) ? v.filter((x) => x && typeof x === 'object') : []
}

function symKey(v) {
  return typeof v === 'string' && v.trim() !== '' ? v.trim().toUpperCase() : null
}

/** An incident is open while its state is anything but RESOLVED (a missing state counts as open: fail visible). */
export function isOpenIncident(inc) {
  return Boolean(inc && typeof inc === 'object' && inc.state !== RESOLVED)
}

/**
 * Join one incident to its position epoch: by epoch_id first, else the epoch row of the same symbol.
 * Returns { epoch, epochError }: epoch is the API row ({symbol, epoch_id, token, opened_utc, source}) or null;
 * epochError is the API's error text for that symbol's epoch row ({symbol, error}), else null.
 */
export function findEpoch(inc, epochs) {
  const rows = list(epochs)
  if (inc?.epoch_id != null) {
    const byId = rows.find((e) => e.epoch_id != null && e.epoch_id === inc.epoch_id)
    if (byId) return { epoch: byId, epochError: null }
  }
  const sym = symKey(inc?.symbol)
  const bySym = sym ? rows.find((e) => symKey(e.symbol) === sym) : null
  if (!bySym) return { epoch: null, epochError: null }
  if (bySym.error != null) return { epoch: null, epochError: String(bySym.error) }
  // An incident that names another epoch must not be shown with the symbol's current epoch as if it were its own.
  if (inc?.epoch_id != null) return { epoch: null, epochError: null }
  return { epoch: bySym, epochError: null }
}

/** The effective exit plan of a symbol: { plan, planError } (plan = API row or null; planError = its error text). */
export function findPlan(symbol, plans) {
  const sym = symKey(symbol)
  const row = sym ? list(plans).find((p) => symKey(p.symbol) === sym) : null
  if (!row) return { plan: null, planError: null }
  if (row.error != null) return { plan: null, planError: String(row.error) }
  return { plan: row, planError: null }
}

/**
 * Shape the /api/desk/exit-incidents payload for the panel.
 * - open: open incidents in API order, each { incident, escalated, epoch, epochError, plan, planError }.
 *   escalated is true when the state is ESCALATED or the id is in the payload's escalated list.
 * - epochs: every epoch row joined to its symbol's plan: { symbol, epoch, epochError, plan, planError }.
 * - resolvedCount: RESOLVED incidents in the payload (the API returns those of the last resolved_lookback_hours).
 * - monitorHealth: the API object as is, or null.
 */
export function buildExitIncidentView(payload) {
  if (!payload || typeof payload !== 'object') {
    return { open: [], epochs: [], resolvedCount: 0, lookbackHours: null, monitorHealth: null }
  }
  const incidents = list(payload.incidents)
  const escalatedIds = new Set(Array.isArray(payload.escalated) ? payload.escalated : [])
  const epochRows = list(payload.epochs)
  const plans = list(payload.effective_plans)

  const open = incidents.filter(isOpenIncident).map((inc) => ({
    incident: inc,
    escalated: inc.state === 'ESCALATED' || (inc.incident_id != null && escalatedIds.has(inc.incident_id)),
    ...findEpoch(inc, epochRows),
    ...findPlan(inc.symbol, plans),
  }))

  const epochs = epochRows.map((e) => ({
    symbol: typeof e.symbol === 'string' ? e.symbol : null,
    epoch: e.error != null ? null : e,
    epochError: e.error != null ? String(e.error) : null,
    ...findPlan(e.symbol, plans),
  }))

  const lookback = payload.resolved_lookback_hours
  return {
    open,
    epochs,
    resolvedCount: incidents.filter((inc) => inc.state === RESOLVED).length,
    lookbackHours: typeof lookback === 'number' && Number.isFinite(lookback) ? lookback : null,
    monitorHealth: payload.monitor_health && typeof payload.monitor_health === 'object' ? payload.monitor_health : null,
  }
}

/**
 * Badge counts from overview.exit_incidents. null when the field is absent (an older API: show nothing);
 * { available: false, error } when the API says it could not read them; else the counts (null when not a number).
 */
export function exitIncidentBadges(ei) {
  if (!ei || typeof ei !== 'object') return null
  if (ei.available !== true) return { available: false, error: ei.error != null ? String(ei.error) : null }
  const count = (v) => (typeof v === 'number' && Number.isFinite(v) ? v : null)
  return {
    available: true,
    open: count(ei.open_count),
    escalated: count(ei.escalated_count),
    monitorFailures: count(ei.monitor_failures),
    unmonitored: Array.isArray(ei.unmonitored_positions) ? ei.unmonitored_positions.length : null,
    unmonitoredSymbols: Array.isArray(ei.unmonitored_positions)
      ? ei.unmonitored_positions.map((p) => p?.symbol).filter((s) => typeof s === 'string' && s)
      : [],
    unmonitoredExcluded: count(ei.unmonitored_excluded_count),
    lastError: typeof ei.monitor_last_error === 'string' && ei.monitor_last_error ? ei.monitor_last_error : null,
  }
}

/**
 * Reconciliation lock view from overview.reconciliation. null when absent (older API) or not required.
 * coverage values: true / false as given, null when unknown; hasRun false when latest_run is null.
 */
export function reconciliationLockView(rec) {
  if (!rec || typeof rec !== 'object' || rec.reconciliation_required !== true) return null
  const lock = rec.lock && typeof rec.lock === 'object' ? rec.lock : {}
  const run = rec.latest_run && typeof rec.latest_run === 'object' ? rec.latest_run : null
  const cov = run?.coverage && typeof run.coverage === 'object' ? run.coverage : {}
  const flag = (v) => (v === true ? true : v === false ? false : null)
  const streak = rec.incomplete_run_streak
  return {
    reasons: Array.isArray(lock.reasons) ? lock.reasons.filter((r) => typeof r === 'string' && r) : [],
    sinceUtc: lock.since_utc ?? null,
    hasRun: run != null,
    runCompletedUtc: run?.completed_utc ?? run?.started_utc ?? null,
    runResult: run?.result ?? null,
    coverage: {
      openOrders: flag(cov.open_orders),
      executions: flag(cov.executions),
      positions: flag(cov.positions),
    },
    incompleteStreak: typeof streak === 'number' && Number.isFinite(streak) && streak > 0 ? streak : 0,
  }
}
