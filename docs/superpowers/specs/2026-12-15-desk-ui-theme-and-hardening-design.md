# Desk dashboard: new theme and frontend hardening — design

Status: approved by the user 2026-12-15 with the default answers in section 7. Plan: `docs/superpowers/plans/2026-12-15-desk-ui-theme-and-hardening.md`.
Scope: `frontend/` (the event_desk dashboard, React 19 + Vite 8). No backend change.
Mockups: canvas https://claude.ai/artifact/N6oHBmGpyVFQUVJ3sn6dcp, boards
"配色 1 Lavender" (light) and "配色 3b Plum Black" (dark).
Audit this builds on: frontend audit of 2026-12-15 (line numbers below refer to the
user's current uncommitted working tree, not to HEAD).

## 1. Why

The user's words: the current dark scheme "feels too generic/AI-made"; find a better
palette, using light purple only if it fits. And: "move beyond just a visual UI" by
improving "the underlying frontend structure, interactivity, edge-case handling, and
responsiveness."

The dashboard watches a live paper-trading desk. Its job is to be believed: if a number
on screen is stale, wrong, or from another symbol, the screen must say so. Today it
often does not (see 5.2).

## 2. Goals, non-goals, anti-goals

Goals
- Replace both themes with the picked pair: Lavender (light) and Plum Black (dark,
  "completely dark": black page, near-black cards, purple only as accent).
- Every data view shows loading, empty, error and stale states that cannot be confused
  with each other or with live data.
- No crash path blanks the whole app.
- Usable at 1440, 1024, 768 and 375 px wide, both themes.
- Keyboard and screen-reader basics: focus ring, pressed/current states, labelled charts.
- Smaller, shared building blocks instead of three 600-1300-line views.

Non-goals
- The trade-detail tab. Its layout (A: list + side drawer, or C: full trade page) is
  still the user's open choice and gets its own design. Shared pieces built here (table,
  chips, KPI tile, sync status) must not assume either layout.
- Any change to `event_desk/` (API, worker, guard). Items that need one are listed in 9.
- New features or new data on existing screens.

Anti-goals (a failure even if everything "works")
- Any change in what the desk does: no new POST, no new request with side effects, no
  change to how often side-effecting GETs (`/overview`, `/regime`, `/chart`, `/mtf`,
  `/intel`, `/watches`) are called, beyond what section 5.2 specifies.
- Any new calculation on market values in the frontend (repo CLAUDE.md §4/§5).
- Losing or overwriting the user's uncommitted frontend work.
- The user's running dashboard (Vite on 127.0.0.1:5173) changing under them mid-work.

## 3. Constraints

- **Live dashboard, hot reload.** Vite on 5173 serves `frontend/src` with HMR; any edit
  there lands on the user's screen at once. All work happens in a separate git worktree
  on its own branch, previewed on another port (5174, `strictPort`). 5173 changes only
  when the user merges.
- **Baseline is uncommitted.** The working tree has the user's own rewrite of
  `useFetch.js` and `index.css`, removal of the S3/patterns tabs, and edits to
  `App.jsx`, `index.html`, `vite.config.js`. A worktree cut from HEAD would not contain
  any of it. So step 0 is a checkpoint commit of exactly those frontend files, and only
  with the user's go-ahead (their rule: commit only when asked).
- **Release-guard static scan.** `event_desk/tests/test_release_guard.py::
  test_static_scan_no_excluded_literals` scans `frontend/src/**/*.js` and `*.jsx` for
  the excluded tickers (case-insensitive, word-bounded). Consequences: stay on `.js/.jsx`
  (moving to TypeScript would hide files from the scan); never write those tickers in
  code, comments, fixtures or test data under `frontend/src`. Desk tests run only on a
  scratch copy with `DESK_REPO_ROOT` set, never against the live data.
