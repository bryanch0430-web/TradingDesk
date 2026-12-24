import { useState } from 'react'
import useFetch from '../../useFetch.js'
import { asPercent, num, pct, show, formatTaipei } from '../../format.js'
import {
  ORDER_STATUS_LABELS, TOOL_META, TRIGGER_LABELS, BACKFILL_LABEL,
  detailPollMs, formatToolArgs, resolveRiskMeta, isBackfillDecision, orderStatusText, planUpdateView,
} from '../../labels.js'
import StateBlock from '../../components/StateBlock.jsx'
import SyncStatus from '../../components/SyncStatus.jsx'
import Chip from '../../components/Chip.jsx'
import TableScroll from '../../components/TableScroll.jsx'
import ToolSnapshotSummary, { KvItems } from './ToolSnapshotSummary.jsx'
import { redoResearch } from '../decisionActions.js'
import ResearchWatches, { WatchStatusChip } from './ResearchWatches.jsx'
import ReviewDigest from './ReviewDigest.jsx'

const LATENCY_FIELDS = [
  ['發布時間', 'published_utc'], ['收到時間', 'received_utc'], ['研究開始', 'research_started_utc'],
  ['決策完成', 'decision_utc'], ['送單時間', 'order_sent_utc'], ['Broker 確認', 'broker_ack_utc'],
]

function ThoughtNode({ icon, tone, title, meta, badges, defaultOpen = false, muted = false, children }) {
  const [open, setOpen] = useState(defaultOpen)
  return (
    <div className={`tc-node ${muted ? 'tc-muted' : ''}`}>
      <div className="tc-rail">
        <span className={`tc-dot tc-${tone}`}>{icon}</span>
        <span className="tc-line" />
      </div>
      <div className="tc-body">
        <button type="button" className="tc-head" onClick={() => setOpen((v) => !v)} aria-expanded={open}>
          <div className="tc-head-left">
            <span className="tc-title">{title}</span>
            {badges}
          </div>
          <div className="tc-head-right">
            {meta && <span className="muted">{meta}</span>}
            <span className="tc-chevron">{open ? '▾ 收合' : '▸ 展開'}</span>
          </div>
        </button>
        {open && <div className="tc-content">{children}</div>}
      </div>
    </div>
  )
}

function ExecutionConsequenceGate({ d, onRedone, onSelectResearch, allowRedo = true }) {
  const orders = d.orders || []
  const risks = d.risk_checks || []

  if (orders.length > 0) {
    return (
      <div className="gate-card gate-active">
        <div className="gate-head">
          <span className="gate-tag">執行閘門與成交結果 (Doing)</span>
          <span className="muted">獨立於 AI 思考；僅由風控引擎放行至 IBKR Paper 4002</span>
        </div>
        {orders.map((o) => {
          const st = ORDER_STATUS_LABELS[o.status] || { label: show(o.status), tone: 'neutral' }
          return (
            <div key={o.order_ref} className="gate-order-row">
              <div className="gate-order-main">
                <b>{o.symbol} {o.action} {num(o.quantity)} 股</b>
                <Chip>{o.order_type}/{o.tif}</Chip>
                <Chip tone={st.tone}>{st.label}</Chip>
                <span className="muted">已成 {num(o.filled_qty)} / 剩餘 {num(o.remaining_qty)}</span>
              </div>
              <div className="gate-prices">
                <span>決策參考價：<b>{num(o.decision_ref_price)}</b></span>
                <span>保護限價：<b>{num(o.limit_price)}</b></span>
                <span>實際成交均價：<b>{num(o.avg_fill_price)}</b></span>
              </div>
            </div>
          )
        })}
      </div>
    )
  }

  const deferred = risks.find((rk) => rk.decision_status === 'DEFERRED')
  const rejected = risks.find((rk) => !rk.approved && rk.decision_status !== 'HOLD_NO_ORDER')
  const [summaryText, gateTone] = deferred
    ? [`已排程於美股開盤再驗證：${(deferred.reasons || []).join('; ')}`, 'gate-warn']
    : rejected
      ? [`風控攔截，未送單：${(rejected.reasons || []).join('; ')}`, 'gate-blocked']
      : ['未進入下單流程（AI 未提出 BUY/SELL 提案，或屬歷史記錄未經自動送單閘門）。', 'gate-neutral']

  return (
    <div className={`gate-card ${gateTone}`}>
      <div className="gate-head">
        <span className="gate-tag">執行閘門結果 (Doing)</span>
        <Chip tone="neutral">無外部送單</Chip>
      </div>
      <p className="gate-summary">{summaryText}</p>
      {allowRedo && <RedoControl d={d} onDone={onRedone} onSelectResearch={onSelectResearch} />}
    </div>
  )
}

