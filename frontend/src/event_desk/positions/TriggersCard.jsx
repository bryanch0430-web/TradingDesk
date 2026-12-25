import { useState } from 'react'
import { formatTaipei, show } from '../../format.js'
import { TRIGGER_LABELS, symbolsText } from '../../labels.js'
import { shortTaipei } from '../../deskStatus.js'
import { HELD_REASONS, agoText, heldGroups, leadText, outcomeChip, reviewText, tradeLines } from '../../triggers.js'
import SyncStatus from '../../components/SyncStatus.jsx'
import StateBlock from '../../components/StateBlock.jsx'
import Chip from '../../components/Chip.jsx'
import WatchesTable from './WatchesTable.jsx'

export const TRIGGERS_ANCHOR = 'desk-triggers'
const SHORT_LIST = 3
const PART_NAMES = { watches: '追蹤器', held_back: '待審訊號', running: '進行中的研究', latest: '最近觸發' }

function RunningNote({ runs, onOpenDecision }) {
  return runs.map((r) => (
    <div key={r.research_id} className="notice running-note" role="status">
      <span>
        {r.suspect ? '這筆研究可能已中斷：' : 'AI 正在研究：'}
        {TRIGGER_LABELS[r.event_type] || show(r.event_type)} {symbolsText(r.symbols)}（{agoText(r.age_seconds)}開始）
      </span>
      <button type="button" className="link-btn" onClick={() => onOpenDecision(r.research_id)}>查看</button>
    </div>
  ))
}

// One line; opens to the single signals.
function HeldBack({ held }) {
  const items = held?.items || []
  const review = <span className="muted">{reviewText(held)}</span>
  const tooOld = held?.too_old_by_then > 0
    ? <p className="muted">另有 {held.too_old_by_then} 則新聞到總覽時已太舊，不會交給 AI。</p>
    : null
  if (items.length === 0) return <div className="held-list">{review}{tooOld}</div>
  return (
    <details className="held-list">
      <summary>
        <b>待審 {held.count}</b>：{heldGroups(items).map(([label, n]) => `${label} ${n}`).join(' · ')} {review}
      </summary>
      <ul>
        {items.map((it, i) => (
          <li key={`${it.type}-${it.id}-${i}`}>
            <b>{symbolsText(it.symbols)}</b>
            <span className="held-text">{show(it.text)}</span>
            <span className="muted">{HELD_REASONS[it.type] || show(it.type)} · {agoText(it.age_minutes * 60)}</span>
          </li>
        ))}
      </ul>
      {held.not_shown > 0 && <p className="muted">另有 {held.not_shown} 則未列出，AI 也只會看到數量。</p>}
      {tooOld}
    </details>
  )
}

// One line per trigger; opens to the headline, the full reason and the decision link.
function TriggerItem({ t, isNew, onOpenDecision }) {
  const chip = outcomeChip(t.outcome)
  const trades = tradeLines(t.outcome)
  const reasons = trades.length > 0
    ? trades.map((line) => `${line.text}${line.reason ? `：${line.reason}` : ''}`)
    : [t.outcome?.reason].filter(Boolean)
  return (
    <li className={isNew ? 'trigger-item is-new' : 'trigger-item'}>
      <details>
        <summary>
          {isNew && <span className="new-tag">新</span>}
          <span className="muted trigger-time" title={formatTaipei(t.received_utc)}>{shortTaipei(t.received_utc)}</span>
          <b>{symbolsText(t.symbols)}</b>
          <span>{TRIGGER_LABELS[t.event_type] || show(t.event_type)}</span>
          <Chip tone={chip.tone}>{chip.label}</Chip>
          <span className="muted trigger-brief">{reasons[0] || show(t.headline)}</span>
        </summary>
        <div className="trigger-more">
          <p className="muted">{show(t.headline)}（{agoText(t.age_seconds)}）</p>
          {reasons.map((text, i) => <p key={i}>{text}</p>)}
          {t.research_id && (
            <button type="button" className="link-btn" onClick={() => onOpenDecision(t.research_id)}>決策詳情</button>
          )}
        </div>
      </details>
    </li>
  )
}

export default function TriggersCard({ triggers, workerDown, onLocateChart, onOpenDecision }) {
  const { res, newIds, markRead } = triggers
  const d = res.data
  const missing = res.errorStatus === 404
  const view = missing ? { ...res, data: null, error: '交易台 API 是舊版本，請重新啟動 API' } : res
  const latest = d?.latest || []
  // a normal run already shows as "AI 研究中" on its own row
  const runs = (d?.running || []).filter((r) => r.suspect || !latest.some((t) => t.event_id === r.event_id))
  const [showAll, setShowAll] = useState(false)
  // new triggers are the newest, so they are always inside the short list
  const visible = showAll ? latest : latest.slice(0, Math.max(SHORT_LIST, newIds.length))
  return (
    <section className="card" id={TRIGGERS_ANCHOR}>
      <div className="card-head">
        <h2>目前觸發</h2>
        <div className="controls">
          {newIds.length > 0 && (
            <button type="button" className="active-btn" onClick={markRead}>將 {newIds.length} 則標為已讀</button>
          )}
          <SyncStatus res={res} />
        </div>
      </div>
      <StateBlock res={view} errorText={missing ? '' : '無法載入觸發狀態'}>
        {d && (
          <>
            <p className="trigger-lead">{leadText(d, { workerDown })}</p>
            {workerDown && <div className="notice">後台程式沒有在運作：追蹤器不會被檢查，新的觸發也不會出現。</div>}
            {d.errors?.length > 0 && (
              <div className="notice">以下部分暫時讀不到：{d.errors.map((e) => PART_NAMES[e] || e).join('、')}</div>
            )}
            <RunningNote runs={runs} onOpenDecision={onOpenDecision} />
            <WatchesTable watches={res} onLocateChart={onLocateChart} />
            <HeldBack held={d.held_back} />
            {latest.length === 0
              ? <p className="muted state-empty">還沒有觸發紀錄</p>
              : (
                <ul className="trigger-list">
                  {visible.map((t) => (
                    <TriggerItem key={t.event_id} t={t} isNew={newIds.includes(t.event_id)} onOpenDecision={onOpenDecision} />
                  ))}
                </ul>
              )}
            {latest.length > Math.max(SHORT_LIST, newIds.length) && (
              <button type="button" className="link-btn trigger-all" aria-expanded={showAll} onClick={() => setShowAll((v) => !v)}>
                {showAll ? '只看最近幾則' : `顯示最近 ${latest.length} 則`}
              </button>
            )}
          </>
        )}
      </StateBlock>
    </section>
  )
}
