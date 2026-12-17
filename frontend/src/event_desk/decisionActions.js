// Decision write action: queue a fresh re-run ("重新研究") of a research that a system error blocked.
// The server decides eligibility and runs the full AI research and risk gate in the worker.

function errorText(e) {
  const msg = e && typeof e === 'object' && 'message' in e ? e.message : e
  return String(msg || '請求失敗')
}

export async function redoResearch(researchId, fetchImpl = fetch) {
  const id = typeof researchId === 'string' ? researchId.trim() : ''
  if (!id) {
    return { ok: false, error: '無效的研究編號' }
  }
  let response
  try {
    response = await fetchImpl(`/api/desk/decisions/${encodeURIComponent(id)}/redo`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: '{}',
    })
  } catch (e) {
    return { ok: false, error: errorText(e) }
  }
  let data = null
  try {
    data = response && typeof response.json === 'function' ? await response.json() : null
  } catch {
    data = null
  }
  if (!response || !response.ok) {
    const detail = data && typeof data.detail === 'string' ? data.detail : ''
    return { ok: false, error: detail || `HTTP ${response ? response.status : '?'}` }
  }
  return { ok: true, eventId: data?.event_id || null }
}
