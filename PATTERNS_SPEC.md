# patterns 規格(草稿 v0.4)

> 狀態:**草稿。用戶已核准步驟 0 與 1(已完成,第 1 項實測除外)。用戶核准本版後才可以做步驟 3、4;步驟 5 之後還要等 3.8 的實測。**
> 日期:2026-11-25。起草:整合主席 E。v0.4 併入 Claude Code 對 v0.3 的覆核(對照表見第 15 節)。
> 先讀根目錄的 `CLAUDE.md`;本檔與它衝突時,隔離規則以 `CLAUDE.md` 第 6 節為準,其餘以本檔為準。
> 本檔沒有任何優勢主張,也沒有經過 A、B、D 審查。預設數值來自 E 的一般知識,未經查證。

## 0. 給 Claude Code 的規則

- P1. 規格沒寫、或標示「待定」「待實測」的地方,停下來問用戶,不要自己選。
- P2. 不得更改「定義參數」與「固定常數」的數值。要改必須由用戶開新版本。
- P3. 不得計算、輸出或顯示任何成效統計(勝率、期望值、R 分佈、平均回報),直到第 12 節的條件成立。單一事件的結果欄位只寫入事件日誌,不出現在報表。
- P4. 不得用歷史資料調整參數,也不得為了「看起來比較準」修改偵測規則。
- P5. 不得計算或輸出任何跨標的、按日期彙總的價格變動(指數回報、漲跌家數、加權平均等)。各階段候選的檔數可以顯示。
- P6. 每個步驟做完就停,回報結果,等用戶確認再做下一步。
- P7. 偵測邏輯(建立、階段、突破、訊號)不得依賴任何結果追蹤的狀態。

## 1. 目標與範圍

**做什麼:** 每個美股交易日收盤後,掃描標的池,找出符合形態的候選,計算樞紐價、停損與目標價,寫入只增不改的事件日誌,並產出當日觀察清單。

**不做什麼(第一階段):**
- 不下單,不連 IBKR。
- 不做回測、最佳化、品質評分。
- 不做日內資料、ETF、相對強弱、大盤濾網。
- 不做前端、排程、Telegram(第二階段)。
- 不計算部位大小;不計交易成本。

| 階段 | 內容 | 狀態 |
|---|---|---|
| 一 | 資料層、基礎元件、Flat Base、Pocket Pivot、NR7 / Squeeze 標籤、風險計算、事件日誌、每日報表 | 本檔 |
| 二 | 排程、通知去重、設定介面、前端分頁、Telegram | 另寫規格 |
| 三 | VCP(由第一階段元件組合) | 另寫規格 |
| 四 | 前瞻驗證(第 12 節) | 另寫規格;有優勢主張時須經 A、B、D |

## 2. 用語

- **交易日:** `exchange_calendars` 的 XNYS 交易日,半日市也算一天。
- **t:** 正在處理的交易日。所有計算只能用到 t 為止的資料。
- **根:** 「最近 n 根」指該股票最近 n 個有 K 線的交易日。建立新候選與產生訊號時,另外要符合 3.6 的納入條件,所以那時的 n 根必然是連續的交易日;存續中的候選遇到缺 K 線時,就以實際有 K 線的交易日計算。
- **到期順延:** 凡是「第 N 個交易日到期」的條件,都按交易日曆計算;到期日沒有 K 線時,順延到其後第一個有 K 線的交易日處理。
- **候選:** 一檔股票上的一個形態實例,有固定的 `candidate_id`。
- **事件:** 候選的一次狀態變化,事件日誌的一行。
- **前瞻:** 事件在下一個交易日開盤前寫入。**重播(replay):** 事後對過去日期重算,只供目視檢查,不進事件日誌。

## 3. 資料層

### 3.1 來源
- **日線:** Massive Daily Market Summary,`GET /v2/aggs/grouped/locale/us/market/stocks/{date}`,參數 `adjusted=false`、`include_otc=false`。一個交易日一次請求。
- **股票資料:** `GET /v3/reference/tickers`(類型、是否在市、`composite_figi`、下市日期),存成帶日期的快照。在市清單每週更新一次;已下市清單每月更新一次,只需要下市日期晚於本地最早 K 線日期的部分(實測:兩份清單 Basic 都可用)。
- **拆股:** Massive 的拆股端點(實測:Basic 可用,含較早的歷史;欄位有 `execution_date`、`split_from`、`split_to`、`ticker`)。
- **認證:** key 放在 `Authorization: Bearer` 標頭,不得出現在網址。
- **API key:** 環境變數 `PATTERNS_MASSIVE_API_KEY`(值可以與 S3 的相同)。
- **方案:** 先用免費 Basic。步驟 1 已測的項目全部可用;是否升級,等 3.8 的實測後由用戶決定。
- **額度:** 實測上限是每分鐘 5 次,回應沒有頻率標頭,所以由程式自己限速(每 13 秒一次)。同一個 key 的額度與 S3 共用,`backfill` 由用戶在 S3 沒有下載時手動執行。收到 HTTP 429 就停止,不得連續重試。
- **歷史範圍:** 實測最早只取得到「今天往前剛好兩年」,而且每天向前移一天。沒有存到本地的日期,之後就取不到。

### 3.2 白名單過濾與儲存
處理每一個交易日的回應,依序:
1. **到齊檢查**(3.5),在記憶體中進行。
2. **白名單過濾:** 只保留類型代碼是 `CS`、`ADRC`、`OS`、`NYRS`、`GDR` 的代號(普通股、ADR、外國公司普通股、紐約註冊股、GDR)。類型未知的代號、以及硬性排除清單(第 4 節)上的代號,一律丟棄。被丟棄的資料不寫入磁碟、紀錄或錯誤訊息。
   - `run` 處理 t 日時,用日期 ≤ t 的最新快照。`backfill` 與 `replay` 用當下的快照(有倖存者偏差,見第 10 節)。
