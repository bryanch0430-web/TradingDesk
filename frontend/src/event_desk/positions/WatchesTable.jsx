import { useState } from 'react'
import { num, pct, show, formatTaipei } from '../../format.js'
import SyncStatus from '../../components/SyncStatus.jsx'
import StateBlock from '../../components/StateBlock.jsx'
import Chip from '../../components/Chip.jsx'
import TableScroll from '../../components/TableScroll.jsx'
import { cancelWatch } from '../watchActions.js'

function missingFieldRes(res) {
  return { ...(res || {}), data: null, loading: false, error: '資料缺少此欄位' }
}

function normalizeWatchId(id) {
  if (typeof id === 'string') return id.trim()
  if (typeof id === 'number' && Number.isFinite(id)) return String(id).trim()
  return ''
}

export default function WatchesTable({ watches, onLocateChart }) {
  const [cancelling, setCancelling] = useState({})
  const [cancelErrors, setCancelErrors] = useState({})
  // Two-step cancel: the first click asks in the row (確認取消 / 返回); only 確認取消 sends the cancel.
  const [confirmingId, setConfirmingId] = useState(null)

  const watchesMissing = watches.data != null && !Array.isArray(watches.data.items)
  const activeWatches = Array.isArray(watches.data?.items) ? watches.data.items : []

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
          AI K 線價格／形態追蹤器{Array.isArray(watches.data?.items) ? ` (${activeWatches.length})` : ''}
        </h3>
        <SyncStatus res={watches} />
      </div>
      <StateBlock
        res={watchesMissing ? missingFieldRes(watches) : watches}
        isEmpty={watches.data != null && !watchesMissing && activeWatches.length === 0}
        emptyText="目前沒有追蹤器"
        errorText={watchesMissing ? '' : '無法載入追蹤器'}
      >
        <TableScroll>
          <table className="wl">
            <thead>
              <tr>
                <th>ETF</th>
                <th>週期</th>
                <th>條件</th>
                <th className="num">目標價 / 幅度</th>
                <th className="num">最小量比</th>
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
                    <td><Chip tone="waiting">{show(w.condition)}</Chip></td>
                    <td className="num">
                      {w.target_price != null ? num(w.target_price) : w.target_pct != null ? pct(w.target_pct) : '—'}
                    </td>
                    <td className="num">{Number(w.min_vol_ratio || 0) > 0 ? `${num(w.min_vol_ratio)}x` : '—'}</td>
                    <td className="wrap-cell">{show(w.note)}</td>
                    <td className="nowrap">{formatTaipei(w.expires_utc)}</td>
                    <td className="center">
                      {isConfirming && !isPending ? (
                        <span className="inline-confirm" role="group" aria-label={`取消追蹤 ${show(w.symbol)} ${show(w.condition)}？`}>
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
      </StateBlock>
    </>
  )
}
