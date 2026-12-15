import { num, show, formatTaipei } from '../../format.js'
import { MARKER_META } from '../../labels.js'
import InfoTip from '../../components/InfoTip.jsx'
import TableScroll from '../../components/TableScroll.jsx'

export default function MarkerTable({
  allKindsHidden,
  allMarkersCount,
  markerItems,
  highlightedKeys,
  onSelectRow,
  onOpenDecision,
}) {
  return (
    <>
      <h3>標記事件列表 (點擊列可標示圖上標記；點擊追蹤可開啟決策詳情)</h3>
      {allKindsHidden ? (
        <p className="muted state-empty">已隱藏全部標記</p>
      ) : markerItems.length === 0 ? (
        <p className="muted state-empty">
          {allMarkersCount === 0 ? '此 ETF 尚無標記事件。' : '目前顯示的分類沒有標記事件。'}
        </p>
      ) : (
        <TableScroll>
          <table className="wl">
            <thead>
              <tr>
                <th className="nowrap">類型</th>
                <th className="nowrap">時間 (台北)</th>
                <th>事件說明</th>
                <th className="num">決策參考價</th>
                <th className="num">保護限價</th>
                <th className="num">實際成交價</th>
                <th>追蹤</th>
              </tr>
            </thead>
            <tbody>
              {[...markerItems].reverse().map((item) => {
                const { marker: m, key, barIndex } = item
                const meta = MARKER_META[m.kind] || { label: show(m.kind), color: 'var(--text-dim)', glyph: '●' }
                const isSelected = highlightedKeys.has(key)
                const selectRow = () => onSelectRow(key, barIndex)
                return (
                  <tr
                    key={key}
                    className={isSelected ? 'desk-row-selected row-clickable' : 'row-clickable'}
                    tabIndex={0}
                    onClick={selectRow}
                    onKeyDown={(e) => {
                      if (e.target !== e.currentTarget) return
                      if (e.key === 'Enter' || e.key === ' ') {
                        e.preventDefault()
                        selectRow()
                      }
                    }}
                  >
                    <td className="nowrap">
                      <span style={{ color: meta.color }}>{meta.glyph}</span> {meta.label}
                    </td>
                    <td className="nowrap">{formatTaipei(m.time_utc)}</td>
                    <td className="clip-cell">
                      <div className="clip-with-tip">
                        <span className="clip">{show(m.label)}</span>
                        {m.label && <InfoTip text={show(m.label)} label="完整事件說明" />}
                      </div>
                    </td>
                    <td className="num">{num(m.decision_ref_price)}</td>
                    <td className="num">{num(m.limit_price)}</td>
                    <td className="num">{num(m.fill_price)}</td>
                    <td>
                      {m.research_id ? (
                        <button
                          type="button"
                          className="link-btn"
                          onClick={(e) => {
                            e.stopPropagation()
                            onOpenDecision(m.research_id)
                          }}
                        >
                          開啟決策詳情
                        </button>
                      ) : '—'}
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </TableScroll>
      )}
    </>
  )
}
