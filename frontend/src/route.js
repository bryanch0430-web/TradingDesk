// Pure hash-route parser and formatter (no React, no window access at import time).

export const VIEWS = ['positions', 'trades', 'decisions', 'chart']
export const VALID_TIMEFRAMES = new Set(['1d', '1h', '5m', '1m'])
export const VALID_RANGES = new Set(['30', '90', '180', '500'])
export const TRADE_ID_RE = /^[A-Z0-9.-]{1,10}-\d{8}T\d{6}Z$/
const VALID_VIEWS = new Set(VIEWS)
const DECISION_FILTER_KEYS = ['date', 'symbol', 'trigger_type', 'outcome']

export function emptyFilters() {
  return { date: '', symbol: '', trigger_type: '', outcome: '' }
}

export function defaultRoute() {
  return {
    view: 'positions',
    tradeId: null,
    researchId: null,
    symbol: null,
    tf: null,
    range: null,
    at: null,
    filters: emptyFilters(),
    hidden: [],
  }
}

function parseQuery(queryPart) {
  const params = new Map()
  if (!queryPart) return params
  for (const pair of queryPart.split('&')) {
    if (!pair) continue
    const eq = pair.indexOf('=')
    const key = decodeURIComponent(eq >= 0 ? pair.slice(0, eq) : pair)
    const val = eq >= 0 ? decodeURIComponent(pair.slice(eq + 1)) : ''
    if (key) params.set(key, val)
  }
  return params
}

export function parseHash(hash) {
  if (typeof hash !== 'string') return defaultRoute()
  let raw = hash.startsWith('#') ? hash.slice(1) : hash
  if (raw === '' || raw === '/') return defaultRoute()
  if (raw.startsWith('/')) raw = raw.slice(1)

  const qIdx = raw.indexOf('?')
  const pathPart = qIdx >= 0 ? raw.slice(0, qIdx) : raw
  const queryPart = qIdx >= 0 ? raw.slice(qIdx + 1) : ''
  const rawSegs = pathPart.split('/')

  try {
    const view = decodeURIComponent(rawSegs[0])
    if (!VALID_VIEWS.has(view)) return defaultRoute()
    if (rawSegs.length > 2) return defaultRoute()

    const params = parseQuery(queryPart)

    if (view === 'positions') {
      if (rawSegs.length === 2 && rawSegs[1] !== '') return defaultRoute()
      return defaultRoute()
    }

    const seg1 = rawSegs.length === 2 ? decodeURIComponent(rawSegs[1]) : ''

    if (view === 'trades') {
      return {
        ...defaultRoute(),
        view: 'trades',
        tradeId: seg1 && TRADE_ID_RE.test(seg1) ? seg1 : null,
      }
    }

    if (view === 'decisions') {
      const filters = emptyFilters()
      for (const k of DECISION_FILTER_KEYS) {
        const v = params.get(k)
        if (v) filters[k] = v
      }
      return {
        ...defaultRoute(),
        view: 'decisions',
        researchId: seg1 || null,
        filters,
      }
    }

    const rawHide = params.get('hide') || ''
    const hidden = rawHide
      ? [...new Set(rawHide.split(',').filter(Boolean))]
      : []

    const rawTf = params.get('tf')
    const rawRange = params.get('range')

    return {
      ...defaultRoute(),
      view: 'chart',
      symbol: seg1 || null,
      tf: rawTf && VALID_TIMEFRAMES.has(rawTf) ? rawTf : null,
      range: rawRange && VALID_RANGES.has(rawRange) ? rawRange : null,
      at: params.get('at') || null,
      // `rid`: the decision whose marker the chart highlights (set by "locate on chart"; one-shot like `at`).
      researchId: params.get('rid') || null,
      hidden,
    }
  } catch {
    return defaultRoute()
  }
}

