import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import useFetch from './useFetch.js'
import useHashRoute from './useHashRoute.js'
import useTriggers from './useTriggers.js'
import { isWorkerDown } from './deskStatus.js'
import { emptyFilters } from './route.js'
import { THEMES, THEME_STORAGE_KEY, readStoredTheme, resolveTheme } from './theme.js'
import StatusStrip from './components/StatusStrip.jsx'
import ErrorBoundary from './components/ErrorBoundary.jsx'
import ChartView from './event_desk/ChartView.jsx'
import DecisionsView from './event_desk/DecisionsView.jsx'
import PositionsView from './event_desk/PositionsView.jsx'
import { TRIGGERS_ANCHOR } from './event_desk/positions/TriggersCard.jsx'
import TradesView from './event_desk/TradesView.jsx'

const THEME_LABELS = { system: '主題：系統', light: '主題：淺色', dark: '主題：深色' }
const THEME_NAMES = { system: '系統', light: '淺色', dark: '深色' }

function RefreshIcon() {
  return (
    <svg width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="M13.5 8a5.5 5.5 0 1 1-1.4-3.7" />
      <path d="M13.5 2.5v3h-3" />
    </svg>
  )
}

function PauseIcon() {
  return (
    <svg width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" aria-hidden="true">
      <line x1="5.5" y1="3.5" x2="5.5" y2="12.5" />
      <line x1="10.5" y1="3.5" x2="10.5" y2="12.5" />
    </svg>
  )
}

