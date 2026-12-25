import { useEffect, useRef } from 'react'
import useFetch from '../useFetch.js'
import AccountCard from './positions/AccountCard.jsx'
import PositionsTable from './positions/PositionsTable.jsx'
import TriggersCard from './positions/TriggersCard.jsx'
import OrdersTable from './positions/OrdersTable.jsx'
import PnlCard from './positions/PnlCard.jsx'
import RegimeCard from './positions/RegimeCard.jsx'
import UniverseCard from './positions/UniverseCard.jsx'
import ExitIncidentsPanel from './positions/ExitIncidentsPanel.jsx'

export default function PositionsView({ onOpenDecision, onLocateChart, autoRefresh = true, universe, triggers, workerDown = false }) {
  const overview = useFetch('/api/desk/overview', { pollMs: 10000, enabled: autoRefresh })
  const dailyPnl = useFetch('/api/desk/daily-pnl?limit=90', { pollMs: 30000, enabled: autoRefresh })
  const trades = useFetch('/api/desk/trades?limit=1', { pollMs: 30000, enabled: autoRefresh })
  const regime = useFetch('/api/desk/regime', { pollMs: 30000, enabled: autoRefresh })

  // The P&L reloads follow the overview refresh by 250 ms; one pending timer at a time, cleared on unmount.
  const refreshTimerRef = useRef(null)
  useEffect(() => () => clearTimeout(refreshTimerRef.current), [])

  const handleRefresh = () => {
    overview.reload('/api/desk/overview?refresh=1')
    universe?.reload()
    triggers.res.reload()
    clearTimeout(refreshTimerRef.current)
    refreshTimerRef.current = setTimeout(() => {
      refreshTimerRef.current = null
      dailyPnl.reload()
      trades.reload()
    }, 250)
  }

  const handleRefreshRegime = () => {
    regime.reload('/api/desk/regime?refresh=1')
  }

  return (
    <>
      <TriggersCard
        triggers={triggers}
        workerDown={workerDown}
        onLocateChart={onLocateChart}
        onOpenDecision={onOpenDecision}
      />
      <AccountCard overview={overview} onRefresh={handleRefresh}>
        <PositionsTable overview={overview} onLocateChart={onLocateChart} />
        <OrdersTable
          overview={overview}
          onOpenDecision={onOpenDecision}
          onLocateChart={onLocateChart}
        />
        <ExitIncidentsPanel autoRefresh={autoRefresh} />
      </AccountCard>
      <PnlCard dailyPnl={dailyPnl} trades={trades} />
      <RegimeCard regime={regime} onRefresh={handleRefreshRegime} />
      <UniverseCard universe={universe} onLocateChart={onLocateChart} />
    </>
  )
}
