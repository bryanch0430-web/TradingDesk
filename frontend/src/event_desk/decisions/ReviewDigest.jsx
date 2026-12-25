import { show } from '../../format.js'
import { symbolsText } from '../../labels.js'
import { HELD_REASONS, agoText } from '../../triggers.js'

/** The held-back signals an hourly review read (event payload `digest`), so the review can be checked against them. */
export default function ReviewDigest({ event }) {
  const digest = event?.event_type === 'SCHEDULED_REVIEW' ? event.payload?.digest : null
  if (!digest) return null
  const items = Array.isArray(digest.items) ? digest.items : []
  return (
    <div className="gate-card gate-neutral">
      <div className="gate-head">
        <span className="gate-tag">本次總覽讀到的訊號 ({items.length + (digest.not_shown || 0)})</span>
        {event.payload.held?.length > 0 && <span className="muted">當時持倉：{event.payload.held.join('、')}</span>}
      </div>
      {items.length === 0
        ? <p className="muted">沒有待審訊號，只檢查持倉。</p>
        : (
          <ul className="held-items">
            {items.map((it, i) => (
              <li key={`${it.type}-${it.id}-${i}`}>
                <b>{symbolsText(it.symbols)}</b>
                <span className="held-text">{show(it.text)}</span>
                <span className="muted">{HELD_REASONS[it.type] || show(it.type)} · 當時 {agoText(it.age_minutes * 60)}</span>
              </li>
            ))}
          </ul>
        )}
    </div>
  )
}
