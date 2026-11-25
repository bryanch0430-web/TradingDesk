# patterns 規格(草稿 v0.1)

> 狀態:**草稿,未經用戶核准。核准前不得建立 `patterns/` 或寫任何實作程式碼。**
> 日期:2026-11-25。起草:整合主席 E。
> 先讀根目錄的 `CLAUDE.md`;本檔與它衝突時,隔離規則以 `CLAUDE.md` 第 6 節為準,其餘以本檔為準。
> 本檔沒有任何優勢主張,也沒有經過 A、B、D 審查。預設數值來自 E 的一般知識,未經查證。

## 0. 給 Claude Code 的規則

- P1. 規格沒寫、或標示「待定」「待實測」的地方,停下來問用戶,不要自己選。
- P2. 不得更改「定義參數」與「固定常數」的數值。要改必須由用戶開新版本。
- P3. 不得計算、輸出或顯示任何成效統計(勝率、期望值、R 分佈、平均回報),直到第 12 節的條件成立。
- P4. 不得用歷史資料調整參數,也不得為了「看起來比較準」修改偵測規則。
- P5. 不得計算或輸出任何跨標的、按日期彙總的價格變動(指數回報、漲跌家數、加權平均等)。各階段候選的檔數可以顯示。
- P6. 每個階段做完就停,回報結果,等用戶確認再做下一步。

## 1. 目標與範圍

**做什麼:** 每個美股交易日收盤後,掃描標的池,找出符合形態的候選,計算樞紐價、停損與目標價,寫入只增不改的事件日誌,並產出當日觀察清單。

**不做什麼(第一階段):**
- 不下單,不連 IBKR。
- 不做回測、最佳化、品質評分。
- 不做日內資料、ETF、相對強弱、大盤濾網。
- 不做前端、排程、Telegram(第二階段)。
- 不計算部位大小。

**分階段:**

| 階段 | 內容 | 狀態 |
|---|---|---|
| 一 | 資料層、基礎元件、Flat Base、Pocket Pivot、NR7 / Squeeze 標籤、風險計算、事件日誌、每日報表 | 本檔 |
| 二 | 排程、通知去重、設定介面、前端分頁、Telegram | 另寫規格 |
| 三 | VCP(由第一階段元件組合) | 另寫規格 |
| 四 | 前瞻驗證(第 12 節) | 另寫規格;有優勢主張時須經 A、B、D |

## 2. 用語

- **t**:正在計算的那根日 K。所有計算只能用到 t 為止的資料。
- **候選(candidate)**:一檔股票上的一個形態實例,有固定的 `candidate_id`。
- **事件(event)**:候選的一次狀態變化,寫入事件日誌的一行。
- **前瞻(forward)**:事件在下一個交易日開盤前寫入。**重播(replay)**:事後對過去日期重算,只供目視檢查,不進事件日誌。

## 3. 資料層

### 3.1 來源
- **日線:** Massive Daily Market Summary,`GET /v2/aggs/grouped/locale/us/market/stocks/{date}`,參數 `adjusted=false`、`include_otc=false`。一個交易日一次請求,回傳全市場。
- **股票資料:** `GET /v3/reference/tickers`(類型、是否在市),每週更新一次,每次存成帶日期的快照。
- **拆股:** Massive 的拆股端點(路徑與免費方案是否可用:待實測)。
- **交易日曆:** `exchange_calendars` 的 XNYS。
- **API key:** 環境變數 `PATTERNS_MASSIVE_API_KEY`(值可以與 S3 的相同)。
- **方案:** 先用免費 Basic。是否升級由用戶在 3.4 的實測後決定。

### 3.2 儲存
- 全市場回應裡會包含排除清單(第 4 節)上的代號。**存檔之前先在記憶體中刪除這些代號的資料**,不寫入磁碟、不寫入紀錄。清單檔註明內容已過濾。
- 過濾後的回應:`data/patterns/raw/grouped/{YYYY-MM-DD}.json.gz`,存檔後不可改。每個檔的 SHA-256 與下載時間寫入 `logs/patterns/raw_manifest.jsonl`。
- 同一日期重新下載時,另存為修訂檔並記錄新雜湊;已寫入的事件不回頭重算。
- 本地快取只增不刪。指數移動平均與 ATR 是由快取起點遞推,刪除舊資料會改變數值。

