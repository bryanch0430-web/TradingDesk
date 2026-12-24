// Wording and tones for GET /api/desk/status (no React imports: node --test loads it).
import { isApiDown } from './apiHealth.js'
import { formatTaipei, show } from './format.js'
import { SESSION_LABELS, TRIGGER_LABELS, OUTCOME_LABELS } from './labels.js'

export const API_DOWN_AFTER_MS = 10000 // one missed answer is not an outage
const SNAPSHOT_OLD_S = 300 // same limit as event_desk/status_view.py

const CHECK_LABELS = {
  database: '資料庫',
  worker: '後台程式',
  broker: '券商連線',
  reconcile: '對帳',
  prices: '行情資料',
  ai: 'AI 研究',
}

const TONES = { ok: 'ok', idle: 'neutral', warn: 'caution', unknown: 'caution', bad: 'bad' }

/** 42 -> "42 秒", 300 -> "5 分鐘", 7200 -> "2 小時", 200000 -> "2 天"; missing -> null. */
export function durationText(seconds) {
  if (typeof seconds !== 'number' || !Number.isFinite(seconds) || seconds < 0) return null
  if (seconds < 60) return `${Math.floor(seconds)} 秒`
  if (seconds < 3600) return `${Math.floor(seconds / 60)} 分鐘`
  if (seconds < 172800) return `${Math.floor(seconds / 3600)} 小時`
  return `${Math.floor(seconds / 86400)} 天`
}

const ago = (seconds) => {
  const d = durationText(seconds)
  return d ? `${d}前` : '時間不明'
}

/** "2026-12-28T14:30:00+00:00" -> "12-28 22:30" (Taipei); missing -> null. */
export function shortTaipei(iso) {
  const s = formatTaipei(iso)
  return /^\d{4}-\d{2}-\d{2} \d{2}:\d{2}$/.test(s) ? s.slice(5) : null
}

const CHECK_TEXT = {
  database: {
    READABLE: () => '可以讀取',
    EMPTY: () => '資料庫是空的',
    UNREADABLE: () => '讀不到資料庫',
  },
  worker: {
    RUNNING: (c) => `運作中，${ago(c.age_seconds)}有心跳`,
    LOOP_STALLED: (c) => `有心跳，但主要工作已停住 ${durationText(c.loop_age_seconds) ?? '一段時間'}`,
    NO_HEARTBEAT: (c) => `沒有在運作，最後心跳 ${ago(c.age_seconds)}`,
    STOPPED: (c) => `已停止（${shortTaipei(c.stopped_utc) ?? '時間不明'} 正常關閉）`,
    NEVER_STARTED: () => '沒有啟動紀錄',
  },
  broker: {
    CONNECTED: (c) => `IBKR Paper 已連線（${ago(c.age_seconds)}確認）`,
    DISCONNECTED: (c) => `IBKR Paper 沒有連線（${ago(c.age_seconds)}確認）`,
    SNAPSHOT_OLD: (c) => `狀態不明，最後紀錄在 ${ago(c.age_seconds)}`,
    NO_SNAPSHOT: () => '還沒有連線紀錄',
  },
  reconcile: {
    MATCHED: (c) => `與券商相符（${ago(c.age_seconds)}）`,
    LOCKED: (c) => `對帳鎖定，買進單會被擋下${c.lock_reasons?.length ? `：${c.lock_reasons.join('、')}` : ''}`,
    MISMATCH: (c) => `與券商不符（${ago(c.age_seconds)}）`,
    INCOMPLETE: (c) => `最近一次對帳不完整${c.incomplete_streak > 1 ? `，已連續 ${c.incomplete_streak} 次` : ''}`,
    OLD_RESULT: (c) => `最後一次對帳在 ${ago(c.age_seconds)}`,
    NEVER_RUN: () => '還沒有對帳紀錄',
  },
  prices: {
    FRESH: (c) => `${ago(c.age_seconds)}更新，最新 5 分 K 棒在 ${ago(c.bar_age_seconds)}`,
    JUST_OPENED: () => '剛開盤，等待第一批 K 棒',
    STALE: (c) => `盤中已有 ${durationText(c.age_seconds) ?? '一段時間'}沒有更新`,
    MARKET_CLOSED: () => '非盤中時段，不需更新',
    DAILY_BEHIND: (c) => `日線未更新到 ${c.daily_expected ?? '最近交易日'}：${behindText(c.daily_behind)}`,
  },
  ai: {
    LAST_RUN_OK: (c) => `上次研究正常完成（${ago(c.age_seconds)}）`,
    LAST_RUN_FAILED: (c) => {
      const what = OUTCOME_LABELS[c.last_status]?.label || c.last_status || '失敗'
      const n = c.failures_in_a_row > 1 ? `，已連續 ${c.failures_in_a_row} 次` : ''
      return `上次研究沒有完成：${what}（${ago(c.age_seconds)}${n}）${c.last_error ? `。${c.last_error}` : ''}`
    },
    RUNNING: (c) => `研究進行中（${TRIGGER_LABELS[c.trigger_type] || show(c.trigger_type)}）`,
    OVERDUE: (c) => `有一筆研究超過時限仍未完成（${ago(c.age_seconds)}開始）`,
    NO_RUN: () => '還沒有研究紀錄',
  },
}

