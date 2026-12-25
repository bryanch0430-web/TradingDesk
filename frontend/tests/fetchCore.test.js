import { test, beforeEach } from 'node:test'
import assert from 'node:assert/strict'
import {
  createResource, isSlow, cache, retryAll, onRetryAll, activePollMs,
} from '../src/fetchCore.js'

// Fake fetch: every call returns a pending promise the test settles by hand.
// With honorAbort (default) an abort rejects like the real fetch does.
function makeFetch({ honorAbort = true } = {}) {
  const calls = []
  const fetchImpl = (url, { signal } = {}) => new Promise((resolve, reject) => {
    calls.push({ url, signal, resolve, reject })
    if (honorAbort && signal) {
      signal.addEventListener('abort', () => reject(new DOMException('aborted', 'AbortError')))
    }
  })
  return { fetchImpl, calls }
}

const okJson = (data) => ({ ok: true, status: 200, json: async () => data })
const httpErr = (status) => ({ ok: false, status, text: '<html>' })

const T0 = 1_700_000_000_000
const fixedNow = () => T0
const A = '/api/desk/chart?symbol=TNA&timeframe=1d&limit=90'
const B = '/api/desk/chart?symbol=FAZ&timeframe=1d&limit=90'
const U = '/api/desk/watches?status=ACTIVE'

beforeEach(() => cache.clear())

test('initial success', async () => {
  const f = makeFetch()
  const r = createResource({ fetchImpl: f.fetchImpl, now: fixedNow })
  const p = r.load(U, 'initial')
  assert.equal(r.state.loading, true)
  assert.equal(r.state.refreshing, true)
  assert.equal(r.state.inFlightSince, T0)
  f.calls[0].resolve(okJson({ items: [{ symbol: 'TNA' }] }))
  assert.equal(await p, 'done')
  assert.deepEqual(r.state.data, { items: [{ symbol: 'TNA' }] })
  assert.equal(r.state.url, U)
  assert.equal(r.state.loading, false)
  assert.equal(r.state.refreshing, false)
  assert.equal(r.state.stale, false)
  assert.equal(r.state.error, null)
  assert.equal(r.state.lastSuccessAt, fixedNow())
  assert.equal(r.state.inFlightSince, null)
})

test('polls while in flight are skipped', async () => {
  const f = makeFetch()
  const r = createResource({ fetchImpl: f.fetchImpl, now: fixedNow })
  const first = r.load(U, 'initial')
  const extra = [r.load(U, 'poll'), r.load(U, 'poll'), r.load(U, 'poll')]
  assert.equal(f.calls.length, 1)
  assert.deepEqual(await Promise.all(extra), ['skipped', 'skipped', 'skipped'])
  f.calls[0].resolve(okJson({ items: [] }))
  assert.equal(await first, 'done')
  assert.equal(f.calls.length, 1)
})

test('manual supersedes poll', async () => {
  const f = makeFetch()
  const r = createResource({ fetchImpl: f.fetchImpl, now: fixedNow })
  const first = r.load(U, 'poll')
  const second = r.load(U, 'manual')
  assert.equal(await first, 'aborted')
  assert.equal(f.calls.length, 2)
  assert.equal(f.calls[0].signal.aborted, true)
  assert.equal(r.state.manual, true)
  f.calls[1].resolve(okJson({ items: [] }))
  assert.equal(await second, 'done')
  assert.equal(r.state.manual, false)
  assert.deepEqual(r.state.data, { items: [] })
})

test('url switch', async () => {
  const f = makeFetch()
  const r = createResource({ fetchImpl: f.fetchImpl, now: fixedNow })
  const pa = r.load(A, 'initial')
  r.load(B, 'initial')
  assert.equal(await pa, 'aborted')
  assert.equal(f.calls[0].signal.aborted, true)
  assert.equal(r.state.url, B)
  assert.equal(r.state.data, null)
  assert.equal(r.state.loading, true)
})