### 3.3 價格調整
- 本地存未調整價。計算時,對除權日 ≤ t 的拆股做向前還原(價格與成交量都調整)。
- 不做股息調整。
- 成交額一律用未調整的收盤價乘以未調整的成交量。
- 候選存續期間遇到拆股:寫一筆 `SPLIT_RESCALE` 事件,把樞紐價、停損、區間高低點按比例換算。

### 3.4 階段一第 1 步要實測的事(回報後由用戶決定)
1. Basic 方案下,當日資料在收盤後多久可取得。
2. 實際的頻率上限。
3. 兩年前邊界附近的日期是否取得到。
4. 股票類型代碼(普通股、ADR 的實際代碼)。
5. 拆股端點與已下市股票清單在 Basic 是否可用。

### 3.5 資料到齊檢查
執行掃描前,確認當日回應至少有 5,000 檔(E 的暫定值),並包含 `AAPL`、`MSFT`、`SPY` 三個哨兵代號(只檢查是否存在,不使用其價格)。不符合就記錄 `DATA_NOT_READY` 並停止,不掃描。

### 3.6 暖機
一檔股票在快取中至少有 252 根日 K 才納入計算。

## 4. 標的池(有版本)

一檔股票在 t 日屬於標的池,須同時符合:
1. 類型是普通股或 ADR(代碼依 3.4 實測)。ETF、ETN、基金、權證、優先股、OTC 一律排除。
2. 不在硬性排除清單:`QQQ, QQQM, TQQQ, SQQQ, QLD, QID, PSQ`。清單放在設定檔,並在抓資料與建標的池兩處各過濾一次。
3. t 日收盤價 ≥ `min_price`。
4. 過去 50 個交易日(含 t)的平均成交額 ≥ `min_adv_usd`。

| 預設組 | `min_price` | `min_adv_usd` | 用途 |
|---|---|---|---|
| `universe_v1_pilot` | 10 | 100,000,000 | 試行期,先用較少檔數核對偵測器 |
| `universe_v2` | 10 | 20,000,000 | 試行後由用戶決定是否切換;切換只做一次 |

- 標的池只限制「建立新候選」。已存在的候選即使之後掉出標的池,仍追蹤到終止,避免選擇偏差。
- 每個事件都記錄 `universe_version`。

## 5. 基礎元件

全部在拆股還原後的日線上計算,只用到 t 為止的資料。

| 元件 | 定義 |
|---|---|
| SMA50、SMA150、SMA200 | 收盤價的簡單移動平均 |
| EMA10、EMA21 | 收盤價的指數移動平均;只供顯示 |
| ATR14 | Wilder 平滑的真實波幅 |
| `hi_52w` | 最近 252 根(含 t)最高價的最大值 |
| 趨勢模板 `tt` | `Close > SMA50 > SMA150 > SMA200`,且 `Close ≥ 0.75 × hi_52w` |
| `vol_ratio` | `Volume(t)` 除以前 50 根(不含 t)成交量的平均 |
| `vol_dryup` | 最近 10 根(含 t)平均成交量,除以最近 50 根(含 t)平均成交量 |
| `nr7` | t 的 `High − Low` 嚴格小於前 6 根每一根的 `High − Low` |
| `squeeze_on` | 布林通道(20,2 倍母體標準差)完全落在肯特納通道(EMA20 ± 1.5 × ATR20)之內 |
| `squeeze_bars` | `squeeze_on` 連續為真的根數 |
| 轉折點 | 第 i 根的最高價嚴格大於前後各 `swing_k` 根 → 轉折高點;在第 i + `swing_k` 根才成立,成立後不再更改。低點同理。階段一只實作與測試,階段三才使用 |

## 6. 偵測器

### 6.1 Flat Base(狀態機)

**建立。** 某股票沒有「形成中」(尚未突破、也未終止)的 Flat Base 候選時,在 t 日:
1. 由 `base_max_bars` 往下到 `base_min_bars`,找第一個(即最長的)L,使視窗 `[t−L+1, t]` 滿足 `(base_high − base_low) / base_high ≤ max_base_depth_pct`。`base_high` 是視窗內最高價的最大值,`base_low` 是最低價的最小值。
2. 找到 L、`tt` 為真、且股票在標的池內 → 建立候選,階段 `FORMING`,寫 `CREATED` 事件。
3. 若該股票上一個 Flat Base 候選以 `BREAKOUT` 結束,新視窗的起點必須晚於那次突破日。

