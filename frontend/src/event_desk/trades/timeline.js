// Pure trade timeline builder (no React, no DOM: node --test loads it directly).
import { num, pct, show } from '../../format.js'
import {
  LEG_ROLE,
  BACKFILL_LABEL,
  BACKFILL_UNCOUNTED,
  BACKFILL_CLOSE_SCHEDULED,
  DECISION_SIM,
  backfillStillHeld,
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

/**
 * Join trade legs with decision briefs into display rows for the trade popup timeline.
 * Returns [{ key, timeUtc, roleLabel, arrow, text, decisionLine, researchId, linkable }].
 */
export function buildTimeline(legs, decisions, backfill = null) {
  if (!Array.isArray(legs) || legs.length === 0) return []

  const decisionById = new Map()
  if (Array.isArray(decisions)) {
    for (const d of decisions) {
      if (d && typeof d === 'object' && typeof d.research_id === 'string' && d.research_id) {
        decisionById.set(d.research_id, d)
      }
    }
  }

  const seenKeys = new Map()
  const rows = legs
    .filter((leg) => leg && typeof leg === 'object')
    .map((leg, idx) => {
      const rawKey = typeof leg.order_ref === 'string' && leg.order_ref
        ? leg.order_ref
        : `${leg.first_fill_utc ?? ''}|${leg.action ?? ''}|${leg.role ?? ''}|${idx}`
      const count = seenKeys.get(rawKey) || 0
      seenKeys.set(rawKey, count + 1)
      const key = count === 0 ? rawKey : `${rawKey}#${count}`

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
      }
      return row
    })

  if (backfill && typeof backfill === 'object') {
    const extra = []
    const uncounted = Array.isArray(backfill.uncounted) ? backfill.uncounted : []
    uncounted.forEach((u, i) => {
      if (!u || typeof u !== 'object') return
      extra.push({
        key: `uncounted|${u.fill_id ?? i}`,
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
    rows.push(...extra)
    rows.sort((a, b) => {
      const ta = a.timeUtc ? Date.parse(a.timeUtc) : NaN
      const tb = b.timeUtc ? Date.parse(b.timeUtc) : NaN
      if (Number.isNaN(ta) || Number.isNaN(tb)) return 0
      return ta - tb
    })
    const held = backfill.still_held_qty
    if (held != null && String(held).trim() !== '' && Number(held) !== 0) {
      const row = {
        key: 'backfill|still_held',
        timeUtc: null,
        roleLabel: backfillStillHeld(held),
        arrow: '▼',
        text: '',
        decisionLine: null,
        researchId: null,
        linkable: false,
        counted: false,
      }
      if (backfill.close_status) row.note = BACKFILL_CLOSE_SCHEDULED
      rows.push(row)
    }
  }
  return rows
}