- **No business logic, no maths on market values in the frontend** (CLAUDE.md §4).
  Drawing a chart (mapping a price to a pixel) is rendering and stays. Deriving new
  market quantities does not get added; existing cases are handled in 5.6 and 9.
- **No new dependencies without the user's yes** (runtime or dev). No file downloads
  (fonts included) without the user's yes.
- **Verification never POSTs.** The cancel-watch button and `?refresh=1` are never
  pressed against the live API. Fault and edge-case checks run against a local stub
  (5.7), not by breaking the live desk.
- Windows; oxlint is the only lint; there are no frontend tests today.
- Times: UTC from the API, shown in Asia/Taipei (existing rule).

## 4. Approaches (data layer)

All three deliver the behaviour in 5.2; they differ in how.

- **A. Harden the existing `useFetch` by hand (baseline).** No dependency. Adds
  in-flight tracking, slow-request detection, stale/error state, a URL-keyed cache so a tab shows its
  last data instantly when revisited, and a shared "API health" signal. About 200 lines
  of our own code to own and get right.
- **B. TanStack Query.** One runtime dependency. Polling that skips while
  a request is in flight, retries with backoff, per-query stale flags and a cache that
  survives tab switches come built in; `useFetch` becomes a thin wrapper. Less custom
  code, a library to keep updated.
- **C. Full rewrite (TypeScript, router, state library).** Rejected: hides files from
  the release-guard scan, and is too much churn on a dashboard watching a live desk.

Pick: **A** (user, 2026-12-15). The design below is written so that A and B would
produce the same screens; B stays possible later.

## 5. Decisions

### 5.1 Themes

Two themes, same structure. The existing toggle (system / light / dark, stored in
`localStorage['desk-theme']`) stays.

Rules
- Purple marks *where you are*: active tab, selected row, focus ring, links, the soft
  "selected filter" button. Nothing else is purple.
- Light primary buttons are ink (`--primary` = text colour). In dark, the primary button
  is the light purple. (Rendered both ways; a violet button on light read as a template.)
- Direction colours (`--up`, `--down`) are only for market direction. Status colours
  (`--ok`, `--bad`, `--warn`) are separate tokens for connection, kill switch, order
  status. Same hex today; separate so a future red-up convention cannot turn
  "connected" red.
- Gain/loss is never colour alone: ▲/▼ and +/− always; candles hollow = up, solid = down.
- Amber (`--warn`) means "needs attention" or "waiting", never a trade side, and always
  carries a glyph: ⚠ for cautions (overextended, counter-trend, divergence), ◷ for
  time/waiting (pending order, active watch, time stop due, last planned day). BUY/SELL
  chips are neutral with text.
- Indicators that mark state (active-tab bar, selected-row bar) use `--focus`, which
  is ≥ 3:1 against the surface in both themes. (Light `--accent-line` #b4a6f0 is only
  2.2:1 and is used for borders of the soft button, never as the only state cue.)
- Numbers use `font-variant-numeric: tabular-nums`.
- Radius: 2px buttons and chips, 4px cards. 1px hairlines; no shadows, gradients, glows.

Full token map (old name → new value). Contrast is WCAG, computed; "worst text pair" is
the lowest of every text token on every background token it can sit on.