3. **存檔:** 過濾後的內容存成 `data/patterns/raw/grouped/{YYYY-MM-DD}.json.gz`,存檔後不可改。SHA-256、下載時間、所用快照日期、回應的狀態欄位寫入 `logs/patterns/raw_manifest.jsonl`。

- 同一日期重新下載時,另存為修訂檔並記錄雜湊,只供稽核。**重建狀態與計算一律使用最初存下的那個檔。**這是暫定規則,要等 3.8 的實測結果確認。
- 新上市股票要等下一次快照才進白名單,之前幾天的 K 線不會被保存,所以它開始累積 252 根的時間最多晚約一週。

### 3.3 數值與價格調整
- **數值型別:** 價格與指標一律用 `Decimal`(精度 28,`ROUND_HALF_EVEN`)。讀 JSON 時以 `parse_float=Decimal` 保留原文。**只量化最後的結果**(要比較、要寫入事件或報表的數值):價格類量化到 0.0001,比率類量化到 0.000001;遞推與累加的中間值不量化。**所有比較都在量化後的數值上進行。**
- **成交量也用 `Decimal`,不假設是整數。**實測發現最近一個交易日的成交量多數帶小數,而且會以指數記號出現(例如 `1.2e+07`)。平均成交量與成交額同樣用 `Decimal`。
- **拆股還原以 t 為基準:** 處理 t 日時,對除權日 ≤ t 的拆股,把除權日之前的價格除以比例、成交量乘以比例。之後才發生的拆股不得使用。
- 在 t 日做出的判定不回頭重算。之後遇到拆股,只換算已記錄的價位(見 6.5)。
- 不做股息調整。除息造成的跳空可能觸發跌破或停損;報表與驗證都要披露這一點。
- 成交額一律用未調整的收盤價乘以未調整的成交量。

### 3.4 步驟 1 的實測結果(2026-11-25,詳見 `logs/patterns/probe_step1_20261125T093424Z.json`)

| 項目 | 結果 |
|---|---|
| 頻率上限 | 每分鐘 5 次;沒有頻率標頭 |
| 兩年邊界 | 最早只到今天往前剛好兩年,逐日前移;足夠 252 根暖機 |
| 類型代碼 | 普通股 `CS`(在市 5,303 檔)、ADR `ADRC`(379 檔);另有 `OS`、`NYRS`、`GDR`(目前在市 0 檔) |
| 拆股端點 | Basic 可用 |
| 已下市清單 | Basic 可用,有下市日期 |
| FIGI | `composite_figi` 與 `share_class_figi` 幾乎總是同時有或同時沒有;普通股有 21.6% 沒有 FIGI |
| 代號變更紀錄 | 端點可用 |
| 成交量格式 | 最近一個交易日多數帶小數,回應狀態是 `DELAYED`;兩年前的日期全是整數 |
| 收盤後多久可取得 | **未測**(見 3.8) |

### 3.5 資料到齊檢查
全部符合才繼續,否則記錄 `DATA_NOT_READY` 並停止當日處理:
1. 回應狀態正常,筆數 ≥ 5,000(E 的暫定值)。
2. 回應中包含 `AAPL`、`MSFT`、`SPY` 三個哨兵代號,而且它們的時間戳對應到所請求的日期。只檢查存在與日期,不使用也不保存其價格(`SPY` 會在白名單過濾時被丟棄)。紀錄與錯誤訊息只寫哨兵的編號(`sentinel_1` 至 `sentinel_3`),不寫代號。
3. 過濾後的檔數不少於上一個已存檔交易日過濾後檔數的 90%(E 的暫定值)。本地還沒有任何已存檔的交易日時,略過這一項。

### 3.6 代號識別與缺漏
- **識別鍵:** 每檔股票第一次出現在本地資料時,指派一個固定的 `symbol_key`(`代號 | 序號`,序號由 1 起),記在 `data/patterns/identity/identity_table.jsonl`(只增不改,雜湊記入 `logs/patterns/`)。指派之後,`symbol_key` 只在身分變更時才換成新的序號。
- 同一張表記錄每次快照看到的 `composite_figi`,只用來比對,不是識別鍵的一部分(實測約兩成普通股沒有 FIGI)。
- **身分變更只在兩種情況成立:**(a) 同一代號在前後兩次快照都有 FIGI,而且兩個值不同;(b) 已下市清單顯示該代號的下市日期落在本地已有 K 線的期間之內,之後該代號又以在市身分出現。某次快照缺 FIGI、或由沒有變成有,都不算身分變更。
- 身分變更時:舊的存續候選以 `DATA_ENDED`(原因 `IDENTITY_CHANGED`)終止,新的要重新累積 252 根。
- 改代號的股票,第一階段不接續歷史(舊代號因缺 K 線而終止,新代號重新累積)。這是已知限制。
- 回補期間沒有歷史快照,假設代號連續。這是已知限制,報表要註明。
- **納入計算的條件:** 截至 t 的最近 252 個交易日,該股票每一天都有 K 線。中間缺任何一天,就要等到重新滿足才可以建立新候選或產生訊號。
  - 這條規則的代價:Massive 某天漏掉少數代號時,那些股票會有一年不能建立新候選。**是否放寬(例如容許少量缺漏),待步驟 5 回補後依實際缺漏率決定。**
  - 每個缺漏都記錄到 `logs/patterns/missing_bars.jsonl`(代號與日期)。
