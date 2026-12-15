import { formatTaipeiTime } from '../format.js'

export default function SyncStatus({ res }) {
  if (!res) return null

  const time = res.lastUpdated ? formatTaipeiTime(res.lastUpdated) : null
  const secs = res.pollMs > 0 ? Math.round(res.pollMs / 1000) : 0

  let text = ''
  let isWarn = false

  if (res.slow) {
    isWarn = true
    if (res.stale && time) {
      text = `⚠ ${time} 之後未更新 · 回應緩慢…`
    } else if (time) {
      text = `⚠ 同步 ${time} · 回應緩慢…`
    } else {
      text = '⚠ 回應緩慢…'
    }
  } else if (res.stale && time) {
    isWarn = true
    text = `⚠ ${time} 之後未更新 · ${secs ? '重試中' : '自動更新暫停'}`
  } else if (time) {
    text = secs ? `同步 ${time} · 每 ${secs} 秒` : `同步 ${time} · 自動更新暫停`
  }

  if (!text) return null

  return (
    <span
      className={`sync-status ${isWarn ? 'sync-stale' : 'muted'}`}
      aria-live="polite"
      title={res.stale && res.error ? res.error : undefined}
    >
      {text}
    </span>
  )
}
