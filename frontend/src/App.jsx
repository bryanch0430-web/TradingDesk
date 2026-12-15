import { useEffect, useState } from 'react'
import useFetch from './useFetch.js'
import { THEMES, THEME_STORAGE_KEY, readStoredTheme, resolveTheme } from './theme.js'
import ApiBanner from './components/ApiBanner.jsx'
import ErrorBoundary from './components/ErrorBoundary.jsx'
import ChartView from './event_desk/ChartView.jsx'
import DecisionsView from './event_desk/DecisionsView.jsx'
import PositionsView from './event_desk/PositionsView.jsx'

const THEME_LABELS = { system: '主題：系統', light: '主題：淺色', dark: '主題：深色' }

function readAutoRefresh() {
  try {
    return window.localStorage.getItem('desk-auto-refresh') !== '0'
  } catch {
    return true
  }
}

export default function App() {
  const [theme, setTheme] = useState(() => readStoredTheme())
  const [autoRefresh, setAutoRefresh] = useState(readAutoRefresh)
  const universe = useFetch('/api/desk/universe', { pollMs: 60000, enabled: autoRefresh })
  useEffect(() => {
    try { window.localStorage.setItem(THEME_STORAGE_KEY, theme) } catch { /* storage unavailable */ }
    const mq = window.matchMedia?.('(prefers-color-scheme: dark)')
    const apply = () => {
      document.documentElement.setAttribute('data-theme', resolveTheme(theme, Boolean(mq?.matches)))
    }
    apply()
    if (theme === 'system' && mq?.addEventListener) {
      mq.addEventListener('change', apply)
      return () => mq.removeEventListener('change', apply)
    }
    return undefined
  }, [theme])
  useEffect(() => {
    try { window.localStorage.setItem('desk-auto-refresh', autoRefresh ? '1' : '0') } catch { /* storage unavailable */ }
  }, [autoRefresh])
  const cycleTheme = () => setTheme((t) => THEMES[(THEMES.indexOf(t) + 1) % THEMES.length])
  const [subView, setSubView] = useState('positions')
  const [selectedResearchId, setSelectedResearchId] = useState(null)
  const [chartTarget, setChartTarget] = useState({
    symbol: '',
    timeframe: '1d',
    focusTimeUtc: null,
    researchId: null,
  })

  const openDecision = (researchId) => {
    if (!researchId) return
    setSelectedResearchId(researchId)
    setSubView('history')
  }

  const locateChart = ({ symbol, focusTimeUtc = null, researchId = null, timeframe = '1d' }) => {
    if (!symbol) return
    setChartTarget({ symbol, timeframe, focusTimeUtc, researchId })
    setSubView('chart')
  }

  return (
    <div className="app">
      <header>
        <h1>槓桿 ETF 事件交易台</h1>
        <div className="header-right">
        <nav>
          <button
            className={subView === 'positions' ? 'active' : ''}
            onClick={() => setSubView('positions')}
          >
            持倉總覽
          </button>
          <button
            className={subView === 'history' ? 'active' : ''}
            onClick={() => setSubView('history')}
          >
            決策歷史與詳情
          </button>
          <button
            className={subView === 'chart' ? 'active' : ''}
            onClick={() => setSubView('chart')}
          >
            K 線圖與標記
          </button>
        </nav>
        <button
          className={`theme-toggle${autoRefresh ? ' active-btn' : ''}`}
          onClick={() => setAutoRefresh((v) => !v)}
          title="背景自動同步持倉、稽核紀錄與 K 線圖"
        >
          {autoRefresh ? '自動更新：開' : '自動更新：暫停'}
        </button>
        <button className="theme-toggle" onClick={cycleTheme} title="切換淺色 / 深色 / 跟隨系統">
          {THEME_LABELS[theme]}
        </button>
        </div>
      </header>
      <ApiBanner />
      <main>
        {subView === 'positions' && (
          <ErrorBoundary label="持倉總覽">
            <PositionsView
              onOpenDecision={openDecision}
              onLocateChart={locateChart}
              autoRefresh={autoRefresh}
              universe={universe}
            />
          </ErrorBoundary>
        )}
        {subView === 'history' && (
          <ErrorBoundary label="決策歷史與詳情">
            <DecisionsView
              selectedResearchId={selectedResearchId}
              onSelectResearchId={setSelectedResearchId}
              onLocateChart={locateChart}
              autoRefresh={autoRefresh}
              universe={universe}
            />
          </ErrorBoundary>
        )}
        {subView === 'chart' && (
          <ErrorBoundary label="K 線圖與標記">
            <ChartView
              target={chartTarget}
              onChangeSymbol={(sym) => setChartTarget((t) => ({ ...t, symbol: sym, focusTimeUtc: null, researchId: null }))}
              onOpenDecision={openDecision}
              autoRefresh={autoRefresh}
              universe={universe}
            />
          </ErrorBoundary>
        )}
      </main>
    </div>
  )
}