- **存續中的候選遇到缺 K 線:** 當天不更新;各項計算以實際有 K 線的交易日為準(見第 2 節)。連續缺 5 個交易日 → `DATA_ENDED`(原因 `MISSING_BARS`)。

### 3.7 備份
`data/patterns/` 不進 git。免費方案只保留約兩年,本地原始檔遺失後,較早的部分無法重新下載。用戶要定期把 `data/patterns/` 複製到 Repo 之外。提供 `verify-raw` 指令,依清單核對每個原始檔的雜湊。

### 3.8 資料何時定稿(待實測;步驟 5 之前要有結果)
步驟 1 觀察到:收盤約 12 小時後取得的最近一個交易日,回應狀態是 `DELAYED`,成交量多數帶小數;兩年前的日期則全是整數。較新的資料之後會不會被更正,未知。

實測方法(結果只記錄檔數與狀態,不記錄價格。這裡的「有變動的檔數」指資料被更正的筆數,不是股價漲跌的統計,不受規則 P5 限制):
0. 先取過去一週內幾個不同日期(例如 3、5、7 個交易日前),各記錄回應狀態、成交量是否全為整數,估計資料大約多久定稿。
1. 收盤後第一次取得交易日 D 的資料時,記下時間與回應狀態,並把白名單過濾後的內容存到 `data/patterns/probe/`(不進 git)。
2. 之後至少兩個時間點(約一天後、約三個交易日後)重新取得 D,與第一次比對:開高低收有變動的檔數、成交量有變動的檔數、回應狀態。

結果出來之前,「計算一律使用最初存下的檔」只是暫定。若較新的資料確實會被更正,要在下一版改成「等資料定稿後才掃描」或其他做法,由用戶決定。

## 4. 標的池(有版本)

一檔股票在 t 日屬於標的池,須同時符合:
1. 通過 3.2 的白名單。
2. 不在硬性排除清單:`QQQ, QQQM, TQQQ, SQQQ, QLD, QID, PSQ`。這是第二道檢查;正常情況下白名單已經擋掉所有 ETF。
3. 符合 3.6 的納入條件。
4. t 日收盤價 ≥ `min_price`。
5. 最近 50 根(含 t)的平均成交額 ≥ `min_adv_usd`。

| 預設組 | `min_price` | `min_adv_usd` | 用途 |
|---|---|---|---|
| `universe_v1_pilot` | 10 | 100,000,000 | 試行期,先用較少檔數核對偵測器 |
| `universe_v2` | 10 | 20,000,000 | 試行後由用戶決定是否切換;切換只做一次 |

- 標的池只限制「建立新候選」與「產生訊號」。已存在的候選即使之後掉出標的池,仍追蹤到終止。
- 每個事件都記錄 `universe_version`。

## 5. 基礎元件

全部在「以 t 為基準還原」的日線上計算,只用截至 t 的最近 252 根。**遞推指標不由快取起點遞推**:每次都在這 252 根的視窗內,以最前面 n 根的簡單平均為種子,由第 n+1 根遞推到 t。這樣數值只取決於最近 252 根,與快取起點無關。遞推過程不量化,只量化第 t 根的結果(見 3.3)。存續中的候選若不足 252 根,無法計算的元件填空值。

| 元件 | 定義 |
|---|---|
| SMA50、SMA150、SMA200 | 收盤價的簡單移動平均 |
| EMA(n) | 種子是視窗最前面 n 根收盤的簡單平均;之後 `EMA = 前值 + 2/(n+1) × (收盤 − 前值)`。用於 EMA10、EMA21(只供顯示)與 EMA20 |
| ATR(n) | 真實波幅 TR:視窗第一根用 `High − Low`,其餘用三者最大值。種子是最前面 n 個 TR 的簡單平均;之後 `ATR = (前值 × (n−1) + TR) / n`。用於 ATR14 與 ATR20 |
| `hi_52w` | 最近 252 根(含 t)最高價的最大值 |
| 趨勢模板 `tt` | `Close > SMA50 > SMA150 > SMA200`,且 `Close ≥ 0.75 × hi_52w` |
| `vol_ratio` | `Volume(t)` 除以前 50 根(不含 t)成交量的平均 |
| `vol_dryup` | 最近 10 根(含 t)平均成交量,除以最近 50 根(含 t)平均成交量 |
| `nr7` | t 的 `High − Low` 嚴格小於前 6 根每一根的 `High − Low` |
| `squeeze_on` | 布林上軌 < 肯特納上軌,且布林下軌 > 肯特納下軌(都是嚴格不等式)。布林:最近 20 根收盤的平均 ± 2 × 母體標準差。肯特納:EMA20 ± 1.5 × ATR20 |
| `squeeze_bars` | `squeeze_on` 連續為真的根數(只在 252 根視窗內計) |
| 轉折點 | 第 i 根的最高價嚴格大於前後各 `swing_k` 根 → 轉折高點;在第 i + `swing_k` 根才成立,成立後不再更改。低點同理。階段一只實作與測試,階段三才使用 |

## 6. 偵測器

### 6.1 Flat Base(狀態機)

「形成中」指候選已建立、尚未突破、也未終止。一檔股票同一時間最多一個形成中的 Flat Base 候選。

**建立。** 某股票沒有形成中的候選、在標的池內、`tt` 為真時,在 t 日:
1. 由 `base_max_bars` 往下到 `base_min_bars`,找第一個(即最長的)L,使視窗 `[t−L+1, t]` 滿足 `(base_high − base_low) / base_high ≤ max_base_depth_pct`。`base_high` 是視窗內最高價的最大值,`base_low` 是最低價的最小值。
2. 視窗起點還要符合:
   - 該股票上一個候選已突破 → 起點晚於突破日。
   - 上一個候選以 `INVALIDATED` 終止 → 起點晚於終止日(被破壞的區間要重新累積)。
   - 上一個候選以 `EXPIRED` 終止 → 沒有限制,但最早在終止日的下一個交易日建立。
