// Shared desk-API health signal (no React imports: node --test loads it).
// downSince = time of the first failure since the last success; any success clears it.

export function createHealth() {
  let snap = Object.freeze({ downSince: null, lastOkAt: null })
  const subscribers = new Set()

  const publish = (next) => {
    snap = Object.freeze(next)
    for (const fn of [...subscribers]) fn(snap)
  }

  return {
    report(ok, atMs, status = null) {
      if (ok) {
        if (snap.downSince === null && snap.lastOkAt === atMs) return
        publish({ downSince: null, lastOkAt: atMs })
      } else {
        // 4xx means the API responded and is up; do not count it as a down signal.
        if (typeof status === 'number' && status >= 400 && status < 500) return
        if (snap.downSince === null) {
          publish({ downSince: atMs, lastOkAt: snap.lastOkAt })
        }
      }
    },
    subscribe(fn) {
      subscribers.add(fn)
      return () => { subscribers.delete(fn) }
    },
    snapshot() {
      return snap
    },
  }
}

export function isApiDown(snapshot, nowMs, thresholdMs = 30000) {
  const since = snapshot ? snapshot.downSince : null
  return since != null && nowMs - since >= thresholdMs
}

/** Calls `fn` each time the API answers again after failing. Returns the unsubscribe function. */
export function onRecovery(source, fn) {
  let wasDown = source.snapshot().downSince !== null
  return source.subscribe((snap) => {
    const isDown = snap.downSince !== null
    const recovered = wasDown && !isDown
    wasDown = isDown
    if (recovered) fn()
  })
}

export const health = createHealth()
