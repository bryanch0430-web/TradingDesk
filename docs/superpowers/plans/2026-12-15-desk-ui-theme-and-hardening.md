# Desk Dashboard Theme and Hardening Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Give the event_desk dashboard the approved Lavender / Plum Black themes and make it honest under failure (stale, slow, down, empty, malformed), keyboard-usable, and usable from 1440 px down to 375 px.

**Architecture:** Logic moves out of React into small pure ES modules (`fetchCore`, `apiHealth`, `format`, `labels`, `chartLogic`, `route`, `theme`) tested with Node's built-in `node:test`; thin hooks and components consume them. A stdlib Python stub API with switchable fault modes feeds a second dev server on 5174, so nothing touches the live desk. Work happens in a git worktree and merges to `main` at four points.

**Tech Stack:** React 19, Vite 8, plain CSS, oxlint, Node v26.13.1 (`node --test`), Python stdlib (dev tools only).

**Spec:** `docs/superpowers/specs/2026-12-15-desk-ui-theme-and-hardening-design.md` (approved 2026-12-15 with defaults: data layer A, system fonts, scrolling tables). Executors read both.

## Global Constraints

- Paths below are relative to the worktree root `.claude/worktrees/desk-ui-refresh` (branch `desk-ui-refresh`) unless they say "main tree". Never edit `frontend/` in the main tree: Vite on 5173 hot-reloads it onto the user's live dashboard.
- Do not touch the other worktrees under `.claude/worktrees/agent-*`.
- No new entries in `dependencies` or `devDependencies`; no downloads (packages, fonts). Tests use `node:test` + `node:assert/strict`.
- Files under `frontend/src` stay `.js` / `.jsx`. Never write the release-guard excluded tickers anywhere under `frontend/src` or `frontend/tests` (code, comments, test data). Use sample symbols `TNA`, `FAZ`, `UPRO`, `TMF`, `ERY`.
- No new calculation on market values in the frontend. Mapping a value to a pixel is rendering and allowed.
- The 5174 preview talks only to the stub on 127.0.0.1:8013. Never POST to 8003, never call `refresh=1` on 8003, never press 取消追蹤 or 重新整理 against the live desk.
- Poll intervals (ms): overview 10000, watches 10000, daily-pnl 30000, regime 30000, universe 60000 (app level, once), decisions list 8000, decision detail 4000 while live / 30000 while only `PENDING_RECONCILE` orders are open, chart 10000 (1m, 5m) / 20000 (1h) / 60000 (1d). Slow = in flight > 2 × pollMs. API-down banner after 30000 ms of consecutive desk failures.
- Times: API gives UTC; show Asia/Taipei. Daily bars are New York trading dates, shown as-is and labelled 美東交易日.
- UI copy in Traditional Chinese, code and comments in English. Copy strings quoted in this plan are exact.
- Commit after each task on branch `desk-ui-refresh` only, messages ending with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`. Merge to `main` only when the user says so, at the merge points.
- Before Tasks 8, 9 and 11 (the start of spec steps 2-4), merge `main` into the branch if `main` changed under `frontend/`.
- Python dev tools: stdlib only, `ruff check` clean.
- Commands (from the main tree root):
  - Tests: `npm --prefix .claude/worktrees/desk-ui-refresh/frontend test`
  - Lint: `npm --prefix .claude/worktrees/desk-ui-refresh/frontend run lint`
  - Build: `npm --prefix .claude/worktrees/desk-ui-refresh/frontend run build`
  - Stub fault mode: `curl -s "http://127.0.0.1:8013/__stub/mode?set=<mode>"`

## Review Focus

1. Vite proxy error when the API is down: HTTP 500/502 with an HTML or text body must become an error ("HTTP 502"), count as a desk failure, and never throw. Test: Task 3, `non-JSON error body`.
2. Laptop sleep / tab return: several poll ticks queued while a request hangs must produce exactly one request. Test: Task 3, `polls while in flight are skipped`.
3. Decimal strings from the API (`'-0.00'`, `'0'`, `'+1.5'`, `' 12 '`, `'NaN'`) must never render `+-`, `+0`, `NaN` or `undefined%`. Test: Task 2, `decimal edge strings`.
4. Corrupted or unavailable theme storage (`'purple'`, storage throws) falls back to the system preference. Test: Task 8, `resolveTheme falls back`.
5. A malformed or unknown hash (`#/%E0%A4%A/x`, `#/nope`) yields the default route, and a research id containing `/` or `?` round-trips. Test: Task 10, `bad hashes` and `id encoding`.

---

### Task 0: Workspace (gated on the user's go-ahead for the checkpoint commit)

**Files:** main tree `frontend/*` (commit only), main tree `docs/superpowers/` (commit only); worktree `frontend/package.json`, `frontend/tests/smoke.test.js`.

**Interfaces:** Produces the worktree, branch `desk-ui-refresh`, and the `test` npm script every later task runs.

