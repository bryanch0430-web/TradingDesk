import { useState } from 'react'
import { num, show, formatTaipei } from '../../format.js'
import { conditionLabel } from '../../labels.js'
import { watchConditionText, watchDistance, watchLevelText, watchPausedText } from '../../triggers.js'
import TableScroll from '../../components/TableScroll.jsx'
import { shortTaipei } from '../../deskStatus.js'
import { cancelWatch } from '../watchActions.js'

function normalizeWatchId(id) {
  if (typeof id === 'string') return id.trim()
  if (typeof id === 'number' && Number.isFinite(id)) return String(id).trim()
  return ''
}

// The active AI watches (`watches` is the useFetch result of /api/desk/triggers).
export default function WatchesTable({ watches, onLocateChart }) {
  const [cancelling, setCancelling] = useState({})
  const [cancelErrors, setCancelErrors] = useState({})
  // Two-step cancel: the first click asks in the row (確認取消 / 返回); only 確認取消 sends the cancel.
  const [confirmingId, setConfirmingId] = useState(null)

  const activeWatches = Array.isArray(watches.data?.watches) ? watches.data.watches : []

  const handleCancelWatch = async (w) => {
    const id = normalizeWatchId(w.watch_id)
    if (!id || cancelling[id]) return
    setConfirmingId(null)
    setCancelling((prev) => ({ ...prev, [id]: true }))
    setCancelErrors((prev) => {
      if (!(id in prev)) return prev
      const next = { ...prev }
      delete next[id]
      return next
    })
    const res = await cancelWatch(id)
    setCancelling((prev) => {
      const next = { ...prev }
      delete next[id]
      return next
    })
    if (res.ok) {
      watches.reload()
    } else {
      setCancelErrors((prev) => ({ ...prev, [id]: res.error }))
    }
  }

  return (
    <>
      <div className="desk-status-row section-head">
        <h3>
          生效中的 AI K 線追蹤器 ({activeWatches.length})
        </h3>
        <span className="muted">條件成立時會立即叫醒 AI</span>
      </div>
      {activeWatches.length === 0 && <p className="muted state-empty">目前沒有生效中的追蹤器</p>}
      {activeWatches.length > 0 && (
        <TableScroll>
          <table className="wl">
            <thead>
              <tr>
                <th>ETF</th>
                <th>週期</th>
                <th>條件</th>
                <th className="num">最新價</th>
                <th>距離觸發</th>
                <th>AI 觀察原因</th>
                <th>到期 (台北)</th>
                <th className="center">操作</th>
              </tr>
            </thead>
            <tbody>
              {activeWatches.map((w, idx) => {
                const watchId = normalizeWatchId(w.watch_id)
                const hasWatchId = Boolean(watchId)
                const isPending = hasWatchId && Boolean(cancelling[watchId])
                const rowError = hasWatchId ? cancelErrors[watchId] : null
                const isConfirming = hasWatchId && confirmingId === watchId
                const distance = watchDistance(w)
                const level = w.level_kind === 'TARGET' ? null : watchLevelText(w)
                const paused = watchPausedText(w)
                return (
                  <tr key={watchId || `watch-${idx}`}>
                    <td>
                      <button
                        type="button"
                        className="link-btn"
                        onClick={() => onLocateChart({ symbol: w.symbol, timeframe: w.timeframe })}
                      >
                        <b>{w.symbol}</b>
                      </button>
                    </td>
                    <td><code>{w.timeframe}</code></td>
                    <td>
                      <b>{watchConditionText(w)}</b>
                      {Number(w.min_vol_ratio || 0) > 0 && <div className="muted">量比至少 {num(w.min_vol_ratio)}x</div>}
                    </td>
                    <td className="num">
                      {num(w.last_price)}
                      {w.last_bar && <div className="muted">{w.timeframe === '1d' ? w.last_bar : `${shortTaipei(w.last_bar)} K 棒`}</div>}
                    </td>
                    <td>
                      <span className={distance.near ? 'watch-near' : undefined}>{distance.text}</span>
                      {(level || paused) && <div className="muted">{[level, paused].filter(Boolean).join(' · ')}</div>}
                    </td>
                    <td className="wrap-cell">{show(w.note)}</td>
                    <td className="nowrap">{formatTaipei(w.expires_utc)}</td>
                    <td className="center">
                      {isConfirming && !isPending ? (
                        <span className="inline-confirm" role="group" aria-label={`取消追蹤 ${show(w.symbol)} ${conditionLabel(w.condition)}？`}>
                          <button
                            type="button"
                            className="link-btn danger"
                            onClick={() => handleCancelWatch(w)}
                          >
                            確認取消
                          </button>
                          <button type="button" className="link-btn" onClick={() => setConfirmingId(null)}>
                            返回
                          </button>
                        </span>
                      ) : (
                        <button
                          type="button"
                          className="link-btn"
                          disabled={!hasWatchId || isPending}
                          onClick={() => setConfirmingId(watchId)}
                        >
                          {isPending ? '取消中…' : '取消追蹤'}
                        </button>
                      )}
                      {rowError && (
                        <div className="down" role="alert">
                          取消失敗：{rowError}
                        </div>
                      )}
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </TableScroll>
      )}
    </>
  )
}
