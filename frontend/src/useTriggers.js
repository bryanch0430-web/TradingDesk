import { useCallback, useEffect, useMemo, useState } from 'react'
import useFetch from './useFetch.js'
import { SEEN_STORAGE_KEY, newTriggerIds, parseSeen, seenMarker } from './triggers.js'

function readSeen() {
  try { return parseSeen(window.localStorage.getItem(SEEN_STORAGE_KEY)) } catch { return null }
}

// Current triggers for the whole page (strip and card). Polls slowly in a hidden tab too, so the count in the tab
// title still tells the user that something fired.
export default function useTriggers(autoRefresh) {
  const res = useFetch('/api/desk/triggers', { pollMs: 10000, hiddenPollMs: 60000, enabled: autoRefresh })
  const [seen, setSeen] = useState(readSeen)

  // First visit: what is already there is not news.
  if (seen === null && res.data) {
    const first = seenMarker(res.data)
    if (first) setSeen(first)
  }

  useEffect(() => {
    if (!seen) return
    try { window.localStorage.setItem(SEEN_STORAGE_KEY, JSON.stringify(seen)) } catch { /* storage unavailable */ }
  }, [seen])

  const newIds = useMemo(() => newTriggerIds(res.data?.latest, seen), [res.data, seen])
  const markRead = useCallback(() => setSeen((old) => seenMarker(res.data) ?? old), [res.data])

  useEffect(() => {
    const base = document.title.replace(/^\(\d+\+?\) /, '')
    document.title = newIds.length > 0 ? `(${newIds.length}) ${base}` : base
  }, [newIds.length])

  return { res, newIds, markRead }
}