**每日更新(候選形成中,依序執行;第 1、2、4 項成立就結束當日處理,第 3 項成立後繼續往下):**
1. **突破:** `Close(t) > pivot`,其中 `pivot` 是截至 t−1 的 `base_high` → 寫 `BREAKOUT`,進入 6.3 的結果追蹤。
2. **跌破:** `Low(t) < base_low` → 終止,`INVALIDATED`(原因 `BASE_LOW_BROKEN`)。
3. **樞紐上移:** `High(t) > base_high` 但未突破 → `base_high = High(t)`,寫 `PIVOT_UPDATED`。更新後深度超過 `max_base_depth_pct` → 終止,`INVALIDATED`(原因 `DEPTH_EXCEEDED`)。
4. **過期:** 建立後已超過 `base_max_bars` 根仍未突破 → 終止,`EXPIRED`。過期後若區間仍符合條件,之後可以重新建立新的候選。
5. **階段:** `Close(t) ≥ pivot × (1 − near_pivot_pct)` → `NEAR_PIVOT`,否則 `FORMING`。階段改變才寫 `STAGE_CHANGE`。

`tt` 只在建立時是門檻;之後每個事件記錄當時的 `tt` 值,不作為終止條件。

### 6.2 Pocket Pivot(單步事件)

t 日同時符合以下各項,寫一筆 `SIGNAL` 事件,並進入 6.3 的結果追蹤:
1. 股票在標的池內,`tt` 為真。
2. `Close(t) > Close(t−1)`。
3. `Volume(t)` 大於前 10 根(不含 t)當中每一個下跌日的成交量。下跌日指當日收盤低於前一日收盤。前 10 根沒有下跌日時,本條視為成立。

- 同一股票可以連續多日出現訊號,每筆都記錄。若當時該股票已有追蹤中的 Pocket Pivot,標記 `overlaps_active = true`。
- 另記 `in_flat_base`:當時是否有存續中的 Flat Base 候選。

### 6.3 突破與訊號之後的結果追蹤

這是結果的定義,上線時凍結。設事件發生在 t:

- **停損:** Flat Base 用 t 及之前 `stop_lookback_bars` 根的最低價;Pocket Pivot 用 `Low(t)`。在 t 日定下後不再移動。
- **參考進場價:** `entry_ref = Open(t+1)`,在 t+1 的掃描寫入 `ENTRY_REF_RECORDED`。
- **1R** = `entry_ref − stop_loss`;`tp1 = entry_ref + 2R`;`tp2 = entry_ref + 3R`。
- `entry_ref ≤ stop_loss` → 終止,`FAILED`(原因 `GAP_BELOW_STOP`)。
- 由 t+1 起逐日檢查,最多 `outcome_horizon_bars` 根:
  - `Low ≤ stop_loss` → 終止,`FAILED`。同一根也觸及目標時,以停損為先,並標記 `same_bar_ambiguous`。
  - `High ≥ tp1`、`High ≥ tp2`:首次達到時各寫一筆 `TP_REACHED`,記錄根數,繼續追蹤。
  - 期滿未停損 → 終止,`HORIZON_END`,記錄以收盤價計的 R 值。
- 資料中斷(下市、改代號)→ 終止,`DATA_ENDED`。

每次終止都寫一筆 `TERMINAL` 事件,`stage` 填終止狀態。終止狀態一覽:突破前是 `INVALIDATED`、`EXPIRED`;突破後是 `FAILED`、`HORIZON_END`;任何時候都可能是 `DATA_ENDED`。

### 6.4 NR7 與 Squeeze
只是標籤,不產生候選,也不單獨通知。每個事件的 `raw_features` 都記錄當日的 `nr7`、`squeeze_on`、`squeeze_bars`。

## 7. 風險計算

- **突破前(顯示用):** `pivot_price = base_high`;`stop_loss` 是最近 `stop_lookback_bars` 根的最低價;`risk_pct_planned = (pivot − stop) / pivot`;目標價以樞紐價為基準計算。
- **突破後:** 依 6.3,以 `entry_ref` 重算 `risk_pct_actual` 與目標價。兩組數字都保留。
- `max_risk_pct`(預設 8%)只用來標記 `risk_over_max`,**不移動停損**。
- 2R、3R 與 8% 是算術參考,沒有實證依據;報表與介面要如此標示。

## 8. 事件日誌