export function formatHash(route) {
  const r = route && typeof route === 'object' ? route : {}
  const view = VALID_VIEWS.has(r.view) ? r.view : 'positions'

  if (view === 'positions') return '#/positions'

  if (view === 'trades') {
    return typeof r.tradeId === 'string' && TRADE_ID_RE.test(r.tradeId)
      ? `#/trades/${encodeURIComponent(r.tradeId)}`
      : '#/trades'
  }

  if (view === 'decisions') {
    const base = typeof r.researchId === 'string' && r.researchId
      ? `#/decisions/${encodeURIComponent(r.researchId)}`
      : '#/decisions'
    const f = r.filters && typeof r.filters === 'object' ? r.filters : {}
    const qs = []
    for (const k of DECISION_FILTER_KEYS) {
      const v = typeof f[k] === 'string' ? f[k] : ''
      if (v) qs.push(`${k}=${encodeURIComponent(v)}`)
    }
    return qs.length ? `${base}?${qs.join('&')}` : base
  }

  const base = typeof r.symbol === 'string' && r.symbol
    ? `#/chart/${encodeURIComponent(r.symbol)}`
    : '#/chart'
  const qs = []
  if (typeof r.tf === 'string' && VALID_TIMEFRAMES.has(r.tf)) qs.push(`tf=${encodeURIComponent(r.tf)}`)
  if (typeof r.range === 'string' && VALID_RANGES.has(r.range)) qs.push(`range=${encodeURIComponent(r.range)}`)
  if (typeof r.at === 'string' && r.at) qs.push(`at=${encodeURIComponent(r.at)}`)
  if (typeof r.researchId === 'string' && r.researchId) qs.push(`rid=${encodeURIComponent(r.researchId)}`)
  const hidden = Array.isArray(r.hidden)
    ? [...new Set(r.hidden.filter((k) => typeof k === 'string' && k))]
    : []
  if (hidden.length > 0) {
    qs.push(`hide=${hidden.map(encodeURIComponent).join(',')}`)
  }
  return qs.length ? `${base}?${qs.join('&')}` : base
}

export function mergeRoute(current, patch) {
  const base = current && typeof current === 'object' ? current : defaultRoute()
  const p = patch && typeof patch === 'object' ? patch : {}
  const baseFilters = base.filters && typeof base.filters === 'object' ? base.filters : emptyFilters()
  const filters = p.filters && typeof p.filters === 'object'
    ? {
        date: p.filters.date !== undefined ? String(p.filters.date ?? '') : (baseFilters.date || ''),
        symbol: p.filters.symbol !== undefined ? String(p.filters.symbol ?? '') : (baseFilters.symbol || ''),
        trigger_type: p.filters.trigger_type !== undefined ? String(p.filters.trigger_type ?? '') : (baseFilters.trigger_type || ''),
        outcome: p.filters.outcome !== undefined ? String(p.filters.outcome ?? '') : (baseFilters.outcome || ''),
      }
    : { ...emptyFilters(), ...baseFilters }

  const view = p.view !== undefined ? p.view : base.view
  // researchId belongs to the view it was set in (a decision's detail, or the chart's highlighted decision):
  // switching view or chart symbol without naming one clears it, so it never leaks into the other view.
  const keepResearchId = view === base.view && (p.symbol === undefined || (p.symbol || null) === base.symbol)
  const next = {
    view,
    tradeId: p.tradeId !== undefined ? (p.tradeId || null) : base.tradeId,
    researchId: p.researchId !== undefined ? (p.researchId || null) : (keepResearchId ? base.researchId : null),
    symbol: p.symbol !== undefined ? (p.symbol || null) : base.symbol,
    tf: p.tf !== undefined ? (p.tf || null) : base.tf,
    range: p.range !== undefined ? (p.range || null) : base.range,
    at: p.at !== undefined ? (p.at || null) : base.at,
    filters,
    hidden: p.hidden !== undefined
      ? (Array.isArray(p.hidden) ? [...p.hidden] : [])
      : (Array.isArray(base.hidden) ? [...base.hidden] : []),
  }
  return parseHash(formatHash(next))
}
