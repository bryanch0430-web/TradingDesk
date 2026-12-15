export default function StateBlock({
  res,
  isEmpty = false,
  emptyText = '目前沒有資料。',
  errorText = '載入失敗',
  children,
}) {
  const hasData = res?.data != null

  if (!hasData && res?.loading) {
    return <p className="muted state-loading" aria-live="polite">載入中…</p>
  }

  if (!hasData && res?.error) {
    return (
      <div className="error state-error" aria-live="polite">
        <span>{errorText ? `${errorText}：${res.error}` : res.error}</span>
        {typeof res.reload === 'function' && (
          <button type="button" onClick={() => res.reload()}>重試</button>
        )}
      </div>
    )
  }

  const dimmed = Boolean(res?.stale || res?.slow)

  if (isEmpty) {
    return (
      <div className={dimmed ? 'state-block is-stale' : 'state-block'}>
        <p className="muted state-empty">{emptyText}</p>
      </div>
    )
  }

  if (!hasData) return null

  return (
    <div className={dimmed ? 'state-block is-stale' : 'state-block'}>
      {children}
    </div>
  )
}