3. 找到 → 建立候選,寫 `CREATED`。階段依下面第 5 項判定(可以直接是 `NEAR_PIVOT`)。**建立當天不執行每日更新。**

**每日更新(建立日之後的每個交易日,依序執行;第 1、2、4 項成立就結束當日處理,第 3 項成立後繼續往下):**
1. **突破:** `Close(t) > pivot`,`pivot` 是截至 t−1 的 `base_high` → 寫 `BREAKOUT`,進入 6.3。同一根同時跌破 `base_low` 時,仍以突破為準。
2. **跌破:** `Low(t) < base_low` → `INVALIDATED`(原因 `BASE_LOW_BROKEN`)。
3. **樞紐上移:** `High(t) > base_high` → `base_high = High(t)`,寫 `PIVOT_UPDATED`。更新後深度超過 `max_base_depth_pct` → `INVALIDATED`(原因 `DEPTH_EXCEEDED`),結束當日處理。
4. **過期:** 建立日之後已過 `base_max_bars` 個交易日(按交易日曆計),在其後第一個有 K 線的交易日,當天沒有符合第 1 項 → `EXPIRED`(原因 `MAX_AGE`)。
5. **階段:** 以當日更新後的 `base_high` 作為 `pivot`。`Close(t) ≥ pivot × (1 − near_pivot_pct)` → `NEAR_PIVOT`,否則 `FORMING`。階段改變才寫 `STAGE_CHANGE`。

`tt` 只在建立時是門檻;之後每個事件記錄當時的 `tt`,不作為終止條件。

### 6.2 Pocket Pivot(單步事件)

t 日同時符合以下各項,寫一筆 `SIGNAL` 事件,並進入 6.3:
1. 股票在標的池內,`tt` 為真。
2. `Close(t) > Close(t−1)`。
3. `Volume(t)` 大於前 10 根(不含 t)當中每一個下跌日的成交量。下跌日指當日收盤低於前一日收盤。前 10 根沒有下跌日時,本條視為成立。

- 同一股票可以連續多日出現訊號,每筆都記錄。
- `recent_signal`:該股票在前 `outcome_horizon_bars` 個交易日內是否有另一筆 Pocket Pivot 訊號。這個標籤只看訊號,不看結果。上線後的前 `outcome_horizon_bars` 個交易日,因為沒有完整的訊號紀錄,填空值。
- `in_flat_base`:當時是否有形成中的 Flat Base 候選。`FLAT_BASE` 沒有啟用時填空值。

### 6.3 結果追蹤

這是結果的定義,上線時凍結。設 `BREAKOUT` 或 `SIGNAL` 發生在 t:

- **停損:** Flat Base 用截至 t(含 t)最近 `stop_lookback_bars` 根的最低價;Pocket Pivot 用 `Low(t)`。在 t 日定下後不再移動(拆股換算除外)。
- **進場日 e:** t 之後第一個有 K 線的交易日,最多等 5 個交易日;等不到 → `DATA_ENDED`(原因 `NO_ENTRY_BAR`)。
- **參考進場價:** `entry_ref = Open(e)`。
  - `entry_ref ≤ stop_loss` → 終止,`NO_ENTRY`(原因 `GAP_BELOW_STOP`),`realized_r` 留空。
  - 否則 `R1 = entry_ref − stop_loss`,`tp1 = entry_ref + 2 × R1`,`tp2 = entry_ref + 3 × R1`,寫 `ENTRY_REF_RECORDED`,階段變成 `TRACKING`。
- **追蹤範圍:** 由 e 起算共 `outcome_horizon_bars` 個交易日(含 e)。每個交易日 j 依序檢查:
  1. 沒有 K 線 → 跳過;連續缺 5 個交易日 → `DATA_ENDED`(原因 `MISSING_BARS`),`realized_r` 留空。
  2. `j > e` 且 `Open(j) ≤ stop_loss` → `FAILED`(原因 `STOP_GAP`),出場價是 `Open(j)`。
  3. `Low(j) ≤ stop_loss` → `FAILED`(原因 `STOP_HIT`),出場價是 `stop_loss`。同一根也觸及尚未達到的目標時,標記 `same_bar_ambiguous`,該目標不算達到。
  4. `High(j) ≥ tp1`、`High(j) ≥ tp2`:首次達到時各寫一筆 `TP_REACHED`(`tp_level` 分別是 1 與 2),記錄由 e 起算的交易日數。
  5. j 是追蹤範圍最後一天;若那天沒有 K 線,則是其後第一個有 K 線的交易日(仍先做第 2 至 4 項)→ `HORIZON_END`(原因 `HORIZON`),出場價是 `Close(j)`。
- `realized_r = (出場價 − entry_ref) / R1`。不含任何成本。
- `FAILED` 只表示停損被觸及。之前是否達到目標,看 `tp1_reached`、`tp2_reached`。日後的統計以這些欄位為準,不以狀態名稱為準。

### 6.4 NR7 與 Squeeze
只是標籤,不產生候選,也不單獨通知。每個事件的 `raw_features` 都記錄當日的 `nr7`、`squeeze_on`、`squeeze_bars`。

