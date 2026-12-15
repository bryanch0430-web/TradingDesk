import { test } from 'node:test'
import assert from 'node:assert/strict'
import { num } from '../src/format.js'

test('num groups thousands', () => {
  assert.equal(num('127717.41'), '127,717.41')
})