| Token | Lavender (light) | Plum Black (dark) | Notes |
|---|---|---|---|
| `--bg` | #f6f5fa | #000000 | page |
| `--surface` | #ffffff | #0b0a0f | cards, header. Dark cards separate from the page by border only (1.06:1 fill) |
| `--surface-2` | #f0eef7 | #111017 | code, inset blocks |
| `--row-hover` | #f4f2fa | #15131c | |
| `--row-sel` | #f1eefc | #1b1729 | selected row tint |
| `--border` | #e5e2ee | #1d1b25 | |
| `--border-strong` | #d2cde0 | #2c2937 | |
| `--grid` | #ece9f4 | #17151e | chart grid |
| `--text` | #1e1b2c | #ece9f5 | 16.8 / 16.5 on surface |
| `--text-strong` | #0f0d18 | #ffffff | |
| `--text-dim` | #5b566e | #a6a0ba | 7.0 / 7.9 |
| `--text-faint` | #6c6681 | #8a849e | 5.4 / 4.9 (was failing: 3.2 / 3.6) |
| `--head` | #5b566e | #a6a0ba | |
| `--accent` (links, active text) | #5643b8 | #cbbffa | 7.3 / 11.6 |
| `--accent-soft` (new) | #f1eefc | #1b1729 | active tab / soft button fill |
| `--accent-line` (new) | #b4a6f0 | #8f7ae6 | soft button border only |
| `--focus` (new) | #6a55cc | #8f7ae6 | focus ring + state bars, 5.5 / 5.7 |
| `--primary` (new) | #1e1b2c | #b9a8f5 | primary button fill |
| `--primary-text` (was `--accent-text`) | #ffffff | #0b0a0f | 16.8 / 9.4 |
| `--up` / `--up-soft` | #0f7a52 / #e2f2ea | #6bdba6 / #0e2119 | chip text 4.6 / 9.8 |
| `--down` / `--down-soft` | #c23a2b / #fbe8e5 | #e8735c / #2a1511 | chip text 4.5 / 5.8 |
| `--warn` / `--warn-soft` | #8f5600 / #fcefd9 | #e5ab52 / #221a0d | chip text 5.3 / 8.4; always with a glyph (⚠ or ◷) |
| `--ok`, `--bad` (new) | = up, = down | = up, = down | status only |
| `--ma-fast` | #5b566e | #a6a0ba | solid line |
| `--ma-slow` | #948eaa | #69637d | dashed line, 3.1 / 3.5 |
| `--mk-news` | #7a748f | #857f99 | marker ● |
| `--mk-ai` | #1e1b2c | #f3f1fa | marker ■ |
| `--mk-order` | #4a4560 | #bdb7cf | marker ▲ |

Checks done: worst text pair ≥ 4.5:1 in both themes (light: down on down-soft 4.52;
dark: faint on surface 4.89). Up/down pair CVD separation ΔE 8.7 (light, on white) and
12.6 (dark); the validator's "lightness band" check is for categorical palettes and does
not apply to a two-pole direction pair. MA and marker colours are neutral greys told
apart by glyph (● ■ ▲) and dash pattern, not hue, so categorical hue checks do not apply;
each is ≥ 3:1 against the surface.

Chart overlays (*builder-check answer, my call*). Every marker kind keeps its distinct
glyph (`ChartView.jsx:5-13`); colour is secondary:

| Overlay | Colour token | Cue besides colour |
|---|---|---|
| NEWS_ARRIVAL ● | `--mk-news` | glyph |
| KLINE_ALERT ◆ | `--warn` | glyph |
| MTF_SETUP ◈ | `--mk-setup` (new) = `--text-dim` | glyph (no longer purple) |
| AI_DECISION ■ | `--mk-ai` | glyph |
| ORDER_SUBMITTED ▲ | `--mk-order` | glyph |
| FILL_PARTIAL ◐ | `--warn` | glyph |
| FILL_FULL ★ | `--ok` (status, not direction) | glyph |
| VWAP line | `--line-vwap` (new) = `--mk-news` | dotted `1,3` (was purple) |
| Cost line | `--text` | solid + label |
| Stop / trailing stop / take-profit lines | `--lvl-stop` = `--down`, `--lvl-trail` = `--warn`, `--lvl-target` = `--up` (new names) | dash pattern + text label |

The level lines are the one place direction colours mark something other than a price
move: a stop sits on the loss side, a target on the gain side. Each is labelled, so
colour is never the only cue.

Mechanics
- One block per theme in CSS: `:root` (light) and `:root[data-theme="dark"]`. The
  `prefers-color-scheme` copy goes away.
