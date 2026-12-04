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

const GROUP_LABEL = {
  NEAR_PIVOT: '接近樞紐',
  BREAKOUT: '突破',
  SIGNAL: '訊號',
  TRACKING: '追蹤中',
  FORMING: '形成中',
  TIGHT_RANGE: '極窄區間',
}
const PATTERN_LABEL = { FLAT_BASE: '平台整理', POCKET_PIVOT: '口袋樞紐' }
const FLAGS = [
  ['vol_confirmed', '量能確認'],
  ['tt', 'TT'],
  ['nr7', 'NR7'],
  ['squeeze_on', 'Squeeze'],
  ['early_close', '提早收市'],
  ['tight_range', '極窄'],
]

const show = (v) => (v === null || v === undefined || v === '' ? '—' : String(v))

function GroupTable({ group, rows, count, asc, onSort }) {
  const sorted = [...rows].sort((a, b) =>
    String(a.symbol).localeCompare(String(b.symbol)) * (asc ? 1 : -1))
  return (
    <div className="group-block">
      <h3>{GROUP_LABEL[group] ?? group} ({count})</h3>
      <div className="scroll wide">
        <table className="wl">
          <thead>
            <tr>
              <th className="sortable" onClick={onSort}>代號 {asc ? '▲' : '▼'}</th>
              <th>形態</th>
              <th>階段</th>
              <th>樞紐價</th>
              <th>停損</th>
              <th>停損比例</th>
              <th>目標 2R <small>(算術參考)</small></th>
              <th>目標 3R <small>(算術參考)</small></th>
              <th>距樞紐比例</th>
              <th>標籤</th>
              <th>量縮比</th>
              <th>風險超上限</th>
            </tr>
          </thead>
          <tbody>
            {sorted.map((r, i) => (
              <tr key={`${r.symbol}-${r.pattern}-${i}`} className={r.bar_on_date === false ? 'row-muted' : undefined}>
                <td className="nowrap"><b>{show(r.symbol)}</b></td>
                <td className="nowrap">{PATTERN_LABEL[r.pattern] ?? show(r.pattern)}</td>
                <td>{show(r.stage)}</td>
                <td className="num">{show(r.pivot_price)}</td>
                <td className="num">{show(r.stop_loss)}</td>
                <td className="num">{show(r.stop_pct)}</td>
                <td className="num">{show(r.tp1_2r)}</td>
                <td className="num">{show(r.tp2_3r)}</td>
                <td className="num">{show(r.distance_to_pivot_pct)}</td>
                <td>
                  {r.bar_on_date === false && <span className="chip warn">當日無K線</span>}
                  {FLAGS.some(([k]) => r[k] === true)
                    ? FLAGS.filter(([k]) => r[k] === true).map(([k, label]) => (
                        <span className="chip" key={k}>{label}</span>
                      ))
                    : r.bar_on_date === false ? null : '—'}
                </td>
                <td className="num">{show(r.vol_dryup)}</td>
                <td>{r.risk_over_max === true ? <span className="over">超過</span> : '—'}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  )
}

function Watchlist() {
  const [date, setDate] = useState('')
  const [asc, setAsc] = useState(true)
  const state = useFetch(`/api/patterns/watchlist${date ? `?date=${encodeURIComponent(date)}` : ''}`)
  const d = state.data
  const extra = d && Array.isArray(d.available_dates) && d.available_dates.length > 0 && (
    <label>日期 <select value={date || d.report_date} onChange={(e) => setDate(e.target.value)}>
      {d.available_dates.map((x) => <option key={x} value={x}>{x}</option>)}
    </select></label>
  )
  const groups = d ? d.groups ?? [] : []
  const order = d ? d.group_order ?? [] : []
  const ordered = [...groups].sort((a, b) => {
    const ia = order.indexOf(a.group), ib = order.indexOf(b.group)
    return (ia < 0 ? 999 : ia) - (ib < 0 ? 999 : ib)
  })
  return (
    <Section title="觀察清單" state={state} extra={extra}>
      {d && (
        <>
          <p className="muted">報告日期:{show(d.report_date)}　來源:{show(d.source)}</p>
          {d.reference_note && <div className="notice strong">{d.reference_note}</div>}
          <p className="notice-line">2R / 3R 目標與 8% 風險上限只是算術參考,沒有實證依據。</p>
          <p className="muted">比例欄為小數,例如 0.0957 即約 9.6%。</p>
          {ordered.length === 0 && <p className="muted">此報告沒有觀察中的候選。</p>}
          {ordered.map((g) => (
            <GroupTable
              key={g.group}
              group={g.group}
              rows={g.rows ?? []}
              count={g.count}
              asc={asc}
              onSort={() => setAsc((v) => !v)}
            />
          ))}
        </>
      )}
    </Section>
  )
}

function Status() {
  const state = useFetch('/api/patterns/status')
  const d = state.data
  const gl = d && d.go_live
  const ev = d && d.event_log
  return (
    <Section title="執行狀態" state={state}>
      {d && (
        <>
          <p>
            上線日:<b>{show(gl && gl.go_live)}</b>　定義版本:{show(gl && gl.definition_version)}
            　規格版本:{show(gl && gl.spec_version)}　建立時間:{formatTaipei(gl && gl.created_utc)}
          </p>
          <p>
            事件日誌:{show(ev && ev.lines)} 行　更新時間:{formatTaipei(ev && ev.updated_utc)}
            　SHA-256:<code>{ev && ev.sha256 ? ev.sha256.slice(0, 12) : '—'}</code>
          </p>
          <p className="muted">最新報告日:{show(d.latest_report_date)}　檢查時間:{formatTaipei(d.checked_utc)}</p>
          <div className="scroll">
            <table>
              <thead>
                <tr><th>日期</th><th>狀態</th><th>新增事件數</th><th>程式版本</th><th>執行時間(台北)</th></tr>
              </thead>
              <tbody>
                {(d.runs ?? []).map((r, i) => (
                  <tr key={`${r.date}-${i}`}>
                    <td>{show(r.date)}</td>
                    <td>{show(r.status)}</td>
                    <td>{show(r.events_appended)}</td>
                    <td><code>{r.code_version ? String(r.code_version).slice(0, 10) : '—'}</code></td>
                    <td>{formatTaipei(r.run_utc)}</td>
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

export default function PatternsTab() {
  return (
    <>
      <Watchlist />
      <Status />
    </>
  )
}
