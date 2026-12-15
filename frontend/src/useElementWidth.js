import { useEffect, useState } from 'react'

/** Measures an element's content-box width via ResizeObserver (0 before first measure). */
export default function useElementWidth(ref) {
  const [width, setWidth] = useState(0)

  useEffect(() => {
    const el = ref?.current
    if (!el) return undefined

    const update = (next) => {
      const w = Number.isFinite(next) && next > 0 ? Math.floor(next) : 0
      setWidth((prev) => (prev === w ? prev : w))
    }

    if (typeof ResizeObserver !== 'undefined') {
      const ro = new ResizeObserver((entries) => {
        const entry = entries[entries.length - 1]
        if (!entry) return
        update(entry.contentRect?.width ?? el.clientWidth)
      })
      ro.observe(el)
      return () => ro.disconnect()
    }

    const onResize = () => update(el.clientWidth)
    onResize()
    if (typeof window !== 'undefined') {
      window.addEventListener('resize', onResize)
      return () => window.removeEventListener('resize', onResize)
    }
    return undefined
  }, [ref])

  return width
}