- A small inline script in `index.html` runs before first paint: reads
  `desk-theme`, resolves "system" with `matchMedia`, sets `<html data-theme>`, and
  listens for system changes. React's theme effect then only writes the stored choice.
  This removes the wrong-theme flash and the duplicated dark block.
- `color-scheme` set per theme (native scrollbars and form controls follow).
- `:focus-visible` gets a 2px `--focus` outline, 2px offset, on every interactive element.

Fonts: **system stack** (user, 2026-12-15):
(Segoe UI, Microsoft JhengHei for CJK; Cascadia Mono / Consolas for numbers). The boards
were drawn with IBM Plex Sans/Mono; self-hosting Plex needs the font files downloaded
(OFL licence) — that is a download, so it waits for a yes. CJK stays on Microsoft
JhengHei either way (Noto Sans TC is several MB).

### 5.2 Data fetching behaviour (same under A or B)

- A poll tick never aborts a request in flight; it is skipped while one is running.
  A manual 重新整理 or a URL change may abort a background request, never the reverse.
- No client-side timeout that aborts a request (*builder-check answer, my call*): an
  abort does not stop the server's work, so a timeout plus retry could pile up
  side-effecting calls. Instead, a request still running after 2× the poll interval
  marks the view stale with "回應緩慢", and no new request starts until it finishes.
  立即重試 may abort and restart it. A manual 重新整理 (`refresh=1`) shows a pending state
  until it completes.
- After a failure while polling, the next attempt is the next poll tick (A) or library
  backoff (B); never faster than the poll interval.
- A background failure keeps the last good data and marks it **stale** (with the error
  and the time of the last success). It never silently looks live.
- A `SyncStatus` element replaces the hard-coded "同步 (10s)/(8s)" labels: "同步 14:14:48"
  when fresh; "⚠ 14:14:48 之後未更新 · 重試中" when stale. Interval shown comes from
  the hook's actual `pollMs`.
- An app-level banner appears when every desk request has failed for ≥ 30 s:
  "⚠ 交易台 API 30 秒無回應 — 畫面保留 hh:mm:ss 的資料，每 N 秒自動重試" with 立即重試
  (as on the boards). It uses `role="status"`.
- While stale, the kill-switch and IBKR-connection badges render in a stale style with
  their as-of time, so a stale "已連線" cannot be read as current.
- Data loaded for a different URL (symbol, filter) is never shown under the new label:
  the view shows its loading state until the new URL's data arrives.
- An error state persists until a success (no flicker every poll).
- Polling still pauses while the browser tab is hidden and refetches on return
  (existing).
- `/universe` is fetched once at app level and shared, not by each view at its own
  interval.
- Returning to a tab shows the last data for its URL immediately, then refreshes
  (URL-keyed cache). No extra requests compared with today.

### 5.3 Edge cases

- Fix the crash: `DecisionsView.jsx:85-121` reads `s.symbol` / `s.items` inside the
  "snapshot missing" branch; move those branches to where the snapshot exists (they
  duplicate 500-534).
- An error boundary around each tab's content: a failure shows "這一區塊出錯了" with the
  message and a 重新載入此區塊 button; header and other tabs keep working.
- Every list distinguishes: loading, empty ("目前沒有…"), error ("無法載入…" + retry),
  stale. A failed watches fetch must not show "沒有追蹤器". Universe card gets states and
  shows the API's count instead of a hard-coded 22. Chart with no bars says so.
- Marker table with every legend item unticked says "已隱藏全部標記", not "no markers".
- Markers older than the visible window are dropped, with "N 個標記在範圍外" shown;
  they are not pinned to the last bar.
- Shared formatters return "—" for null, undefined, NaN, non-finite and objects, and
  never print "undefined%", "NaN" or a bare "%". Quantities go through the number
  formatter. Sign prefixes come from the formatter (formatting, not maths).
