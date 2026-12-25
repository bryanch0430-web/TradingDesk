import { useCallback, useEffect, useRef, useState } from 'react'
import { createResource, initialState, isSlow, onRetryAll } from './fetchCore.js'
import { health, onRecovery } from './apiHealth.js'

// Thin React wrapper over fetchCore's resource (state machine and precedence rules live there).
// Returns { data, error, errorStatus, loading, refreshing, stale, slow, manual, lastUpdated, pollMs, reload }.
// - `data` is only ever data for the current `url`; a new url shows its cached data or loading.
// - `pollMs` in the result is the effective interval: 0 when polling is off (`enabled` false or no url).
// - Polling pauses while the tab is hidden (or slows to `hiddenPollMs`); returning to the tab fires one poll.
// - A view left in error reloads once the API answers again, also when it does not poll.
// - `reload()` = manual reload of the current url; `reload(requestUrl)` sends that url instead
//   (e.g. '?refresh=1') and stores the answer under the current url. Non-string args are ignored.

const DESK_PREFIX = '/api/desk'
const RECOVERY_GAP_MS = 5000 // one broken endpoint among healthy ones must not be retried on every answer of the others

function reportDesk(ok, atMs, url, status) {
  if (typeof url === 'string' && url.startsWith(DESK_PREFIX)) health.report(ok, atMs, status)
}

function isHidden() {
  return typeof document !== 'undefined' && document.visibilityState === 'hidden'
}

export default function useFetch(url, options = {}) {
  const { pollMs = 0, hiddenPollMs = 0, enabled = true } = options || {}
  const target = url || null
  const activePollMs = target && enabled && pollMs > 0 ? pollMs : 0

  const [snap, setSnap] = useState(() => initialState(target))
  const [nowMs, setNowMs] = useState(0)
  const resRef = useRef(null)
  const urlRef = useRef(target)

  // One resource per mounted hook, created here (not during render) so StrictMode's
  // dev remount gets a live resource after the first one is disposed.
  useEffect(() => {
    const res = createResource({ onState: setSnap, report: reportDesk })
    resRef.current = res
    return () => {
      res.dispose()
      if (resRef.current === res) resRef.current = null
    }
  }, [])

  // Initial load for each url (runs whether or not polling is enabled).
  useEffect(() => {
    urlRef.current = target
    if (target) resRef.current?.load(target, 'initial')
    else resRef.current?.cancel()
  }, [target])

  useEffect(() => {
    if (!activePollMs) return undefined
    let lastTickMs = Date.now()
    const tick = () => {
      if (isHidden() && !(hiddenPollMs > 0 && Date.now() - lastTickMs >= hiddenPollMs)) return
      lastTickMs = Date.now()
      resRef.current?.load(target, 'poll')
    }
    const id = setInterval(tick, activePollMs)
    const onVisibility = () => {
      if (!isHidden()) tick()
    }
    if (typeof document !== 'undefined') document.addEventListener('visibilitychange', onVisibility)
    return () => {
      clearInterval(id)
      if (typeof document !== 'undefined') document.removeEventListener('visibilitychange', onVisibility)
    }
  }, [target, activePollMs, hiddenPollMs])

  useEffect(() => {
    if (!target) return undefined
    let lastTryMs = 0
    return onRecovery(health, () => {
      const res = resRef.current
      if (!res || res.state.url !== target || res.state.error === null) return
      if (Date.now() - lastTryMs < RECOVERY_GAP_MS) return
      lastTryMs = Date.now()
      res.load(target, 'poll')
    })
  }, [target])

  useEffect(() => onRetryAll(() => {
    if (target) resRef.current?.load(target, 'retry')
  }, activePollMs), [target, activePollMs])

  const view = snap.url === target ? snap : initialState(target)

  // Re-evaluate `slow` once per second, only while a request is in flight.
  const inFlight = view.inFlightSince != null
  useEffect(() => {
    if (!inFlight || !activePollMs) return undefined
    const id = setInterval(() => setNowMs(Date.now()), 1000)
    return () => clearInterval(id)
  }, [inFlight, activePollMs])

  const reload = useCallback((overrideUrl) => {
    const current = urlRef.current
    const res = resRef.current
    if (!current || !res) return
    const requestUrl = typeof overrideUrl === 'string' && overrideUrl ? overrideUrl : current
    res.load(current, 'manual', { requestUrl })
  }, [])

  return {
    data: view.data,
    error: view.error,
    errorStatus: view.errorStatus,
    loading: view.loading,
    refreshing: view.refreshing,
    stale: view.stale,
    slow: isSlow(view, nowMs, activePollMs),
    manual: view.manual,
    lastUpdated: view.lastSuccessAt != null ? new Date(view.lastSuccessAt).toISOString() : null,
    pollMs: activePollMs,
    reload,
  }
}
