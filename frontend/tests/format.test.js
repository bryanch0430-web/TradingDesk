import { test } from 'node:test'
import assert from 'node:assert/strict'
import {
  show, num, signed, pct, tone, asPercent,
  zonedToUtcMs, formatTaipei, formatTaipeiTime, formatBarTime, formatDuration, formatMonthDay,
} from '../src/format.js'

test('missing values', () => {
  for (const v of [null, undefined, '', NaN, Infinity, {}, true]) {
    assert.equal(num(v), '—')
    assert.equal(pct(v), '—')
    assert.equal(signed(v), '—')
    assert.equal(tone(v), '')
  }
  assert.equal(show({}), '—')
  assert.equal(show(null), '—')
  assert.equal(show('x'), 'x')
  assert.equal(show(0), '0')
})

test('decimal edge strings', () => {
  assert.equal(signed('-0.00'), '-0.00')
  assert.equal(signed('0'), '0')
  assert.equal(signed('+1.5'), '+1.5')
  assert.equal(signed('1.5'), '+1.5')
  assert.equal(num(' 12 '), '12')
  assert.equal(num('NaN'), '—')
  assert.equal(num('abc'), '—')
  assert.equal(num('1e-5'), '1e-5')
  assert.equal(num(1234567.5), '1,234,567.5')
  assert.equal(tone('-0.00'), '')
  assert.equal(pct('2.5', { sign: true }), '+2.5%')
  assert.equal(pct('4.23', { sign: true, arrow: true }), '▲ +4.23%')
  assert.equal(pct('-1.64', { sign: true, arrow: true }), '▼ -1.64%')
  assert.equal(pct('0', { arrow: true }), '0%')
})

test('asPercent', () => {
  assert.equal(asPercent(0.5), '50%')
  assert.equal(asPercent('0.125', { digits: 1 }), '12.5%')
  assert.equal(asPercent(null), '—')
  assert.equal(asPercent('1e400'), '—')
  assert.equal(asPercent(-0.001), '0%')
  assert.equal(asPercent(-0.0004, { digits: 1 }), '0%')
  assert.equal(asPercent(-0), '0%')
  assert.equal(asPercent('-0'), '0%')
  assert.equal(asPercent(-0.01), '-1%')
  assert.equal(asPercent(-0.001, { digits: 1 }), '-0.1%')
})

test('non-finite strings and signed zero edge cases', () => {
  for (const v of ['1e400', '-1e400']) {
    assert.equal(num(v), '—')
    assert.equal(signed(v), '—')
    assert.equal(pct(v), '—')
    assert.equal(asPercent(v), '—')
    assert.equal(tone(v), '')
  }
  assert.equal(signed('+0'), '0')
  assert.equal(signed('+0.00'), '0.00')
  assert.equal(signed('-0'), '0')
  assert.equal(signed(-0), '0')
  assert.equal(pct('+0', { sign: true }), '0%')
  assert.equal(pct('+0.00', { sign: true }), '0.00%')
  assert.equal(pct('-0', { sign: true }), '0%')
})

test('taipei', () => {
  assert.equal(formatTaipei('2026-12-14T18:23:31Z'), '2026-12-15 02:23')
  assert.equal(formatTaipeiTime('2026-12-14T18:23:31Z'), '02:23:31')
  assert.equal(formatTaipeiTime('2026-12-14T18:23:31'), '2026-12-14T18:23:31 (時區不明)')
  assert.equal(formatTaipei('2026-12-14T18:23:31'), '2026-12-14T18:23:31 (時區不明)')
  assert.equal(formatTaipei(null), '—')
  assert.equal(formatTaipeiTime(''), '—')
})

test('bar times', () => {
  assert.equal(formatBarTime('2026-12-11', { timeframe: '1d' }), '2026-12-11')
  assert.equal(
    formatBarTime('2026-12-14T11:30:00', { timeframe: '5m', zone: 'America/New_York' }),
    '12-15 00:30',
  )
  assert.equal(
    formatBarTime('2026-07-14T11:30:00', { timeframe: '5m', zone: 'America/New_York' }),
    '07-14 23:30',
  )
  assert.equal(
    formatBarTime('2026-12-14T11:30:00', { timeframe: '5m' }),
    '2026-12-14T11:30:00 (時區不明)',
  )
  assert.equal(
    formatBarTime('2026-12-14T11:30:00Z', { timeframe: '1m' }),
    '12-14 19:30',
  )
})

test('zonedToUtcMs', () => {
  assert.equal(zonedToUtcMs('2026-07-14T09:30', 'America/New_York'), Date.UTC(2026, 6, 14, 13, 30))
  assert.equal(zonedToUtcMs('2026-12-14T09:30:15', 'America/New_York'), Date.UTC(2026, 11, 14, 14, 30, 15))
})

test('zonedToUtcMs rejects non-string, blank, or invalid zone', () => {
  for (const zone of [undefined, null, '', '   ', 42, 'Not/A_Zone']) {
    assert.equal(Number.isNaN(zonedToUtcMs('2026-12-14T09:30:15', zone)), true)
  }
})

test('time formatters reject junk', () => {
  for (const v of [NaN, {}, true, 'not-a-date', new Date(NaN), Infinity]) {
    assert.equal(formatTaipei(v), '—')
    assert.equal(formatTaipeiTime(v), '—')
    assert.equal(formatBarTime(v, { timeframe: '5m', zone: 'America/New_York' }), '—')
    if (typeof v !== 'string') assert.equal(formatBarTime(v, { timeframe: '1d' }), '—')
  }
  assert.equal(formatBarTime('not-a-date', { timeframe: '5m' }), '—')
})

test('formatDuration formats minutes, hours, days, open trades, and invalid inputs', () => {
  assert.equal(formatDuration('2026-12-15T02:27:00Z', '2026-12-15T22:32:00Z'), '20 小時')
  assert.equal(formatDuration('2026-12-11T16:07:00Z', '2026-12-14T18:24:00Z'), '3 天')
  assert.equal(formatDuration('2026-12-15T10:00:00Z', '2026-12-15T10:45:00Z'), '45 分')
  assert.equal(
    formatDuration('2026-12-15T10:00:00Z', null, Date.parse('2026-12-15T10:45:00Z')),
    '45 分',
  )
  assert.equal(
    formatDuration('2026-12-15T10:00:00Z', null, Date.parse('2026-12-17T10:00:00Z')),
    '2 天',
  )
  assert.equal(formatDuration('x', null), '—')
  assert.equal(formatDuration(null, '2026-12-15T10:00:00Z'), '—')
  assert.equal(formatDuration('2026-12-15T10:00:00Z', 'not-a-date'), '—')
  assert.equal(formatDuration('2026-12-15T10:00:00Z', '2026-12-15T09:00:00Z'), '—')
})

test('formatMonthDay extracts MM-DD from ISO dates and rejects invalid inputs', () => {
  assert.equal(formatMonthDay('2026-12-15'), '12-15')
  assert.equal(formatMonthDay(' 2026-01-05 '), '01-05')
  for (const v of [null, undefined, '', '2026-12-15T10:00:00Z', '12-15', 20261215, {}]) {
    assert.equal(formatMonthDay(v), null)
  }
})
