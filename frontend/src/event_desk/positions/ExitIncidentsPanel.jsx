import { useState } from 'react'
import useFetch from '../../useFetch.js'
import { num, show, formatTaipei } from '../../format.js'
import {
  EXIT_INCIDENT_STATE_LABELS,
  EXIT_REASON_LABELS,
  PLAN_SOURCE_LABELS,
  labelOf,
} from '../../labels.js'
import SyncStatus from '../../components/SyncStatus.jsx'
import StateBlock from '../../components/StateBlock.jsx'
import Chip from '../../components/Chip.jsx'
import TableScroll from '../../components/TableScroll.jsx'
import { buildExitIncidentView } from './exitIncidents.js'

const EXIT_INCIDENTS_URL = '/api/desk/exit-incidents'

function reasonsText(reasons) {
  if (!Array.isArray(reasons) || reasons.length === 0) return '—'
  return reasons.map((r) => labelOf(EXIT_REASON_LABELS, r).label).join('、')
}

function PlanCell({ plan, planError }) {
  if (planError) return <span className="muted" title={planError}>計畫無法讀取</span>
  if (!plan) return <span className="muted">—</span>
  const src = labelOf(PLAN_SOURCE_LABELS, plan.plan_source).label
  return (
    <>
      <span>{src}</span>
      {plan.plan_source === 'update' && plan.plan_update_created_utc && (
        <div className="muted">{formatTaipei(plan.plan_update_created_utc)}</div>
      )}
    </>
  )
}

function EpochCell({ epoch, epochError }) {
  if (epochError) return <span className="muted" title={epochError}>Epoch 無法讀取</span>
  if (!epoch) return <span className="muted">—</span>
  return <code title={epoch.opened_utc ? `開始：${formatTaipei(epoch.opened_utc)}` : undefined}>{show(epoch.token)}</code>
}

function MonitorHealth({ health }) {
  if (!health) return null
  const failures = health.consecutive_failures
  return (
    <div className="desk-status-row">
      {health.ok === true ? (
        <span className="badge on">出場監控正常</span>
      ) : health.ok == null ? (
        <span className="badge off">尚無出場監控紀錄</span>
      ) : (
        <span className="badge danger">
          出場監控異常{typeof failures === 'number' && failures > 0 ? `：連續失敗 ${num(failures)} 次` : ''}
        </span>
      )}
      <span className="muted">
        最近成功：{formatTaipei(health.last_ok_utc)}
        {health.last_failure_utc ? ` · 最近失敗：${formatTaipei(health.last_failure_utc)}` : ''}
      </span>
      {health.last_error && <span className="muted">錯誤：{health.last_error}</span>}
    </div>
  )
}

function ExitIncidentsBody({ res }) {
  const view = buildExitIncidentView(res.data)
  const lookback = view.lookbackHours != null ? view.lookbackHours : 72
  return (
    <StateBlock res={res} errorText="無法載入出場事件">
      <MonitorHealth health={view.monitorHealth} />
      <p className="muted">
        未解除事件 {view.open.length} 筆 · 最近 {lookback} 小時已解除 {view.resolvedCount} 筆
        {res.data?.checked_utc ? ` · 檢查：${formatTaipei(res.data.checked_utc)}` : ''}
      </p>
      {view.open.length > 0 && (
        <TableScroll>
          <table className="wl">
            <thead>
              <tr>
                <th>ETF</th>
                <th>狀態</th>
                <th>觸發原因</th>
                <th className="num">嘗試 / 續抱</th>
                <th>開始 (台北)</th>
                <th>更新 (台北)</th>
                <th>Epoch</th>
                <th>出場計畫</th>
                <th>最近說明</th>
              </tr>
            </thead>
            <tbody>
              {view.open.map((row, idx) => {
                const inc = row.incident
                const st = labelOf(EXIT_INCIDENT_STATE_LABELS, inc.state)
                return (
                  <tr key={inc.incident_id ?? `inc-${idx}`}>
                    <td><b>{show(inc.symbol)}</b></td>
                    <td>
                      <Chip tone={st.tone}>{st.label}</Chip>
                      {row.escalated && inc.state !== 'ESCALATED' && <Chip tone="bad">已升級</Chip>}
                      {inc.next_review_utc && <div className="muted">下次重審 {formatTaipei(inc.next_review_utc)}</div>}
                    </td>
                    <td>{reasonsText(inc.reasons)}</td>
                    <td className="num">{num(inc.attempts)} / {num(inc.holds)}</td>
                    <td className="nowrap">{formatTaipei(inc.opened_utc)}</td>
                    <td className="nowrap">{formatTaipei(inc.updated_utc)}</td>
                    <td><EpochCell epoch={row.epoch} epochError={row.epochError} /></td>
                    <td><PlanCell plan={row.plan} planError={row.planError} /></td>
                    <td className="wrap-cell">{show(inc.last_reason)}</td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </TableScroll>
      )}
      {view.epochs.length > 0 && (
        <>
          <h4>Position Epochs</h4>
          <TableScroll>
            <table className="wl">
              <thead>
                <tr>
                  <th>ETF</th>
                  <th>Epoch</th>
                  <th>開始 (台北)</th>
                  <th>來源</th>
                  <th>出場計畫</th>
                </tr>
              </thead>
              <tbody>
                {view.epochs.map((e, idx) => (
                  <tr key={`${e.symbol ?? 'epoch'}-${e.epoch?.epoch_id ?? idx}`}>
                    <td><b>{show(e.symbol)}</b></td>
                    <td><EpochCell epoch={e.epoch} epochError={e.epochError} /></td>
                    <td className="nowrap">{e.epoch ? formatTaipei(e.epoch.opened_utc) : '—'}</td>
                    <td>{e.epoch ? show(e.epoch.source) : '—'}</td>
                    <td><PlanCell plan={e.plan} planError={e.planError} /></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </TableScroll>
        </>
      )}
    </StateBlock>
  )
}

/** Collapsible panel; /api/desk/exit-incidents is fetched only while it is open. */
export default function ExitIncidentsPanel({ autoRefresh = true }) {
  const [open, setOpen] = useState(false)
  const res = useFetch(open ? EXIT_INCIDENTS_URL : null, { pollMs: 30000, enabled: autoRefresh && open })
  return (
    <details className="exit-incidents-panel" onToggle={(e) => setOpen(e.currentTarget.open)}>
      <summary>
        <h3>出場事件與 Position Epochs</h3>
      </summary>
      {open && (
        <>
          <div className="controls desk-status-row">
            <SyncStatus res={res} />
            <button type="button" onClick={() => res.reload()} disabled={res.manual}>
              重新整理
            </button>
          </div>
          <ExitIncidentsBody res={res} />
        </>
      )}
    </details>
  )
}