### 6.5 每個交易日的處理次序
1. 讀入資料,以 t 為基準還原。
2. **拆股換算:** 除權日在 t(或上次處理之後到 t 之間)的拆股,對**所有未終止的項目**(包含已突破或已有訊號、還在等進場價的項目),換算 `base_high`、`base_low`、`pivot_price`、`stop_loss`、`entry_ref`、`R1`、`tp1`、`tp2`,量化到 0.0001,寫 `SPLIT_RESCALE`(含 `split_from`、`split_to`)。之後的比較都用換算後的數值。
3. 結果追蹤(6.3)。
4. Flat Base 每日更新(6.1)。
5. Flat Base 建立(6.1)。
6. Pocket Pivot 訊號(6.2)。
7. 依代號、再依上述次序寫入事件;寫完整性紀錄。

## 7. 風險計算

- **突破前(顯示用):** `pivot_price = base_high`;`stop_loss` 是截至 t(含 t)最近 `stop_lookback_bars` 根的最低價;`risk_pct_planned = (pivot − stop) / pivot`;目標價以樞紐價為基準。
- **突破後:** 依 6.3,以 `entry_ref` 計算 `risk_pct_actual` 與目標價。兩組數字都保留。
- `max_risk_pct`(預設 8%)**不移動停損**,也不寫入事件。它只在產出報表時用來標示風險超過上限的列。
- 2R、3R 與 8% 是算術參考,沒有實證依據;報表與介面要如此標示。

## 8. 事件日誌

- 檔案:`data/patterns/events/pattern_events.jsonl`,只增不改,只收前瞻事件。
- 候選的現況不另存,每次執行由事件日誌重建。
- **識別碼:**
  - Flat Base 的 `candidate_id` = `symbol_key | FLAT_BASE | 視窗起點 | 建立日`。
  - Pocket Pivot 的 `candidate_id` = `symbol_key | POCKET_PIVOT | 訊號日`。
  - `event_id` = `candidate_id | event_type | bar_date | detail` 的雜湊。`detail` 用來區分同一天的同類事件(例如 `TP1`、`TP2`)。
  - 同一日期重跑不會產生重複事件。
- **前瞻判定:** `written_at` 以 UTC 記錄。換成紐約時間後,早於 `bar_date` 的下一個交易日 09:30 才算前瞻;否則 `late = true`,不納入日後驗證。
- **程式版本:** `code_version` 是當時的 git commit。`run` 在 `patterns/` 有未 commit 的改動時拒絕執行。
- **完整性:** 每行含前一行的雜湊。每次執行後,把檔案的 SHA-256 與行數寫入 `logs/patterns/event_log_manifest.jsonl`。

**欄位:**

| 類別 | 欄位 |
|---|---|
| 識別 | `event_id`, `candidate_id`, `symbol_key`, `symbol`, `pattern`, `event_type`, `detail`, `stage`, `terminal_reason`, `preexisting` |
| 時間 | `bar_date`, `written_at`, `late` |
| 價位 | `pivot_price`, `base_high`, `base_low`, `stop_loss`, `risk_pct_planned`, `entry_ref`, `risk_pct_actual`, `tp1`, `tp2`, `ema10`, `ema21` |
| 結果 | `tp_level`, `tp1_reached`, `tp2_reached`, `bars_to_tp1`, `bars_to_tp2`, `exit_price`, `realized_r`, `sessions_held`, `same_bar_ambiguous` |
| 拆股 | `split_from`, `split_to` |
| 特徵 `raw_features` | `base_bars`, `base_depth_pct`, `distance_to_pivot_pct`, `vol_ratio`, `vol_confirmed`, `vol_dryup`, `tt`, `nr7`, `squeeze_on`, `squeeze_bars`, `atr14`, `adv50_usd`, `early_close`, `in_flat_base`, `recent_signal` |
| 版本 | `definition_version`, `universe_version`, `ops_version`, `code_version`, `raw_file_sha256`, `prev_hash` |

- `pattern`:`FLAT_BASE`、`POCKET_PIVOT`。
- `event_type`:`CREATED`、`STAGE_CHANGE`、`PIVOT_UPDATED`、`BREAKOUT`、`SIGNAL`、`ENTRY_REF_RECORDED`、`TP_REACHED`、`SPLIT_RESCALE`、`TERMINAL`。每次終止都寫一筆 `TERMINAL`,`stage` 填終止狀態。
- `stage`:`FORMING`、`NEAR_PIVOT`、`BREAKOUT`、`SIGNAL`、`TRACKING`;終止狀態 `INVALIDATED`、`EXPIRED`、`NO_ENTRY`、`FAILED`、`HORIZON_END`、`DATA_ENDED`。
- `terminal_reason`:`BASE_LOW_BROKEN`、`DEPTH_EXCEEDED`、`MAX_AGE`、`GAP_BELOW_STOP`、`STOP_GAP`、`STOP_HIT`、`HORIZON`、`NO_ENTRY_BAR`、`MISSING_BARS`、`IDENTITY_CHANGED`。
- `preexisting`:候選是否在上線日當天建立。
- `base_bars`:由視窗起點到 t 的交易日數,存續期間可以超過 `base_max_bars`。
- `base_depth_pct` = `(base_high − base_low) / base_high`。
- `distance_to_pivot_pct` = `(pivot − Close) / pivot`;`atr14` 是當日的 ATR14;`adv50_usd` 是第 4 節第 5 項的平均成交額。
- `vol_confirmed` = `vol_ratio ≥ breakout_vol_mult`,只是標籤,不是門檻。
- `early_close`:當日是否半日市。
- `sessions_held`:由進場日 e 到出場日的交易日數(含頭尾)。`bars_to_tp1`、`bars_to_tp2` 同樣由 e 起算。
- `exit_price` 是 6.3 的出場價;`raw_file_sha256` 是 `bar_date` 那個原始檔的雜湊;`prev_hash` 是事件日誌前一行的雜湊。
- 無法計算的特徵填空值,不得以其他數值代替。

