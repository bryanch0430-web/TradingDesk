// Watch write action (see also decisionActions.js for the redo POST).

function errorText(e) {
  const msg = e && typeof e === 'object' && 'message' in e ? e.message : e
  return String(msg || '請求失敗')
}

export async function cancelWatch(watchId, fetchImpl = fetch) {
  const raw = typeof watchId === 'string'
    ? watchId
    : (typeof watchId === 'number' && Number.isFinite(watchId) ? String(watchId) : '')
  const id = raw.trim()
  if (!id) {
    return { ok: false, error: '無效的追蹤編號' }
  }
  const url = `/api/desk/watches/${encodeURIComponent(id)}/cancel`
  let response
  try {
    response = await fetchImpl(url, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: '{}',
    })
  } catch (e) {
    return { ok: false, error: errorText(e) }
  }
  if (!response || !response.ok) {
    return { ok: false, error: `HTTP ${response ? response.status : '?'}` }
  }
  return { ok: true }
}
