import { useState } from 'react'
import useFetch, { formatTaipei } from './useFetch.js'

function Section({ title, state, children, extra }) {
  return (
    <section className="card">
      <div className="card-head">
        <h2>{title}</h2>
        <div className="controls">
          {extra}
          <button onClick={state.reload} disabled={state.loading}>重新整理</button>
        </div>
      </div>
      {state.loading && !state.data && <p className="muted">載入中…</p>}
      {state.error && <p className="error">載入失敗:{state.error}</p>}
      {state.data && children}
    </section>
  )
}

const show = (v) => (v === null || v === undefined || v === '' ? '—' : String(v))

function boolText(v) {
  if (v === true) return '是'
  if (v === false) return '否'
  return '—'
}

const TYPE_LABEL = { CPI: 'CPI', EMPSIT: '就業報告' }

function Calendar() {
  const [limit, setLimit] = useState('50')
  const [type, setType] = useState('ALL')
  const state = useFetch(`/api/s3/calendar${limit === 'ALL' ? '' : `?limit=${limit}`}`)
  const d = state.data
  const items = d ? d.items.filter((i) => type === 'ALL' || i.release_type === type) : []
  const extra = (
    <>
      <label>類型 <select value={type} onChange={(e) => setType(e.target.value)}>
        <option value="ALL">全部</option>
        <option value="CPI">CPI</option>
        <option value="EMPSIT">就業報告</option>
      </select></label>
      <label>筆數 <select value={limit} onChange={(e) => setLimit(e.target.value)}>
        <option value="50">50</option>
        <option value="200">200</option>
        <option value="ALL">全部</option>
      </select></label>
    </>
  )
  return (
    <Section title="公佈日曆" state={state} extra={extra}>
      {d && !d.forward_loaded && (
        <p className="notice">日曆只到 {d.as_of_max_date},之後的公佈日尚未載入。</p>
      )}
      {d && <p className="muted">共 {d.count} 筆,顯示 {items.length} 筆</p>}
      <div className="scroll">
        <table>
          <thead><tr><th>日期</th><th>類型</th><th>核對狀態</th></tr></thead>
          <tbody>
            {items.map((i, k) => (
              <tr key={`${i.date}-${i.release_type}-${k}`}>
                <td>{i.date}</td>
                <td>{TYPE_LABEL[i.release_type] ?? i.release_type}</td>
                <td>{i.calendar_status}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </Section>
  )
}

const CL_STATUS = {
  DONE: ['完成', 'cl-done'],
  WAITING: ['等待中', 'cl-waiting'],
  BLOCKED: ['受阻', 'cl-blocked'],
  LOCKED: ['未解鎖', 'cl-locked'],
}

function Checklist() {
  const state = useFetch('/api/s3/checklist')
  const d = state.data
  return (
    <Section title="檢查清單(階段一進度)" state={state}>
      {d && (
        <>
          <p className="muted">來源:{show(d.source)} ・ 更新:{show(d.updated)}</p>
          <div className="scroll">
            <table>
              <thead><tr><th>編號</th><th>項目</th><th>狀態</th><th>日期</th><th>依據</th><th>備註</th></tr></thead>
              <tbody>
                {(d.items ?? []).map((it, k) => {
                  const st = CL_STATUS[it.status]
                  return (
                    <tr key={`${it.id}-${k}`}>
                      <td className="nowrap">{show(it.id)}</td>
                      <td>{show(it.title)}</td>
                      <td>{st ? <span className={`chip ${st[1]}`}>{st[0]}</span> : show(it.status)}</td>
                      <td className="nowrap">{show(it.date)}</td>
                      <td>{it.evidence ? <code>{it.evidence}</code> : '—'}</td>
                      <td>{show(it.note)}</td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
        </>
      )}
    </Section>
  )
}

function statusClass(s) {
  if (s === 'OK') return 'ok'
  if (s === 'FAILED') return 'bad'
  return ''
}

function Audit() {
  const state = useFetch('/api/s3/audit?limit=50')
  const d = state.data
  return (
    <Section title="審計紀錄" state={state}>
      {d && <p className="muted">共 {d.total} 筆,顯示最新 {d.items.length} 筆</p>}
      <div className="scroll">
        <table>
          <thead><tr><th>時間(台北)</th><th>腳本</th><th>目的</th><th>狀態</th><th>觸及事件後回報</th></tr></thead>
          <tbody>
            {d?.items.map((i, k) => (
              <tr key={k}>
                <td className="nowrap">{formatTaipei(i.started_utc)}</td>
                <td>{i.script}</td>
                <td>{i.purpose}</td>
                <td className={`status ${statusClass(i.status)}`}>{i.status}</td>
                <td>{boolText(i.post_event_returns_touched)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </Section>
  )
}

const PHASE_LABEL = { open: '開市', close: '收市', close_early: '提早收市', reconcile: '對帳' }

function Badge({ label, on }) {
  return <span className={`badge ${on ? 'on' : 'off'}`}>{label}:{on ? '監聽中' : '未監聽'}</span>
}

function Paper() {
  const state = useFetch('/api/s3/paper')
  const d = state.data
  return (
    <Section title="Paper 競價單測試" state={state}>
      {d && (
        <>
          <p>
            <Badge label="IB Gateway 4002" on={d.gateway_port_4002_listening} />{' '}
            <Badge label="TWS 7497" on={d.tws_port_7497_listening} />{' '}
            <span className="muted">檢查時間:{formatTaipei(d.checked_utc)}(台北)</span>
          </p>
          <div className="scroll">
            <table>
              <thead><tr><th>時間(台北)</th><th>階段</th><th>模式</th><th>執行狀態</th><th>訂單</th><th>中止原因</th></tr></thead>
              <tbody>
                {d.tests.map((t, k) => (
                  <tr key={k}>
                    <td className="nowrap">{formatTaipei(t.started_utc)}</td>
                    <td>{PHASE_LABEL[t.phase] ?? t.phase}</td>
                    <td>{t.mode}</td>
                    <td className={`status ${statusClass(t.run_status)}`}>{t.run_status}</td>
                    <td>{(t.orders ?? []).length === 0 ? '—' : t.orders.map((o, j) => (<div key={j}>{show(o.label)} · {show(o.status)} · 已接受 {boolText(o.accepted)}</div>))}</td>
                    <td>{t.aborted ?? '—'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
    </Section>
  )
}

export default function S3Tab() {
  // Process status only: no prices, returns or P&L are computed or shown here.
  return (
    <>
      <Calendar />
      <Checklist />
      <Audit />
      <Paper />
    </>
  )
}
