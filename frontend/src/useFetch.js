import { useCallback, useEffect, useRef, useState } from 'react'

// Fetch JSON from `url`; exposes loading/refreshing/error/lastUpdated and reload(overrideUrl?).
// Optional `{ pollMs, enabled }`: silently refreshes in background without wiping existing UI data.
export default function useFetch(url, options = {}) {
  const { pollMs = 0, enabled = true } = options || {}
  const [state, setState] = useState({
    data: null,
    error: null,
    loading: Boolean(url),
    refreshing: false,
    lastUpdated: null,
    loadedUrl: null,
  })
  const [tick, setTick] = useState(0)
  const ctrlRef = useRef(null)
  const mountedRef = useRef(true)
  const urlRef = useRef(url)
  urlRef.current = url

  useEffect(() => {
    mountedRef.current = true
    return () => {
      mountedRef.current = false
      ctrlRef.current?.abort()
    }
  }, [])

  const doFetch = useCallback(async (targetUrl, { silent = false } = {}) => {
    if (!targetUrl) return
    ctrlRef.current?.abort()
    const ctrl = new AbortController()
    ctrlRef.current = ctrl
    const canonicalUrl = urlRef.current || targetUrl
    setState((s) => {
      const hasData = s.loadedUrl === canonicalUrl && s.data !== null
      if (silent && hasData) {
        return { ...s, refreshing: true }
      }
      return { ...s, loading: true, refreshing: true, error: null }
    })
    try {
      const r = await fetch(targetUrl, { signal: ctrl.signal })
      if (!r.ok) {
        const body = await r.text().catch(() => '')
        throw new Error(`HTTP ${r.status} ${body.slice(0, 200)}`)
      }
      const data = await r.json()
      if (!mountedRef.current || ctrl.signal.aborted) return
      setState({
        data,
        error: null,
        loading: false,
        refreshing: false,
        lastUpdated: new Date().toISOString(),
        loadedUrl: canonicalUrl,
      })
    } catch (e) {
      if (e.name === 'AbortError' || !mountedRef.current) return
      setState((s) => {
        const hasData = s.loadedUrl === canonicalUrl && s.data !== null
        if (silent && hasData) {
          return { ...s, refreshing: false }
        }
        return {
          ...s,
          data: hasData ? s.data : null,
          error: String(e.message || e),
          loading: false,
          refreshing: false,
        }
      })
    }
  }, [])

  useEffect(() => {
    if (!url) {
      ctrlRef.current?.abort()
      setState({
        data: null,
        error: null,
        loading: false,
        refreshing: false,
        lastUpdated: null,
        loadedUrl: null,
      })
      return undefined
    }
    doFetch(url, { silent: false })
    return () => {
      ctrlRef.current?.abort()
    }
  }, [url, tick, doFetch])

  useEffect(() => {
    if (!url || !pollMs || pollMs <= 0 || !enabled) {
      return undefined
    }
    const triggerSilent = () => {
      if (typeof document !== 'undefined' && document.visibilityState === 'hidden') return
      if (urlRef.current) doFetch(urlRef.current, { silent: true })
    }
    const id = setInterval(triggerSilent, pollMs)
    const onVis = () => {
      if (typeof document !== 'undefined' && document.visibilityState === 'visible') {
        triggerSilent()
      }
    }
    if (typeof document !== 'undefined') {
      document.addEventListener('visibilitychange', onVis)
    }
    return () => {
      clearInterval(id)
      if (typeof document !== 'undefined') {
        document.removeEventListener('visibilitychange', onVis)
      }
    }
  }, [url, pollMs, enabled, doFetch])

  const reload = useCallback((overrideUrl) => {
    if (typeof overrideUrl === 'string' && overrideUrl) {
      doFetch(overrideUrl, { silent: false })
      return
    }
    setTick((t) => t + 1)
  }, [doFetch])

  return { ...state, reload }
}