- 檔案:`data/patterns/events/pattern_events.jsonl`,只增不改,只收前瞻事件。
- 候選的現況不另存,每次執行由事件日誌重建。
- `event_id` 由 `symbol | pattern | 候選起點 | event_type | bar_date` 決定。同一日期重跑不會產生重複事件。
- **前瞻判定:** 事件的 `written_at` 早於 `bar_date` 的下一個交易日 09:30(紐約時間)才算前瞻;否則標記 `late = true`,不納入日後驗證。
- **完整性:** 每行含前一行的雜湊。每次執行後,把檔案的 SHA-256 與行數寫入 `logs/patterns/event_log_manifest.jsonl`。

**欄位:**

| 類別 | 欄位 |
|---|---|
| 識別 | `event_id`, `candidate_id`, `symbol`, `pattern`, `event_type`, `stage`, `terminal_reason` |
| 時間 | `bar_date`, `written_at`, `late` |
| 價位 | `pivot_price`, `stop_loss`, `risk_pct_planned`, `entry_ref`, `risk_pct_actual`, `tp1`, `tp2`, `ema10`, `ema21` |
| 結果 | `bars_to_tp1`, `bars_to_tp2`, `close_r`, `same_bar_ambiguous` |
| 特徵 `raw_features` | `base_bars`, `base_depth_pct`, `distance_to_pivot_pct`, `vol_ratio`, `vol_confirmed`, `vol_dryup`, `tt`, `nr7`, `squeeze_on`, `squeeze_bars`, `atr14`, `adv50_usd`, `risk_over_max`, `early_close`, `in_flat_base`, `overlaps_active` |
| 版本 | `definition_version`, `universe_version`, `ops_version`, `code_version`, `raw_file_sha256`, `prev_hash` |

- `pattern`:`FLAT_BASE`、`POCKET_PIVOT`。
- `stage`:`FORMING`、`NEAR_PIVOT`、`BREAKOUT`、`SIGNAL`,以及終止狀態 `INVALIDATED`、`EXPIRED`、`FAILED`、`HORIZON_END`、`DATA_ENDED`。
- `base_bars`:由視窗起點到 t 的根數,存續期間可以超過 `base_max_bars`。
- `event_type`:`CREATED`、`STAGE_CHANGE`、`PIVOT_UPDATED`、`BREAKOUT`、`SIGNAL`、`ENTRY_REF_RECORDED`、`TP_REACHED`、`SPLIT_RESCALE`、`TERMINAL`。
- `vol_confirmed` = `vol_ratio ≥ breakout_vol_mult`,只是標籤,不是門檻。
- `early_close`:當日是否半日市。
- `distance_to_pivot_pct` = `(pivot − Close) / pivot`;`atr14` 是當日的 ATR14;`adv50_usd` 是第 4 節第 4 項的 50 日平均成交額。

## 9. 參數

### 9.1 定義參數(每個預設組鎖定;上線後不可改,要改就開新版本)

| 參數 | 預設 | 用在 |
|---|---|---|
| `base_min_bars` | 25 | 建立時視窗的最短長度 |
| `base_max_bars` | 65 | 建立時視窗的最長長度;也是建立後等待突破的最長根數 |
| `max_base_depth_pct` | 0.15 | Flat Base 最大深度 |
| `near_pivot_pct` | 0.03 | `NEAR_PIVOT` 的距離 |
| `stop_lookback_bars` | 10 | Flat Base 停損 |
| `breakout_vol_mult` | 1.4 | `vol_confirmed` 標籤 |
| `outcome_horizon_bars` | 40 | 結果追蹤期 |
| `swing_k` | 5 | 轉折點(階段三才用) |

放在 `patterns/config/definitions/<預設組>.yaml`。凍結時把檔案雜湊寫入 `logs/patterns/definition_freeze.jsonl`,並有測試檢查兩者一致。

### 9.2 固定常數(寫在程式內,不開放設定)
SMA 50 / 150 / 200;EMA 10 / 21;ATR 14;52 週 = 252 根;趨勢模板的 0.75;成交量平均 50 根;`vol_dryup` 的 10 與 50;NR7 的 7;布林 20 與 2.0;肯特納 20 與 1.5;Pocket Pivot 回看 10 根;目標 2R 與 3R;暖機 252 根。

### 9.3 操作設定(可調整;每次變更產生新的 `ops_version`)
`universe_preset`、`enabled_patterns`、`max_risk_pct`、頻率上限、報表輸出位置。放在 `patterns/config/patterns.yaml`。

## 10. 執行方式(階段一只有手動執行)

| 指令 | 作用 |
|---|---|
| `backfill` | 下載暖機所需的歷史日線 |
| `run` | 依紐約時間找出最近一個已收盤、尚未處理的交易日,依序處理到最新 |
| `report --date` | 產出某日的觀察清單 |
| `replay --from --to` | 對過去日期重算,寫入 `data/patterns/replay/`,不進事件日誌,不輸出任何結果欄位 |

