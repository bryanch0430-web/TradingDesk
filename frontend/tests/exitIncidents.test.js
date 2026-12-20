import { test } from 'node:test'
import assert from 'node:assert/strict'
import {
  isOpenIncident,
  findEpoch,
  findPlan,
  buildExitIncidentView,
  exitIncidentBadges,
  reconciliationLockView,
} from '../src/event_desk/positions/exitIncidents.js'

const EPOCHS = [
  { symbol: 'TNA', epoch_id: 7, token: 'TNA#7', opened_utc: '2026-12-18T14:31:00+00:00', source: 'fill' },
  { symbol: 'SOXL', error: 'epoch unreadable' },
  { symbol: 'TQQX', epoch_id: 3, token: 'TQQX#3', opened_utc: '2026-12-17T14:31:00+00:00', source: 'snapshot' },
]
const PLANS = [
  { symbol: 'TNA', stop_pct: '0.05', plan_source: 'update', plan_update_created_utc: '2026-12-19T15:00:00+00:00' },
  { symbol: 'SOXL', error: 'plan unreadable' },
]

test('isOpenIncident: everything but RESOLVED is open; junk is not an incident', () => {
  assert.equal(isOpenIncident({ state: 'TRIGGERED' }), true)
  assert.equal(isOpenIncident({ state: 'ESCALATED' }), true)
  assert.equal(isOpenIncident({}), true)
  assert.equal(isOpenIncident({ state: 'RESOLVED' }), false)
  assert.equal(isOpenIncident(null), false)
})

test('findEpoch joins by epoch_id first, then by symbol, and carries an epoch error', () => {
  assert.equal(findEpoch({ symbol: 'XXX', epoch_id: 7 }, EPOCHS).epoch.token, 'TNA#7')
  assert.equal(findEpoch({ symbol: 'tqqx' }, EPOCHS).epoch.token, 'TQQX#3')
  // an incident naming an epoch that is not listed is not shown with the symbol's current epoch
  assert.deepEqual(findEpoch({ symbol: 'tqqx', epoch_id: 99 }, EPOCHS), { epoch: null, epochError: null })
  assert.deepEqual(findEpoch({ symbol: 'SOXL', epoch_id: 1 }, EPOCHS), { epoch: null, epochError: 'epoch unreadable' })
  assert.deepEqual(findEpoch({ symbol: 'NONE' }, EPOCHS), { epoch: null, epochError: null })
  assert.deepEqual(findEpoch({ symbol: 'TNA' }, null), { epoch: null, epochError: null })
})

test('findPlan joins by symbol and carries a plan error', () => {
  assert.equal(findPlan('TNA', PLANS).plan.plan_source, 'update')
  assert.deepEqual(findPlan('SOXL', PLANS), { plan: null, planError: 'plan unreadable' })
  assert.deepEqual(findPlan('NONE', PLANS), { plan: null, planError: null })
  assert.deepEqual(findPlan(null, PLANS), { plan: null, planError: null })
})

test('buildExitIncidentView keeps open incidents in API order, counts resolved, flags escalated', () => {
  const view = buildExitIncidentView({
    incidents: [
      { incident_id: 'a', symbol: 'TNA', epoch_id: 7, state: 'UNDER_REVIEW' },
      { incident_id: 'b', symbol: 'SOXL', epoch_id: 2, state: 'RESOLVED' },
      { incident_id: 'c', symbol: 'SOXL', epoch_id: 2, state: 'HOLD_REASSESS' },
      { incident_id: 'd', symbol: 'TQQX', epoch_id: 3, state: 'ESCALATED' },
      null,
    ],
    escalated: ['c'],
    epochs: EPOCHS,
    effective_plans: PLANS,
    resolved_lookback_hours: 72,
    monitor_health: { ok: false, consecutive_failures: 2 },
  })
  assert.deepEqual(view.open.map((r) => r.incident.incident_id), ['a', 'c', 'd'])
  assert.deepEqual(view.open.map((r) => r.escalated), [false, true, true])
  assert.equal(view.open[0].epoch.token, 'TNA#7')
  assert.equal(view.open[0].plan.plan_source, 'update')
  assert.equal(view.open[1].epochError, 'epoch unreadable')
  assert.equal(view.open[1].planError, 'plan unreadable')
  assert.equal(view.open[2].plan, null)
  assert.equal(view.resolvedCount, 1)
  assert.equal(view.lookbackHours, 72)
  assert.equal(view.monitorHealth.consecutive_failures, 2)
  assert.deepEqual(view.epochs.map((e) => [e.symbol, e.epoch?.token ?? null, e.epochError, e.plan?.plan_source ?? null]), [
    ['TNA', 'TNA#7', null, 'update'],
    ['SOXL', null, 'epoch unreadable', null],
    ['TQQX', 'TQQX#3', null, null],
  ])
})

test('buildExitIncidentView handles an empty or malformed payload', () => {
  const empty = { open: [], epochs: [], resolvedCount: 0, lookbackHours: null, monitorHealth: null }
  assert.deepEqual(buildExitIncidentView(null), empty)
  assert.deepEqual(buildExitIncidentView({ incidents: 'x', epochs: null, monitor_health: 'bad' }), empty)
})

test('exitIncidentBadges: absent -> null, unavailable -> error, available -> counts (null stays null)', () => {
  assert.equal(exitIncidentBadges(undefined), null)
  assert.deepEqual(exitIncidentBadges({ available: false, error: 'db locked' }), { available: false, error: 'db locked' })
  const b = exitIncidentBadges({
    available: true,
    open_count: 2,
    escalated_count: 0,
    monitor_failures: null,
    monitor_last_error: 'timeout',
    unmonitored_positions: [{ symbol: 'TNA', quantity: 10 }, { symbol: '' }],
    unmonitored_excluded_count: 1,
  })
  assert.equal(b.open, 2)
  assert.equal(b.escalated, 0)
  assert.equal(b.monitorFailures, null)
  assert.equal(b.unmonitored, 2)
  assert.deepEqual(b.unmonitoredSymbols, ['TNA'])
  assert.equal(b.unmonitoredExcluded, 1)
  assert.equal(b.lastError, 'timeout')
  assert.equal(exitIncidentBadges({ available: true, unmonitored_positions: 3 }).unmonitored, null)
})

test('reconciliationLockView: only when required; coverage true/false/unknown; no run; streak', () => {
  assert.equal(reconciliationLockView(undefined), null)
  assert.equal(reconciliationLockView({ reconciliation_required: false, lock: { active: false } }), null)
  const v = reconciliationLockView({
    reconciliation_required: true,
    lock: { active: true, reasons: ['EXECUTIONS_GAP', ''], since_utc: '2026-12-20T01:00:00+00:00' },
    latest_run: { run_id: 'r1', completed_utc: '2026-12-20T02:00:00+00:00', result: 'INCOMPLETE', coverage: { open_orders: true, executions: false } },
    incomplete_run_streak: 3,
  })
  assert.deepEqual(v.reasons, ['EXECUTIONS_GAP'])
  assert.equal(v.hasRun, true)
  assert.deepEqual(v.coverage, { openOrders: true, executions: false, positions: null })
  assert.equal(v.incompleteStreak, 3)
  const noRun = reconciliationLockView({ reconciliation_required: true, lock: { active: true }, latest_run: null, incomplete_run_streak: 0 })
  assert.equal(noRun.hasRun, false)
  assert.deepEqual(noRun.reasons, [])
  assert.equal(noRun.incompleteStreak, 0)
})
