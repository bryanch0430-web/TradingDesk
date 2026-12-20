import { useEffect, useId, useMemo, useRef, useState } from 'react'
import useFetch from '../../useFetch.js'
import { num, signed, pct, tone, show, formatTaipei, formatDuration, formatMonthDay } from '../../format.js'
import { COMMISSION_STATUS_LABELS, MARKER_META, labelOf, reasonText, markerMeta, tradeStatusView } from '../../labels.js'
import { placeMarkers } from '../../chartLogic.js'
import StateBlock from '../../components/StateBlock.jsx'
import Chip from '../../components/Chip.jsx'
import KpiTile from '../../components/KpiTile.jsx'
import KlineChart from '../chart/KlineChart.jsx'
import { LevelLegend } from '../chart/LevelLines.jsx'
import { tradeLevelLines } from '../chart/levelLines.js'
import DecisionDetail from '../decisions/DecisionDetail.jsx'
import { buildTimeline } from './timeline.js'
import { simulatedRowLabel, tradeDetailUrl } from './ledgerView.js'

const EMPTY_ARRAY = []
const EMPTY_SET = new Set()

const FOCUSABLE_SELECTOR = [
  'a[href]',
  'button:not([disabled])',
  'input:not([disabled])',
  'select:not([disabled])',
  'textarea:not([disabled])',
  '[tabindex]:not([tabindex="-1"])',
].join(', ')

function getFocusable(container) {
  if (!container) return []
  return Array.from(container.querySelectorAll(FOCUSABLE_SELECTOR)).filter(
    (el) => !el.hasAttribute('hidden') && el.getAttribute('aria-hidden') !== 'true',
  )
}

function buildMarkerKeys(markers) {
  const seen = new Map()
  return markers.map((m) => {
    const base = `${m?.kind ?? ''}|${m?.time_utc ?? ''}|${m?.research_id ?? ''}|${m?.label ?? ''}`
    const n = seen.get(base) || 0
    seen.set(base, n + 1)
    return `${base}#${n}`
  })
}

function formatMoney(usd) {
  const s = signed(usd)
  return s === '—' ? '—' : `USD ${s}`
}

function formatPnlSummary(usd, pctVal) {
  const s = signed(usd)
  if (s === '—') return '—'
  const p = pct(pctVal, { sign: true, arrow: true })
  return p === '—' ? `USD ${s}` : `USD ${s} (${p})`
}

// The headline figure (pnl_usd) is gross of commission (event_desk/trades.py); the note adds the trade's
// commission status and, for a CLOSED trade only, its observed net figure (an OPEN trade's net figure covers its
// realized part only, so it is not set beside a headline that includes the unrealized part).
function commissionNote(trade) {
  const status = trade?.commission_status
  if (status == null || status === '') return '不含利息・未扣佣金'
  const net = trade.status === 'CLOSED' ? signed(trade.observed_net_trading_pnl) : '—'
  const netText = net === '—' ? '' : `・扣佣淨額 USD ${net}`
  return `不含利息・未扣佣金（${labelOf(COMMISSION_STATUS_LABELS, status).label}${netText}）`
}

function formatQty(trade) {
  if (!trade) return '—'
  if (trade.status === 'OPEN') {
    if (trade.open_qty > 0 && trade.sold_qty > 0 && trade.bought_qty > 0) {
      return `${num(trade.open_qty)} / ${num(trade.bought_qty)}`
    }
    return num(trade.open_qty)
  }
  if (trade.status === 'INCOMPLETE') {
    if (trade.bought_qty > 0) return num(trade.bought_qty)
    if (trade.sold_qty > 0) return num(trade.sold_qty)
    return '—'
  }
  return num(trade.bought_qty)
}