test('late response ignored', async () => {
  const f = makeFetch({ honorAbort: false })
  const r = createResource({ fetchImpl: f.fetchImpl, now: fixedNow })
  const pa = r.load(A, 'initial')
  const pb = r.load(B, 'initial')
  const before = r.state
  f.calls[0].resolve(okJson({ symbol: 'TNA' }))
  assert.equal(await pa, 'aborted')
  assert.equal(r.state.data, null)
  assert.equal(r.state, before)
  assert.equal(cache.get(A), undefined)
  f.calls[1].resolve(okJson({ symbol: 'FAZ' }))
  assert.equal(await pb, 'done')
  assert.deepEqual(r.state.data, { symbol: 'FAZ' })
})

test('background failure keeps data', async () => {
  const f = makeFetch()
  const r = createResource({ fetchImpl: f.fetchImpl, now: fixedNow })
  const p1 = r.load(U, 'initial')
  f.calls[0].resolve(okJson({ items: [{ symbol: 'UPRO' }] }))
  await p1
  const p2 = r.load(U, 'poll')
  f.calls[1].resolve(httpErr(500))
  assert.equal(await p2, 'done')
  assert.deepEqual(r.state.data, { items: [{ symbol: 'UPRO' }] })
  assert.equal(r.state.stale, true)
  assert.equal(r.state.error, 'HTTP 500')
  assert.equal(r.state.loading, false)
  assert.equal(r.state.lastSuccessAt, T0)
})

test('error without data persists', async () => {
  const f = makeFetch()
  const r = createResource({ fetchImpl: f.fetchImpl, now: fixedNow })
  const p1 = r.load(U, 'initial')
  f.calls[0].resolve(httpErr(500))
  await p1
  assert.equal(r.state.error, 'HTTP 500')
  assert.equal(r.state.loading, false)
  assert.equal(r.state.stale, false)
  const p2 = r.load(U, 'poll')
  assert.equal(r.state.error, 'HTTP 500')
  assert.equal(r.state.loading, false)
  assert.equal(r.state.refreshing, true)
  f.calls[1].reject(new TypeError('Failed to fetch'))
  await p2
  assert.equal(r.state.error, 'Failed to fetch')
  assert.equal(r.state.loading, false)
  assert.equal(r.state.data, null)
})

test('non-JSON error body', async () => {
  const f = makeFetch()
  const reports = []
  const r = createResource({ fetchImpl: f.fetchImpl, now: fixedNow, report: (...a) => reports.push(a) })
  const p1 = r.load(U, 'initial')
  f.calls[0].resolve({ ok: false, status: 502, text: '<html>' })
  assert.equal(await p1, 'done')
  assert.equal(r.state.error, 'HTTP 502')
  assert.equal(reports.length, 1)
  assert.equal(reports[0][0], false)
  assert.equal(reports[0][1], T0)

  const p2 = r.load(U, 'poll')
  f.calls[1].resolve({ ok: true, status: 200, json: async () => { throw new SyntaxError('Unexpected token <') } })
  assert.equal(await p2, 'done')
  assert.equal(r.state.error, '回應不是 JSON')
  assert.equal(r.state.loading, false)
})

test('cache', async () => {
  const f1 = makeFetch()
  const r1 = createResource({ fetchImpl: f1.fetchImpl, now: fixedNow })
  const p = r1.load(U, 'initial')
  f1.calls[0].resolve(okJson({ items: [{ symbol: 'TMF' }] }))
  await p
  assert.deepEqual(cache.get(U), { data: { items: [{ symbol: 'TMF' }] }, lastSuccessAt: T0 })

  const f2 = makeFetch()
  const r2 = createResource({ fetchImpl: f2.fetchImpl, now: fixedNow })
  r2.load(U, 'initial')
  assert.deepEqual(r2.state.data, { items: [{ symbol: 'TMF' }] })
  assert.equal(r2.state.loading, false)
  assert.equal(r2.state.refreshing, true)
  assert.equal(r2.state.lastSuccessAt, T0)
  assert.equal(f2.calls.length, 1)
})

