import { test } from 'node:test'
import assert from 'node:assert/strict'
import { defaultRoute, parseHash, formatHash, mergeRoute } from '../src/route.js'

test('default route for empty and root hashes', () => {
  const expected = {
    view: 'positions',
    tradeId: null,
    researchId: null,
    symbol: null,
    tf: null,
    range: null,
    at: null,
    filters: { date: '', symbol: '', trigger_type: '', outcome: '' },
    hidden: [],
  }
  assert.deepEqual(parseHash(''), expected)
  assert.deepEqual(parseHash('#'), expected)
  assert.deepEqual(parseHash('#/'), expected)
  assert.deepEqual(parseHash('#/positions'), expected)
  assert.deepEqual(parseHash(null), expected)
  assert.deepEqual(parseHash(undefined), expected)
})

test('parses decisions route with id and filters', () => {
  const r = parseHash('#/decisions/abc?symbol=TNA&outcome=BUY')
  assert.deepEqual(r, {
    view: 'decisions',
    tradeId: null,
    researchId: 'abc',
    symbol: null,
    tf: null,
    range: null,
    at: null,
    filters: { date: '', symbol: 'TNA', trigger_type: '', outcome: 'BUY' },
    hidden: [],
  })
})

test('parses chart route with tf, range, at and hide', () => {
  const r = parseHash('#/chart/FAZ?tf=5m&range=90&at=2026-12-14T18%3A23%3A31Z&hide=NEWS_ARRIVAL,KLINE_ALERT')
  assert.deepEqual(r, {
    view: 'chart',
    tradeId: null,
    researchId: null,
    symbol: 'FAZ',
    tf: '5m',
    range: '90',
    at: '2026-12-14T18:23:31Z',
    filters: { date: '', symbol: '', trigger_type: '', outcome: '' },
    hidden: ['NEWS_ARRIVAL', 'KLINE_ALERT'],
  })
})

test('bad hashes fall back to default route', () => {
  const def = defaultRoute()
  assert.deepEqual(parseHash('#/%E0%A4%A/x'), def)
  assert.deepEqual(parseHash('#/nope'), def)
  assert.deepEqual(parseHash('#/decisions/%E0%A4%A'), def)
  assert.deepEqual(parseHash('#/chart/TNA?at=%E0%A4%A'), def)
  assert.deepEqual(parseHash('#/decisions/a/b'), def)
  assert.deepEqual(parseHash('#/positions/extra'), def)
})

test('id encoding round-trips reserved characters', () => {
  const route = {
    ...defaultRoute(),
    view: 'decisions',
    researchId: 'r/1?x',
  }
  const hash = formatHash(route)
  assert.equal(hash, '#/decisions/r%2F1%3Fx')
  assert.deepEqual(parseHash(hash), route)

  const withFilters = {
    ...route,
    filters: { date: '2026-12-14', symbol: 'UPRO', trigger_type: 'NEWS', outcome: 'HOLD' },
  }
  const hashWithFilters = formatHash(withFilters)
  assert.equal(hashWithFilters, '#/decisions/r%2F1%3Fx?date=2026-12-14&symbol=UPRO&trigger_type=NEWS&outcome=HOLD')
  assert.deepEqual(parseHash(hashWithFilters), withFilters)
})

test('canonical hashes round-trip unchanged', () => {
  const canonical = [
    '#/positions',
    '#/decisions',
    '#/decisions/abc?symbol=TNA&outcome=BUY',
    '#/decisions/abc?date=2026-12-14&symbol=TNA&trigger_type=NEWS&outcome=BUY',
    '#/decisions/r%2F1%3Fx',
    '#/chart',
    '#/chart/FAZ?tf=5m&range=90&at=2026-12-14T18%3A23%3A31Z&hide=NEWS_ARRIVAL,KLINE_ALERT',
    '#/chart/ERY?tf=1h',
  ]
  for (const h of canonical) {
    assert.equal(formatHash(parseHash(h)), h)
  }
})

