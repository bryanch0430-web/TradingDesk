import { num, pct, show, formatTaipei, formatTaipeiTime } from '../../format.js'
import SyncStatus from '../../components/SyncStatus.jsx'
import StateBlock from '../../components/StateBlock.jsx'
import KpiTile from '../../components/KpiTile.jsx'

const CONN_LABELS = {
  CONNECTED: ['IBKR Paper 已連線', 'on'],
  CONNECTED_READONLY_ONLY: ['僅唯讀連線 (無法送單)', 'warn'],
  DISCONNECTED: ['未連線', 'off'],
  REPLAY: ['回放模式', 'off'],
}

function StatusBadge({ label, tone, stale = false }) {
  return <span className={`badge ${tone}${stale ? ' is-stale' : ''}`}>{label}</span>
}

export default function AccountCard({ overview, onRefresh, children }) {
  const d = overview.data
  const connInfo = d ? (CONN_LABELS[d.connection_status] || [show(d.connection_status), 'off']) : ['—', 'off']
  const statusStale = overview.stale || overview.slow
  const staleSuffix = statusStale && overview.lastUpdated
    ? `（${formatTaipeiTime(overview.lastUpdated).slice(0, 5)} 的狀態）`
    : ''

  return (
    <section className="card">
      <div className="card-head">
        <h2>IBKR Paper 持倉與帳戶總覽</h2>
        <div className="controls">
          <SyncStatus res={overview} />
          <button type="button" onClick={onRefresh} disabled={overview.manual}>
            重新整理
          </button>
        </div>
      </div>

      <StateBlock res={overview} errorText="無法載入帳戶總覽">
        {d && (
          <>
            <div className="desk-status-row">
              <StatusBadge label={`${connInfo[0]}${staleSuffix}`} tone={connInfo[1]} stale={statusStale} />
              <StatusBadge
                label={`${d.kill_switch ? '停止開關：已啟動 (STOP_ORDERS)' : '停止開關：關閉'}${staleSuffix}`}
                tone={d.kill_switch ? 'danger' : 'on'}
                stale={statusStale}
              />
              <StatusBadge
                label={`執行模式：${d.execution_mode === 'paper_submit' ? 'Paper 自動送單' : '僅記錄'}`}
                tone={d.execution_mode === 'paper_submit' ? 'on' : 'off'}
              />
              {d.drawdown?.stopped && <StatusBadge label="淨值回撤 30% 停單觸發" tone="danger" />}
              <span className="muted">
                帳號：{show(d.account)} (Port {show(d.port)}) · 市場時段：{show(d.market_session?.session)} ·
                快照時間：{formatTaipei(d.snapshot_taken_utc)} · 檢查：{formatTaipei(d.checked_utc)}
              </span>
            </div>

            {d.readonly_only && (
              <div className="notice strong">
                缺少具送單權限的 paper 連線：{d.connection_note || '目前僅為唯讀連線，無法自動送出 paper 訂單。'}
              </div>
            )}
            {!d.readonly_only && d.connection_note && (
              <div className="notice">{d.connection_note}</div>
            )}
            {d.currency_info?.base_currency && d.currency_info.base_currency !== 'USD' && (
              <p className="muted">
                帳戶基準幣別：<b>{d.currency_info.base_currency}</b>
                （1 USD = {num(d.currency_info.fx_base_per_usd)} {d.currency_info.base_currency}），
                下列金額已依 IBKR 匯率換算為 USD（原幣淨值：{d.currency_info.base_currency} {num(d.currency_info.native_values?.NetLiquidation)}）。
              </p>
            )}

            <div className="desk-kpi-grid">
              <KpiTile label="淨清算價值 (NLV)" value={`USD ${num(d.account_values?.NetLiquidation)}`} />
              <KpiTile label="可用資金 (AvailableFunds)" value={`USD ${num(d.account_values?.AvailableFunds)}`} />
              <KpiTile label="在途預留資金 (Reserved)" value={`USD ${num(d.account_values?.ReservedBuyNotional)}`} />
              <KpiTile label="可分配餘額 (Effective)" value={`USD ${num(d.account_values?.EffectiveAvailableFunds)}`} />
              <KpiTile label="現金 (TotalCashValue)" value={`USD ${num(d.account_values?.TotalCashValue)}`} />
              <KpiTile
                label="回撤基準 / 幅度"
                value={d.drawdown?.baseline ? `${num(d.drawdown.baseline)} (${pct(d.drawdown.drawdown_pct)})` : '尚未建立'}
              />
            </div>
          </>
        )}
      </StateBlock>

      {children}
    </section>
  )
}
