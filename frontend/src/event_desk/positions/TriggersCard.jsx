import { formatTaipei, show } from '../../format.js'
import { TRIGGER_LABELS, symbolsText } from '../../labels.js'
import { shortTaipei } from '../../deskStatus.js'
import { HELD_REASONS, agoText, heldGroups, leadText, outcomeChip, reviewText, tradeLines } from '../../triggers.js'
import SyncStatus from '../../components/SyncStatus.jsx'
import StateBlock from '../../components/StateBlock.jsx'
import Chip from '../../components/Chip.jsx'
import WatchesTable from './WatchesTable.jsx'

export const TRIGGERS_ANCHOR = 'desk-triggers'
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

function HeldBack({ held }) {
  const items = held?.items || []
  return (
    <>
      <div className="desk-status-row section-head">
        <h3>等待每小時總覽的訊號{held?.policy_on ? ` (${held.count})` : ''}</h3>
        <span className="muted">{reviewText(held)}</span>
      </div>
      {held?.policy_on && items.length === 0 && <p className="muted state-empty">目前沒有等待中的訊號</p>}
      {items.length > 0 && (
        <details className="held-list">
          <summary>
            {heldGroups(items).map(([label, n]) => `${label} ${n}`).join(' · ')}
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
        </details>
      )}
      {held?.too_old_by_then > 0 && (
        <p className="muted">另有 {held.too_old_by_then} 則新聞到總覽時已太舊，不會交給 AI。</p>
      )}
    </>
  )
}

function TriggerItem({ t, isNew, onOpenDecision }) {
  const chip = outcomeChip(t.outcome)
  const trades = tradeLines(t.outcome)
  return (
    <li className={isNew ? 'trigger-item is-new' : 'trigger-item'}>
      <div className="trigger-item-head">
        {isNew && <span className="new-tag">新</span>}
        <b>{symbolsText(t.symbols)}</b>
        <span>{TRIGGER_LABELS[t.event_type] || show(t.event_type)}</span>
        <Chip tone={chip.tone}>{chip.label}</Chip>
        <span className="muted" title={formatTaipei(t.received_utc)}>{shortTaipei(t.received_utc)} · {agoText(t.age_seconds)}</span>
        {t.research_id && (
          <button type="button" className="link-btn trigger-open" onClick={() => onOpenDecision(t.research_id)}>決策詳情</button>
        )}
      </div>
      <p className="trigger-headline">{show(t.headline)}</p>
      {trades.map((line, i) => (
        <p key={i} className="trigger-reason"><b>{line.text}</b>{line.reason ? `：${line.reason}` : ''}</p>
      ))}
      {trades.length === 0 && t.outcome?.reason && <p className="trigger-reason">{t.outcome.reason}</p>}
    </li>
  )
}

export default function TriggersCard({ triggers, workerDown, onLocateChart, onOpenDecision }) {
  const { res, newIds, markRead } = triggers
  const d = res.data
  const missing = res.errorStatus === 404
  const view = missing ? { ...res, data: null, error: '交易台 API 是舊版本，請重新啟動 API' } : res
  const latest = d?.latest || []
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
            <RunningNote runs={d.running || []} onOpenDecision={onOpenDecision} />
            <WatchesTable watches={res} onLocateChart={onLocateChart} />
            <HeldBack held={d.held_back} />
            <div className="desk-status-row section-head"><h3>最近觸發與結果</h3></div>
            {latest.length === 0
              ? <p className="muted state-empty">還沒有觸發紀錄</p>
              : (
                <ul className="trigger-list">
                  {latest.map((t) => (
                    <TriggerItem key={t.event_id} t={t} isNew={newIds.includes(t.event_id)} onOpenDecision={onOpenDecision} />
                  ))}
                </ul>
              )}
          </>
        )}
      </StateBlock>
    </section>
  )
}
