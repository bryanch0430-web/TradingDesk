import { useCallback, useEffect, useState } from 'react'

// Fetch JSON from `url`; exposes loading/error state and a reload function.
export default function useFetch(url) {
  const [state, setState] = useState({ data: null, error: null, loading: true })
  const [tick, setTick] = useState(0)
  const reload = useCallback(() => setTick((t) => t + 1), [])

  useEffect(() => {
    const ctrl = new AbortController()
    setState((s) => ({ ...s, loading: true, error: null }))
    fetch(url, { signal: ctrl.signal })
      .then(async (r) => {
        if (!r.ok) {
          const body = await r.text().catch(() => '')
          throw new Error(`HTTP ${r.status} ${body.slice(0, 200)}`)
        }
        return r.json()
      })
      .then((data) => setState({ data, error: null, loading: false }))
      .catch((e) => {
        if (e.name !== 'AbortError') setState({ data: null, error: String(e.message || e), loading: false })
      })
    return () => ctrl.abort()
  }, [url, tick])

  return { ...state, reload }
}

const fmt = new Intl.DateTimeFormat('en-CA', {
  timeZone: 'Asia/Taipei',
  year: 'numeric', month: '2-digit', day: '2-digit',
  hour: '2-digit', minute: '2-digit', hourCycle: 'h23',
})

// UTC ISO string -> "YYYY-MM-DD HH:mm" in Asia/Taipei.
export function formatTaipei(iso) {
  if (!iso) return '—'
  if (typeof iso === 'string' && !/(Z|[+-]\d{2}:?\d{2})$/i.test(iso.trim())) return `${iso} (無時區)`
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return String(iso)
  const p = Object.fromEntries(fmt.formatToParts(d).map((x) => [x.type, x.value]))
  return `${p.year}-${p.month}-${p.day} ${p.hour}:${p.minute}`
}
