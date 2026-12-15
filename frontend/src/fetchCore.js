// Framework-free fetch state machine behind useFetch (no React imports: node --test loads it).
//
// Precedence for a resource (one per hook):
// - A different url always aborts the request in flight and starts a new one.
// - Same url in flight: 'poll' and 'initial' are skipped (never abort);
//   a 'manual' with the same requestUrl as an in-flight 'manual' is skipped (no stacked refresh=1);
//   any other 'manual' or 'retry' aborts the request in flight and restarts.
// - No client-side timeout: a hung request blocks polls until it settles or a manual/retry replaces it.
// - Data is kept on failure (stale); an error stays until the next success.

const EMPTY = Object.freeze({
  url: null,
  data: null,
  error: null,
  errorStatus: null,
  loading: false,
  refreshing: false,
  stale: false,
  manual: false,
  lastSuccessAt: null,
  inFlightSince: null,
})

// URL-keyed cache of the last good data, shared by every resource in the page.
const cacheStore = new Map()
export const cache = {
  get: (url) => cacheStore.get(url),
  set: (url, entry) => { cacheStore.set(url, entry) },
  clear: () => { cacheStore.clear() },
}

// State shown for `url` before any request ran: cached data if any, else loading.
export function initialState(url) {
  if (!url) return EMPTY
  const hit = cache.get(url)
  return {
    ...EMPTY,
    url,
    data: hit ? hit.data : null,
    lastSuccessAt: hit ? hit.lastSuccessAt : null,
    loading: !hit,
  }
}

export function isSlow(state, nowMs, pollMs) {
  const since = state ? state.inFlightSince : null
  return since != null && pollMs > 0 && nowMs - since > 2 * pollMs
}

function errorText(e) {
  const msg = e && typeof e === 'object' && 'message' in e ? e.message : e
  return String(msg || '請求失敗')
}

export function createResource({
  fetchImpl = fetch,
  now = Date.now,
  onState = () => {},
  report = () => {},
} = {}) {
  let state = EMPTY
  let seq = 0
  let current = null // { id, ctrl, kind, requestUrl }
  let disposed = false

  const set = (patch) => {
    state = { ...state, ...patch }
    if (!disposed) onState(state)
  }
  const isCurrent = (id) => !disposed && current !== null && current.id === id
  const settle = () => {
    current = null
    return { loading: false, refreshing: false, manual: false, inFlightSince: null }
  }
  const fail = (url, message, status = null) => {
    const errorStatus = typeof status === 'number' && Number.isFinite(status) ? status : null
    set({ ...settle(), error: message, errorStatus, stale: state.data !== null })
    // 4xx responses mean the API answered; only network errors, 5xx, and malformed JSON count as down.
    if (errorStatus === null || errorStatus < 400 || errorStatus >= 500) {
      report(false, now(), url, errorStatus)
    }
    return 'done'
  }

  async function load(url, kind, { requestUrl = url } = {}) {
    if (disposed || !url) return 'skipped'
    const sameUrl = state.url === url
    if (current !== null) {
      if (sameUrl) {
        if (kind === 'poll' || kind === 'initial') return 'skipped'
        if (kind === 'manual' && current.kind === 'manual' && current.requestUrl === requestUrl) {
          return 'skipped'
        }
      }
      current.ctrl.abort()
      current = null
    }

    const id = ++seq
    const ctrl = new AbortController()
    current = { id, ctrl, kind, requestUrl }
    const inFlight = { refreshing: true, manual: kind === 'manual', inFlightSince: now() }
    if (sameUrl) {
      set({ ...inFlight, loading: state.data === null && state.error === null })
    } else {
      const seed = initialState(url)
      state = seed
      set({ ...inFlight, loading: seed.data === null })
    }

    let response
    try {
      response = await fetchImpl(requestUrl, { signal: ctrl.signal })
    } catch (e) {
      if (!isCurrent(id)) return 'aborted'
      if (e && e.name === 'AbortError') {
        set(settle())
        return 'aborted'
      }
      return fail(url, errorText(e))
    }
    if (!isCurrent(id)) return 'aborted'
    if (!response || !response.ok) {
      const status = response && typeof response.status === 'number' ? response.status : null
      return fail(url, `HTTP ${status ?? '?'}`, status)
    }

    let data
    try {
      data = await response.json()
    } catch {
      if (!isCurrent(id)) return 'aborted'
      return fail(url, '回應不是 JSON')
    }
    if (!isCurrent(id)) return 'aborted'

    const at = now()
    cache.set(url, { data, lastSuccessAt: at })
    set({ ...settle(), data, error: null, errorStatus: null, stale: false, lastSuccessAt: at })
    report(true, at, url)
    return 'done'
  }

  function cancel() {
    if (current !== null) {
      current.ctrl.abort()
      current = null
    }
    if (state !== EMPTY) {
      state = EMPTY
      if (!disposed) onState(state)
    }
  }

  function dispose() {
    disposed = true
    if (current !== null) current.ctrl.abort()
    current = null
  }

  return {
    load,
    cancel,
    dispose,
    get state() { return state },
  }
}

// App-wide "立即重試": every mounted hook registers a retry callback and its active poll interval.
const retryRegistry = new Set()

export function onRetryAll(fn, pollMs) {
  const entry = { fn, pollMs }
  retryRegistry.add(entry)
  return () => { retryRegistry.delete(entry) }
}

export function retryAll() {
  for (const entry of [...retryRegistry]) entry.fn()
}

export function activePollMs() {
  let min = null
  for (const { pollMs } of retryRegistry) {
    if (pollMs > 0 && (min === null || pollMs < min)) min = pollMs
  }
  return min
}
