// Held position and the exit monitor's levels (event_desk/exits.position_plan), drawn as horizontal lines.
import { num } from '../../format.js'

export function positivePct(v) {
  const s = num(v)
  if (s === '—') return null
  const n = Number(s.replace(/,/g, ''))
  if (!Number.isFinite(n) || n <= 0) return null
  return s.startsWith('+') ? s.slice(1) : s
}

export function positionLines(p) {
  if (!p) return []
  const stopPct = positivePct(p.stop_pct)
  const tpPct = positivePct(p.take_profit_pct)
  return [
    { key: 'cost', price: p.avg_cost, label: '持倉成本', color: 'var(--text)', dash: '', chipClass: '' },
    {
      key: 'stop',
      price: p.stop_level,
      label: stopPct != null ? `停損 -${stopPct}%` : '停損',
      color: 'var(--lvl-stop)',
      dash: '6,3',
      chipClass: 'chip-lvl-stop',
    },
    {
      key: 'trail',
      price: p.trailing_stop_level,
      label: '移動停損',
      color: 'var(--lvl-trail)',
      dash: '2,3',
      chipClass: 'chip-lvl-trail',
    },
    {
      key: 'tp',
      price: p.take_profit_level,
      label: tpPct != null ? `停利 +${tpPct}%` : '停利',
      color: 'var(--lvl-target)',
      dash: '6,3',
      chipClass: 'chip-lvl-target',
    },
  ].filter((ln) => ln.price != null)
}
