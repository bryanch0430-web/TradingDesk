import { useId, useState } from 'react'

export default function InfoTip({ text, label = '詳細說明' }) {
  const [open, setOpen] = useState(false)
  const tipId = useId()

  const content = typeof text === 'string' ? text.trim() : ''
  if (!content) return null

  return (
    <span className="info-tip">
      <button
        type="button"
        className={`info-tip-btn${open ? ' is-open' : ''}`}
        aria-label={label}
        aria-expanded={open}
        aria-describedby={open ? tipId : undefined}
        onClick={(e) => {
          e.stopPropagation()
          setOpen((v) => !v)
        }}
        onKeyDown={(e) => {
          if (e.key === 'Escape' && open) {
            e.stopPropagation()
            setOpen(false)
          }
        }}
      >
        ⓘ
      </button>
      {open && (
        <span
          id={tipId}
          role="note"
          className="info-tip-text"
          onClick={(e) => e.stopPropagation()}
        >
          {content}
        </span>
      )}
    </span>
  )
}
