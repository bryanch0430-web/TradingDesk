import { useEffect, useRef, useState } from 'react'
import useFetch from '../useFetch.js'
import { countArrivals } from '../labels.js'
import DecisionList from './decisions/DecisionList.jsx'
import DecisionDetail from './decisions/DecisionDetail.jsx'

export default function DecisionsView({
  selectedResearchId,
  onSelectResearchId,
  onLocateChart,
  autoRefresh = true,
  universe,
}) {
  const [filters, setFilters] = useState({ date: '', symbol: '', triggerType: '', outcome: '' })
  const etfs = Array.isArray(universe?.data?.etfs) ? universe.data.etfs.map((e) => e.symbol) : []

  const qs = new URLSearchParams()
  if (filters.date) qs.set('date', filters.date)
  if (filters.symbol) qs.set('symbol', filters.symbol)
  if (filters.triggerType) qs.set('trigger_type', filters.triggerType)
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
      onSelectResearchId?.(topId)
    }
  }, [selectedResearchId, topId, onSelectResearchId])

  useEffect(() => {
    if (seenTopId === null && topId) {
      setSeenTop({ url: listUrl, id: topId })
    }
  }, [listUrl, seenTopId, topId])

  const arrivals = countArrivals(items, seenTopId)

  const handleChangeFilter = (key, value) => {
    setFilters((prev) => ({ ...prev, [key]: value }))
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
        autoRefresh={autoRefresh}
      />
    </>
  )
}
