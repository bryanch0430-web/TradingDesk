// Pure trade timeline builder (no React, no DOM: node --test loads it directly).
import { num, pct, show, formatTaipei } from '../../format.js'
import {
  LEG_ROLE,
  BACKFILL_LABEL,
  BACKFILL_UNCOUNTED,
  BACKFILL_CLOSE_SCHEDULED,
  BACKFILL_CLOSE_SENT,
  DECISION_SIM,
  backfillStillHeld,
  exitReasonText,
} from '../../labels.js'

function formatDecisionLine(decision) {
  if (!decision || decision.found !== true) return null
  const headParts = []
  if (decision.action != null && String(decision.action).trim() !== '') {
    headParts.push(String(decision.action).trim())
  }
  const sizeStr = pct(decision.size_pct)
  if (sizeStr !== '—') {
    headParts.push(sizeStr)
  }
  const head = headParts.join(' ')
  const rationale = typeof decision.rationale === 'string' ? decision.rationale.trim() : ''
  const parts = [head, rationale].filter(Boolean)
  return parts.length > 0 ? parts.join(' · ') : null
}

function legArrow(action, role) {
  if (action === 'BUY') return '▲'
  if (action === 'SELL') return '▼'
  return role === 'entry' || role === 'add' ? '▲' : '▼'
}

function legActionLabel(action, rawAction) {
  if (action === 'BUY') return '買'
  if (action === 'SELL') return '賣'
  return show(rawAction)
}

// Order statuses that are still working (event_desk active set); a backfill close in one of them reads 已送出.
export const ACTIVE_ORDER_STATUSES = new Set([
  'PENDING_SEND',
  'PRE_SUBMITTED',
  'SUBMITTED',
  'PARTIALLY_FILLED',
  'PENDING_RECONCILE',
  'CANCEL_REQUESTED',
])

/** True for an order status that is still working (not terminal). */
export function isActiveOrderStatus(status) {
  return typeof status === 'string' && ACTIVE_ORDER_STATUSES.has(status)
}

function uniqueKey(seen, rawKey) {
  const count = seen.get(rawKey) || 0
  seen.set(rawKey, count + 1)
  return count === 0 ? rawKey : `${rawKey}#${count}`
}

function timeMs(iso) {
  const t = iso ? Date.parse(iso) : NaN
  return Number.isNaN(t) ? null : t
}

function reasonLine(backfill) {
  const code = typeof backfill.reason_code === 'string' ? backfill.reason_code.trim() : ''
  const start = backfill.gap_start_utc ? formatTaipei(backfill.gap_start_utc) : ''
  const end = backfill.gap_end_utc ? formatTaipei(backfill.gap_end_utc) : ''
  const parts = []
  if (code) parts.push(`原因：${exitReasonText(code)}`)
  if (start && end && start !== '—' && end !== '—') parts.push(`系統 ${start} 至 ${end} 關閉`)
  return parts.length > 0 ? parts.join('，') : null
}

/**
 * Join trade legs with decision briefs into display rows for the trade popup timeline.
 * Returns [{ key, timeUtc, roleLabel, arrow, text, decisionLine, researchId, linkable }].
 */
export function buildTimeline(legs, decisions, backfill = null) {
  const legList = Array.isArray(legs) ? legs : []
  const hasBackfill = backfill && typeof backfill === 'object'
  if (legList.length === 0 && !hasBackfill) return []

  const decisionById = new Map()
  if (Array.isArray(decisions)) {
    for (const d of decisions) {
      if (d && typeof d === 'object' && typeof d.research_id === 'string' && d.research_id) {
        decisionById.set(d.research_id, d)
      }
    }
  }

  const seenKeys = new Map()
  const rows = legList
    .filter((leg) => leg && typeof leg === 'object')
    .map((leg, idx) => {
      const rawKey = typeof leg.order_ref === 'string' && leg.order_ref
        ? leg.order_ref
        : `${leg.first_fill_utc ?? ''}|${leg.action ?? ''}|${leg.role ?? ''}|${idx}`
      const key = uniqueKey(seenKeys, rawKey)

      const action = typeof leg.action === 'string' ? leg.action.trim().toUpperCase() : ''
      const roleLabel = Object.hasOwn(LEG_ROLE, leg.role) ? LEG_ROLE[leg.role] : show(leg.role)
      const arrow = legArrow(action, leg.role)
      const text = `${legActionLabel(action, leg.action)} ${num(leg.qty)} @ ${num(leg.price)}`

      const researchId = typeof leg.research_id === 'string' && leg.research_id ? leg.research_id : null
      const decision = researchId ? decisionById.get(researchId) || null : null
      const linkable = Boolean(researchId && decision?.found === true)
      const decisionLine = formatDecisionLine(decision)

      const row = {
        key,
        timeUtc: leg.first_fill_utc || leg.last_fill_utc || null,
        roleLabel,
        arrow,
        text,
        decisionLine,
        researchId,
        linkable,
      }
      if (leg.simulated === true) {
        row.badge = BACKFILL_LABEL
        row.linkText = DECISION_SIM
        if (hasBackfill) row.reasonLine = reasonLine(backfill)
      }
      return row
    })

  if (!hasBackfill) return rows

  const uncounted = Array.isArray(backfill.uncounted) ? backfill.uncounted : []
  uncounted.forEach((u, i) => {
    if (!u || typeof u !== 'object') return
    rows.push({
      key: uniqueKey(seenKeys, `uncounted|${u.fill_id || i}`),
      timeUtc: u.fill_utc || null,
      roleLabel: BACKFILL_UNCOUNTED,
      arrow: '▼',
      text: `賣 ${num(u.qty)} @ ${num(u.price)}`,
      decisionLine: null,
      researchId: null,
      linkable: false,
      counted: false,
    })
  })

  // Stable sort by time; rows without a valid time go last, keeping input order.
  const sorted = rows
    .map((row, idx) => ({ row, idx, t: timeMs(row.timeUtc) }))
    .sort((a, b) => {
      if (a.t === null && b.t === null) return a.idx - b.idx
      if (a.t === null) return 1
      if (b.t === null) return -1
      return a.t - b.t || a.idx - b.idx
    })
    .map((x) => x.row)

  const heldRaw = backfill.still_held_qty
  const heldStr = heldRaw == null ? '' : String(heldRaw).trim()
  const heldNum = heldStr === '' ? NaN : Number(heldStr)
  if (Number.isFinite(heldNum) && heldNum > 0) {
    const row = {
      key: 'backfill|still_held',
      timeUtc: null,
      roleLabel: backfillStillHeld(heldStr),
      arrow: '',
      text: '',
      decisionLine: null,
      researchId: null,
      linkable: false,
      stillHeld: true,
    }
    // R36: a DAY limit is working now; an OPG close (or an unknown tif) waits for the next open
    if (isActiveOrderStatus(backfill.close_status)) {
      row.note = backfill.close_tif === 'DAY' ? BACKFILL_CLOSE_SENT : BACKFILL_CLOSE_SCHEDULED
    }
    sorted.push(row)
  }
  return sorted
}