- Timestamps without a time zone are shown with a "時區不明" marker in both formatters
  (today only one checks).
- Chart times (*builder-check answer, my call*): daily bars are exchange trading dates
  and are shown as-is, labelled "美東交易日", never converted. Intraday bar times that
  carry no zone are read in the chart response's own `timezone` field, then shown in
  Taipei time; "時區不明" appears only when neither the value nor the response gives a
  zone. Daily markers match bars on the New York trading date (`bar_date` when present,
  else `time_utc` converted to America/New_York), not the UTC date. The chart tooltip
  shows the same times as the marker table.
- Cancel-watch: confirm step naming the watch; button disabled while pending (no
  double POST); checks `r.ok`; shows the error if it fails; refetches watches on success.
- Decision list stops auto-following the newest item: the shown decision stays put;
  new arrivals show a "N 筆新決策" pill that jumps to them.
- `BLOCKED` stops polling like the other final statuses (today it polls every 4 s
  forever). `PENDING_RECONCILE` ("待核對 (斷線不明)") is not final: it keeps polling,
  slowed to every 30 s, and the pane says "待核對 — 每 30 秒檢查" (*builder-check answer,
  my call*). This keeps an existing frontend status list rather than moving it to the
  API (see 9).
- Long text (AI notes, summaries, evidence chips) wraps; chips may wrap with a max width.
- The fills table gets the same scroll wrapper as other tables.

### 5.4 Interactivity and accessibility

- Hash routes, no library: `#/positions`, `#/decisions/<research_id>`,
  `#/chart/<symbol>?tf=…&range=…&at=<utc>`, with list filters in the query.
  Back/forward work; links can be bookmarked. `openDecision` and `locateChart` write
  the hash.
- `focusTimeUtc` (passed today but unused) becomes `at` (*builder-check answer, my
  call*): if the time falls inside the loaded bars, that bar gets the crosshair and its
  marker row is selected; if not, the chart says "指定時間 hh:mm 不在目前範圍內". No
  panning, no wider `limit`, no extra request.
- Filters, timeframe, range and legend toggles live in the hash, so they survive tab
  switches. Fetched data survives via the cache in 5.2.
- Nav: `aria-current="page"` on the active tab. Toggles (auto-refresh, theme, timeframe,
  legend) use `aria-pressed`. Fix `active-btn` styling outside `.controls`.
- `SyncStatus` and error messages are `aria-live="polite"`.
- SVG charts get `role="img"` and an `aria-label` that says what they show.
- Chart hover uses pointer events (enter/move/leave), so the crosshair clears on leave
  and works on touch. Chart markers are not keyboard targets; the marker table is the
  keyboard path, and clicking a row highlights its marker.
- Information that only lives in `title` tooltips (現價 source, notes) becomes visible
  text or an ⓘ toggle with `aria-describedby`.

### 5.5 Responsiveness

Target widths 1440, 1024, 768, 375. Breakpoints at 1024 and 768 (replacing the single
760).

- Header wraps below 1024; below 768 the tabs become a scrollable row under the title,
  controls shrink to icon buttons with labels for screen readers. Touch targets ≥ 40 px.
- KPI tiles: 4 across → 2 across below 1024 → 2 compact across at 375.
- Tables keep horizontal scroll inside their card, with a sticky first column and an
  edge fade showing there is more. Columns are ordered so symbol and P&L come first.
  **No phone card layouts** (user, 2026-12-15).
- Charts measure their container (`ResizeObserver`) and draw at real pixel size, so
  labels stay readable at 375. Add x-axis time labels. Candle and P&L-bar widths come
  from the spacing (no fixed minimum wider than the spacing).
- The P&L chart fills its box without letterboxing.

### 5.6 Structure

- Split by section: PositionsView → AccountCard, PositionsTable, WatchesTable,
  OrdersTable, PnlCard, RegimeCard, UniverseCard. DecisionsView → DecisionList,
  DecisionDetail, ToolSnapshotSummary (a map from tool name to renderer instead of a
  20-branch `if` chain). ChartView → KlineChart, MtfPanel, MarkerTable.
