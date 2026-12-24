import { num, pct, show, formatTaipei, formatTaipeiTime } from '../../format.js'
import SyncStatus from '../../components/SyncStatus.jsx'
import StateBlock from '../../components/StateBlock.jsx'
import KpiTile from '../../components/KpiTile.jsx'
import { SESSION_LABELS } from '../../labels.js'
import { oldBrokerBadge } from '../../deskStatus.js'
import { exitIncidentBadges, reconciliationLockView } from './exitIncidents.js'

const CONN_LABELS = {
  CONNECTED: ['IBKR Paper 已連線', 'on'],
  CONNECTED_READONLY_ONLY: ['僅唯讀連線 (無法送單)', 'warn'],
  DISCONNECTED: ['未連線', 'off'],
  REPLAY: ['回放模式', 'off'],
}

function StatusBadge({ label, tone, stale = false, title }) {
  return <span className={`badge ${tone}${stale ? ' is-stale' : ''}`} title={title}>{label}</span>
}

function coverageMark(v) {
  return v === true ? '✓' : v === false ? '✗' : '—'
}

function ReconLockNotice({ lock }) {
  return (
    <div className="notice strong recon-lock-notice" role="status">
      <div>對帳鎖定中：新的買進 (BUY) 單一律擋下；賣出 (SELL) 仍可送出，但數量不超過券商持倉。</div>
      <div className="desk-status-row">
        <span>原因：{lock.reasons.length > 0 ? lock.reasons.join('、') : '—'}</span>
        {lock.sinceUtc && <span className="muted">鎖定時間：{formatTaipei(lock.sinceUtc)}</span>}
      </div>
      <div className="desk-status-row">
        {lock.hasRun ? (
          <>
            <span>最近對帳：</span>
            <span>未成交單 {coverageMark(lock.coverage.openOrders)}</span>
            <span>成交回報 {coverageMark(lock.coverage.executions)}</span>
            <span>持倉 {coverageMark(lock.coverage.positions)}</span>
            <span className="muted">
              {formatTaipei(lock.runCompletedUtc)}{lock.runResult ? ` · ${lock.runResult}` : ''}
            </span>
          </>
        ) : (
          <span>尚無對帳紀錄</span>
        )}
        {lock.incompleteStreak > 0 && <span>連續 {num(lock.incompleteStreak)} 次對帳不完整</span>}
      </div>
    </div>
  )
}

function ExitIncidentBadges({ info }) {
  if (!info) return null
  if (!info.available) {
    return <StatusBadge label="出場事件不可用" tone="off" title={info.error || undefined} />
  }
  const unmonitoredTitle = info.unmonitoredSymbols.length > 0 ? info.unmonitoredSymbols.join('、') : undefined
  return (
    <>
      {info.open > 0 && <StatusBadge label={`出場事件 ${num(info.open)}`} tone="warn" />}
      {info.escalated > 0 && <StatusBadge label={`已升級 ${num(info.escalated)}`} tone="danger" />}
      {info.monitorFailures > 0 && (
        <StatusBadge label={`監控失敗 ${num(info.monitorFailures)}`} tone="danger" title={info.lastError || undefined} />
      )}
      {info.unmonitored > 0 && (
        <StatusBadge label={`未監控持倉 ${num(info.unmonitored)}`} tone="danger" title={unmonitoredTitle} />
      )}
      {info.unmonitoredExcluded > 0 && (
        <StatusBadge
          label={`未監控持倉（隱藏標的）${num(info.unmonitoredExcluded)}`}
          tone="danger"
          title="券商持有但出場監控未追蹤、且不在可見範圍內的持倉"
        />
      )}
    </>
  )
}

function PracticeNotice({ practice }) {
  return (
    <>
      <div className="notice" role="note">
        練習帳戶：以 HKD {num(practice.start_hkd)} 起步（{formatTaipei(practice.started_utc)} 開始），AI 的買入比例會放大{' '}
        {num(practice.size_multiplier)} 倍。下列金額是練習帳戶；IBKR 模擬帳戶實際為 USD {num(practice.broker_nlv_usd)}。
      </div>
      <div className="desk-kpi-grid cols-3">
        <KpiTile label="練習淨值" value={`HKD ${num(practice.nlv_hkd)}`} />
        <KpiTile label="開始至今盈虧（已扣手續費）" value={`HKD ${num(practice.pnl_hkd)} (${pct(practice.pnl_pct)})`} />
        <KpiTile label={practice.fees_estimated ? '已付手續費（部分為估計）' : '已付手續費'} value={`HKD ${num(practice.fees_hkd)}`} />
      </div>
    </>
  )
}

export default function AccountCard({ overview, onRefresh, children }) {
  const d = overview.data
  const oldBroker = oldBrokerBadge(d)
  const connInfo = oldBroker ? [oldBroker, 'warn'] : d ? (CONN_LABELS[d.connection_status] || [show(d.connection_status), 'off']) : ['—', 'off']
  const statusStale = overview.stale || overview.slow
  const reconLock = d ? reconciliationLockView(d.reconciliation) : null
  const exitInfo = d ? exitIncidentBadges(d.exit_incidents) : null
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
              {reconLock && <StatusBadge label={`對帳鎖定${staleSuffix}`} tone="danger" stale={statusStale} />}
              <ExitIncidentBadges info={exitInfo} />
              <span className="muted">
                帳號：{show(d.account)} (Port {show(d.port)}) · 市場時段：{SESSION_LABELS[d.market_session?.session] || show(d.market_session?.session)} ·
                快照時間：{formatTaipei(d.snapshot_taken_utc)} · 檢查：{formatTaipei(d.checked_utc)}
              </span>
            </div>

            {reconLock && <ReconLockNotice lock={reconLock} />}
            {exitInfo?.available && exitInfo.lastError && (
              <div className="notice">出場監控最近錯誤：{exitInfo.lastError}</div>
            )}
            {d.readonly_only && (
              <div className="notice strong">
                缺少具送單權限的 paper 連線：{d.connection_note || '目前僅為唯讀連線，無法自動送出 paper 訂單。'}
              </div>
            )}
            {!d.readonly_only && d.connection_note && (
              <div className="notice">{d.connection_note}</div>
            )}
            {d.practice && <PracticeNotice practice={d.practice} />}
            {!d.practice && d.currency_info?.base_currency && d.currency_info.base_currency !== 'USD' && (
              <p className="muted">
                帳戶基準幣別：<b>{d.currency_info.base_currency}</b>
                （1 USD = {num(d.currency_info.fx_base_per_usd)} {d.currency_info.base_currency}），
                下列金額已依 IBKR 匯率換算為 USD（原幣淨值：{d.currency_info.base_currency} {num(d.currency_info.native_values?.NetLiquidation)}）。
              </p>
            )}

            <div className="desk-kpi-grid cols-3">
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
