import { useEffect, useState, useSyncExternalStore } from 'react'
import { health } from '../apiHealth.js'
import { activePollMs, retryAll } from '../fetchCore.js'
import { formatTaipeiTime } from '../format.js'
import { checkRows, deskVerdict, marketText } from '../deskStatus.js'
import { reviewText } from '../triggers.js'
import Chip from './Chip.jsx'
import SyncStatus from './SyncStatus.jsx'

const subscribe = (cb) => health.subscribe(cb)
const getSnapshot = () => health.snapshot()

// One line under the header on every view: is the desk working, is the market open, is a trigger active or new.
// It opens to the single checks. The API being down and the worker being down are different messages.
export default function StatusStrip({ status, triggers, onOpenTriggers }) {
  const snap = useSyncExternalStore(subscribe, getSnapshot)
  const [nowMs, setNowMs] = useState(() => Date.now())
  const [open, setOpen] = useState(false)

  const failing = snap.downSince != null
  useEffect(() => {
    if (!failing) return undefined
    const id = setInterval(() => setNowMs(Date.now()), 1000)
    return () => clearInterval(id)
  }, [failing])

  const verdict = deskVerdict({ res: status, health: snap, nowMs })
  const apiDown = verdict.kind === 'api-down'
  const market = marketText(status.data?.market)
  const t = triggers.res.data
  const held = t?.held_back
  const running = (t?.running || []).filter((r) => !r.suspect).length
  const isNew = triggers.newIds.length
  const rows = checkRows(status.data)
  const pollMs = activePollMs()
  const shownAt = status.lastUpdated ? formatTaipeiTime(status.lastUpdated) : null

  return (
    <section className={`status-strip is-${verdict.tone}${apiDown ? ' is-frozen' : ''}`} aria-label="系統狀態">
      <div className="status-strip-row">
        <span className="status-verdict" role="status">
          <span className="status-dot" aria-hidden="true" />
          {verdict.text}
        </span>
        {apiDown && (
          <>
            <span className="muted">
              {shownAt ? `以下是 ${shownAt} 的資料` : '還沒有取得資料'}
              {pollMs != null ? `，每 ${Math.round(pollMs / 1000)} 秒自動重試` : '，自動更新已暫停'}
            </span>
            <button type="button" className="strip-btn" onClick={() => retryAll()}>立即重試</button>
          </>
        )}
        {market && <span className="status-fact">{market}</span>}
        {t && (
          <button type="button" className="strip-btn" onClick={onOpenTriggers} title={reviewText(held)}>
            追蹤 {t.watches?.length ?? 0} · 待審 {held?.count ?? 0}
          </button>
        )}
        {running > 0 && !apiDown && <Chip tone="waiting">AI 研究中</Chip>}
        {isNew > 0 && (
          <button type="button" className="strip-btn new-trigger-btn" onClick={onOpenTriggers}>
            {isNew} 則新觸發
          </button>
        )}
        <span className="status-strip-end">
          {!apiDown && <SyncStatus res={status} />}
          {rows.length > 0 && (
            <button type="button" className="strip-btn" aria-expanded={open} onClick={() => setOpen((v) => !v)}>
              {open ? '收起檢查' : '檢查項目'}
            </button>
          )}
        </span>
      </div>
      {open && rows.length > 0 && (
        <ul className="status-checks">
          {rows.map((r) => (
            <li key={r.id} className={`is-${r.tone}`}>
              <span className="status-dot" aria-hidden="true" />
              <b>{r.label}</b>
              <span>{r.text}</span>
            </li>
          ))}
        </ul>
      )}
    </section>
  )
}
