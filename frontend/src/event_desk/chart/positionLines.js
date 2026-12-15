// Held position and the exit monitor's levels (event_desk/exits.position_plan), drawn as horizontal lines.
import { num } from '../../format.js'
export function positionLines(p) {
  if (!p) return []
  return [
    { key: 'cost', price: p.avg_cost, label: '持倉成本', color: 'var(--text)', dash: '', chipClass: '' },
    {
      key: 'stop',
      price: p.stop_level,
      label: p.stop_pct != null ? `停損 -${num(p.stop_pct)}%` : '停損',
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
      label: p.take_profit_pct != null ? `停利 +${num(p.take_profit_pct)}%` : '停利',
      color: 'var(--lvl-target)',
      dash: '6,3',
      chipClass: 'chip-lvl-target',
    },
  ].filter((ln) => ln.price != null)
}