// "重新研究": shown only when the server says this run was blocked by an error (d.redo from the API).
function RedoControl({ d, onDone, onSelectResearch }) {
  const [busy, setBusy] = useState(false)
  const [msg, setMsg] = useState(null)
  const redo = d.redo
  if (!redo) return null
  if (redo.redo_event_id) {
    return (
      <p className="muted">
        已排入重新研究（<code>{redo.redo_event_id}</code> · {show(redo.redo_event_status)}）
        {redo.redo_research_id && onSelectResearch && (
          <> — <button type="button" className="link-btn" onClick={() => onSelectResearch(redo.redo_research_id)}>查看新研究 {redo.redo_research_id}</button></>
        )}
      </p>
    )
  }
  if (!redo.can_redo) {
    return redo.blocked_reason ? <p className="muted">無法重新研究：{redo.reason}</p> : null
  }
  const onClick = async () => {
    setBusy(true)
    setMsg(null)
    const res = await redoResearch(d.research_id)
    setBusy(false)
    setMsg(res.ok ? null : `重新研究失敗：${res.error}`)
    if (res.ok) onDone?.()
  }
  return (
    <div className="controls">
      <button type="button" onClick={onClick} disabled={busy}>{busy ? '排入中…' : '重新研究'}</button>
      <span className="muted">用最新報價重跑整個 AI 研究與風控；同一觸發最多只會下一張單。</span>
      {msg && <span role="alert">{msg}</span>}
    </div>
  )
}

// A HOLD's requested plan update (raw model values; whether it was applied is shown on the position's plan).
function PlanUpdateBlock({ dec }) {
  const v = planUpdateView(dec)
  if (!v) return null
  return (
    <div className="proposal-metrics">
      <b>計畫更新（AI 要求）</b>
      <span className="metric-pill">新持有天數 {v.holdingDays}</span>
      <span className="metric-pill">新停損 {v.stopPct}</span>
      <span className="muted">是否採用以持倉計畫為準</span>
    </div>
  )
}

function heroToneOf(status, action) {
  if (status === 'FAILED' || status === 'TIMEOUT') return 'hero-bad'
  if (action === 'BUY') return 'hero-buy'
  if (action === 'SELL') return 'hero-sell'
  return 'hero-hold'
}

