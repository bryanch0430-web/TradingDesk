import { useEffect, useState, useSyncExternalStore } from 'react'
import { health, isApiDown } from '../apiHealth.js'
import { activePollMs, retryAll } from '../fetchCore.js'
import { formatTaipeiTime } from '../format.js'

const subscribe = (cb) => health.subscribe(cb)
const getSnapshot = () => health.snapshot()

export default function ApiBanner() {
  const snap = useSyncExternalStore(subscribe, getSnapshot)
  const [nowMs, setNowMs] = useState(() => Date.now())

  const isFailing = snap.downSince != null
  useEffect(() => {
    if (!isFailing) return undefined
    const id = setInterval(() => setNowMs(Date.now()), 1000)
    return () => clearInterval(id)
  }, [isFailing])

  if (!isApiDown(snap, nowMs)) return null

  const pollMs = activePollMs()
  const dataClause = snap.lastOkAt != null
    ? `畫面保留 ${formatTaipeiTime(snap.lastOkAt)} 的資料`
    : '尚未取得資料'
  const retryClause = pollMs != null
    ? `每 ${Math.round(pollMs / 1000)} 秒自動重試`
    : '自動更新已暫停'

  return (
    <div className="api-banner" role="status">
      <span className="api-banner-text">
        {`⚠ 交易台 API 30 秒無回應 — ${dataClause}，${retryClause}`}
      </span>
      <button type="button" onClick={() => retryAll()}>立即重試</button>
    </div>
  )
}
