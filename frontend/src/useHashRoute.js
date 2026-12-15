import { useCallback, useEffect, useRef, useState } from 'react'
import { formatHash, mergeRoute, parseHash } from './route.js'

function readHash() {
  return typeof window !== 'undefined' ? window.location.hash : ''
}

export default function useHashRoute() {
  const [route, setRoute] = useState(() => parseHash(readHash()))
  const routeRef = useRef(route)

  useEffect(() => {
    if (typeof window === 'undefined') return undefined
    const sync = () => {
      const next = parseHash(window.location.hash)
      if (formatHash(next) === formatHash(routeRef.current)) return
      routeRef.current = next
      setRoute(next)
    }
    window.addEventListener('hashchange', sync)
    window.addEventListener('popstate', sync)
    return () => {
      window.removeEventListener('hashchange', sync)
      window.removeEventListener('popstate', sync)
    }
  }, [])

  const navigate = useCallback((patch, { replace = false } = {}) => {
    const prev = routeRef.current
    const prevHash = formatHash(prev)
    const next = mergeRoute(prev, patch)
    const nextHash = formatHash(next)

    routeRef.current = next
    setRoute(next)

    if (typeof window === 'undefined') return
    const currentHash = window.location.hash
    if (nextHash === currentHash) return

    const url = `${window.location.pathname}${window.location.search}${nextHash}`
    if (replace || nextHash === prevHash) {
      window.history.replaceState(null, '', url)
    } else {
      window.history.pushState(null, '', url)
    }
  }, [])

  return [route, navigate]
}
