import { test } from 'node:test'
import assert from 'node:assert/strict'
import { THEMES, resolveTheme, readStoredTheme } from '../src/theme.js'

test('THEMES lists system, light, dark', () => {
  assert.deepEqual(THEMES, ['system', 'light', 'dark'])
})

test('resolveTheme falls back', () => {
  assert.equal(resolveTheme('light', true), 'light')
  assert.equal(resolveTheme('dark', false), 'dark')
  assert.equal(resolveTheme('system', true), 'dark')
  assert.equal(resolveTheme('system', false), 'light')
  assert.equal(resolveTheme('purple', true), 'dark')
  assert.equal(resolveTheme('purple', false), 'light')
  assert.equal(resolveTheme(null, false), 'light')
  assert.equal(resolveTheme(null, true), 'dark')
  assert.equal(resolveTheme(undefined, true), 'dark')
})

test('readStoredTheme falls back on corrupted or throwing storage', () => {
  assert.equal(readStoredTheme({ getItem: () => 'light' }), 'light')
  assert.equal(readStoredTheme({ getItem: () => 'dark' }), 'dark')
  assert.equal(readStoredTheme({ getItem: () => 'system' }), 'system')
  assert.equal(readStoredTheme({ getItem: () => 'purple' }), 'system')
  assert.equal(readStoredTheme({ getItem: () => null }), 'system')
  assert.equal(
    readStoredTheme({
      getItem() {
        throw new Error('storage blocked')
      },
    }),
    'system',
  )
  assert.equal(
    resolveTheme(
      readStoredTheme({
        getItem() {
          throw new Error('storage blocked')
        },
      }),
      true,
    ),
    'dark',
  )
})
