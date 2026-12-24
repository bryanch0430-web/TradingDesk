import { useEffect, useRef, useState } from 'react'
import useFetch from '../useFetch.js'
import { emptyFilters } from '../route.js'
import { countArrivals } from '../labels.js'
import DecisionList from './decisions/DecisionList.jsx'
import DecisionDetail from './decisions/DecisionDetail.jsx'

const DEFAULT_FILTERS = emptyFilters()

export default function DecisionsView({
  selectedResearchId,
  filters = DEFAULT_FILTERS,
  onSelectResearchId,
  onChangeFilter,
  onLocateChart,
  autoRefresh = true,
  universe,
}) {
  const etfs = Array.isArray(universe?.data?.etfs) ? universe.data.etfs.map((e) => e.symbol) : []

  const qs = new URLSearchParams()
  if (filters.date) {
    qs.set('date', filters.date)
    qs.set('tz', 'taipei') // the rows show Taipei time, so the day must be a Taipei day
  }
  if (filters.symbol) qs.set('symbol', filters.symbol)
  if (filters.trigger_type) qs.set('trigger_type', filters.trigger_type)
  if (filters.outcome) qs.set('outcome', filters.outcome)
  const listUrl = `/api/desk/decisions${qs.toString() ? `?${qs.toString()}` : ''}`

  const list = useFetch(listUrl, { pollMs: 8000, enabled: autoRefresh })
  const listMissing = list.data != null && !Array.isArray(list.data.items)
  const items = Array.isArray(list.data?.items) ? list.data.items : []
  const topId = items.length > 0 ? items[0].research_id : null
  const activeId = selectedResearchId || null

  const [seenTop, setSeenTop] = useState({ url: listUrl, id: null })
  const seenTopId = seenTop.url === listUrl ? seenTop.id : null
  const autoSelectedRef = useRef(false)

  useEffect(() => {
    if (selectedResearchId) {
      autoSelectedRef.current = true
      return
    }
    if (!autoSelectedRef.current && topId) {
      autoSelectedRef.current = true
      onSelectResearchId?.(topId, { replace: true })
    }
  }, [selectedResearchId, topId, onSelectResearchId])

  // First top of this list URL becomes the "seen" top: adjusted during render (React's derived-state pattern), so the
  // new-arrivals count starts from it without a set-state-in-effect pass.
  if (seenTopId === null && topId) {
    setSeenTop({ url: listUrl, id: topId })
  }

  const arrivals = countArrivals(items, seenTopId)

  const handleChangeFilter = (key, value) => {
    onChangeFilter?.(key, value)
  }

  const handleJumpArrivals = () => {
    if (!topId) return
    onSelectResearchId?.(topId)
    setSeenTop({ url: listUrl, id: topId })
  }

  const handleSelectRow = (id) => {
    onSelectResearchId?.(id)
    if (id === topId) setSeenTop({ url: listUrl, id: topId })
  }

  return (
    <>
      <DecisionList
        list={list}
        items={items}
        listMissing={listMissing}
        activeId={activeId}
        arrivals={arrivals}
        etfs={etfs}
        filters={filters}
        onChangeFilter={handleChangeFilter}
        onSelectRow={handleSelectRow}
        onJumpArrivals={handleJumpArrivals}
      />
      <DecisionDetail
        key={activeId || 'none'}
        researchId={activeId}
        onLocateChart={onLocateChart}
        onSelectResearch={handleSelectRow}
        autoRefresh={autoRefresh}
      />
    </>
  )
}