- 觀察清單輸出到 `data/patterns/reports/watchlist_<日期>.csv` 與 `.md`,依 `NEAR_PIVOT`、`BREAKOUT`、`SIGNAL`、`FORMING` 分組。
- 每列顯示:代號、形態、階段、樞紐價、停損(與百分比)、兩個目標價、與樞紐的距離、各標籤。
- 上線第一天會一次建立許多既有的候選,這是預期行為。

## 11. 隔離與測試

隔離規則的強制方式採用 Claude Code 2026-11-25 提出的七項做法,全部放在 `patterns/tests/`:
1. 匯入邊界(雙向 AST 掃描)。
2. 路徑函式、靜態字串檢查、audit hook 檢查開檔路徑。
3. `sys.prefix` 不是根目錄的 `.venv`;根目錄 `requirements.lock` 與 `pyproject.toml` 的雜湊不變。
4. 排除清單在抓資料層與標的池層各擋一次;輸出與紀錄中不出現清單上的代號。
5. 不安裝、不匯入券商套件;不出現券商埠號;audit hook 監看連線。
6. 前綴不變性:每個元件與偵測器在 `bars[:t]` 的輸出,與完整序列的第 t 根一致;靜態禁止 `shift(-…)` 與 `center=True`。
7. 密鑰不出現在資料、紀錄與標準輸出。

另外要有:
- **人工樣本測試:** 以手工編造的 K 線覆蓋 Flat Base 的每一條路徑(建立、接近、樞紐上移、突破、進場價、達標、停損、同根歧義、跌破、過深、過期)、Pocket Pivot、NR7、Squeeze、拆股換算。
- **重跑測試:** 同一日期跑兩次,事件日誌不變。
- **不彙總測試:** 輸出中沒有規則 P5 禁止的欄位。
- **結果欄位測試:** `replay` 的輸出不含任何結果欄位。

**階段一驗收:** patterns 測試全部通過;S3 的全部測試原樣通過;根目錄檔案雜湊不變;原始檔清單完整;試行標的池能產出報表;重跑結果相同。

## 12. 前瞻驗證(階段四的預留條件)

- 結果定義以 6.3 為準,上線時凍結。
- 只計 `late = false` 的前瞻事件;重播不計。
- 每個形態、每個 `definition_version` 至少累積 100 筆已終止的突破或訊號事件之前,任何報表與介面都不得顯示成效統計(100 是 E 的暫定值,待用戶決定)。
- 成本、對照組、多重檢定的處理,在階段四規格內決定。任何優勢主張都要經 A 設計、B 與 D 審查。

## 13. 依 E 的建議先行採用的決定(用戶核准前可以改)

1. 標的池:普通股與 ADR,不含 ETF;試行門檻 1 億美元,之後 2,000 萬美元。
2. Massive 先用 Basic。
3. 不做相對強弱與大盤濾網。
4. 六項修訂全部採用:事件日誌在階段一;`max_risk_pct` 只標示;NR7 / Squeeze 是標籤、Pocket Pivot 是單步事件;參數全部列出;記錄次日開盤價;以紐約時間判定交易日。
5. API key 用獨立的環境變數名。
6. 事件日誌不進 git,雜湊記在 `logs/patterns/`。
7. 價格只做拆股還原。
8. 規則 P5(不做跨標的彙總),並回報 B 備案。
9. Telegram 延到階段二。
10. S3 程式碼暫不搬移。
11. 第 9.1 節的全部預設數值,以及第 12 節的 100 筆門檻。

## 14. 階段一的工作步驟(每步做完就停)

0. 建立 `patterns/.venv`、鎖定檔、`patterns/pyproject.toml`,以及第 11 節七項隔離測試的骨架。
1. 做 3.4 的五項實測,回報。用戶決定方案。
2. 資料層:下載、存檔、雜湊清單、拆股還原、資料到齊檢查;執行 `backfill`。
3. 基礎元件與測試。
4. 偵測器、狀態機、結果追蹤,以及人工樣本測試。
5. 風險計算、事件日誌、完整性紀錄、報表。
6. 以試行標的池對最近 20 個交易日做 `replay`,產出清單供用戶目視核對(不含任何結果)。
7. 用戶核准後凍結定義參數,記錄上線日期。之後每個交易日手動執行 `run`,直到階段二的排程完成。
