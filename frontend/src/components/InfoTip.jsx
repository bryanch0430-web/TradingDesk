import { useCallback, useEffect, useId, useLayoutEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'

const MARGIN = 8
const GAP = 6

// Floating explanation behind an ⓘ button. The text is a fixed-position popover in a portal on <body>, so opening
// it never changes the width or height of the table cell (or chip row) the button sits in. It opens below the
// button, flips above when there is no room below, stays inside the viewport, follows scroll / resize while open,
// and closes on a click outside, a second click on the button, or Escape.
export default function InfoTip({ text, label = '詳細說明' }) {
  const [open, setOpen] = useState(false)
  const tipId = useId()
  const btnRef = useRef(null)
  const tipRef = useRef(null)

  const content = typeof text === 'string' ? text.trim() : ''

  // Writes the position straight to the popover's style: it follows every scroll without a React render.
  const place = useCallback(() => {
    const btn = btnRef.current
    const tip = tipRef.current
    if (!btn || !tip) return
    const r = btn.getBoundingClientRect()
    const vw = document.documentElement.clientWidth || window.innerWidth
    const vh = window.innerHeight
    const tw = tip.offsetWidth
    const th = tip.offsetHeight
    const left = Math.max(MARGIN, Math.min(r.left, vw - MARGIN - tw))
    let top = r.bottom + GAP
    let placement = 'below'
    if (top + th > vh - MARGIN) {
      if (r.top - GAP - th >= MARGIN) {
        top = r.top - GAP - th
        placement = 'above'
      } else {
        top = Math.max(MARGIN, vh - MARGIN - th)
      }
    }
    tip.style.left = `${Math.round(left)}px`
    tip.style.top = `${Math.round(top)}px`
    tip.dataset.placement = placement
  }, [])

  useLayoutEffect(() => {
    if (open) place()
  }, [open, content, place])

  useEffect(() => {
    if (!open) return undefined
    const onMove = () => place()
    const onPointerDown = (e) => {
      const t = e.target
      if (btnRef.current?.contains(t) || tipRef.current?.contains(t)) return
      setOpen(false)
    }
    const onKey = (e) => {
      if (e.key !== 'Escape') return
      // Close the tip only, not an enclosing dialog that also listens for Escape.
      e.stopPropagation()
      setOpen(false)
    }
    // Scroll does not bubble: capture catches table, modal and page scrollers alike.
    window.addEventListener('scroll', onMove, true)
    window.addEventListener('resize', onMove)
    document.addEventListener('pointerdown', onPointerDown, true)
    document.addEventListener('keydown', onKey, true)
    return () => {
      window.removeEventListener('scroll', onMove, true)
      window.removeEventListener('resize', onMove)
      document.removeEventListener('pointerdown', onPointerDown, true)
      document.removeEventListener('keydown', onKey, true)
    }
  }, [open, place])

  if (!content) return null

  return (
    <span className="info-tip">
      <button
        ref={btnRef}
        type="button"
        className={`info-tip-btn${open ? ' is-open' : ''}`}
        aria-label={label}
        aria-expanded={open}
        aria-describedby={open ? tipId : undefined}
        onClick={(e) => {
          e.stopPropagation()
          setOpen((v) => !v)
        }}
      >
        ⓘ
      </button>
      {open && typeof document !== 'undefined' && createPortal(
        <span
          ref={tipRef}
          id={tipId}
          role="note"
          className="info-tip-text info-tip-pop"
          onClick={(e) => e.stopPropagation()}
        >
          {content}
        </span>,
        document.body,
      )}
    </span>
  )
}