## 9. 參數

### 9.1 定義參數(每個預設組鎖定;上線後不可改,要改就開新版本)

| 參數 | 預設 | 用在 |
|---|---|---|
| `base_min_bars` | 25 | 建立時視窗的最短長度 |
| `base_max_bars` | 65 | 建立時視窗的最長長度;也是建立後等待突破的最長交易日數 |
| `max_base_depth_pct` | 0.15 | Flat Base 最大深度 |
| `near_pivot_pct` | 0.03 | `NEAR_PIVOT` 的距離 |
| `stop_lookback_bars` | 10 | Flat Base 停損 |
| `breakout_vol_mult` | 1.4 | `vol_confirmed` 標籤 |
| `outcome_horizon_bars` | 40 | 結果追蹤期;`recent_signal` 的回看期 |
| `swing_k` | 5 | 轉折點(階段三才用) |

放在 `patterns/config/definitions/<預設組>.yaml`。凍結時把檔案雜湊寫入 `logs/patterns/definition_freeze.jsonl`,並有測試檢查兩者一致。

### 9.2 固定常數(寫在程式內,不開放設定)
SMA 50 / 150 / 200;EMA 10 / 21 / 20;ATR 14 / 20;計算視窗與暖機 252 根;趨勢模板的 0.75;成交量平均 50 根;`vol_dryup` 的 10 與 50;NR7 的 7;布林 20 與 2.0;肯特納 1.5;Pocket Pivot 回看 10 根;目標 2R 與 3R;缺 K 線容忍 5 個交易日;量化單位 0.0001 與 0.000001。

### 9.3 操作設定(可調整;每次變更產生新的 `ops_version`)
`universe_preset`、`enabled_patterns`、`max_risk_pct`、頻率上限、報表輸出位置。放在 `patterns/config/patterns.yaml`。操作設定不得影響任何寫入事件日誌的數值,兩項例外:`universe_preset`(以 `universe_version` 記錄),以及 `enabled_patterns`(決定哪些形態會產生事件;`FLAT_BASE` 停用時 `in_flat_base` 填空值;以 `ops_version` 記錄)。

## 10. 執行方式(階段一只有手動執行)

| 指令 | 作用 |
|---|---|
| `backfill` | 下載暖機所需的歷史日線 |
| `run` | 處理上線日(含)之後、尚未處理的交易日,依序到最近一個已收盤的交易日 |
| `report --date` | 產出某日的觀察清單 |
| `replay --from --to` | 對過去日期逐日重算,寫入 `data/patterns/replay/`;只做到 `BREAKOUT` 與 `SIGNAL`,不做結果追蹤 |
| `verify-raw` | 依清單核對原始檔雜湊 |

- **上線日:** 記錄在 `logs/patterns/go_live.json`。沒有這個檔時 `run` 拒絕執行。上線日之前的日期只能 `replay`。
- 上線日當天會一次建立許多既有的候選(`preexisting = true`),這是預期行為。
- 交易日一律依紐約時間與 XNYS 日曆判定。
- **觀察清單**輸出到 `data/patterns/reports/watchlist_<日期>.csv` 與 `.md`,只列未終止的項目,依 `NEAR_PIVOT`、`BREAKOUT`、`SIGNAL`、`TRACKING`、`FORMING` 分組。
- 每列顯示:代號、形態、階段、樞紐價、停損(與百分比)、兩個目標價、與樞紐的距離、各標籤、風險是否超過 `max_risk_pct`。不顯示任何結果欄位。
- `replay` 的清單要註明:類型與標的池是用現在的快照判定,因此有倖存者偏差。
- `replay` 不做結果追蹤,所以它的清單只在突破或訊號當天列出該項目,之後不再列。

## 11. 隔離與測試

全部放在 `patterns/tests/`。每一步結束都要:跑 S3 的全部測試、在根目錄跑 `ruff check`、比對根目錄檔案的基準雜湊。`patterns/pyproject.toml` 要有自己的 `[tool.ruff]`;patterns 的程式碼必須讓根目錄的 `ruff check` 保持通過,不修改根目錄的 `pyproject.toml`。

**隔離規則的強制方式(對應 `CLAUDE.md` 第 6 節):**
1. **匯入:** 雙向 AST 掃描,包含 `importlib` 與 `__import__` 的字串;禁止以 `subprocess` 呼叫 `scripts/` 或 `s3`。
2. **資料:** 路徑函式是唯一入口,只允許讀寫 `data/patterns/` 與 `logs/patterns/`,另外允許**唯讀** `patterns/config/`(定義參數、操作設定、排除清單);靜態禁止 S3 路徑字串與入口以外的開檔;audit hook 檢查開檔路徑。另外,測試時把資料根目錄指向不含 S3 資料的臨時資料夾,越界讀取會直接失敗。
3. **環境:** `sys.prefix` 不是根目錄的 `.venv`。第 0 步把根目錄 `requirements.lock`、`pyproject.toml` 的基準雜湊 commit 進 Repo,之後每步比對。另外比對根目錄 `.venv` 已安裝套件的名稱與版本清單,確認沒有被改動。
4. **公佈日:** 排除清單在抓資料層與標的池層各擋一次。斷言所有輸出、紀錄、原始檔與錯誤訊息中,沒有排除清單上的代號,也沒有任何白名單類型以外的代號(哨兵只以編號出現)。
5. **交易:** 鎖定檔沒有 `ib_async`、`ibapi`、`ib_insync`,而且三者的 `find_spec` 都是 `None`;AST 禁止這些匯入與券商埠號;audit hook 監看連線。
6. **時點:**
   - 無拆股的樣本:每個元件與偵測器在 `bars[:t]` 的輸出,與完整序列的第 t 根一致。
   - 有拆股的樣本:以各自的基準日還原後,比率類輸出相同,價位類輸出在換算後相差不超過一個量化單位。
   - 事件層級:由同一天、空的狀態開始,逐日執行 `run` 與一次 `replay` 整段,產生的偵測事件(到 `BREAKOUT`、`SIGNAL` 為止)相同。
   - 靜態禁止 `shift(-…)`、`center=True`、`bfill`、`interpolate`,以及以 `iloc` 取未來的索引。
