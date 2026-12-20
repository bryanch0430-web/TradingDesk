import { useState } from 'react'
import useFetch from '../useFetch.js'
import SyncStatus from '../components/SyncStatus.jsx'
import StateBlock from '../components/StateBlock.jsx'
import { LEDGER_OBSERVED, LEDGER_OPTIONS, LEDGER_SWITCH_LABEL } from '../labels.js'
import TradeSummary from './trades/TradeSummary.jsx'
import TradesTable from './trades/TradesTable.jsx'
import TradeModal from './trades/TradeModal.jsx'
import { simulatedExcludedLine, tradesListUrl } from './trades/ledgerView.js'

export default function TradesView({
  autoRefresh = true,
  tradeId = null,
  onOpenTrade,
  onCloseTrade,
  onOpenDecision,
}) {
  // 實際成交 on every load; 含 AI 模擬 only while chosen here (never persisted).
  const [ledger, setLedger] = useState(LEDGER_OBSERVED)
  const trades = useFetch(tradesListUrl(ledger, 200), { pollMs: 30000, enabled: autoRefresh })
  const d = trades.data
  const items = Array.isArray(d?.items) ? d.items : []
  const isEmpty = d != null && items.length === 0
  // What the payload says it is, not the switch: a stale answer never gets the simulation notes.
  const counterfactual = d?.counterfactual === true
  const excludedLine = counterfactual ? simulatedExcludedLine(d?.excluded_counts) : null

  return (
    <>
      <section className="card">
        <div className="card-head">
          <h2>交易紀錄</h2>
          <div className="controls">
            <div role="group" aria-label={LEDGER_SWITCH_LABEL} className="controls">
              {LEDGER_OPTIONS.map((o) => (
                <button
                  key={o.value}
                  type="button"
                  className={ledger === o.value ? 'active-btn' : ''}
                  aria-pressed={ledger === o.value}
                  title={o.title}
                  onClick={() => setLedger(o.value)}
                >
                  {o.label}
                </button>
              ))}
            </div>
            <SyncStatus res={trades} />
            <button type="button" onClick={() => trades.reload()} disabled={trades.manual}>
              重新整理
            </button>
          </div>
        </div>
        <StateBlock
          res={trades}
          isEmpty={isEmpty}
          emptyText="目前沒有交易紀錄"
          errorText="無法載入交易紀錄"
        >
          {d && (
            <>
              <TradeSummary
                summary={d.summary}
                counterfactual={counterfactual}
                excludedLine={excludedLine}
              />
              <TradesTable items={items} onOpenTrade={onOpenTrade} />
            </>
          )}
        </StateBlock>
      </section>
      {tradeId && (
        <TradeModal
          tradeId={tradeId}
          ledger={ledger}
          autoRefresh={autoRefresh}
          onClose={onCloseTrade}
          onOpenDecision={onOpenDecision}
        />
      )}
    </>
  )
}
