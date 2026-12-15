import useFetch from '../useFetch.js'
import SyncStatus from '../components/SyncStatus.jsx'
import StateBlock from '../components/StateBlock.jsx'
import TradeSummary from './trades/TradeSummary.jsx'
import TradesTable from './trades/TradesTable.jsx'
import TradeModal from './trades/TradeModal.jsx'

export default function TradesView({
  autoRefresh = true,
  tradeId = null,
  onOpenTrade,
  onCloseTrade,
  onOpenDecision,
}) {
  const trades = useFetch('/api/desk/trades?limit=200', { pollMs: 30000, enabled: autoRefresh })
  const d = trades.data
  const items = Array.isArray(d?.items) ? d.items : []
  const isEmpty = d != null && items.length === 0

  return (
    <>
      <section className="card">
        <div className="card-head">
          <h2>交易紀錄</h2>
          <div className="controls">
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
              <TradeSummary summary={d.summary} />
              <TradesTable items={items} onOpenTrade={onOpenTrade} />
            </>
          )}
        </StateBlock>
      </section>
      {tradeId && (
        <TradeModal
          tradeId={tradeId}
          autoRefresh={autoRefresh}
          onClose={onCloseTrade}
          onOpenDecision={onOpenDecision}
        />
      )}
    </>
  )
}