function behindText(symbols) {
  const list = Array.isArray(symbols) ? symbols : []
  return list.length > 4 ? `${list.slice(0, 3).join('、')} 等 ${list.length} 檔` : list.join('、') || '—'
}

/** One row per check: { id, label, tone, text }. */
export function checkRows(status) {
  const checks = Array.isArray(status?.checks) ? status.checks : []
  return checks.filter((c) => c && CHECK_LABELS[c.id]).map((c) => ({
    id: c.id,
    label: CHECK_LABELS[c.id],
    state: c.state,
    tone: TONES[c.state] || 'caution',
    text: c.code === 'CHECK_FAILED' ? `檢查失敗（${c.error || '原因不明'}）` : (CHECK_TEXT[c.id][c.code]?.(c) ?? String(c.code ?? '—')),
  }))
}

/** "盤中，12-29 05:00 收盤" / "休市，12-28 22:30 開盤" (Taipei). */
export function marketText(market) {
  if (!market?.session) return null
  const name = SESSION_LABELS[market.session] || show(market.session)
  const at = shortTaipei(market.session === 'RTH' ? market.rth_close_utc : market.next_rth_open_utc)
  return at ? `${name}，${at} ${market.session === 'RTH' ? '收盤' : '開盤'}` : name
}

export const isWorkerDown = (status) => status?.checks?.find((c) => c.id === 'worker')?.state === 'bad'

/**
 * The one-line verdict of the strip: { kind, tone, text }.
 * kind: 'loading' | 'api-down' | 'api-old' | 'worker-down' | 'problems' | 'ok'.
 * `res` is the useFetch result for /api/desk/status, `health` the shared API signal.
 */
export function deskVerdict({ res, health, nowMs }) {
  const status = res?.data ?? null
  if (res?.errorStatus === 404) {
    return { kind: 'api-old', tone: 'caution', text: '交易台 API 是舊版本，重新啟動後才會顯示狀態與觸發' }
  }
  if (isApiDown(health, nowMs, API_DOWN_AFTER_MS) || (!status && res?.error)) {
    return { kind: 'api-down', tone: 'bad', text: status ? '連不上交易台 API，畫面不是最新' : '連不上交易台 API' }
  }
  if (!status) return { kind: 'loading', tone: 'neutral', text: '正在檢查系統狀態…' }
  const rows = checkRows(status)
  const db = rows.find((r) => r.id === 'database')
  if (db && db.state === 'bad') return { kind: 'problems', tone: 'bad', text: `資料庫：${db.text}` }
  if (isWorkerDown(status)) {
    return { kind: 'worker-down', tone: 'bad', text: `後台程式${rows.find((r) => r.id === 'worker').text}` }
  }
  const problems = rows.filter((r) => r.tone === 'bad' || r.tone === 'caution')
  if (problems.length > 0) {
    const tone = problems.some((r) => r.tone === 'bad') ? 'bad' : 'caution'
    const text = problems.length === 1 ? `${problems[0].label}：${problems[0].text}` : `${problems.length} 項需要注意：${problems.map((r) => r.label).join('、')}`
    return { kind: 'problems', tone, text }
  }
  return { kind: 'ok', tone: 'ok', text: '系統正常' }
}

/** The broker badge of the account card: an old snapshot says nothing about the connection now. null = use the normal label. */
export function oldBrokerBadge(overview) {
  if (!overview || overview.connection_status === 'REPLAY') return null
  const age = (Date.parse(overview.checked_utc) - Date.parse(overview.snapshot_taken_utc)) / 1000
  return age > SNAPSHOT_OLD_S ? `IBKR Paper 連線狀態不明（最後紀錄 ${ago(age)}）` : null
}