test('requestUrl', async () => {
  const f = makeFetch()
  const r = createResource({ fetchImpl: f.fetchImpl, now: fixedNow })
  const p = r.load('/api/desk/overview', 'manual', { requestUrl: '/api/desk/overview?refresh=1' })
  assert.equal(f.calls[0].url, '/api/desk/overview?refresh=1')
  f.calls[0].resolve(okJson({ positions: [] }))
  assert.equal(await p, 'done')
  assert.equal(r.state.url, '/api/desk/overview')
  assert.deepEqual(r.state.data, { positions: [] })
  assert.deepEqual(cache.get('/api/desk/overview').data, { positions: [] })
  assert.equal(cache.get('/api/desk/overview?refresh=1'), undefined)
})

test('isSlow', () => {
  const pollMs = 10000
  const s = { inFlightSince: T0 }
  assert.equal(isSlow(s, T0 + 2 * pollMs, pollMs), false)
  assert.equal(isSlow(s, T0 + 2 * pollMs + 1, pollMs), true)
  assert.equal(isSlow({ inFlightSince: null }, T0 + 10 * pollMs, pollMs), false)
  assert.equal(isSlow(s, T0 + 10 * pollMs, 0), false)
  assert.equal(isSlow({ inFlightSince: 0 }, 2 * pollMs + 1, pollMs), true)
})

// Extra cases for the precedence rules this module defines beyond the brief.
test('second manual with the same requestUrl is skipped', async () => {
  const f = makeFetch()
  const r = createResource({ fetchImpl: f.fetchImpl, now: fixedNow })
  const opts = { requestUrl: '/api/desk/overview?refresh=1' }
  const p1 = r.load('/api/desk/overview', 'manual', opts)
  assert.equal(await r.load('/api/desk/overview', 'manual', opts), 'skipped')
  assert.equal(f.calls.length, 1)
  f.calls[0].resolve(okJson({}))
  assert.equal(await p1, 'done')
})

test('retry aborts and restarts a hung request', async () => {
  const f = makeFetch()
  const r = createResource({ fetchImpl: f.fetchImpl, now: fixedNow })
  const p1 = r.load(U, 'poll')
  const p2 = r.load(U, 'retry')
  assert.equal(await p1, 'aborted')
  assert.equal(f.calls.length, 2)
  f.calls[1].resolve(okJson({ items: [] }))
  assert.equal(await p2, 'done')
})

test('dispose silences late results', async () => {
  const f = makeFetch({ honorAbort: false })
  const states = []
  const r = createResource({ fetchImpl: f.fetchImpl, now: fixedNow, onState: (s) => states.push(s) })
  const p = r.load(U, 'initial')
  const n = states.length
  r.dispose()
  assert.equal(f.calls[0].signal.aborted, true)
  f.calls[0].resolve(okJson({ items: [] }))
  assert.equal(await p, 'aborted')
  assert.equal(states.length, n)
  assert.equal(await r.load(U, 'manual'), 'skipped')
})

test('retry registry', () => {
  const hits = []
  const off1 = onRetryAll(() => hits.push('a'), 10000)
  const off2 = onRetryAll(() => hits.push('b'), 8000)
  const off3 = onRetryAll(() => hits.push('c'), 0)
  assert.equal(activePollMs(), 8000)
  retryAll()
  assert.deepEqual(hits, ['a', 'b', 'c'])
  off2()
  assert.equal(activePollMs(), 10000)
  off1()
  assert.equal(activePollMs(), null)
  off3()
  assert.equal(activePollMs(), null)
})

