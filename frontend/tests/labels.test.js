import { test } from 'node:test'
import assert from 'node:assert/strict'
import { FINAL_ORDER_STATUSES, detailPollMs, countArrivals } from '../src/labels.js'

test('FINAL_ORDER_STATUSES contains expected terminal statuses', () => {
  for (const status of [
    'FILLED',
    'CANCELLED',
    'INACTIVE',
    'REJECTED',
    'EXPIRED',
    'RECONCILE_NOT_FOUND',
    'BLOCKED',
  ]) {
    assert.equal(FINAL_ORDER_STATUSES.has(status), true)
  }
  assert.equal(FINAL_ORDER_STATUSES.has('PENDING_RECONCILE'), false)
  assert.equal(FINAL_ORDER_STATUSES.has('SUBMITTED'), false)
})

test('detailPollMs returns 4000 for RUNNING detail', () => {
  assert.equal(detailPollMs({ status: 'RUNNING', orders: [] }), 4000)
  assert.equal(detailPollMs({ status: 'running', orders: [{ status: 'FILLED' }] }), 4000)
})

test('detailPollMs returns 4000 for SUBMITTED order', () => {
  assert.equal(detailPollMs({ status: 'OK', orders: [{ status: 'SUBMITTED' }] }), 4000)
  assert.equal(
    detailPollMs({ status: 'OK', orders: [{ status: 'PENDING_RECONCILE' }, { status: 'SUBMITTED' }] }),
    4000,
  )
})

test('detailPollMs returns 30000 for PENDING_RECONCILE only', () => {
  assert.equal(detailPollMs({ status: 'OK', orders: [{ status: 'PENDING_RECONCILE' }] }), 30000)
  assert.equal(detailPollMs({ status: 'OK', orders: [{ status: 'pending_reconcile' }] }), 30000)
  assert.equal(
    detailPollMs({ status: 'OK', orders: [{ status: 'FILLED' }, { status: 'PENDING_RECONCILE' }] }),
    30000,
  )
})

test('detailPollMs returns 0 for blocked (lower case) and other final orders', () => {
  assert.equal(detailPollMs({ status: 'OK', orders: [{ status: 'blocked' }] }), 0)
  assert.equal(
    detailPollMs({
      status: 'OK',
      orders: [
        { status: 'FILLED' },
        { status: 'CANCELLED' },
        { status: 'INACTIVE' },
        { status: 'REJECTED' },
        { status: 'EXPIRED' },
        { status: 'RECONCILE_NOT_FOUND' },
        { status: 'BLOCKED' },
      ],
    }),
    0,
  )
  assert.equal(detailPollMs({ status: 'OK', orders: [] }), 0)
})

test('detailPollMs returns 0 for null or missing detail', () => {
  assert.equal(detailPollMs(null), 0)
  assert.equal(detailPollMs(undefined), 0)
})

test('countArrivals handles top, third, absent, and null', () => {
  const items = [
    { research_id: 'r-3' },
    { research_id: 'r-2' },
    { research_id: 'r-1' },
  ]
  assert.equal(countArrivals(items, 'r-3'), 0)
  assert.equal(countArrivals(items, 'r-1'), 2)
  assert.equal(countArrivals(items, 'r-999'), 0)
  assert.equal(countArrivals(items, null), 0)
  assert.equal(countArrivals(null, 'r-3'), 0)
  assert.equal(countArrivals([], 'r-3'), 0)
})
