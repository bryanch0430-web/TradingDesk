import { test } from 'node:test'
import assert from 'node:assert/strict'
import { redoResearch } from '../src/event_desk/decisionActions.js'

test('redoResearch sends POST and returns the queued event id', async () => {
  const calls = []
  const fakeFetch = async (url, init) => {
    calls.push({ url, init })
    return { ok: true, status: 201, json: async () => ({ event_id: 'ev_redo_abc', inserted: true }) }
  }
  const res = await redoResearch('res_4c07ee034490', fakeFetch)
  assert.deepEqual(res, { ok: true, eventId: 'ev_redo_abc' })
  assert.equal(calls[0].url, '/api/desk/decisions/res_4c07ee034490/redo')
  assert.equal(calls[0].init.method, 'POST')
  assert.equal(calls[0].init.body, '{}')
})

test('redoResearch shows the server reason on 409', async () => {
  const fakeFetch = async () => ({ ok: false, status: 409, json: async () => ({ detail: 'IBKR paper 尚未連線' }) })
  assert.deepEqual(await redoResearch('res_1', fakeFetch), { ok: false, error: 'IBKR paper 尚未連線' })
})

test('redoResearch falls back to HTTP status and handles network errors', async () => {
  assert.deepEqual(await redoResearch('res_1', async () => ({ ok: false, status: 500, json: async () => { throw new Error('x') } })), { ok: false, error: 'HTTP 500' })
  assert.deepEqual(await redoResearch('res_1', async () => { throw new Error('offline') }), { ok: false, error: 'offline' })
})

test('redoResearch rejects an empty id without calling fetch', async () => {
  let called = false
  const res = await redoResearch('  ', async () => { called = true })
  assert.equal(called, false)
  assert.equal(res.ok, false)
})
