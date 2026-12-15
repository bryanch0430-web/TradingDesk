import useFetch from '../useFetch.js'
import AccountCard from './positions/AccountCard.jsx'
import PositionsTable from './positions/PositionsTable.jsx'
import WatchesTable from './positions/WatchesTable.jsx'
import OrdersTable from './positions/OrdersTable.jsx'
import PnlCard from './positions/PnlCard.jsx'
import RegimeCard from './positions/RegimeCard.jsx'
import UniverseCard from './positions/UniverseCard.jsx'

export default function PositionsView({ onOpenDecision, onLocateChart, autoRefresh = true, universe }) {
  const overview = useFetch('/api/desk/overview', { pollMs: 10000, enabled: autoRefresh })
  const dailyPnl = useFetch('/api/desk/daily-pnl?limit=90', { pollMs: 30000, enabled: autoRefresh })
  const trades = useFetch('/api/desk/trades?limit=200', { pollMs: 30000, enabled: autoRefresh })
  const regime = useFetch('/api/desk/regime', { pollMs: 30000, enabled: autoRefresh })
  const watches = useFetch('/api/desk/watches?status=ACTIVE', { pollMs: 10000, enabled: autoRefresh })

  const handleRefresh = () => {
    overview.reload('/api/desk/overview?refresh=1')
    universe?.reload()
    watches.reload()
    setTimeout(() => {
      dailyPnl.reload()
      trades.reload()
    }, 250)
  }

  const handleRefreshRegime = () => {
    regime.reload('/api/desk/regime?refresh=1')
  }

  return (
    <>
      <AccountCard overview={overview} onRefresh={handleRefresh}>
        <PositionsTable overview={overview} onLocateChart={onLocateChart} />
        <WatchesTable watches={watches} onLocateChart={onLocateChart} />
        <OrdersTable
          overview={overview}
          onOpenDecision={onOpenDecision}
          onLocateChart={onLocateChart}
        />
      </AccountCard>
      <PnlCard dailyPnl={dailyPnl} trades={trades} />
      <RegimeCard regime={regime} onRefresh={handleRefreshRegime} />
      <UniverseCard universe={universe} onLocateChart={onLocateChart} />
    </>
  )
}
