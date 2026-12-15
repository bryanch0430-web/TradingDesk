import { num, pct, show } from '../../format.js'
import { BIAS_LABELS } from '../../labels.js'
import Chip from '../../components/Chip.jsx'

const ALIGNMENT_BADGE = {
  PULLBACK_LONG: { label: '回踩共振買點', tone: 'ok' },
  VWAP_CONFLUENCE: { label: 'VWAP ＋ 20MA 共振', tone: 'ok' },
  ORB_BREAKOUT: { label: '開盤 30m 帶量突破', tone: 'ok' },
  SQUEEZE_BREAKOUT: { label: '波動壓縮突破', tone: 'ok' },
  RSI_DIVERGENCE: { label: 'RSI 底背離確認', tone: 'ok' },
  ALIGNED_BULL: { label: '三週期多頭排列', tone: 'ok' },
  ALIGNED_BEAR: { label: '三週期空頭趨勢', tone: 'bad' },
  OVEREXTENDED: { label: '5m 乖離過高', tone: 'caution' },
  COUNTER_TREND: { label: '逆大週期小心假訊號', tone: 'caution' },
  CHOPPY: { label: '多空分歧盤整', tone: 'neutral' },
  INSUFFICIENT_DATA: { label: '多週期資料不足', tone: 'neutral' },
}

const PB_STATE_LABEL = {
  PULLBACK_RECLAIM_LONG: '回踩 20MA 站穩',
  PULLBACK_REJECT_SHORT: '反彈遇壓受阻',
  OVEREXTENDED_UP: '正乖離過大',
  OVEREXTENDED_DOWN: '負乖離過大',
  NEUTRAL: '常態波動',
  INSUFFICIENT_DATA: 'K 棒不足',
}

const CARDS = [
  { key: '1d', title: '1D 戰略方向' },
  { key: '1h', title: '1H 波段結構' },
  { key: '5m', title: '5m 戰術切入' },
]

export default function MtfPanel({ mtf, timeframe, onSelectTimeframe }) {
  if (!mtf) return null
  const align = ALIGNMENT_BADGE[mtf.alignment] || { label: show(mtf.alignment), tone: 'neutral' }
  const tfs = mtf.timeframes || {}
  const setups = (mtf.active_setups && mtf.active_setups.length > 0)
    ? mtf.active_setups
    : (mtf.setup_code ? [mtf.setup_code] : [])

  return (
    <div className="mtf-panel">
      <div className="mtf-head">
        <div className="mtf-title-row">
          <b>MTF 多週期 20MA 共振</b>
          <Chip tone={align.tone}>{align.label}</Chip>
          {setups.map((sc) => <Chip key={sc} tone="ok">{sc}</Chip>)}
        </div>
        <span className="muted">{mtf.summary_zh}</span>
      </div>
      <div className="mtf-grid">
        {CARDS.map(({ key, title }) => {
          const info = tfs[key] || {}
          const bias = info.bias || 'UNKNOWN'
          const pbLabel = PB_STATE_LABEL[info.pullback_state] || info.pullback_state
          const orb = info.orb_30m
          return (
            <button
              key={key}
              type="button"
              className={`mtf-card ${timeframe === key ? 'mtf-card-active' : ''}`}
              aria-pressed={timeframe === key}
              onClick={() => onSelectTimeframe(key)}
            >
              <div className="mtf-card-top">
                <span><b>{title}</b></span>
                <Chip tone={BIAS_LABELS[bias]?.tone || 'neutral'}>{bias}</Chip>
              </div>
              <div className="mtf-card-metrics">
                <span>現價 {num(info.close)}</span>
                <span>20MA {num(info.sma20)}</span>
                <span>乖離 {pct(info.dist_sma20_pct)}</span>
                {key === '5m' && info.vwap != null && <span>VWAP {num(info.vwap)}</span>}
              </div>
              <div className="mtf-card-sub">
                {key === '5m' && pbLabel && <Chip>{pbLabel}</Chip>}
                {info.squeeze_breakout && <Chip tone="ok">Squeeze 突破</Chip>}
                {!info.squeeze_breakout && info.squeeze_on && <Chip tone="caution">波動壓縮中</Chip>}
                {info.rsi_divergence && <Chip tone="caution">{info.rsi_divergence}</Chip>}
                {orb?.available && (
                  <Chip tone={orb.breakout ? 'ok' : 'neutral'}>
                    ORB30 {num(orb.orh)}/{num(orb.orl)}
                  </Chip>
                )}
              </div>
            </button>
          )
        })}
      </div>
    </div>
  )
}
