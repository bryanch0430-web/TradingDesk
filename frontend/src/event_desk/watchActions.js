// Watch write action (the only POST the desk UI makes).

function errorText(e) {
  const msg = e && typeof e === 'object' && 'message' in e ? e.message : e
  return String(msg || '請求失敗')
}

export async function cancelWatch(watchId, fetchImpl = fetch) {
  const url = `/api/desk/watches/${encodeURIComponent(String(watchId ?? ''))}/cancel`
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