// embedded: shown inside another view (the trade popup): no card frame, no chart / redo actions.
export default function DecisionDetail({ researchId, onLocateChart, onSelectResearch, autoRefresh = true, embedded = false }) {
  const detailUrl = researchId ? `/api/desk/decisions/${encodeURIComponent(researchId)}` : null
  const [pollMs, setPollMs] = useState(0)
  const detail = useFetch(detailUrl, { pollMs, enabled: Boolean(autoRefresh && detailUrl) })
  const [showReasoning, setShowReasoning] = useState(false)
  const [expandedTool, setExpandedTool] = useState(null)

  const d = detail.data
  // pollMs depends on the fetched detail, which useFetch needs as input:
  // adjust it during render (React's derived-state pattern), not in an effect.
  const nextPollMs = detailPollMs(d)
  if (nextPollMs !== pollMs) setPollMs(nextPollMs)

  if (!researchId) {
    return (
      <section className="card">
        <p className="muted">請從上方「行動稽核」列表點選一筆決策，檢視決策結論、證據標籤與思維鏈軌跡。</p>
      </section>
    )
  }

  const isNotFound = detail.errorStatus === 404
  const detailRes = isNotFound ? { ...detail, error: '找不到這筆決策' } : detail
  const decs = d?.decisions || []
  // Symbols held when this research ran: a HOLD on them means "keep the position", not "stay out".
  const heldSyms = new Set(
    (d?.holdings_snapshot?.positions || [])
      .filter((p) => Number(p.quantity) > 0)
      .map((p) => String(p.symbol || '').toUpperCase()),
  )
  const primaryDec = decs[0] || null
  const heroSymbol = primaryDec?.symbol || d?.target_symbols?.[0] || ''
  const toolCalls = d?.tool_calls || []
  const risks = d?.risk_checks || []
  const orders = d?.orders || []
  const latency = d?.latency || {}
  const focusTime = d?.completed_utc || d?.started_utc

  const nApproved = risks.filter((r) => r.approved).length
  const nHold = risks.filter((r) => r.decision_status === 'HOLD_NO_ORDER').length
  const nDeferred = risks.filter((r) => r.decision_status === 'DEFERRED').length
  const nBlocked = risks.length - nApproved - nHold - nDeferred
  const rIcon = risks.length === 0 ? '–' : nApproved > 0 ? '✓' : nBlocked > 0 ? '✕' : nDeferred > 0 ? '●' : '–'
  const rTone = risks.length === 0 ? 'skip' : nApproved > 0 ? 'done' : nBlocked > 0 ? 'bad' : nDeferred > 0 ? 'active' : 'skip'

  const Frame = embedded ? 'div' : 'section'
  return (
    <Frame className={embedded ? 'decision-embedded' : 'card'}>
      <div className={embedded ? 'decision-embedded-head' : 'card-head'}>
        {embedded ? <b>決策詳情與思維鏈稽核</b> : <h2>決策詳情與思維鏈稽核</h2>}
        <div className="controls">
          <span className="muted"><code>{researchId}</code></span>
          {nextPollMs === 30000 && <Chip tone="waiting" role="status">待核對 — 每 30 秒檢查</Chip>}
          {(detail.pollMs > 0 || detail.stale) && <SyncStatus res={detail} />}
          {heroSymbol && onLocateChart && (
            <button type="button" onClick={() => onLocateChart({ symbol: heroSymbol, focusTimeUtc: focusTime, researchId: d?.research_id })}>
              在 K 線圖定位 ({heroSymbol})
            </button>
          )}
          <button type="button" onClick={() => detail.reload()} disabled={detail.loading || detail.manual}>重新整理</button>
        </div>
      </div>

      <StateBlock res={detailRes} errorText={isNotFound ? '' : '無法載入決策詳情'}>
        {d && (
          <div className="audit-detail">
            <div className={`decision-hero ${heroToneOf(d.status || 'OK', primaryDec?.action)}`}>
              <div className="hero-top">
                <div className="hero-title-row">
                  <span className="hero-action-badge">
                    {d.status === 'RUNNING'
                      ? '● AI 研究執行中…'
                      : primaryDec
                        ? `${show(primaryDec.action)} ${show(primaryDec.symbol)}${primaryDec.size_pct ? ` · ${pct(primaryDec.size_pct)}` : ''}`
                        : d.status === 'OK' ? 'HOLD 觀望' : d.status}
                  </span>
                  <Chip>{TRIGGER_LABELS[d.trigger_type] || show(d.trigger_type)}</Chip>
                  <span className="muted">模型：<code>{show(d.model)}</code> ({show(d.prompt_version)})</span>
                  {isBackfillDecision(d)
                    ? <Chip tone="caution">{BACKFILL_LABEL}</Chip>
                    : d.is_replay && <Chip tone="caution">歷史回放</Chip>}
                </div>
                <div className="hero-time muted">決策時間：{formatTaipei(focusTime)}</div>
              </div>

              {decs.length > 0 ? (
                <div className="hero-proposals">
                  {decs.map((dec, idx) => (
                    <div key={`${dec.symbol}-${idx}`} className="proposal-block">
                      <div className="proposal-metrics">
                        {decs.length > 1 && onLocateChart && (
                          <button type="button" className="link-btn" onClick={() => onLocateChart({ symbol: dec.symbol, focusTimeUtc: focusTime, researchId: d.research_id })}>
                            <b>{show(dec.symbol)} {show(dec.action)}{dec.size_pct != null ? ` ${pct(dec.size_pct)}` : ''}</b>
                          </button>
                        )}
                        <span className="metric-pill">信心 {asPercent(dec.conviction)}</span>
                        <span className="metric-pill">預計持有 {show(dec.holding_days)} 交易日</span>
                        <span className="metric-pill">參考停損 {pct(dec.stop_pct)}</span>
                      </div>
                      <PlanUpdateBlock dec={dec} />
                      <p className="hero-rationale">{show(dec.rationale)}</p>
                      {(dec.evidence || []).length > 0 && (
                        <div className="citation-row">
                          <span className="muted">引用證據：</span>
                          {dec.evidence.map((ev) => <span key={ev} className="citation-pill">{ev}</span>)}
                        </div>
                      )}
                    </div>
                  ))}
                </div>
              ) : (
                <p className="hero-rationale">
                  {show(d.no_trade_reason || (d.errors?.length ? d.errors.join('; ') : '本次評估未提出交易方向，維持空手/觀望。'))}
                </p>
              )}

              {d.market_view && (
                <div className="reasoning-box">
                  <button type="button" className="reasoning-toggle" aria-expanded={showReasoning} onClick={() => setShowReasoning((v) => !v)}>
                    <span>{showReasoning ? '▾' : '▸'} AI 市場脈絡與推理摘要 (Market View / Reasoning)</span>
                  </button>
                  {showReasoning && <p className="reasoning-text">{d.market_view}</p>}
                </div>
              )}
            </div>

            <ExecutionConsequenceGate d={d} onRedone={() => detail.reload()} onSelectResearch={onSelectResearch} allowRedo={!embedded} />

            <ReviewDigest event={d.event} />

            <ResearchWatches watches={d.kline_watches} researchId={d.research_id} onSelectResearch={onSelectResearch} />

            <div className="thought-chain-wrap">
              <h3 className="tc-section-title">完整稽核思維鏈 (ThoughtChain Audit Trail)</h3>

              <ThoughtNode
                icon="✓" tone="done" title="1. 觸發事件與各段延遲"
                meta={`${TRIGGER_LABELS[d.trigger_type] || show(d.trigger_type)} · ${show(d.trigger_source)}`}
                badges={<span className="tc-inline-summary">開始 {formatTaipei(latency.research_started_utc)} → 決策 {formatTaipei(latency.decision_utc)}</span>}
              >
                <p className="muted">{show(d.event?.headline)}</p>
                <div className="desk-latency-grid">
                  {LATENCY_FIELDS.map(([label, key]) => (
                    <div key={key}><span className="muted">{label}：</span>{formatTaipei(latency[key])}</div>
                  ))}
                </div>
              </ThoughtNode>

              <ThoughtNode
                icon={toolCalls.length > 0 ? '✓' : '–'} tone={toolCalls.length > 0 ? 'done' : 'skip'}
                muted={toolCalls.length === 0} defaultOpen={toolCalls.length > 0}
                title={`2. AI 工具查詢過程與結果 (${toolCalls.length} 次)`}
                badges={toolCalls.length > 0 && (
                  <span className="tc-pills">
                    {toolCalls.map((tc) => <Chip key={`${tc.step}-${tc.tool_name}`} className="tool-pill">{TOOL_META[tc.tool_name]?.short || tc.tool_name}</Chip>)}
                  </span>
                )}
              >
                {toolCalls.length === 0 ? (
                  <p className="muted">此筆研究未額外呼叫工具（僅依預載快照直接判定）。</p>
                ) : (
                  <div className="tool-trace-list">
                    {toolCalls.map((tc) => {
                      const meta = TOOL_META[tc.tool_name] || { title: tc.tool_name, short: tc.tool_name }
                      const isOpen = expandedTool === tc.step
                      return (
                        <div key={`${tc.step}-${tc.tool_name}`} className="tool-trace-card">
                          <div className="tool-trace-head">
                            <div className="tool-trace-title">
                              <Chip>{`步驟 #${tc.step}`}</Chip>
                              <b>{meta.title}</b>
                              <code className="muted tool-code">{tc.tool_name}</code>
                              <Chip>{formatToolArgs(tc.tool_name, tc.args)}</Chip>
                            </div>
                            <div className="tool-trace-meta">
                              <WatchStatusChip watches={d.kline_watches} step={tc.step} />
                              <Chip tone={tc.status === 'OK' ? 'ok' : 'bad'}>{tc.status} · {num(tc.duration_ms)}ms</Chip>
                              <button type="button" className="link-btn" aria-expanded={isOpen} onClick={() => setExpandedTool(isOpen ? null : tc.step)}>
                                {isOpen ? '收合原始 JSON' : '原始 JSON'}
                              </button>
                            </div>
                          </div>
                          {tc.why && <div className="tool-trace-why"><span className="muted">AI 查詢目的：</span>{tc.why}</div>}
                          <div className="tool-trace-result"><ToolSnapshotSummary tc={tc} /></div>
                          {isOpen && <pre className="snapshot-box tool-raw-json">{JSON.stringify(tc.result_snapshot, null, 2)}</pre>}
                        </div>
                      )
                    })}
                  </div>
                )}
              </ThoughtNode>

              <ThoughtNode
                icon={rIcon} tone={rTone} defaultOpen={risks.length > 0}
                muted={risks.length === 0 || (nApproved === 0 && nBlocked === 0 && nDeferred === 0)}
                title={`3. 獨立風控閘門 (${risks.length} 筆檢查)`}
                badges={risks.length > 0 && (
                  <span className="tc-pills">
                    {nApproved > 0 && <Chip tone="ok">放行 {nApproved} 筆</Chip>}
                    {nBlocked > 0 && <Chip tone="bad">攔截 {nBlocked} 筆</Chip>}
                    {nDeferred > 0 && <Chip tone="waiting">暫緩 {nDeferred} 筆</Chip>}
                    {nHold > 0 && <Chip tone="neutral">觀望不送單 {nHold} 筆</Chip>}
                  </span>
                )}
              >
                {risks.length === 0 ? (
                  <p className="muted">未進入下單風控（HOLD／資料不足／失敗／歷史紀錄）。</p>
                ) : (
                  <>
                    <p className="muted risk-intro">
                      獨立程式把關（AI 無法直接下單）：逐筆核對帳號權限、即時報價時效（≤15秒）、買賣價差（≤50bps）與單檔 25% 資金上限，全部通過才會交給 IBKR Paper 送單。
                    </p>
                    <div className="tool-trace-list">
                      {risks.map((rk) => {
                        const { held, act, st, policy } = resolveRiskMeta(rk, heldSyms)
                        const q = rk.quote_snapshot && typeof rk.quote_snapshot === 'object' ? rk.quote_snapshot : null
                        const showMetrics = rk.action !== 'HOLD' || Number(rk.planned_qty) > 0 || rk.ref_price != null || q
                        const reasonText = (rk.reasons || []).join('；')
                        return (
                          <div key={rk.risk_id} className="tool-trace-card">
                            <div className="tool-trace-head">
                              <div className="tool-trace-title">
                                <b>{rk.symbol}</b>
                                <Chip tone={act.tone}>{act.label}</Chip>
                                <Chip tone={st.tone}>{st.label}</Chip>
                              </div>
                              <div className="tool-trace-meta"><span className="muted">{policy}</span></div>
                            </div>
                            {showMetrics && (
                              <KvItems items={[
                                ['核准股數', `${num(rk.planned_qty)} 股`],
                                ['決策參考價', rk.ref_price != null ? num(rk.ref_price) : null],
                                ['保護限價', rk.limit_price != null ? num(rk.limit_price) : null],
                                Number(rk.reserved_notional) > 0 ? ['保留資金', `USD ${num(rk.reserved_notional)}`] : null,
                                q?.bid != null && q?.ask != null ? ['即時 Bid / Ask', `${num(q.bid)} / ${num(q.ask)}`] : null,
                                q?.spread_bps != null ? ['買賣價差', `${num(q.spread_bps)} bps`] : null,
                                q?.source ? ['報價來源', q.source] : null,
                              ]} />
                            )}
                            {reasonText && (
                              <p className="muted tool-note-spaced">
                                <b>{rk.decision_status === 'HOLD_NO_ORDER' ? (held ? 'AI 續抱原因：' : 'AI 觀望原因：') : '判定說明：'}</b>
                                {reasonText}
                              </p>
                            )}
                          </div>
                        )
                      })}
                    </div>
                  </>
                )}
              </ThoughtNode>

              <ThoughtNode
                icon={orders.length === 0 ? '–' : orders.some((o) => o.status === 'FILLED') ? '✓' : '●'}
                tone={orders.length === 0 ? 'skip' : orders.some((o) => o.status === 'FILLED') ? 'done' : 'active'}
                muted={orders.length === 0} defaultOpen={orders.length > 0}
                title={`4. Paper 委託與逐筆成交 (${orders.length} 筆)`}
              >
                {orders.length === 0 ? <p className="muted">無送出訂單。</p> : orders.map((o) => (
                  <div key={o.order_ref} className="order-card">
                    <p>
                      <b>{o.symbol} {o.action} {num(o.quantity)} 股</b> ({o.order_type}/{o.tif}) ·
                      狀態：<b>{orderStatusText(o.status)}</b> · 已成 {num(o.filled_qty)} / 剩餘 {num(o.remaining_qty)} ·
                      決策參考價 <b>{num(o.decision_ref_price)}</b> · 實際成交均價 <b>{num(o.avg_fill_price)}</b>
                    </p>
                    {o.messages?.length > 0 && <p className="muted">訊息：{o.messages.join(' | ')}</p>}
                    {o.fills?.length > 0 && (
                      <TableScroll>
                        <table>
                          <thead>
                            <tr>
                              <th>Fill ID</th><th>成交時間 (台北)</th><th className="num">股數</th>
                              <th className="num">成交價</th><th className="num">累計 / 剩餘</th><th>交易所</th>
                            </tr>
                          </thead>
                          <tbody>
                            {o.fills.map((fl) => (
                              <tr key={fl.fill_id}>
                                <td><code>{fl.fill_id}</code></td>
                                <td>{formatTaipei(fl.fill_utc)}</td>
                                <td className="num">{num(fl.filled_qty)}</td>
                                <td className="num">{num(fl.fill_price)}</td>
                                <td className="num">{num(fl.cumulative_qty)} / {num(fl.remaining_qty)}</td>
                                <td>{show(fl.exchange)}</td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </TableScroll>
                    )}
                  </div>
                ))}
              </ThoughtNode>

              <ThoughtNode icon="✓" tone="skip" muted title="5. 研究啟動當下凍結帳戶快照 (Point-in-Time)" meta={formatTaipei(d.as_of_utc)}>
                <p className="muted">凍結於 {formatTaipei(d.as_of_utc)}，不隨今日持倉變動而改變：</p>
                <pre className="snapshot-box">{JSON.stringify(d.holdings_snapshot, null, 2)}</pre>
              </ThoughtNode>
            </div>
          </div>
        )}
      </StateBlock>
    </Frame>
  )
}