- Shared modules: `labels.js` (one copy of each status and crowding label map; where
  two wordings exist today the builder picks one and uses it everywhere), `format.js`
  (all formatters, including the time ones now in `useFetch.js`), and `components/`
  (DataTable with the four states, Chip, KpiTile, SyncStatus, ErrorBoundary).
- Plain CSS stays. Inline styles move to classes; dead selectors are removed.
- Existing arithmetic, handled without backend changes: conviction shown via a percent
  formatter (formatting the given value); FX rate shown as given via the number
  formatter (no re-rounding). Tooltip colour from close − open, and the
  HOLD-relabel/gate-outcome logic, stay as they are for now and are listed in 9.

### 5.7 Verification

Per build step, with commands and output cited:
- `npm --prefix <worktree>/frontend run lint` (oxlint) clean; `vite build` succeeds.
- Release-guard static scan passes on a scratch copy of the repo with `DESK_REPO_ROOT`
  set.
- Screenshots at 1440, 1024, 768, 375 in both themes.
- The 5174 preview talks only to a local stub API, never to the live desk
  (*builder-check answer, my call*): a second live client would double the
  side-effecting GETs, and screenshot runs would request charts the user is not looking
  at. The stub is a small stdlib Python server in the scratchpad on its own port, with
  fault modes: API down, HTTP 500, malformed JSON, slow response > poll interval, empty
  lists, null snapshot, missing fields, symbol switch.
- Stub fixtures are recorded once, before step 1, by GETting only URLs the user's open
  dashboard already polls with the same parameters: no `refresh=1`, `/chart` only for
  currently held symbols at the default timeframe and limit. Fixtures stay in the
  scratchpad, never under `frontend/src` (they hold account data, and the release-guard
  scan covers that folder). No cancel-watch, no 重新整理 against the live desk, ever.
- The worktree gets its own `node_modules` by copying the main tree's folder locally
  (no network download, and no sharing of the running 5173 server's `.vite` cache).

## 6. Build order

0. With the user's go-ahead: checkpoint commit of the user's frontend working-tree
   changes (exactly the files under `frontend/` listed in section 3), then create a
   worktree and branch for this work. Nothing else is committed in step 0 (the
   `logs/` and S3 files in the working tree are not touched).
1. Safety fixes: crash, error boundaries, fetch behaviour (5.2), stale/error states,
   cancel-watch safeguards, final-status list.
2. Themes: tokens, boot script, focus ring, fonts per 7.2.
3. Shared modules and component split, hash routes, state that survives tab switches.
4. Responsive layouts.

Merging (*builder-check answer, my call*): the three view files also change with desk
feature work (e.g. `74b20df`). So each step is offered for merge to `main` once it is
verified, instead of one large merge at the end, and before each step the branch first
takes in any new `main` changes under `frontend/`. The user merges; 5173 is unchanged
until they do.

## 7. Decided by the user (2026-12-15)

1. Data layer: A, no new dependency.
2. Fonts: system stack.
3. Phone: scrolling tables with sticky first column.
4. Step-0 checkpoint commit: asked separately, together with the plan.

## 8. Left to the builder

Exact pixel values within the breakpoints, component file names, the stub server's
shape, cache eviction, skeleton styling, which of two drifted label wordings to keep,
retry details under A, and the wording of empty/error messages (Traditional Chinese,
plain).

## 9. Follow-ups that need a backend change (not in this scope)

- API marks final statuses / says whether to keep polling (replaces the frontend list).
- API provides HOLD display state and gate outcome instead of the frontend deriving them.
- API provides bar direction for the chart tooltip.
- API flags a position's price as older than its entry (the boards show "收盤價早於進場").
- Trade-detail endpoint for the trade tab (separate design).
