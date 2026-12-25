import { num, pct, show, formatTaipei } from '../../format.js'
import { WATCH_RELATION, conditionLabel, watchStatusMeta } from '../../labels.js'
import Chip from '../../components/Chip.jsx'
import { KvItems } from './ToolSnapshotSummary.jsx'

/** Current-status chip of the watch a set_kline_watch / cancel_kline_watch tool call touched (matched by step). */
export function WatchStatusChip({ watches, step }) {
  const w = (watches || []).find((x) => x && x.step === step && x.found)
  if (!w) return null
  const st = watchStatusMeta(w.effective_status || w.status)
  return <Chip tone={st.tone}>追蹤器目前狀態：{st.label}</Chip>
}

/**
 * AI K-line watches this research run set, cancelled or was triggered by (API: decision detail `kline_watches`),
 * each with the watch's current status.
 */
export default function ResearchWatches({ watches, researchId, onSelectResearch }) {
  const list = Array.isArray(watches) ? watches.filter((w) => w && typeof w === 'object') : []
  if (list.length === 0) return null
  return (
    <div className="gate-card gate-neutral">
      <div className="gate-head">
        <span className="gate-tag">AI K 線價格／形態追蹤器 ({list.length})</span>
        <span className="muted">本次研究設定、取消，或觸發本次研究的追蹤器；狀態為目前狀態</span>
      </div>
      <div className="watch-card-list">
        {list.map((w) => {
          const st = watchStatusMeta(w.effective_status || w.status)
          const src = w.source_research_id
          return (
            <div key={`${w.relation}-${w.watch_id}`} className="tool-trace-card">
              <div className="tool-trace-head">
                <div className="tool-trace-title">
                  <Chip>{WATCH_RELATION[w.relation] || show(w.relation)}</Chip>
                  {w.found ? (
                    <b>{show(w.symbol)} [{show(w.timeframe)}] {conditionLabel(w.condition)}</b>
                  ) : (
                    <b>查無此追蹤器的資料</b>
                  )}
                  <code className="muted tool-code">{w.watch_id}</code>
                </div>
                <div className="tool-trace-meta">
                  {w.step != null && <span className="muted">工具步驟 #{w.step}</span>}
                  {w.found && <Chip tone={st.tone}>狀態：{st.label}</Chip>}
                </div>
              </div>
              {w.found && (
                <KvItems items={[
                  ['目標價', w.target_price != null && w.target_price !== '' ? num(w.target_price) : null],
                  ['漲跌幅門檻', w.target_pct != null && w.target_pct !== '' ? pct(w.target_pct) : null],
                  ['最小量比', Number(w.min_vol_ratio || 0) > 0 ? `${num(w.min_vol_ratio)}x` : null],
                  ['建立時間', w.created_utc ? formatTaipei(w.created_utc) : null],
                  ['到期', w.expires_utc ? formatTaipei(w.expires_utc) : null],
                  ['觸發時間', w.triggered_utc ? formatTaipei(w.triggered_utc) : null],
                  ['觸發價', w.trigger_price != null && w.trigger_price !== '' ? num(w.trigger_price) : null],
                  ['最後更新', w.updated_utc && w.updated_utc !== w.created_utc ? formatTaipei(w.updated_utc) : null],
                ]} />
              )}
              {w.found && w.note && <p className="muted tool-note-spaced">備註：{w.note}</p>}
              {w.found && src && src !== researchId && onSelectResearch && (
                <p className="muted tool-note-spaced">
                  最後設定此追蹤器的研究：
                  <button type="button" className="link-btn" onClick={() => onSelectResearch(src)}>{src}</button>
                </p>
              )}
            </div>
          )
        })}
      </div>
    </div>
  )
}
