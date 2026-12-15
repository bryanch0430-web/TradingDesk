import { useCallback, useEffect, useRef, useState } from 'react'

/**
 * Horizontal scroll container for wide tables.
 * Keeps the first column sticky and shows a right-edge fade only while more
 * content sits off to the right.
 */
export default function TableScroll({ children, className = '' }) {
  const scrollRef = useRef(null)
  const [edges, setEdges] = useState({ left: false, right: false })

  const updateEdges = useCallback(() => {
    const el = scrollRef.current
    if (!el) return
    const left = el.scrollLeft > 1
    const right = el.scrollWidth - el.clientWidth - el.scrollLeft > 1
    setEdges((prev) => (prev.left === left && prev.right === right ? prev : { left, right }))
  }, [])

  useEffect(() => {
    const el = scrollRef.current
    if (!el) return undefined
    updateEdges()

    if (typeof ResizeObserver !== 'undefined') {
      const ro = new ResizeObserver(updateEdges)
      ro.observe(el)
      if (el.firstElementChild) ro.observe(el.firstElementChild)
      return () => ro.disconnect()
    }

    if (typeof window !== 'undefined') {
      window.addEventListener('resize', updateEdges)
      return () => window.removeEventListener('resize', updateEdges)
    }
    return undefined
  }, [updateEdges])

  useEffect(() => {
    updateEdges()
  }, [children, updateEdges])

  const wrapCls = [
    'table-scroll-wrap',
    edges.left ? 'is-scrolled' : '',
    edges.right ? 'has-more-right' : '',
    className,
  ].filter(Boolean).join(' ')

  return (
    <div className={wrapCls}>
      <div ref={scrollRef} className="table-scroll" onScroll={updateEdges}>
        {children}
      </div>
    </div>
  )
}