function ThemeIcon({ theme }) {
  if (theme === 'light') {
    return (
      <svg width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" aria-hidden="true">
        <circle cx="8" cy="8" r="3" />
        <line x1="8" y1="1.5" x2="8" y2="3" />
        <line x1="8" y1="13" x2="8" y2="14.5" />
        <line x1="1.5" y1="8" x2="3" y2="8" />
        <line x1="13" y1="8" x2="14.5" y2="8" />
        <line x1="3.4" y1="3.4" x2="4.5" y2="4.5" />
        <line x1="11.5" y1="11.5" x2="12.6" y2="12.6" />
        <line x1="12.6" y1="3.4" x2="11.5" y2="4.5" />
        <line x1="4.5" y1="11.5" x2="3.4" y2="12.6" />
      </svg>
    )
  }
  if (theme === 'dark') {
    return (
      <svg width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
        <path d="M12.8 9.8A5.2 5.2 0 0 1 6.2 3.2a5.5 5.5 0 1 0 6.6 6.6Z" />
      </svg>
    )
  }
  return (
    <svg width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.5" aria-hidden="true">
      <circle cx="8" cy="8" r="5.5" />
      <path d="M8 2.5a5.5 5.5 0 0 1 0 11Z" fill="currentColor" stroke="none" />
    </svg>
  )
}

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
  const status = useFetch('/api/desk/status', { pollMs: 10000, enabled: autoRefresh })
  const triggers = useTriggers(autoRefresh)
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
  const [route, navigate] = useHashRoute()
  const lastDecisionsRef = useRef({
    researchId: route.view === 'decisions' ? route.researchId : null,
    filters: route.view === 'decisions' ? { ...route.filters } : emptyFilters(),
  })
  const lastChartRef = useRef({
    symbol: route.view === 'chart' ? route.symbol : null,
    tf: route.view === 'chart' ? route.tf : null,
    range: route.view === 'chart' ? route.range : null,
    at: route.view === 'chart' ? route.at : null,
    hidden: route.view === 'chart' ? [...route.hidden] : [],
  })

  useEffect(() => {
    if (route.view === 'decisions') {
      lastDecisionsRef.current = {
        researchId: route.researchId,
        filters: { ...route.filters },
      }
    } else if (route.view === 'chart') {
      lastChartRef.current = {
        symbol: route.symbol,
        tf: route.tf,
        range: route.range,
        at: route.at,
        hidden: [...route.hidden],
      }
    }
  }, [route])

  const openDecision = useCallback((researchId) => {
    if (!researchId) return
    navigate({
      view: 'decisions',
      researchId,
      filters: lastDecisionsRef.current.filters,
    })
  }, [navigate])

  const openTriggers = useCallback(() => {
    navigate({ view: 'positions' })
    // the view renders after the route change
    setTimeout(() => document.getElementById(TRIGGERS_ANCHOR)?.scrollIntoView({ block: 'start' }), 50)
  }, [navigate])

  const locateChart = useCallback(({ symbol, focusTimeUtc = null, timeframe = null, researchId = null }) => {
    if (!symbol) return
    navigate({
      view: 'chart',
      symbol,
      tf: timeframe || lastChartRef.current.tf || null,
      range: lastChartRef.current.range || null,
      at: focusTimeUtc || null,
      researchId: researchId || null,
      hidden: lastChartRef.current.hidden || [],
    })
  }, [navigate])

  const handleSelectResearchId = useCallback((researchId, opts) => {
    navigate({ researchId }, opts)
  }, [navigate])

  const handleChangeFilter = useCallback((key, value) => {
    navigate({ filters: { [key]: value } }, { replace: true })
  }, [navigate])

  const handleChangeSymbol = useCallback((sym) => {
    navigate({ symbol: sym, at: null, researchId: null })
  }, [navigate])

  const handleChangeTimeframe = useCallback((tf) => {
    navigate({ tf }, { replace: true })
  }, [navigate])

  const handleChangeRange = useCallback((range) => {
    navigate({ range }, { replace: true })
  }, [navigate])

  const handleChangeHidden = useCallback((hidden) => {
    navigate({ hidden }, { replace: true })
  }, [navigate])

  const handleOpenTrade = useCallback((tradeId) => {
    navigate({ view: 'trades', tradeId })
  }, [navigate])

  const handleCloseTrade = useCallback(() => {
    navigate({ view: 'trades', tradeId: null }, { replace: true })
  }, [navigate])

  const chartTarget = useMemo(() => ({
    symbol: route.symbol || '',
    timeframe: route.tf || '1d',
    range: route.range || '90',
    focusTimeUtc: route.at,
    researchId: route.view === 'chart' ? route.researchId : null,
    hidden: route.hidden,
  }), [route.view, route.symbol, route.tf, route.range, route.at, route.researchId, route.hidden])

  return (
    <div className="app">
      <header>
        <h1>槓桿 ETF 事件交易台</h1>
        <nav aria-label="主導覽">
          <button
            type="button"
            className={route.view === 'positions' ? 'active' : ''}
            aria-current={route.view === 'positions' ? 'page' : undefined}
            onClick={() => navigate({ view: 'positions' })}
          >
            持倉總覽
          </button>
          <button
            type="button"
            className={route.view === 'trades' ? 'active' : ''}
            aria-current={route.view === 'trades' ? 'page' : undefined}
            onClick={() => navigate({ view: 'trades', tradeId: null })}
          >
            交易紀錄
          </button>
          <button
            type="button"
            className={route.view === 'decisions' ? 'active' : ''}
            aria-current={route.view === 'decisions' ? 'page' : undefined}
            onClick={() => navigate({
              view: 'decisions',
              researchId: lastDecisionsRef.current.researchId,
              filters: lastDecisionsRef.current.filters,
            })}
          >
            決策歷史與詳情
          </button>
          <button
            type="button"
            className={route.view === 'chart' ? 'active' : ''}
            aria-current={route.view === 'chart' ? 'page' : undefined}
            onClick={() => navigate({
              view: 'chart',
              symbol: lastChartRef.current.symbol,
              tf: lastChartRef.current.tf,
              range: lastChartRef.current.range,
              at: lastChartRef.current.at,
              hidden: lastChartRef.current.hidden,
            })}
          >
            K 線圖與標記
          </button>
        </nav>
        <div className="header-controls">
          <button
            type="button"
            className={`theme-toggle${autoRefresh ? ' active-btn' : ''}`}
            aria-pressed={autoRefresh}
            onClick={() => setAutoRefresh((v) => !v)}
            title="背景自動同步持倉、稽核紀錄與 K 線圖"
          >
            <span className="header-btn-icon" aria-hidden="true">
              {autoRefresh ? <RefreshIcon /> : <PauseIcon />}
            </span>
            <span className="header-btn-label">
              {autoRefresh ? '自動更新：開' : '自動更新：暫停'}
            </span>
          </button>
          <button
            type="button"
            className="theme-toggle"
            onClick={cycleTheme}
            aria-label={`切換主題，目前：${THEME_NAMES[theme]}`}
            title="切換淺色 / 深色 / 跟隨系統"
          >
            <span className="header-btn-icon" aria-hidden="true">
              <ThemeIcon theme={theme} />
            </span>
            <span className="header-btn-label">{THEME_LABELS[theme]}</span>
          </button>
        </div>
      </header>
      <StatusStrip status={status} triggers={triggers} onOpenTriggers={openTriggers} />
      <main>
        {route.view === 'positions' && (
          <ErrorBoundary label="持倉總覽">
            <PositionsView
              onOpenDecision={openDecision}
              onLocateChart={locateChart}
              autoRefresh={autoRefresh}
              universe={universe}
              triggers={triggers}
              workerDown={isWorkerDown(status.data)}
            />
          </ErrorBoundary>
        )}
        {route.view === 'trades' && (
          <ErrorBoundary label="交易紀錄">
            <TradesView
              autoRefresh={autoRefresh}
              tradeId={route.tradeId}
              onOpenTrade={handleOpenTrade}
              onCloseTrade={handleCloseTrade}
              onOpenDecision={openDecision}
              onLocateChart={locateChart}
            />
          </ErrorBoundary>
        )}
        {route.view === 'decisions' && (
          <ErrorBoundary label="決策歷史與詳情">
            <DecisionsView
              selectedResearchId={route.researchId}
              filters={route.filters}
              onSelectResearchId={handleSelectResearchId}
              onChangeFilter={handleChangeFilter}
              onLocateChart={locateChart}
              autoRefresh={autoRefresh}
              universe={universe}
            />
          </ErrorBoundary>
        )}
        {route.view === 'chart' && (
          <ErrorBoundary label="K 線圖與標記">
            <ChartView
              target={chartTarget}
              onChangeSymbol={handleChangeSymbol}
              onChangeTimeframe={handleChangeTimeframe}
              onChangeRange={handleChangeRange}
              onChangeHidden={handleChangeHidden}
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
