import { num } from '../../format.js'
import { layoutLevelLines, levelLegend } from './levelLines.js'

/**
 * Horizontal price lines inside the K-line SVG. Each line: { key, price, label, color, dash, width?, labelSide?,
 * fromIdx?, toIdx? }. With fromIdx / toIdx the line spans only those bars. `pin` keeps an off-scale level visible
 * at the chart edge. Pass every line of the chart in one call so all labels avoid each other (layoutLevelLines).
 */
export function LevelLinesSvg({ lines, yPrice, lo, hi, xLeft, xRight, xCenter, step, top, pin = false, labelSide = 'start' }) {
  const placed = layoutLevelLines(lines, { yPrice, xCenter, lo, hi, xLeft, xRight, step, top, pin, labelSide })
  return placed.map(({ key, line: ln, x1, x2, y, off, suffix, showLabel, textX, textY, anchor }) => (
    <g key={`lvl-${key}`} opacity={off ? 0.75 : undefined} pointerEvents="none">
      <line x1={x1} x2={x2} y1={y} y2={y} style={{ stroke: ln.color }} strokeWidth={ln.width ?? 1.2} strokeDasharray={ln.dash} />
      {showLabel && (
        <text x={textX} y={textY} textAnchor={anchor} fontSize="11" style={{ fill: ln.color }}>
          {ln.label} {num(ln.price)}{suffix}
        </text>
      )}
    </g>
  ))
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