- [ ] **Step 1:** In the main tree, `git status --short frontend docs` must show exactly: `M frontend/index.html`, `M frontend/src/App.jsx`, `D frontend/src/PatternsTab.jsx`, `D frontend/src/S3Tab.jsx`, `M frontend/src/index.css`, `M frontend/src/useFetch.js`, `M frontend/vite.config.js`, `?? docs/`. Anything else: stop and ask the user.
- [ ] **Step 2:** Commit those frontend paths only (`git add` the seven paths by name), message `frontend: desk-only dashboard, polling useFetch and light/dark tokens (checkpoint of user's work)`. Then commit `docs/superpowers/` alone, message `docs: desk UI theme and hardening design and plan`. Expected: `7 files changed`, then `2 files changed`. Nothing under `logs/`, `reports/`, `scripts/` is staged.
- [ ] **Step 3:** Create the worktree with superpowers:using-git-worktrees: path `.claude/worktrees/desk-ui-refresh`, new branch `desk-ui-refresh` from `main`.
- [ ] **Step 4:** Copy (do not link) main tree `frontend/node_modules` into the worktree's `frontend/`, then delete the copy's `node_modules/.vite`. No `npm install`.
- [ ] **Step 5:** Baseline: lint and build commands succeed. Note oxlint's warning count in the commit message of step 7.
- [ ] **Step 6:** Add script `"test": "node --test"` to worktree `frontend/package.json`. Create `frontend/tests/smoke.test.js`: `num('127717.41')` equals `'127,717.41'`. Run tests: `1 pass`.
- [ ] **Step 7:** Commit on the branch.

### Task 1: Stub API and stub dev mode

**Files:**
- Create: `frontend/devtools/stub_api.py`, `frontend/devtools/record_fixtures.py`
- Modify: `frontend/vite.config.js`; main tree `.claude/launch.json` (add two configurations)

**Interfaces:**
- Produces: `python frontend/devtools/stub_api.py --port 8013 --fixtures <dir>`; modes `ok`, `down`, `http500`, `malformed`, `slow`, `empty`, `nullsnap`, `missing`; control `GET /__stub/mode[?set=<mode>]`. Fixtures dir (git-ignored, durable): main tree `data/ui-fixtures/`.
- Produces: `vite --mode stub` proxies `/api/desk` to `http://127.0.0.1:8013`; any other mode keeps `http://127.0.0.1:8003`.
- Produces launch configs `desk-stub-api` (port 8013) and `desk-ui-refresh` (port 5174, `npm --prefix .claude/worktrees/desk-ui-refresh/frontend run dev -- --port 5174 --mode stub`).

