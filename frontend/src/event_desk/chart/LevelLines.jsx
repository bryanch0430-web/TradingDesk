import { num } from '../../format.js'
import { levelLegend, levelPlacement } from './levelLines.js'

/**
 * Horizontal price lines inside the K-line SVG. Each line: { key, price, label, color, dash, fromIdx?, toIdx? }.
 * With fromIdx / toIdx the line spans only those bars. `pin` keeps an off-scale level visible at the chart edge.
 */
export function LevelLinesSvg({ lines, yPrice, lo, hi, xLeft, xRight, xCenter, step, top, pin = false, labelSide = 'start' }) {
  const usedY = []
  return (lines || []).map((ln) => {
    const place = levelPlacement(ln.price, lo, hi, pin)
    if (!place) return null
    const y = yPrice(place.at)
    const x1 = ln.fromIdx != null ? Math.max(xLeft, xCenter(ln.fromIdx) - step / 2) : xLeft
    const x2 = ln.toIdx != null ? Math.min(xRight, xCenter(ln.toIdx) + step / 2) : xRight
    const suffix = place.off === 'above' ? ' ↑ 圖外' : place.off === 'below' ? ' ↓ 圖外' : ''
    // Labels of levels at nearly the same price would print on top of each other: move the later one down a row.
    let textY = place.off === 'above' ? y + 12 : Math.max(top + 10, y - 4)
    const lane = Math.round((labelSide === 'end' ? x2 : x1) / 40)
    const stepY = place.off === 'below' ? -12 : 12
    while (usedY.some((u) => u.lane === lane && Math.abs(u.y - textY) < 12)) textY += stepY
    usedY.push({ lane, y: textY })
    // A span narrower than its label (an intraday trade on daily bars) keeps the line and drops the label.
    const showLabel = ln.fromIdx == null || x2 - x1 >= 120
    return (
      <g key={`lvl-${ln.key}`} opacity={place.off ? 0.75 : undefined} pointerEvents="none">
        <line x1={x1} x2={x2} y1={y} y2={y} style={{ stroke: ln.color }} strokeWidth="1.2" strokeDasharray={ln.dash} />
        {showLabel && (
          <text
            x={labelSide === 'end' ? x2 - 4 : Math.min(x1 + 4, xRight - 4)}
            y={textY}
            textAnchor={labelSide === 'end' ? 'end' : 'start'}
            fontSize="11"
            style={{ fill: ln.color }}
          >
            {ln.label} {num(ln.price)}{suffix}
          </text>
        )}
      </g>
    )
  })
}

/** Legend entries (one per line kind) for a .desk-legend / .trade-modal-meta row. */
export function LevelLegend({ lines }) {
  return levelLegend(lines).map((item) => (
    <span key={item.key} className="legend-swatch">
      <svg width="20" height="8" aria-hidden="true">
        <line x1="0" x2="20" y1="4" y2="4" style={{ stroke: item.color }} strokeWidth="1.6" strokeDasharray={item.dash} />
      </svg>
      {item.label}
    </span>
  ))
}