7. **密鑰:** 設假密鑰後掃描資料、紀錄與標準輸出;包含 HTTP 錯誤與 traceback 的路徑(不得出現含 `apiKey=` 的網址)。

**功能測試:**
- **人工樣本:** 以手工編造的 K 線覆蓋 Flat Base 的每一條路徑(建立即接近、樞紐上移、突破、同根突破與跌破、跌破、過深、過期及其邊界日、終止後重建的三種限制)、Pocket Pivot(含沒有下跌日)、NR7(含波幅為零)、Squeeze(含邊界相等)、結果追蹤的每一種終止(含跳空穿過停損、同根歧義、先達標後停損、進場日延後、進場日與 t 之間拆股)。另外要有「到期日缺 K 線」的樣本:Flat Base 的過期日、追蹤範圍的最後一天;以及存續中的候選在停損回看期內缺 K 線。
- **識別碼:** `event_id` 唯一,包含同一根達到兩個目標、終止後以相同視窗起點重建兩種情況。
- **事件日誌:** 雜湊鏈驗證;同一日期跑兩次,日誌不變。
- **時間:** 跨夏令時間切換日(3 月、11 月)的 `late` 判定;半日市。
- **凍結:** 定義參數檔的雜湊與凍結紀錄一致。
- **輸出:** 報表沒有規則 P5 禁止的欄位,也沒有結果欄位;`replay` 的輸出不含任何結果追蹤。

**階段一驗收:** 以上全部通過;原始檔清單完整;試行標的池能產出報表。

## 12. 前瞻驗證(階段四的預留條件)

- 結果定義以 6.3 為準,上線時凍結。
- 只計 `late = false` 的前瞻事件;重播不計。`NO_ENTRY` 與 `DATA_ENDED` 單獨列出,不併入其他類別。
- 每個形態、每個 `definition_version` 至少累積 100 筆已終止的突破或訊號事件之前,任何報表與介面都不得顯示成效統計(100 是 E 的暫定值,待用戶決定)。
- 成本、對照組、多重檢定、股息跳空的處理,在階段四規格內決定。任何優勢主張都要經 A 設計、B 與 D 審查。

## 13. 依 E 的建議先行採用的決定(用戶核准前可以改)

1. 標的池:公司股票(類型代碼見 3.2),不含 ETF;試行門檻 1 億美元,之後 2,000 萬美元。
2. Massive 先用 Basic。
3. 不做相對強弱與大盤濾網。
4. 六項修訂全部採用:事件日誌在階段一;`max_risk_pct` 只標示;NR7 / Squeeze 是標籤、Pocket Pivot 是單步事件;參數全部列出;以次日開盤價為進場參考;以紐約時間判定交易日。
5. API key 用獨立的環境變數名。
6. 事件日誌不進 git,雜湊記在 `logs/patterns/`。
7. 價格只做拆股還原,數值用 `Decimal`。
8. 規則 P5(不做跨標的彙總),上線前由 E 向 B 備案。
9. Telegram 延到階段二。
10. S3 程式碼暫不搬移。
11. 第 9.1 節的全部預設數值、3.5 的兩個門檻、第 12 節的 100 筆門檻。
12. v0.4 新增:`symbol_key` 指派後固定,記在識別表;代號重用只在下市日期落在本地 K 線期間內才算;patterns 可以唯讀自己的 `patterns/config/`。
13. v0.3 新增:白名單類型是 `CS`、`ADRC`、`OS`、`NYRS`、`GDR`;成交量用 `Decimal`;身分變更的兩種判定;252 天連續的要求暫時保留,回補後再定。
14. v0.2 新增:納入計算要求最近 252 個交易日沒有缺 K 線;被破壞的區間要重新累積才可再建立;跳空低於停損時以開盤價計出場;開盤已低於停損時記為 `NO_ENTRY`;第一階段不接續改代號的歷史。

## 14. 階段一的工作步驟(每步做完就停)

0. **已完成(2026-11-25)。** `patterns/.venv`、鎖定檔、`patterns/pyproject.toml`、隔離測試骨架、基準雜湊。
1. **已完成,第 1 項除外。** 3.4 的實測。尚欠:收盤後多久可取得,以及 3.8 的定稿實測。
2. **本版。** 步驟 3 已由用戶核准(2026-11-25);步驟 4 待用戶核准本版。
3. 數值工具(`Decimal`、量化)、基礎元件與測試。只用人工樣本。
4. 事件的資料結構與識別碼、狀態機、偵測器、結果追蹤;人工樣本測試;`run` 與 `replay` 一致性測試。只用人工樣本。
5. **要等 3.8 的結果與用戶對方案的決定。** 資料層:股票資料快照、白名單過濾、下載、清單、拆股、到齊檢查;執行 `backfill`。回補後回報缺漏率,由用戶決定 3.6 的納入條件是否放寬。
6. 事件日誌的寫檔、雜湊鏈、完整性紀錄、報表。
7. 以試行標的池對最近 20 個交易日做 `replay`,產出清單供用戶目視核對。
8. 上線:E 向 B 備案規則 P5;用戶核准;凍結定義參數;寫入上線日。之後每個交易日手動執行 `run`,直到階段二的排程完成。