export default function TradeModal({ tradeId, ledger, autoRefresh = true, onClose, onOpenDecision }) {
  const titleId = useId()
  const dialogRef = useRef(null)
  const closeBtnRef = useRef(null)
  const onCloseRef = useRef(onClose)

  const [crosshairState, setCrosshairState] = useState({ tradeId: null, idx: null })
  const crosshairIdx = crosshairState.tradeId === tradeId ? crosshairState.idx : null
  const setCrosshairIdx = (idx) => setCrosshairState({ tradeId, idx })
  // Timeline rows whose decision detail is expanded inside the popup (reset when another trade opens).
  const [expandedState, setExpandedState] = useState({ tradeId: null, keys: EMPTY_ARRAY })
  const expandedKeys = expandedState.tradeId === tradeId ? expandedState.keys : EMPTY_ARRAY
  const toggleExpanded = (key) => setExpandedState({
    tradeId,
    keys: expandedKeys.includes(key) ? expandedKeys.filter((k) => k !== key) : [...expandedKeys, key],
  })

  // Same ledger as the list: a simulated row must not open with its actual-fills-only figures.
  const url = tradeDetailUrl(tradeId, ledger)
  const [pollMs, setPollMs] = useState(0)
  const detail = useFetch(url, { pollMs, enabled: Boolean(autoRefresh && url) })

  useEffect(() => {
    onCloseRef.current = onClose
  }, [onClose])

  // Move focus into the dialog on open and return it to the triggering control on close.
  useEffect(() => {
    if (!tradeId) return undefined
    const opener = document.activeElement instanceof HTMLElement && document.activeElement !== document.body
      ? document.activeElement
      : null
    const target = closeBtnRef.current || dialogRef.current
    if (target && typeof target.focus === 'function') {
      target.focus()
    }
    return () => {
      if (opener && opener.isConnected && typeof opener.focus === 'function') {
        opener.focus()
      }
    }
  }, [tradeId])

  // Trap Tab inside the dialog and close on Escape.
  useEffect(() => {
    if (!tradeId) return undefined
    const handleKeyDown = (e) => {
      if (e.key === 'Escape') {
        e.preventDefault()
        onCloseRef.current?.()
        return
      }
      if (e.key === 'Tab') {
        const dialog = dialogRef.current
        if (!dialog) return
        const focusables = getFocusable(dialog)
        if (focusables.length === 0) {
          e.preventDefault()
          dialog.focus()
          return
        }
        const first = focusables[0]
        const last = focusables[focusables.length - 1]
        const active = document.activeElement
        if (e.shiftKey) {
          if (active === first || !dialog.contains(active)) {
            e.preventDefault()
            last.focus()
          }
        } else if (active === last || !dialog.contains(active)) {
          e.preventDefault()
          first.focus()
        }
      }
    }
    document.addEventListener('keydown', handleKeyDown)
    return () => document.removeEventListener('keydown', handleKeyDown)
  }, [tradeId])

  // Lock page scroll while the modal is open.
  useEffect(() => {
    if (!tradeId) return undefined
    const prevOverflow = document.body.style.overflow
    document.body.style.overflow = 'hidden'
    return () => {
      document.body.style.overflow = prevOverflow
    }
  }, [tradeId])

  const d = detail.data && typeof detail.data === 'object' ? detail.data : null
  const trade = d?.trade && typeof d.trade === 'object' ? d.trade : null
  const bars = Array.isArray(d?.bars) ? d.bars : EMPTY_ARRAY
  const markers = Array.isArray(d?.markers) ? d.markers : EMPTY_ARRAY
  const decisions = Array.isArray(d?.decisions) ? d.decisions : null
  const timeframe = typeof d?.timeframe === 'string' && d.timeframe ? d.timeframe : '1d'
  const zone = d?.timezone

  const { placed, outside } = useMemo(
    () => placeMarkers(bars, markers, timeframe, zone),
    [bars, markers, timeframe, zone],
  )

  const placedWithKeys = useMemo(() => {
    const keys = buildMarkerKeys(markers)
    const keyByMarker = new Map()
    markers.forEach((m, i) => keyByMarker.set(m, keys[i]))
    return placed.map(({ marker, index }) => ({
      marker,
      index,
      key: keyByMarker.get(marker) || `mk-${index}`,
    }))
  }, [markers, placed])

  const foundResearchIds = useMemo(() => {
    const set = new Set()
    if (Array.isArray(decisions)) {
      for (const item of decisions) {
        if (item?.found === true && typeof item.research_id === 'string' && item.research_id) {
          set.add(item.research_id)
        }
      }
    }
    return set
  }, [decisions])

  const chartPosition = useMemo(() => {
    const avgCost = d?.position?.avg_cost ?? trade?.avg_cost ?? trade?.avg_entry ?? null
    return avgCost != null ? { avg_cost: avgCost } : null
  }, [d?.position?.avg_cost, trade?.avg_cost, trade?.avg_entry])

  // Stop / take-profit / sell price lines: levels come from the API as is; an absent level draws nothing.
  const levelLines = useMemo(() => tradeLevelLines(d?.levels), [d?.levels])

  const timelineRows = useMemo(
    () => buildTimeline(trade?.legs, decisions, trade?.backfill),
    [trade?.legs, decisions, trade?.backfill],
  )

  // pollMs depends on the loaded trade status, which useFetch needs as input:
  // adjust it during render (React's derived-state pattern), not in an effect.
  const nextPollMs = trade?.status === 'OPEN' ? 30000 : 0
  if (nextPollMs !== pollMs) setPollMs(nextPollMs)

  if (!tradeId) return null

  const is404 = !d && detail.errorStatus === 404
  const tradeReasons = Array.isArray(trade?.reasons) ? trade.reasons.filter(Boolean) : []
  const chartReasons = Array.isArray(d?.reasons) ? d.reasons.filter(Boolean) : []
  const chartUnavailableText = chartReasons.length > 0
    ? chartReasons.map((code) => reasonText(code)).join('；')
    : '沒有快取的 K 線資料'
  const showOpenSplit = trade?.status === 'OPEN'
    && trade.sold_qty > 0
    && (trade.realized_pnl_usd != null || trade.unrealized_pnl_usd != null)
  const markMmDd = trade?.status === 'OPEN' && trade.mark_source === 'daily_close'
    ? formatMonthDay(trade.mark_date)
    : null
  const buyMeta = MARKER_META.FILL_BUY || { glyph: '▲', color: 'var(--up)', label: '買進成交' }
  const sellMeta = MARKER_META.FILL_SELL || { glyph: '▼', color: 'var(--down)', label: '賣出成交' }
  // simulated (backfill) and uncounted real SELLs have their own glyphs: a legend entry when the trade has one
  const variantMetas = [
    markers.find((m) => m?.kind === 'FILL_SELL' && m.simulated === true),
    markers.find((m) => m?.kind === 'FILL_SELL' && m.counted === false),
  ].filter(Boolean).map((m) => markerMeta(m))

  const handleSelectMarker = (m) => {
    if (!m?.research_id) return
    if (decisions && !foundResearchIds.has(m.research_id)) return
    onOpenDecision?.(m.research_id)
  }

  return (
    <div
      className="trade-modal-backdrop"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose?.()
      }}
    >
      <div
        ref={dialogRef}
        className="trade-modal"
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        tabIndex={-1}
      >
        <div className="trade-modal-head">
          <h2 id={titleId} className="trade-modal-title">
            {trade ? (
              <>
                <span>{show(trade.symbol)}</span>
                <span className="muted" aria-hidden="true">·</span>
                <Chip tone={tradeStatusView(trade).tone} role={tradeStatusView(trade).running ? 'status' : undefined}>
                  {tradeStatusView(trade).label}
                </Chip>
                {simulatedRowLabel(trade) && <Chip tone="caution">{simulatedRowLabel(trade)}</Chip>}
                <span className="muted" aria-hidden="true">·</span>
                <span className={`num ${tone(trade.pnl_usd)}`}>
                  {formatPnlSummary(trade.pnl_usd, trade.pnl_pct)}
                </span>
                <span className="muted" aria-hidden="true">·</span>
                <span className="muted">{commissionNote(trade)}</span>
              </>
            ) : (
              <span>交易詳情</span>
            )}
          </h2>
          <button
            ref={closeBtnRef}
            type="button"
            className="trade-modal-close"
            onClick={() => onClose?.()}
            aria-label="關閉"
            title="關閉 (Esc)"
          >
            ✕
          </button>
        </div>

        <div className="trade-modal-body">
          {is404 ? (
            <div className="notice strong" role="status">
              找不到這筆交易
            </div>
          ) : (
            <StateBlock
              res={detail}
              isEmpty={d != null && !trade}
              emptyText="找不到這筆交易"
              errorText="無法載入交易詳情"
            >
              {trade && (
                <>
                  {showOpenSplit && (
                    <p className="muted">
                      已實現 {formatMoney(trade.realized_pnl_usd)} / 未實現 {formatMoney(trade.unrealized_pnl_usd)}
                    </p>
                  )}

                  {tradeReasons.length > 0 && (
                    <div className="notice spaced">
                      {tradeReasons.map((code) => reasonText(code)).join('；')}
                    </div>
                  )}

                  {d.available === false ? (
                    <div className="notice spaced" role="status">
                      {chartUnavailableText}
                    </div>
                  ) : bars.length === 0 ? (
                    <p className="muted state-empty">這個區間沒有 K 線資料</p>
                  ) : (
                    <>
                      <div className="trade-modal-meta">
                        <span>週期：{timeframe}</span>
                        <span>
                          <span style={{ color: buyMeta.color }}>{buyMeta.glyph}</span> {buyMeta.label}
                        </span>
                        <span>
                          <span style={{ color: sellMeta.color }}>{sellMeta.glyph}</span> {sellMeta.label}
                        </span>
                        {variantMetas.map((meta) => (
                          <span key={meta.label}>
                            <span style={{ color: meta.color }}>{meta.glyph}</span> {meta.label}
                          </span>
                        ))}
                        {chartPosition && (
                          <span className="legend-swatch">
                            <svg width="20" height="8" aria-hidden="true">
                              <line x1="0" x2="20" y1="4" y2="4" style={{ stroke: 'var(--text)' }} strokeWidth="1.6" />
                            </svg>
                            持倉成本
                          </span>
                        )}
                        <LevelLegend lines={levelLines} />
                        {outside > 0 && <span>{outside} 個標記在範圍外</span>}
                      </div>
                      <KlineChart
                        symbol={show(trade.symbol)}
                        bars={bars}
                        placed={placedWithKeys}
                        watches={EMPTY_ARRAY}
                        position={chartPosition}
                        levelLines={levelLines}
                        timeframe={timeframe}
                        zone={zone}
                        crosshairIdx={crosshairIdx}
                        onCrosshairChange={setCrosshairIdx}
                        highlightedKeys={EMPTY_SET}
                        onSelectMarker={handleSelectMarker}
                      />
                    </>
                  )}

                  <h3>成交與決策時間軸</h3>
                  {timelineRows.length === 0 ? (
                    <p className="muted state-empty">沒有成交紀錄</p>
                  ) : (
                    <ol className="trade-timeline">
                      {timelineRows.map((row) => (
                        <li
                          key={row.key}
                          className={`trade-timeline-item ${row.stillHeld ? 'is-held' : row.arrow === '▲' ? 'is-buy' : 'is-sell'}${row.counted === false ? ' is-uncounted' : ''}`}
                        >
                          <div className="trade-timeline-row">
                            <div className="trade-timeline-main">
                              {row.arrow && (
                                <span
                                  className={`trade-timeline-arrow ${row.arrow === '▲' ? 'up' : 'down'}`}
                                  aria-hidden="true"
                                >
                                  {row.arrow}
                                </span>
                              )}
                              <Chip tone={row.stillHeld ? 'caution' : undefined} className="trade-timeline-role">{row.roleLabel}</Chip>
                              {row.text && <span className="trade-timeline-fill num">{row.text}</span>}
                              {row.badge && <Chip tone="caution">{row.badge}</Chip>}
                              {(row.timeUtc || !row.stillHeld) && (
                                <span className="muted nowrap">{row.timeUtc ? formatTaipei(row.timeUtc) : '—'}</span>
                              )}
                              {row.note && <span className="muted">{row.note}</span>}
                            </div>
                            {row.linkable && row.researchId ? (
                              <span className="trade-timeline-actions">
                                <button
                                  type="button"
                                  className="link-btn"
                                  aria-expanded={expandedKeys.includes(row.key)}
                                  onClick={() => toggleExpanded(row.key)}
                                >
                                  {expandedKeys.includes(row.key) ? '▾ 收合決策詳情' : `▸ 展開${row.linkText || '決策詳情'}`}
                                </button>
                                <button
                                  type="button"
                                  className="link-btn"
                                  onClick={() => onOpenDecision?.(row.researchId)}
                                >
                                  在決策分頁開啟
                                </button>
                              </span>
                            ) : row.counted === false || row.stillHeld ? null : (
                              <span className="muted">無決策紀錄</span>
                            )}
                          </div>
                          {row.reasonLine && (
                            <div className="trade-timeline-decision">{row.reasonLine}</div>
                          )}
                          {row.decisionLine && (
                            <div className="trade-timeline-decision">{row.decisionLine}</div>
                          )}
                          {row.linkable && row.researchId && expandedKeys.includes(row.key) && (
                            <DecisionDetail researchId={row.researchId} autoRefresh={autoRefresh} embedded />
                          )}
                        </li>
                      ))}
                    </ol>
                  )}

                  <h3>交易統計</h3>
                  <div className="desk-kpi-grid">
                    <KpiTile
                      label="進場均價"
                      value={num(trade.avg_entry)}
                      sub={trade.opened_utc ? formatTaipei(trade.opened_utc) : undefined}
                    />
                    <KpiTile
                      label="出場均價"
                      value={num(trade.avg_exit)}
                      sub={
                        trade.closed_utc
                          ? formatTaipei(trade.closed_utc)
                          : (trade.status === 'OPEN' ? '持倉中' : undefined)
                      }
                    />
                    <KpiTile
                      label="持有"
                      value={formatDuration(trade.opened_utc, trade.closed_utc)}
                    />
                    <KpiTile
                      label="股數"
                      value={formatQty(trade)}
                      sub={
                        trade.status === 'OPEN' && trade.mark != null
                          ? (markMmDd ? `收盤 ${markMmDd} · ${num(trade.mark)}` : `現價 ${num(trade.mark)}`)
                          : undefined
                      }
                    />
                  </div>
                </>
              )}
            </StateBlock>
          )}
        </div>
      </div>
    </div>
  )
}
