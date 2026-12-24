import { num, show, formatTaipei } from '../../format.js'
import {
  OUTCOME_LABELS, TRIGGER_LABELS, BACKFILL_LABEL, isBackfillDecision, orderStatusText, runSymbols, symbolsText,
} from '../../labels.js'
import StateBlock from '../../components/StateBlock.jsx'
import SyncStatus from '../../components/SyncStatus.jsx'
import Chip from '../../components/Chip.jsx'
import InfoTip from '../../components/InfoTip.jsx'
import TableScroll from '../../components/TableScroll.jsx'

function summarizeRun(r) {
  const decs = r.decisions || []
  if (r.status === 'RUNNING') {
    return r.target_symbols?.length
      ? `AI 研究進行中（${symbolsText(r.target_symbols)}）…`
      : 'AI 研究進行中…'
  }
  if (r.status === 'FAILED') return '研究失敗'
  if (r.status === 'TIMEOUT') return '研究逾時'
  if (r.status === 'INTERRUPTED') return '中斷自動回收'
  if (r.status === 'INSUFFICIENT_DATA') return '資料不足，不交易'
  if (r.status === 'STALE_DATA') return '行情過期，不交易'
  if (decs.length > 0) {
    return decs.map((d) => `${d.symbol} ${d.action}${d.size_pct ? ` ${d.size_pct}%` : ''}`).join(' · ')
  }
  return '觀望 HOLD（無交易提案）'
}

export default function DecisionList({
  list,
  items,
  listMissing,
  activeId,
  arrivals,
  etfs,
  filters,
  onChangeFilter,
  onSelectRow,
  onJumpArrivals,
}) {
  const FILTER_KEYS = ['date', 'symbol', 'trigger_type', 'outcome']
  const activeFilterKeys = FILTER_KEYS.filter((k) => filters?.[k])
  const clearFilters = () => {
    for (const k of activeFilterKeys) onChangeFilter(k, '')
  }
  const onRowKeyDown = (e, id) => {
    if (e.target !== e.currentTarget) return // keys on an inner button / tip act on that control only
    if (e.key === 'Enter' || e.key === ' ') {
      e.preventDefault()
      onSelectRow(id)
    }
  }

  const listRes = listMissing
    ? { ...list, data: null, loading: false, error: '資料缺少此欄位' }
    : list

  return (
    <section className="card">
      <div className="card-head">
        <h2>行動稽核紀錄{Array.isArray(list.data?.items) ? ` (${items.length})` : ''}</h2>
        <div className="controls">
          {arrivals > 0 && (
            <button type="button" className="active-btn" onClick={onJumpArrivals}>
              {arrivals} 筆新決策
            </button>
          )}
          <label>
            日期 (台北) <input type="date" value={filters.date} onChange={(e) => onChangeFilter('date', e.target.value)} />
          </label>
          <label>
            ETF{' '}
            <select value={filters.symbol} onChange={(e) => onChangeFilter('symbol', e.target.value)}>
              <option value="">全部</option>
              {filters.symbol && !etfs.includes(filters.symbol) && (
                <option value={filters.symbol}>{filters.symbol}</option>
              )}
              {etfs.map((s) => <option key={s} value={s}>{s}</option>)}
            </select>
          </label>
          <label>
            觸發來源{' '}
            <select value={filters.trigger_type} onChange={(e) => onChangeFilter('trigger_type', e.target.value)}>
              <option value="">全部</option>
              {Object.entries(TRIGGER_LABELS).map(([k, label]) => (
                <option key={k} value={k}>{label}</option>
              ))}
            </select>
          </label>
          <label>
            結果{' '}
            <select value={filters.outcome} onChange={(e) => onChangeFilter('outcome', e.target.value)}>
              <option value="">全部</option>
              {Object.entries(OUTCOME_LABELS).map(([k, meta]) => (
                <option key={k} value={k}>{meta.optionLabel || meta.label}</option>
              ))}
            </select>
          </label>
          {activeFilterKeys.length > 0 && (
            <button type="button" onClick={clearFilters}>清除篩選</button>
          )}
          <SyncStatus res={list} />
          <button type="button" onClick={() => list.reload()} disabled={list.loading || list.manual}>
            重新整理
          </button>
        </div>
      </div>

      <StateBlock
        res={listRes}
        isEmpty={list.data != null && !listMissing && items.length === 0}
        emptyText="目前沒有符合條件的決策"
        errorText={listMissing ? '' : '無法載入決策'}
      >
        <TableScroll>
          <table className="wl">
            <thead>
              <tr>
                <th className="nowrap">ETF</th>
                <th className="nowrap">時間 (台北)</th>
                <th>決策摘要</th>
                <th className="center">觸發來源</th>
                <th className="center">狀態</th>
                <th className="num">工具查詢</th>
                <th className="center">執行閘門</th>
                <th className="center">檢視</th>
              </tr>
            </thead>
            <tbody>
              {items.map((r) => {
                const isRunning = r.status === 'RUNNING'
                const ob = isRunning
                  ? OUTCOME_LABELS.RUNNING
                  : (OUTCOME_LABELS[r.outcome] || { label: show(r.outcome), tone: 'neutral' })
                const isSel = activeId === r.research_id
                const syms = runSymbols(r)
                return (
                  <tr
                    key={r.research_id}
                    className={isSel ? 'desk-row-selected row-clickable' : 'row-clickable'}
                    onClick={() => onSelectRow(r.research_id)}
                    onKeyDown={(e) => onRowKeyDown(e, r.research_id)}
                    tabIndex={0}
                    aria-selected={isSel}
                  >
                    <td className="nowrap" title={syms.length > 4 ? syms.join('、') : undefined}><b>{symbolsText(syms)}</b></td>
                    <td className="nowrap">{formatTaipei(r.started_utc)}</td>
                    <td className="wrap-cell">
                      <div className="decision-summary-cell">
                        <b>{summarizeRun(r)}</b>
                        {r.headline && (
                          <div className="clip-with-tip">
                            <span className="muted clip">{r.headline}</span>
                            <InfoTip text={r.headline} label="完整標題" />
                          </div>
                        )}
                      </div>
                    </td>
                    <td className="center">
                      <Chip>{TRIGGER_LABELS[r.trigger_type] || show(r.trigger_type)}</Chip>
                      {isBackfillDecision(r) && <Chip tone="caution">{BACKFILL_LABEL}</Chip>}
                    </td>
                    <td className="center">
                      <Chip tone={ob.tone}>{ob.label}</Chip>
                    </td>
                    <td className="num">{num(r.tool_call_count)} 次</td>
                    <td className="center">
                      {isRunning
                        ? '等待決策…'
                        : r.orders?.length
                          ? r.orders.map((o) => `${o.symbol} ${o.action} [${orderStatusText(o.status)}]`).join(', ')
                          : '無送單'}
                    </td>
                    <td className="center nowrap">
                      <button
                        type="button"
                        className="link-btn"
                        onClick={(e) => {
                          e.stopPropagation()
                          onSelectRow(r.research_id)
                        }}
                      >
                        {isSel ? '檢視中' : '時間線詳情'}
                      </button>
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </TableScroll>
      </StateBlock>
    </section>
  )
}