## 15. v0.1 → v0.2 修訂對照(Claude Code 2026-11-25 的審閱)

| 審閱項目 | 處理 | 位置 |
|---|---|---|
| H1 拆股與前綴不變性 | 一律以 t 為基準還原;判定不回頭重算;測試分無拆股與有拆股兩種 | 3.3、6.5、11 |
| H2 遞推起點與種子 | 改在固定 252 根視窗內計算,寫明種子與平滑;加備份與 `verify-raw` | 5、3.7 |
| H3 識別碼撞號 | `candidate_id` 加建立日;`event_id` 加 `detail` | 8 |
| H4 缺 K 線與代號識別 | 「根」的定義;納入條件;缺 5 日終止;`symbol_key`;已知限制 | 2、3.6 |
| H5 停損出場價 | 跳空用開盤價,否則用停損價;`realized_r`;`NO_ENTRY` | 6.3 |
| H6 第一次執行 | 上線日紀錄;之前只能 `replay` | 10、14 |
| 抓資料層只擋 7 個代號 | 改為白名單;到齊檢查排在過濾之前 | 3.2、3.5 |
| 到齊檢查太弱 | 加日期核對與 90% 門檻 | 3.5 |
| 修訂檔的用途 | 只供稽核,計算用原檔 | 3.2 |
| `risk_over_max` | 移出事件,改在報表計算 | 7、9.3 |
| 停損回看根數 | 統一為「截至 t(含 t)最近 n 根」 | 6.3、7 |
| Squeeze、NR7 邊界 | 一律嚴格不等式 | 5 |
| 浮點比較 | `Decimal` 與量化 | 3.3 |
| 欄位與列舉值 | UTC、`code_version`、`terminal_reason`、`tp_level`、拆股比例 | 8 |
| replay 的倖存者偏差 | 報表註明 | 10 |
| 股息跳空 | 披露;階段四處理 | 3.3、12 |
| key 共用額度 | 手動錯開;429 退避 | 3.1 |
| 根目錄 ruff | patterns 自備設定並保持根目錄檢查通過 | 11 |
| 狀態機 1–6 | 建立日不更新;終止後重建的限制;措辭;樞紐取值;同根優先次序;過期邊界 | 6.1 |
| Pocket Pivot 7 | `overlaps_active` 改為只看訊號的 `recent_signal`;規則 P7 | 6.2、0 |
| 結果追蹤 8–14 | 拆股換算項目與次序;進場日延後;`TRACKING`;追蹤範圍;`tp1_reached`;股息披露 | 6.3、6.5、8 |
| 測試補強 | 全部採用 | 11 |
| 步驟次序 | 採用建議次序,重新編號 | 14 |

### v0.2 → v0.3(Claude Code 的覆核與步驟 1 的實測;原文在 `logs/patterns/spec_review_v0.2.md`)

| 項目 | 處理 | 位置 |
|---|---|---|
| H4 餘留:存續候選缺 K 線後「n 根」無法定義 | 「根」改為有 K 線的交易日;納入條件另計 | 2、3.6、5 |
| A 到期日缺 K 線就永不終止 | 到期順延到其後第一個有 K 線的交易日 | 2、6.1、6.3 |
| 拆股換算範圍 | 改為所有未終止的項目 | 6.5 |
| 環境測試 | 加比對根目錄 `.venv` 的套件清單 | 11 |
| B 哨兵與規則 4 的測試矛盾 | 紀錄只寫哨兵編號 | 3.5、11 |
| C FIGI 規則 | 用 `composite_figi`;身分變更只在兩種情況成立 | 3.6 |
| D 量化時機與成交量型別 | 只量化最後結果;成交量用 `Decimal` | 3.3、5 |
| E 白名單用到未來資訊 | `run` 用日期 ≤ t 的快照;第一天略過 90% 門檻 | 3.2、3.5 |
| F 252 天連續的代價 | 暫時保留,記錄缺漏,回補後再定 | 3.6、14 |
| G `enabled_patterns` | 列為例外 | 9.3、6.2 |
| H 上線初期的 `recent_signal` | 填空值;一致性測試由同一天空狀態開始 | 6.2、11 |
| I replay 清單累積 | 只在當天列出 | 10 |
| J 新上市股票的說明 | 改正 | 3.2 |
| 實測:類型代碼 | 白名單定為五種代碼 | 3.2、3.4 |
| 實測:成交量帶小數、狀態 `DELAYED` | 新增定稿實測 | 3.8 |
| 實測:頻率、歷史邊界、端點可用性 | 寫入 | 3.1、3.4 |

### v0.3 → v0.4(Claude Code 2026-11-25 對 v0.3 的覆核)

| 項目 | 處理 | 位置 |
|---|---|---|
| 高:`symbol_key` 在 FIGI 出現時會改變 | 指派後固定,記在識別表;FIGI 只用來比對 | 3.6 |
| 中:代號重用沒有時間限制 | 只在下市日期落在本地 K 線期間內才算;已下市清單每月更新 | 3.1、3.6 |
| 中:設定檔與資料規則矛盾 | 允許唯讀 `patterns/config/` | 11 |
| 中:3.8 可以縮短 | 加第 0 步;說明變動檔數的意義 | 3.8 |
| 低:`OS`、`NYRS`、`GDR` 目前沒有在市代號 | 保留在白名單;註明 | 3.4 |
