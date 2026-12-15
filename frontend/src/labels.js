// Decision polling status rules and arrival counting (no React imports: node --test loads it).

export const FINAL_ORDER_STATUSES = new Set([
  'FILLED',
  'CANCELLED',
  'INACTIVE',
  'REJECTED',
  'EXPIRED',
  'RECONCILE_NOT_FOUND',
  'BLOCKED',
])

/**
 * Polling interval (ms) for a decision detail record:
 * - 4000 while RUNNING or any order is neither final nor PENDING_RECONCILE
 * - 30000 while the only non-final orders are PENDING_RECONCILE
 * - 0 otherwise (including null/missing detail)
 */
export function detailPollMs(detail) {
  if (!detail || typeof detail !== 'object') return 0
  if (String(detail.status || '').toUpperCase() === 'RUNNING') return 4000

  const orders = Array.isArray(detail.orders) ? detail.orders : []
  let hasPendingReconcile = false
  for (const order of orders) {
    const status = String(order?.status || '').toUpperCase()
    if (FINAL_ORDER_STATUSES.has(status)) continue
    if (status === 'PENDING_RECONCILE') {
      hasPendingReconcile = true
    } else {
      return 4000
    }
  }
  return hasPendingReconcile ? 30000 : 0
}

/**
 * Count how many newer items appeared above `seenTopId` in a newest-first list.
 * Returns 0 when `seenTopId` is null/empty or absent from `items`.
 */
export function countArrivals(items, seenTopId) {
  if (!seenTopId || !Array.isArray(items) || items.length === 0) return 0
  const idx = items.findIndex((it) => it && it.research_id === seenTopId)
  return idx > 0 ? idx : 0
}
