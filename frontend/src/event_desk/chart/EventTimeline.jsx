import { useState } from 'react'
import { formatTaipei } from '../../format.js'
import Chip from '../../components/Chip.jsx'
import { eventStatusMeta, eventText, eventTypeMeta, splitEventRows } from './events.js'

/**
 * Event list for the K-line tab. `placed` is [{ event, index }] from placeEvents: every entry carries the same
 * number as its line on the chart. Reads only the generic event shape (see events.js).
 */
export default function EventTimeline({ placed, selectedId, onSelect, onOpenDecision, partial = false }) {
  const [showAll, setShowAll] = useState(false)
  const { shown, hidden } = splitEventRows(placed)
  const rows = showAll ? [...shown, ...hidden] : shown
  if (shown.length === 0 && hidden.length === 0) return null

  return (
    <div className="event-timeline">
      <div className="desk-status-row compact">
        <span className="muted">
          事件時間軸：編號與圖上紫色直線相同，直線落在事件建立的時間；點擊可在圖上標示
          {partial ? '（狀態資料暫時無法載入，只列出追蹤中的事件）' : ''}
        </span>
      </div>
      {rows.length > 0 && (
        <ol className="event-timeline-list">
          {rows.map(({ event, index }) => {
            const type = eventTypeMeta(event.type)
            const st = eventStatusMeta(event)
            const select = () => onSelect?.(event, index)
            return (
              <li
                key={event.id}
                className={`event-item ${event.active ? 'is-active' : 'is-inactive'}${selectedId === event.id ? ' is-selected' : ''}`}
                tabIndex={0}
                onClick={select}
                onKeyDown={(e) => {
                  if (e.target !== e.currentTarget) return
                  if (e.key === 'Enter' || e.key === ' ') {
                    e.preventDefault()
                    select()
                  }
                }}
              >
                <span className="event-badge" style={{ background: type.color }}>{event.n}</span>
                <Chip>{type.label}</Chip>
                <span className="event-text">{eventText(event)}</span>
                <Chip tone={st.tone}>{st.label}</Chip>
                <span className="muted nowrap">{event.timeUtc ? formatTaipei(event.timeUtc) : '—'}</span>
                {(event.extras || []).map((x) => (
                  <span key={x.label} className="muted nowrap">
                    {x.label} {x.timeUtc ? formatTaipei(x.timeUtc) : x.text}
                  </span>
                ))}
                {index < 0 && <span className="muted nowrap">不在圖表範圍</span>}
                {event.researchId && onOpenDecision && (
                  <button
                    type="button"
                    className="link-btn"
                    onClick={(e) => {
                      e.stopPropagation()
                      onOpenDecision(event.researchId)
                    }}
                  >
                    來源決策
                  </button>
                )}
              </li>
            )
          })}
        </ol>
      )}
      {hidden.length > 0 && (
        <button type="button" className="link-btn" onClick={() => setShowAll((v) => !v)}>
          {showAll ? '收合已結束事件' : `顯示其餘 ${hidden.length} 筆已結束、不在圖表範圍的事件`}
        </button>
      )}
    </div>
  )
}