- [ ] **Step 1: `record_fixtures.py`.** `--out <dir>`, `--base` default `http://127.0.0.1:8003`. GET only, refuses any URL containing `refresh`. Fixed list: `/api/desk/overview`, `/api/desk/universe`, `/api/desk/daily-pnl?limit=90`, `/api/desk/regime`, `/api/desk/watches?status=ACTIVE`, `/api/desk/decisions`; then `/api/desk/decisions/<id>` for the first 5 `items[].research_id`; then `/api/desk/chart?symbol=<s>&timeframe=1d&limit=90` for each symbol in the overview's positions. File name: `fixture_name(path_and_query: str) -> str` = path+query with every non-alphanumeric run replaced by `_`, plus `.json`. Prints `<status> <url>` per request.
- [ ] **Step 2: `stub_api.py`.** `ThreadingHTTPServer` on 127.0.0.1. Logs every request line to stdout (the default handler log). GET `/api/desk/...` serves the fixture by `fixture_name` (fallback: same path without query; else 404 `{"error": "no fixture"}`). POST `/api/desk/watches/<id>/cancel` returns `{"ok": true}` after 800 ms. Modes apply to every `/api/desk` request: `down` closes the socket without a response; `http500` returns 500 with a text body; `malformed` returns 200 with `<html>oops</html>`; `slow` sleeps 25 s then serves; `empty` replaces every top-level list with `[]`; `nullsnap` sets every `tool_calls[].result_snapshot` to null; `missing` deletes keys `positions`, `recent_orders`, `etfs`, `bars`.
- [ ] **Step 3:** `vite.config.js` becomes `defineConfig(({ mode }) => …)` with the desk proxy target chosen by `mode === 'stub'`.
- [ ] **Step 4:** Add the two launch configs to the main tree's `.claude/launch.json` (keep the existing entries).
- [ ] **Step 5: Record once** (read-equivalent to the user's open dashboard): `python .claude/worktrees/desk-ui-refresh/frontend/devtools/record_fixtures.py --out data/ui-fixtures`. Expected: every line starts `200`; files in `data/ui-fixtures/`. `git status --short data` prints nothing (ignored).
- [ ] **Step 6: Verify.** Start `desk-stub-api` and `desk-ui-refresh` with preview_start. `curl -s http://127.0.0.1:8013/api/desk/overview` returns JSON. The 5174 page shows 持倉總覽 with fixture values. `set=down` then `set=ok` round-trips. `ruff check frontend/devtools` clean.
- [ ] **Step 7:** Commit.

### Task 2: Formatters

**Files:** Modify `frontend/src/format.js`; Test `frontend/tests/format.test.js`.

**Interfaces — Produces** (all return strings; "missing" = null, undefined, `''`, NaN, ±Infinity, non-numeric string where a number is expected, object, boolean):
- `show(v)`: missing-or-object → `'—'`, else `String(v)`. Replaces the three local copies.
- `pct(v, { sign = false, arrow = false } = {})`: `arrow` prefixes `▲ ` when the value is > 0 and `▼ ` when < 0.
- `num(v)`, `signed(v)`, `tone(v) -> 'up'|'down'|''`: same contracts as today, plus missing → `'—'` (tone → `''`).
- `asPercent(v, { digits = 0 } = {})`: formats a fraction with `Intl.NumberFormat('en-US', { style: 'percent', maximumFractionDigits: digits })`.
- `zonedToUtcMs(wall: string, zone: string) -> number`: a zone-less `YYYY-MM-DDTHH:mm[:ss]` read as wall time in IANA `zone`. Approach: take `Date.UTC` of the parts as a guess, compute the zone's offset at the guess with `Intl.DateTimeFormat(..., { timeZone: zone }).formatToParts`, subtract, re-check once (DST edge).
- `formatTaipei(iso)` → `'YYYY-MM-DD HH:mm'`; `formatTaipeiTime(iso)` → `'HH:mm:ss'`. Both: zone-less input → `` `${iso} (時區不明)` ``; missing → `'—'`. Moved here from `useFetch.js`.
- `formatBarTime(time, { timeframe, zone })`: `'1d'` → `time` unchanged; intraday with offset/`Z` → Taipei `'MM-DD HH:mm'`; zone-less with `zone` → via `zonedToUtcMs`, Taipei `'MM-DD HH:mm'`; zone-less without zone → `` `${time} (時區不明)` ``.

- [ ] **Step 1: Write the failing tests.**
  - `missing values`: for each of `null, undefined, '', NaN, Infinity, {}, true`: `num` → `'—'`, `pct` → `'—'`, `signed` → `'—'`, `show({})` → `'—'`.
  - `decimal edge strings`: `signed('-0.00') === '-0.00'`, `signed('0') === '0'`, `signed('+1.5') === '+1.5'`, `signed('1.5') === '+1.5'`, `num(' 12 ') === '12'`, `num('NaN') === '—'`, `tone('-0.00') === ''`, `pct('2.5', { sign: true }) === '+2.5%'`, `pct('4.23', { sign: true, arrow: true }) === '▲ +4.23%'`, `pct('-1.64', { sign: true, arrow: true }) === '▼ -1.64%'`, `pct('0', { arrow: true }) === '0%'`.
  - `asPercent`: `asPercent(0.5) === '50%'`, `asPercent('0.125', { digits: 1 }) === '12.5%'`, `asPercent(null) === '—'`.
  - `taipei`: `formatTaipei('2026-12-14T18:23:31Z') === '2026-12-15 02:23'`, `formatTaipeiTime('2026-12-14T18:23:31Z') === '02:23:31'`, `formatTaipeiTime('2026-12-14T18:23:31') === '2026-12-14T18:23:31 (時區不明)'`.
  - `bar times`: `formatBarTime('2026-12-11', { timeframe: '1d' }) === '2026-12-11'`; `formatBarTime('2026-12-14T11:30:00', { timeframe: '5m', zone: 'America/New_York' }) === '12-15 00:30'`; `formatBarTime('2026-07-14T11:30:00', { timeframe: '5m', zone: 'America/New_York' }) === '07-14 23:30'`; `formatBarTime('2026-12-14T11:30:00', { timeframe: '5m' }) === '2026-12-14T11:30:00 (時區不明)'`.
- [ ] **Step 2:** Run tests: these fail.
- [ ] **Step 3:** Implement in `format.js`; update imports of the time formatters (`useFetch.js` keeps no formatter).
- [ ] **Step 4:** Tests pass; lint and build succeed.
- [ ] **Step 5:** Commit.

### Task 3: Fetch core, API health, `useFetch`

**Files:** Create `frontend/src/fetchCore.js`, `frontend/src/apiHealth.js`; Rewrite `frontend/src/useFetch.js`; Test `frontend/tests/fetchCore.test.js`, `frontend/tests/apiHealth.test.js`.

**Interfaces — Produces:**
- `createResource({ fetchImpl = fetch, now = Date.now, onState = () => {}, report = () => {} }) -> Resource`
  - `load(url: string, kind: 'initial'|'poll'|'manual'|'retry', { requestUrl = url } = {}) -> Promise<'done'|'skipped'|'aborted'>`; state is keyed by `url`, the request goes to `requestUrl` (how `?refresh=1` lands under `/overview`).
  - `state: ResourceState = { url, data, error, loading, refreshing, stale, manual, lastSuccessAt, inFlightSince }`; `dispose()`.
- `isSlow(state, nowMs, pollMs) -> boolean`: `inFlightSince != null && pollMs > 0 && nowMs - inFlightSince > 2 * pollMs`.
- `cache`: `get(url) -> { data, lastSuccessAt } | undefined`, `set(url, entry)`, `clear()`.
- `retryAll()`; `onRetryAll(fn, pollMs) -> unsubscribe`; `activePollMs() -> number|null` (smallest `pollMs` among registered hooks with polling enabled; null if none).
- `createHealth() -> { report(ok: boolean, atMs: number), subscribe(fn) -> unsubscribe, snapshot() -> { downSince: number|null, lastOkAt: number|null } }`; `isApiDown(snapshot, nowMs, thresholdMs = 30000) -> boolean`; singleton `health`.
- `useFetch(url: string|null, { pollMs = 0, enabled = true } = {}) -> { data, error, loading, refreshing, stale, slow, manual, lastUpdated: string|null, pollMs, reload(overrideUrl?: string) }`. `data` is only ever data for the current `url`. Hidden tab pauses polling, visible triggers one `'poll'` (as today). `slow` re-evaluated once per second while a request is in flight. Only URLs starting `/api/desk` call `health.report`. Each mounted hook registers with `onRetryAll(fn, enabled ? pollMs : 0)` and runs a `'retry'` load.

- [ ] **Step 1: Write the failing tests** (fake `fetchImpl` returning controllable promises; fake `now`):
  - `initial success`: data set, `loading false`, `stale false`, `lastSuccessAt === now()`.
  - `polls while in flight are skipped`: three `'poll'` loads during one pending request → `fetchImpl` called once; extra calls resolve `'skipped'`.
  - `manual supersedes poll`: `'manual'` during a pending poll aborts it (first resolves `'aborted'`), second request runs, `manual` true until it settles.
  - `url switch`: load B while A pending → A aborted, `state.url === B`, `data === null`, `loading true` (no cache for B).
  - `late response ignored`: A's response arriving after switching to B (fake fetch ignores the abort signal) leaves `state.data` unchanged.
  - `background failure keeps data`: success then HTTP 500 → `data` kept, `stale true`, `error === 'HTTP 500'`, `loading false`.
  - `error without data persists`: two failing loads → `error` set throughout, `loading false` during the second (no flicker).
  - `non-JSON error body`: `{ ok: false, status: 502, text: '<html>' }` → `error === 'HTTP 502'`, `report(false)` called once; `{ ok: true, json throws }` → `error === '回應不是 JSON'`.
  - `cache`: a second resource loading a cached url starts with `data` set, `loading false`, `refreshing true`.
  - `requestUrl`: `load('/api/desk/overview', 'manual', { requestUrl: '/api/desk/overview?refresh=1' })` stores data under `/api/desk/overview`.
  - `isSlow`: false at 2 × pollMs, true at 2 × pollMs + 1.
  - apiHealth `threshold`: fail at 0 and 10000 → `isApiDown` false at 29999, true at 30000; ok at 31000 → false.
- [ ] **Step 2:** Run: fail.
- [ ] **Step 3:** Implement `fetchCore.js` (request ids for late-response checks; `AbortController` per request), `apiHealth.js`, then `useFetch.js` on top. Existing call sites keep working unchanged.
- [ ] **Step 4:** Tests pass; lint, build succeed; 5174 shows the same screens as before with stub `ok`.
- [ ] **Step 5:** Commit.

### Task 4: Status components, error boundaries, crash fix

**Files:** Create `frontend/src/components/SyncStatus.jsx`, `ApiBanner.jsx`, `ErrorBoundary.jsx`, `StateBlock.jsx`; Modify `frontend/src/App.jsx`, `frontend/src/event_desk/DecisionsView.jsx:85-121`, the three `同步` labels (`PositionsView.jsx:107`, `DecisionsView.jsx:1191`, `ChartView.jsx:418`), `PositionsView.jsx:122-130` (badges), `frontend/src/index.css`.

**Interfaces:**
- Consumes: `useFetch` result (Task 3), `health`, `isApiDown`, `retryAll`, `formatTaipeiTime`.
- Produces:
  - `<SyncStatus res />`: fresh `同步 HH:mm:ss · 每 N 秒`; stale `⚠ HH:mm:ss 之後未更新 · 重試中`; slow `回應緩慢…`; no auto-refresh `同步 HH:mm:ss · 自動更新暫停`. `aria-live="polite"`.
  - `<ApiBanner />`: when `isApiDown`, `role="status"` banner `⚠ 交易台 API 30 秒無回應 — 畫面保留 HH:mm:ss 的資料，每 N 秒自動重試` plus button `立即重試` → `retryAll()`. HH:mm:ss = `lastOkAt`; N = `activePollMs() / 1000`; when that is null the clause reads `自動更新已暫停`.
  - `<ErrorBoundary label>`: fallback `這一區塊出錯了` + error message + button `重新載入此區塊` (remounts children).
  - `<StateBlock res isEmpty emptyText errorText>`: no data + loading → `載入中…`; no data + error → `errorText` + error + `重試` (`res.reload()`); `isEmpty` → `emptyText`; else children, wrapped in `.is-stale` when `res.stale`.

- [ ] **Step 1:** Move the `set_kline_watch` / `list_kline_watches` branches out of the `!s` guard at `DecisionsView.jsx:85-121` (they duplicate 500-534); the guard keeps only the `result_summary` fallback.
- [ ] **Step 2:** Build the four components; wrap each tab's content in `ErrorBoundary`; render `ApiBanner` under the header; replace the three `同步` labels with `SyncStatus`.
- [ ] **Step 3:** While `overview.stale`, the kill-switch and IBKR badges get class `is-stale` and the suffix `（HH:mm 的狀態）`.
- [ ] **Step 4: Verify on 5174** (screenshot each): `nullsnap` → decision detail renders, no blank app; `http500` → stale label within one poll; `malformed` → stale label; `down` for 35 s → banner, then `ok` → banner gone within one poll; `slow` → `回應緩慢…` and no second request in the stub log. Lint, build, tests.
- [ ] **Step 5:** Commit.

### Task 5: Positions tab edge states and cancel-watch

**Files:** Create `frontend/src/event_desk/watchActions.js`; Test `frontend/tests/watchActions.test.js`; Modify `frontend/src/App.jsx`, `frontend/src/event_desk/PositionsView.jsx`, `ChartView.jsx:364`, `DecisionsView.jsx:1124`.

**Interfaces:**
- Produces: `cancelWatch(watchId: string, fetchImpl = fetch) -> Promise<{ ok: true } | { ok: false, error: string }>` (POST `/api/desk/watches/<encoded id>/cancel`, body `{}`).
- Produces: App-level `universe = useFetch('/api/desk/universe', { pollMs: 60000, enabled: autoRefresh })`, passed as prop `universe` to all three views; their own universe fetches are removed.

- [ ] **Step 1: Failing tests:** `ok` → `{ ok: true }`; HTTP 500 → `{ ok: false, error: 'HTTP 500' }`; network rejection → `{ ok: false }` with the message; id `a/b` is encoded in the URL.
- [ ] **Step 2:** Run: fail. **Step 3:** Implement. **Step 4:** Pass.
- [ ] **Step 5:** UI: `取消追蹤` asks `window.confirm('取消追蹤 <symbol> <the row's condition text>？')`; button disabled and labelled `取消中…` while pending; failure shows `取消失敗：<error>` in the row; success → `watches.reload()`. `重新整理` disabled while `overview.manual`.
- [ ] **Step 6:** States via `StateBlock`: watches (`目前沒有追蹤器` / `無法載入追蹤器`), positions, orders, universe card (count = `u.etfs.length`, replacing the hard-coded 22), P&L, regime. Missing `positions`, `recent_orders`, `etfs` → `資料缺少此欄位`. FX rate via `num()` (no `toFixed(4)`, `PositionsView.jsx:149`). P&L SVG gets `role="img"` and `aria-label="每日損益，最近 N 天"`.
- [ ] **Step 7: Verify on 5174:** `empty`, `missing`, `http500` (cancel shows `取消失敗：HTTP 500`), `ok` (cancel shows `取消中…` ~0.8 s then the list reloads). Stub log shows `/universe` requested once per 60 s total, not per view. Lint, build, tests.
- [ ] **Step 8:** Commit.

### Task 6: Decisions tab

**Files:** Create `frontend/src/labels.js`; Test `frontend/tests/labels.test.js`; Modify `frontend/src/event_desk/DecisionsView.jsx`.

**Interfaces — Produces:**
- `FINAL_ORDER_STATUSES: Set<string>` = `FILLED, CANCELLED, INACTIVE, REJECTED, EXPIRED, RECONCILE_NOT_FOUND, BLOCKED`.
- `detailPollMs(detail) -> number`: 4000 if `detail.status === 'RUNNING'` or any order is neither final nor `PENDING_RECONCILE`; 30000 if the only open orders are `PENDING_RECONCILE`; else 0. Statuses compared upper-cased.
- `countArrivals(items, seenTopId) -> number`: index of `seenTopId` in `items` (newest first); 0 if absent or null.

- [ ] **Step 1: Failing tests:** `detailPollMs` for RUNNING → 4000; one SUBMITTED order → 4000; one `PENDING_RECONCILE` only → 30000; one `blocked` (lower case) only → 0; null detail → 0. `countArrivals` for top, third, absent.
- [ ] **Step 2–4:** Fail, implement, pass.
- [ ] **Step 5:** `DetailPanel` polls at `detailPollMs(d)` (replacing `livePoll`); at 30000 it shows `待核對 — 每 30 秒檢查`. 404 → `StateBlock` with `找不到這筆決策`. The list uses `StateBlock` with `目前沒有符合條件的決策` / `無法載入決策`.
- [ ] **Step 6:** No auto-follow: with no selection, select `items[0]` once via `onSelectResearchId`; remember `seenTopId`; when `countArrivals > 0` show button `N 筆新決策`, which selects `items[0]` and resets `seenTopId`.
- [ ] **Step 7:** Display fixes: conviction via `asPercent` (`:819`); signs via `signed` (`:191, 405, 416, 468, 473`); quantities via `num` (`:663, 1060, 1084`); fills table (`:1068`) inside the same scroll wrapper as other tables.
- [ ] **Step 8: Verify on 5174:** select an older decision, edit a fixture to add a newer item, wait one poll → detail stays, pill shows `1 筆新決策`. Lint, build, tests.
- [ ] **Step 9:** Commit.

### Task 7: Chart tab

**Files:** Create `frontend/src/chartLogic.js`; Test `frontend/tests/chartLogic.test.js`; Modify `frontend/src/event_desk/ChartView.jsx`.

**Interfaces — Produces:**
- `nyTradingDate(isoUtc: string) -> string|null` (`YYYY-MM-DD` in America/New_York).
- `placeMarkers(bars, markers, timeframe, zone) -> { placed: Array<{ marker, index }>, outside: number }`. Daily: match `marker.bar_date ?? nyTradingDate(marker.time_utc)` to `bar.time` exactly, else outside. Intraday: bar instants via `zonedToUtcMs(bar.time, zone)` (or `Date.parse` when the bar time has an offset); index = last bar starting at or before the marker; before the first bar → outside. Replaces `matchBarIndex` (`ChartView.jsx:111-132`).
- `focusIndex(bars, atUtc, timeframe, zone) -> number` (same matching; −1 when outside).

- [ ] **Step 1: Failing tests:** marker before the window → `outside === 1`, not pinned to the last bar; daily marker `2026-12-12T00:30:00Z` → matches bar `2026-12-11`; intraday marker `2026-12-14T16:52:00Z` with 5m bars `2026-12-14T11:45:00`, `11:50:00`, `11:55:00` in `America/New_York` → index of `11:50:00`; `focusIndex` outside → −1.
- [ ] **Step 2–4:** Fail, implement, pass.
- [ ] **Step 5:** ChartView: use `placeMarkers`; show `N 個標記在範圍外` when `outside > 0`. Hover via `onPointerEnter` / `onPointerMove` / `onPointerLeave`; leave clears the crosshair. Tooltip and marker table times via `formatBarTime` / `formatTaipei`; daily axis label `美東交易日`. SVG `role="img"`, `aria-label="<symbol> <timeframe> K 線，<N> 根"`. All legend kinds hidden → `已隱藏全部標記`; `available` with no bars → `這個區間沒有 K 線資料`. Clicking a marker-table row highlights its marker.
- [ ] **Step 6:** `target.focusTimeUtc` → `focusIndex`: inside → crosshair on that bar and its marker row selected; outside → `指定時間 HH:mm 不在目前範圍內`. No extra request.
- [ ] **Step 7: Verify on 5174:** symbol with fixture → chart; symbol without fixture → error state titled with the new symbol (never old bars); open a chart from a decision → focus behaviour. Lint, build, tests.
- [ ] **Step 8:** Commit. **Merge point 1** (spec step 1): report to the user with screenshots; merge only on their word. Before Task 8, merge `main` into the branch if `main` changed under `frontend/`.

### Task 8: Themes

**Files:** Rewrite tokens in `frontend/src/index.css`; Modify `frontend/index.html`, `frontend/src/App.jsx`, `frontend/src/event_desk/ChartView.jsx:5-13, 136-141, 224`, every `cl-waiting` use; Create `frontend/src/theme.js`; Test `frontend/tests/tokens.test.js`, `frontend/tests/theme.test.js`.

**Interfaces — Produces:**
- Tokens exactly as spec §5.1 (main table and chart-overlay table), defined only in `:root` (Lavender) and `:root[data-theme="dark"]` (Plum Black). Fonts: `--sans: "Segoe UI", "Microsoft JhengHei", system-ui, sans-serif`; `--mono: "Cascadia Mono", Consolas, ui-monospace, monospace`.
- `resolveTheme(stored: unknown, prefersDark: boolean) -> 'light'|'dark'`; `THEMES = ['system', 'light', 'dark']`.
- Chip classes `.chip.caution` (prefix `⚠ `) and `.chip.waiting` (prefix `◷ `) replacing `cl-waiting`.

- [ ] **Step 1: Failing tests.**
  - `tokens.test.js` reads `src/index.css`: both blocks define every spec token with the spec hex; the file contains no `prefers-color-scheme`, no `@font-face`, no `fonts.googleapis`. WCAG contrast (in-test helper) per theme: ≥ 4.5 for `text/surface`, `text-dim/surface`, `text-faint/surface`, `text-faint/bg`, `accent/surface`, `accent/accent-soft`, `up/up-soft`, `down/down-soft`, `warn/warn-soft`, `primary-text/primary`, `up/surface`, `down/surface`, `down/row-sel`; ≥ 3 for `focus/surface`, `ma-slow/surface`, `mk-news/surface`.
  - `theme.test.js` `resolveTheme falls back`: `('light', true) → 'light'`, `('dark', false) → 'dark'`, `('system', true) → 'dark'`, `('purple', true) → 'dark'`, `(null, false) → 'light'`.
- [ ] **Step 2:** Run: fail.
- [ ] **Step 3:** Rewrite the token blocks; add `--ok`, `--bad`, `--focus`, `--primary`, `--primary-text`, `--accent-soft`, `--accent-line`, `--*-soft`, `--mk-setup`, `--line-vwap`, `--lvl-stop`, `--lvl-trail`, `--lvl-target`. Status uses of `--up`/`--down` (connection, kill switch, order status badges; audit css 192-193, 229-232, 274-276, 307-309) switch to `--ok`/`--bad`. `:focus-visible { outline: 2px solid var(--focus); outline-offset: 2px }`. Active tab: `--accent-soft` fill + inset 2px `--focus` bar. `.active-btn` styled globally. Primary button: `--primary` / `--primary-text`. Radius 2px controls and chips, 4px cards. `color-scheme: light` / `dark` per block. Numbers (`.num`, numeric `td`, KPI values) use `font-variant-numeric: tabular-nums`.
- [ ] **Step 4:** Inline boot script in `index.html` `<head>` (mirrors `resolveTheme`; comment says keep in sync) sets `<html data-theme>` before paint and follows system changes while the stored value is `system`. App's theme effect writes storage and the resolved `data-theme`.
- [ ] **Step 5:** Chart overlay colours per the spec overlay table (`MTF_SETUP` → `--mk-setup`, `FILL_FULL` → `--ok`, VWAP → `--line-vwap` dotted `1,3`, level lines → `--lvl-*`). Candles: up hollow (stroke `--up`, fill `--surface`), down solid `--down`. Return-% cells in positions, orders and the decision list use `pct(v, { sign: true, arrow: true })`.
- [ ] **Step 6:** Replace `cl-waiting`. `waiting`: order statuses PENDING_SEND, PRE_SUBMITTED, SUBMITTED; watches (`PositionsView.jsx:273`, `DecisionsView.jsx:111`, `ChartView.jsx:442`); time stop due and last planned day (`ChartView.jsx:466, 472`). `caution`: OVEREXTENDED, COUNTER_TREND, squeeze, RSI divergence (`ChartView.jsx:23-24, 93-94`), MIXED bias, MISSED_OPPORTUNITY, COT ELEVATED_LONG, HIGH-impact calendar, no configured LLM fallbacks (`PositionsView.jsx:486, 537, 572`; `DecisionsView.jsx:36, 44`). Any other use: `waiting` if it is about time or pending, else `caution`.
- [ ] **Step 7: Verify:** tests pass; screenshots of all three tabs at 1440 in both themes beside canvas boards 1 and 3b; reload with each stored theme shows no wrong-theme flash. Lint, build.
- [ ] **Step 8:** Commit. **Merge point 2.**

### Task 9: Shared modules and component split (behaviour-preserving)

**Files:** Extend `frontend/src/labels.js`; Create `frontend/src/components/Chip.jsx`, `KpiTile.jsx`; Create `frontend/src/event_desk/positions/{AccountCard,PositionsTable,WatchesTable,OrdersTable,PnlCard,RegimeCard,UniverseCard}.jsx`, `decisions/{DecisionList,DecisionDetail,ToolSnapshotSummary}.jsx`, `chart/{KlineChart,MtfPanel,MarkerTable}.jsx`; the three view files become composers; Test `frontend/tests/labels.test.js` (extend).

**Interfaces — Produces:**
- In `labels.js`: `ORDER_STATUS_LABELS` (one copy of `PositionsView.jsx:7-18` = `DecisionsView.jsx:561-572`), `CROWDING_LABELS` (builder picks one of the drifted wordings at `PositionsView.jsx:570` / `DecisionsView.jsx:455`), `BIAS_LABELS` (merges `BIAS_TONE` and `BIAS_CLASS`), `TRIGGER_LABELS`, `OUTCOME_LABELS` (they drive the `<option>` lists at `DecisionsView.jsx:1156-1176`), `MARKER_META`, `watchTargetText(w) -> string`.
- `TOOL_RENDERERS: Record<string, (snapshot, tc) => JSX.Element>` in `ToolSnapshotSummary.jsx`, replacing the 20-branch chain.
- `<Chip tone="up"|"down"|"ok"|"bad"|"caution"|"waiting"|"neutral">`, `<KpiTile label value sub tone>`.

- [ ] **Step 1: Failing tests:** `watchTargetText({ symbol: 'TNA', timeframe: '5m', condition: 'ABOVE', target_price: '47.5' }) === 'TNA [5m] ABOVE 47.5'`; with `target_pct: '2'` and no price → `'TNA [5m] ABOVE 2%'`; every key of `FINAL_ORDER_STATUSES` and `PENDING_RECONCILE` has an `ORDER_STATUS_LABELS` entry.
- [ ] **Step 2–4:** Fail, implement, pass.
- [ ] **Step 5:** Split the views; use `show`, labels and the components; move inline styles to classes (`DecisionsView.jsx:1224, 1228` first); delete dead selectors `.markdown`, `th.sortable`, `.scroll.wide`, `.row-muted`, `.desk-subnav`, `.desk-timeline`, `.notice-line` (grep each has no use first).
- [ ] **Step 6: Verify:** screenshots of each tab at 1440, both themes, match Task 8's by eye; no file in `src/event_desk` over 400 lines. Lint, build, tests.
- [ ] **Step 7:** Commit.

### Task 10: Hash routes and accessibility

**Files:** Create `frontend/src/route.js`, `frontend/src/useHashRoute.js`, `frontend/src/components/InfoTip.jsx`; Test `frontend/tests/route.test.js`; Modify `App.jsx` and the views.

**Interfaces — Produces:**
- `Route = { view: 'positions'|'decisions'|'chart', researchId: string|null, symbol: string|null, tf: string|null, range: string|null, at: string|null, filters: { date: string, symbol: string, trigger_type: string, outcome: string }, hidden: string[] }`.
- `parseHash(hash: string) -> Route`; `formatHash(route: Route) -> string`. Forms: `#/positions`, `#/decisions/<encodeURIComponent(id)>?date=&symbol=&trigger_type=&outcome=`, `#/chart/<symbol>?tf=&range=&at=&hide=<kind,kind>`. Empty params omitted.
- `useHashRoute() -> [Route, navigate(patch: Partial<Route>, { replace = false } = {})]`: push for view / researchId / symbol changes, replace for filters / tf / range / hidden.
- `<InfoTip text>`: `ⓘ` button toggling visible text, `aria-describedby`.

- [ ] **Step 1: Failing tests:** default for `''`; `'#/decisions/abc?symbol=TNA&outcome=BUY'` parses; `'#/chart/FAZ?tf=5m&range=90&at=2026-12-14T18%3A23%3A31Z&hide=NEWS_ARRIVAL,KLINE_ALERT'` parses; `bad hashes`: `'#/%E0%A4%A/x'` and `'#/nope'` → default route; `id encoding`: id `'r/1?x'` round-trips through `formatHash` → `parseHash`; canonical hashes round-trip unchanged.
- [ ] **Step 2–4:** Fail, implement, pass.
- [ ] **Step 5:** App: route replaces `subView`, `selectedResearchId`, `chartTarget`; `openDecision` / `locateChart` navigate; `focusTimeUtc` becomes `at`. Views take filters, timeframe, range and hidden kinds from the route and write them with `replace`.
- [ ] **Step 6:** Accessibility: nav buttons get `aria-current="page"` when active; auto-refresh and timeframe buttons get `aria-pressed`; the theme button's `aria-label` names the current theme. Title-only information becomes `InfoTip` (`PositionsView.jsx:195, 690-691`; `ChartView.jsx:442, 472, 476, 548`; `DecisionsView.jsx:1230`).
- [ ] **Step 7: Verify on 5174:** Back/Forward move between tabs and decisions; reload keeps view, filters and timeframe; a pasted `#/decisions/<id>` opens it; Tab key reaches every control with a visible ring. Lint, build, tests.
- [ ] **Step 8:** Commit. **Merge point 3.**

### Task 11: Responsive layouts

**Files:** Modify `frontend/src/index.css` (replace the 760 px block); Create `frontend/src/useElementWidth.js`, `frontend/src/components/TableScroll.jsx`; Modify `KlineChart.jsx`, `PnlCard.jsx`, `PositionsTable.jsx`, `App.jsx`.

**Interfaces — Produces:**
- `useElementWidth(ref) -> number` (ResizeObserver; 0 before first measure).
- `<TableScroll>`: horizontal scroll container; first column sticky (`position: sticky; left: 0; background: var(--surface)`); right-edge fade only while more content is off to the right.

- [ ] **Step 1:** Breakpoints `@media (max-width: 1024px)` and `(max-width: 768px)`. Header wraps below 1024; below 768 the tabs become a scrollable row under the title and the header controls become icon buttons keeping their text for screen readers. Touch targets ≥ 40 px below 768.
- [ ] **Step 2:** KPI grid 4 → 2 columns below 1024 (compact tiles below 768). Every table inside `TableScroll`. Positions table column order: ETF, 報酬率, 未實現, 現價, 數量, 成本. Note, summary and evidence cells and chips wrap (chips `max-width: 32ch`).
- [ ] **Step 3:** Charts draw at measured width: K-line height 360 (300 below 768), 11 px text at real size, 5–6 x-axis time labels via `formatBarTime`, candle body `max(1, min(14, step * 0.7))`; P&L chart height 120 at measured width (no letterboxing), bar width `max(1, step * 0.7)`.
- [ ] **Step 4: Verify on 5174:** screenshots at 1440, 1024, 768, 375 × both themes × three tabs; at 375 `document.documentElement.scrollWidth <= 375` on each tab (javascript_tool). Lint, build, tests.
- [ ] **Step 5:** Commit. **Merge point 4.**

### Task 12: Final verification

- [ ] **Step 1:** Tests, lint, build; `ruff check frontend/devtools`.
- [ ] **Step 2: Release-guard scan on a scratch copy:** copy main tree `event_desk/` to `<scratchpad>/guard/event_desk`, then from the main tree run `DESK_REPO_ROOT=<absolute worktree path> .venv/Scripts/python.exe -m pytest <scratchpad>/guard/event_desk/tests/test_release_guard.py -k static_scan -q -p no:cacheprovider`. Expected: `1 passed`.
- [ ] **Step 3:** Fault walkthrough on 5174, one screenshot each: `ok`, `down` (≥ 35 s), `http500`, `malformed`, `slow`, `empty`, `nullsnap`, `missing`, symbol switch.
- [ ] **Step 4:** Whole-branch review with superpowers:requesting-code-review, focused on Global Constraints and Review Focus.
- [ ] **Step 5:** Report to the user: what changed, evidence (commands and outputs), what was not checked, and the follow-ups in spec §9.
