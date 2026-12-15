import { test } from 'node:test'
import assert from 'node:assert/strict'
import { cancelWatch } from '../src/event_desk/watchActions.js'

test('cancelWatch returns ok on success and sends POST with empty JSON body', async () => {
  const calls = []
  const fakeFetch = async (url, init) => {
    calls.push({ url, init })
    return { ok: true, status: 200 }
  }

  const res = await cancelWatch('watch-TNA-1', fakeFetch)

  assert.deepEqual(res, { ok: true })
  assert.equal(calls.length, 1)
  assert.equal(calls[0].url, '/api/desk/watches/watch-TNA-1/cancel')
  assert.equal(calls[0].init.method, 'POST')
  assert.equal(calls[0].init.headers['Content-Type'], 'application/json')
  assert.equal(calls[0].init.body, '{}')
})

test('cancelWatch returns HTTP 500 on 500 response', async () => {
  const fakeFetch = async () => ({ ok: false, status: 500 })

  const res = await cancelWatch('watch-FAZ-2', fakeFetch)

  assert.deepEqual(res, { ok: false, error: 'HTTP 500' })
})

test('cancelWatch returns error message on network rejection', async () => {
  const fakeFetch = async () => {
    throw new Error('network down')
  }

  const res = await cancelWatch('watch-UPRO-3', fakeFetch)

  assert.deepEqual(res, { ok: false, error: 'network down' })
})

test('cancelWatch encodes slash in watchId', async () => {
  let seenUrl = null
  const fakeFetch = async (url) => {
    seenUrl = url
    return { ok: true, status: 200 }
  }

  const res = await cancelWatch('a/b', fakeFetch)

  assert.deepEqual(res, { ok: true })
  assert.equal(seenUrl, '/api/desk/watches/a%2Fb/cancel')
})

test('cancelWatch rejects blank, null, undefined, and whitespace watchId without calling fetchImpl', async () => {
  let called = 0
  const fakeFetch = async () => {
    called += 1
    return { ok: true, status: 200 }
  }

  for (const badId of ['', '   ', null, undefined, NaN]) {
    const res = await cancelWatch(badId, fakeFetch)
    assert.deepEqual(res, { ok: false, error: '無效的追蹤編號' })
  }
  assert.equal(called, 0)
})
