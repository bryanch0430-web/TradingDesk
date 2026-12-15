export default function KpiTile({ label, value, sub, tone = '' }) {
  return (
    <div className="desk-kpi">
      <span className="muted">{label}</span>
      <b className={tone || undefined}>{value}</b>
      {sub != null && sub !== '' && <span className="muted">{sub}</span>}
    </div>
  )
}