test('formatHash omits empty params', () => {
  assert.equal(formatHash(defaultRoute()), '#/positions')
  assert.equal(
    formatHash({ ...defaultRoute(), view: 'decisions' }),
    '#/decisions',
  )
  assert.equal(
    formatHash({ ...defaultRoute(), view: 'chart', symbol: 'TMF', tf: '', range: null, at: '', hidden: [] }),
    '#/chart/TMF',
  )
})

test('mergeRoute patches fields without clobbering siblings', () => {
  const start = parseHash('#/chart/FAZ?tf=5m&range=90&hide=NEWS_ARRIVAL')
  const updated = mergeRoute(start, { range: '180' })
  assert.equal(formatHash(updated), '#/chart/FAZ?tf=5m&range=180&hide=NEWS_ARRIVAL')

  const decStart = parseHash('#/decisions/abc?symbol=TNA')
  const decNext = mergeRoute(decStart, { filters: { outcome: 'BUY' } })
  assert.equal(formatHash(decNext), '#/decisions/abc?symbol=TNA&outcome=BUY')
})

test('chart tf and range reject injected or unknown values and accept allowlisted options', () => {
  const injRange = parseHash('#/chart/TNA?range=90%26refresh%3D1')
  assert.equal(injRange.view, 'chart')
  assert.equal(injRange.symbol, 'TNA')
  assert.equal(injRange.range, null)

  const injTf = parseHash('#/chart/TNA?tf=5m%26refresh%3D1')
  assert.equal(injTf.view, 'chart')
  assert.equal(injTf.symbol, 'TNA')
  assert.equal(injTf.tf, null)

  const unknown = parseHash('#/chart/FAZ?tf=2h&range=999')
  assert.equal(unknown.tf, null)
  assert.equal(unknown.range, null)
  assert.equal(
    formatHash({ ...defaultRoute(), view: 'chart', symbol: 'FAZ', tf: '2h', range: '999' }),
    '#/chart/FAZ',
  )

  for (const tf of ['1d', '1h', '5m', '1m']) {
    const r = parseHash(`#/chart/UPRO?tf=${tf}`)
    assert.equal(r.tf, tf)
    assert.equal(formatHash(r), `#/chart/UPRO?tf=${tf}`)
  }
  for (const range of ['30', '90', '180', '500']) {
    const r = parseHash(`#/chart/TMF?range=${range}`)
    assert.equal(r.range, range)
    assert.equal(formatHash(r), `#/chart/TMF?range=${range}`)
  }
})

test('parses and formats trades route with valid tradeId', () => {
  const list = parseHash('#/trades')
  assert.deepEqual(list, { ...defaultRoute(), view: 'trades', tradeId: null })
  assert.equal(formatHash(list), '#/trades')

  const id = 'TNA-20261211T160700Z'
  const detail = parseHash(`#/trades/${id}`)
  assert.deepEqual(detail, { ...defaultRoute(), view: 'trades', tradeId: id })
  assert.equal(formatHash(detail), `#/trades/${id}`)

  const opened = mergeRoute(list, { tradeId: 'FAZ-20261211T174000Z' })
  assert.equal(formatHash(opened), '#/trades/FAZ-20261211T174000Z')
  const closed = mergeRoute(opened, { tradeId: null })
  assert.equal(formatHash(closed), '#/trades')
})

test('rejects tampered or invalid tradeId in trades route', () => {
  for (const badHash of ['#/trades/..%2Fx', '#/trades/tna-20261211T160700Z', '#/trades/TNA-2026']) {
    const r = parseHash(badHash)
    assert.equal(r.view, 'trades')
    assert.equal(r.tradeId, null)
  }
  assert.equal(formatHash({ ...defaultRoute(), view: 'trades', tradeId: '../x' }), '#/trades')
  assert.equal(formatHash({ ...defaultRoute(), view: 'trades', tradeId: 'tna-20261211T160700Z' }), '#/trades')
})