test('4xx exposes errorStatus and does not report API down; 5xx and non-JSON do', async () => {
  const f = makeFetch()
  const reports = []
  const r = createResource({ fetchImpl: f.fetchImpl, now: fixedNow, report: (...a) => reports.push(a) })

  const p404 = r.load('/api/desk/decisions/missing', 'initial')
  f.calls[0].resolve(httpErr(404))
  assert.equal(await p404, 'done')
  assert.equal(r.state.error, 'HTTP 404')
  assert.equal(r.state.errorStatus, 404)
  assert.equal(reports.length, 0)

  const p400 = r.load('/api/desk/decisions/bad', 'initial')
  f.calls[1].resolve(httpErr(400))
  assert.equal(await p400, 'done')
  assert.equal(r.state.error, 'HTTP 400')
  assert.equal(r.state.errorStatus, 400)
  assert.equal(reports.length, 0)

  const p500 = r.load('/api/desk/decisions/err', 'initial')
  f.calls[2].resolve(httpErr(500))
  assert.equal(await p500, 'done')
  assert.equal(r.state.error, 'HTTP 500')
  assert.equal(r.state.errorStatus, 500)
  assert.equal(reports.length, 1)
  assert.equal(reports[0][0], false)
  assert.equal(reports[0][3], 500)

  const pOk = r.load('/api/desk/decisions/err', 'retry')
  f.calls[3].resolve(okJson({ research_id: 'err' }))
  assert.equal(await pOk, 'done')
  assert.equal(r.state.error, null)
  assert.equal(r.state.errorStatus, null)
  assert.equal(reports.length, 2)
  assert.equal(reports[1][0], true)
})

test('cancel aborts in-flight request and allows subsequent load', async () => {
  const f = makeFetch()
  const r = createResource({ fetchImpl: f.fetchImpl, now: fixedNow })
  const pa = r.load(A, 'initial')
  assert.equal(r.state.loading, true)
  r.cancel()
  assert.equal(f.calls[0].signal.aborted, true)
  assert.equal(await pa, 'aborted')
  assert.equal(r.state.url, null)
  assert.equal(r.state.loading, false)
  assert.equal(r.state.refreshing, false)

  const pb = r.load(B, 'initial')
  f.calls[1].resolve(okJson({ symbol: 'FAZ' }))
  assert.equal(await pb, 'done')
  assert.deepEqual(r.state.data, { symbol: 'FAZ' })
})

test('a hung request fails after the limit and polling goes on', async (t) => {
  t.mock.timers.enable({ apis: ['setTimeout'] })
  for (const honorAbort of [true, false]) {
    const reports = []
    const f = makeFetch({ honorAbort })
    const r = createResource({ fetchImpl: f.fetchImpl, now: fixedNow, timeoutMs: 45000, report: (...a) => reports.push(a[0]) })
    const p = r.load(U, 'poll')
    t.mock.timers.tick(44999)
    assert.equal(await r.load(U, 'poll'), 'skipped')
    t.mock.timers.tick(1)
    assert.equal(await p, 'done')
    assert.equal(r.state.error, '45 秒沒有回應')
    assert.equal(r.state.inFlightSince, null)
    assert.deepEqual(reports, [false])
    const again = r.load(U, 'poll')
    f.calls[1].resolve(okJson({ items: [] }))
    assert.equal(await again, 'done')
    assert.equal(r.state.error, null)
    cache.clear()
  }
})

test('a body that never arrives also times out; a manual refresh may take longer', async (t) => {
  t.mock.timers.enable({ apis: ['setTimeout'] })
  const f = makeFetch()
  const r = createResource({ fetchImpl: f.fetchImpl, now: fixedNow, timeoutMs: 1000, manualTimeoutMs: 5000 })
  const p = r.load(U, 'manual')
  f.calls[0].resolve({ ok: true, status: 200, json: () => new Promise(() => {}) })
  t.mock.timers.tick(1000)
  assert.equal(r.state.refreshing, true)
  t.mock.timers.tick(4000)
  assert.equal(await p, 'done')
  assert.equal(r.state.error, '5 秒沒有回應')
})
