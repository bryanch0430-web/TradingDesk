import { test } from 'node:test'
import assert from 'node:assert/strict'
import { createHealth, isApiDown, health, onRecovery } from '../src/apiHealth.js'

test('threshold', () => {
  const h = createHealth()
  h.report(false, 0)
  h.report(false, 10000)
  assert.equal(h.snapshot().downSince, 0)
  assert.equal(isApiDown(h.snapshot(), 29999), false)
  assert.equal(isApiDown(h.snapshot(), 30000), true)
  h.report(true, 31000)
  assert.equal(isApiDown(h.snapshot(), 31000), false)
  assert.deepEqual(h.snapshot(), { downSince: null, lastOkAt: 31000 })
})

test('subscribe and stable snapshot', () => {
  const h = createHealth()
  assert.deepEqual(h.snapshot(), { downSince: null, lastOkAt: null })
  assert.equal(isApiDown(h.snapshot(), 1e12), false)
  const seen = []
  const off = h.subscribe((s) => seen.push(s))
  h.report(true, 5000)
  const s1 = h.snapshot()
  assert.equal(h.snapshot(), s1)
  h.report(false, 6000)
  h.report(false, 7000)
  assert.equal(seen.length, 2)
  assert.deepEqual(seen[1], { downSince: 6000, lastOkAt: 5000 })
  off()
  h.report(true, 8000)
  assert.equal(seen.length, 2)
  assert.equal(isApiDown(h.snapshot(), 8000 + 60000), false)
})

test('custom threshold and singleton', () => {
  assert.equal(isApiDown({ downSince: 100, lastOkAt: null }, 1100, 1000), true)
  assert.equal(isApiDown({ downSince: 100, lastOkAt: null }, 1099, 1000), false)
  assert.equal(typeof health.report, 'function')
  assert.equal(typeof health.subscribe, 'function')
  assert.equal(typeof health.snapshot, 'function')
})

test('4xx status does not mark API down while 5xx and null status do', () => {
  const h = createHealth()
  h.report(false, 1000, 404)
  h.report(false, 2000, 400)
  h.report(false, 3000, 422)
  assert.equal(h.snapshot().downSince, null)
  assert.equal(isApiDown(h.snapshot(), 60000), false)

  h.report(false, 4000, 502)
  assert.equal(h.snapshot().downSince, 4000)
  assert.equal(isApiDown(h.snapshot(), 34000), true)

  const h2 = createHealth()
  h2.report(false, 5000, null)
  assert.equal(h2.snapshot().downSince, 5000)
})

test('onRecovery fires once per down -> up, not on every success', () => {
  const h = createHealth()
  let n = 0
  const off = onRecovery(h, () => { n += 1 })
  h.report(true, 1)
  h.report(true, 2)
  assert.equal(n, 0)
  h.report(false, 3)
  h.report(false, 4)
  assert.equal(n, 0)
  h.report(true, 5)
  h.report(true, 6)
  assert.equal(n, 1)
  h.report(false, 7)
  off()
  h.report(true, 8)
  assert.equal(n, 1)
})

test('onRecovery knows that the API was already down when it was registered', () => {
  const h = createHealth()
  h.report(false, 1)
  let n = 0
  onRecovery(h, () => { n += 1 })
  h.report(true, 2)
  assert.equal(n, 1)
})
