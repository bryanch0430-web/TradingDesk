# 專案總覽:S3 事件研究 + patterns 形態觀察清單

> 給 Claude Code 與其他 LLM:開始任何工作前先讀完本檔。
> 本檔是導覽,不是規格。與規格衝突時以規格為準(見第 8 節)。
> 最後更新:2026-11-25(第五版:patterns 規格的版本改為以規格檔內為準)。由整合主席 E 起草,用戶審閱中。
> 狀態會過期:S3 進度以 `reports/stage1_progress_2026-11-14.md` 為準。

## 1. 這個 Repo 是什麼

兩條互相獨立的工作線,放在同一個 Repo:

| | S3(事件研究) | patterns(形態觀察清單) |
|---|---|---|
| 目的 | 檢驗一個預先登記的假設:CPI / 就業報告公佈日,QQQ 開市跳空的當日延續 | 每日美股收盤後掃描,列出可量化形態的候選,並計算停損與目標價 |
| 性質 | 研究協議加前瞻 paper 程序,不是實盤策略 | 觀察清單工具;之後累積前瞻日誌才做驗證 |
| 規格 | `FINAL OUTPUT v2 - S3 research protocol and Claude Code task list.txt`(已凍結) | `PATTERNS_SPEC.md`(草稿,未核准;版本見檔內) |
| 狀態 | 階段一進行中 | 未開始,**不得實作** |
| 下單 | 只有 paper 帳戶的流程演練 | 永不下單 |

兩條線之間沒有任何資料或邏輯往來。patterns 不是 S3 的濾網,S3 也不使用任何形態訊號。

## 2. 目前狀態(2026-11-25)

### S3
- **階段一已完成:** 公佈日曆、QQQ 日線清洗、C4 凍結、C1 描述、歷史事件清單(不含回報)、成本 / 月度 / 推論 / 外層校準的程式與測試(`pytest` 49 個通過)。
- **等待中:**
  - 官方競價價來源:尚未選定。摘要已寫好(`reports/official_price_source_summary_for_B_2026-11-15.md`),待用戶轉交 B 裁決。
  - C2 / C3:只有程式,未用真數據跑;等 A 鎖定參數。`stop_slippage` 未封存。
  - IBKR 截單偏移、佣金方案:未確認。
- **Paper 競價單測試已完成:** 開市競價單(MOO,2026-11-16)與收市競價單(MOC,2026-11-30)都被接受並成交,沒有被拒。
  - MOC 經 IB Gateway paper 埠 4002 以排程送出;2026-12-03 唯讀核對,paper QQQ 持倉為 0、無未成交單。
  - 對帳排程沒有執行,所以腳本沒有記錄 MOC 的成交價與時間。
  - 2026-11-18 與 2026-11-25 的排程在落單前就失敗(TWS 登出 / 上鎖),沒有送出任何訂單。
  - 落單腳本預設改連 IB Gateway paper 埠 4002(`f7277de`)。細節見進度報告。
- **已確認:** 開戶實體是 Interactive Brokers Hong Kong(用戶 2026-11-15)。
- **階段二、三、四:未解鎖,不得執行。**

### patterns
- 規格 v1.0 已核准;2026-11-30 上線;每個交易日手動執行 run。
- 草稿第 13 節列出依 E 的建議先行採用的決定;用戶核准前可以改。

### frontend
- 技術選型(用戶 2026-12-03):FastAPI 後端加 React(Vite)前端。
- **S3 狀態 API:**`s3api/`,用自己的虛擬環境 `s3api/.venv` 與 `s3api/requirements.lock`,不動根目錄 `.venv`。
  - 只綁定 127.0.0.1:8001,唯讀。
  - 端點:`/api/s3/calendar`、`/api/s3/checklist`、`/api/s3/audit`、`/api/s3/paper`。
  - 每個回應經 `s3.guard.check_api_payload`。
  - Paper 狀態只查埠是否監聽,不連 IBKR。
  - 測試:`s3api\.venv\Scripts\python.exe -m pytest s3api\tests`。
- **patterns 唯讀 API:**`patternsapi/`(在 `patterns/` 之外,不會令 `patterns run` 因未 commit 改動而拒絕執行)。
  - 用自己的虛擬環境 `patternsapi/.venv` 與 `patternsapi/requirements.lock`。
  - 只綁定 127.0.0.1:8002。
  - 端點:`/api/patterns/watchlist`(讀現有 `watchlist_<date>.csv`,不做新計算)、`/api/patterns/status`(run 紀錄、上線日、事件日誌行數)。
  - 重用 `patterns_core` 的 `COLUMNS`、`REFERENCE_NOTE`、`RESULT_FIELDS` 與排除清單;輸出閘門擋結果欄位與排除代號;不匯入 `s3`。
  - 測試:`patternsapi\.venv\Scripts\python.exe -m pytest patternsapi\tests -o addopts=""`。
- **前端:**`frontend/`(React + Vite,dev 在 127.0.0.1:5173,proxy `/api/s3` → 8001、`/api/patterns` → 8002)。
  - S3 分頁:公佈日曆、階段一檢查清單、審計紀錄、Paper 測試狀態。
  - patterns 分頁:觀察清單(按組別,2R / 3R 與 8% 標示為算術參考),以及執行狀態。
- 一鍵啟動:`powershell -ExecutionPolicy Bypass -File start_app.ps1`(開三個服務並打開瀏覽器);預覽設定在 `.claude/launch.json`。

### Git
- 分支 `main`;第一次 commit 是 `ddcd1eb`(2026-11-25,61 個檔案)。沒有 remote,未推送。
- `data/` 不進 git,完整性靠 `logs/` 內的 SHA-256 清單。

## 3. 接下來的工作(依序)

1. S3 依自己的規格繼續:完成 MOC 測試,等 A、B 回覆。
2. 用戶回覆第 7 節的待確認事項。
3. 用戶審閱並核准 `PATTERNS_SPEC.md`。
4. 實作 patterns 第一階段(基礎元件、三個偵測器、風險計算、事件日誌)。
5. patterns 有輸出之後,才建 frontend。

## 4. 目錄結構與職責

```text
repo/
├── CLAUDE.md                 本檔
├── PATTERNS_SPEC.md          patterns 規格(草稿,未核准)
├── .gitattributes            `* -text`:checkout 時不改動任何位元組
├── FINAL OUTPUT v2 - ...txt  S3 規格(唯讀)
├── START HERE - ...txt       S3 開工提示(唯讀)
├── pyproject.toml            S3 的專案設定(現有)
├── requirements.lock         S3 的鎖定檔(現有)
├── s3/                       S3 後端套件(現有)
├── scripts/                  S3 腳本(現有)
├── tests/                    S3 測試(現有)
├── reports/                  S3 報告(現有)
├── logs/                     S3 審計紀錄、雜湊清單與執行輸出(現有)
├── data/raw|cleaned|forward  S3 資料(現有;不進 git)
│
├── patterns/                 [新] 形態後端:偵測、參數、風險計算、掃描、自己的 API
├── patterns/tests/           [新] 形態測試(含隔離規則的檢查)
├── patterns/pyproject.toml   [新] 形態自己的設定;不動根目錄的設定
├── data/patterns/            [新] 形態自己的價格快取與事件日誌
├── logs/patterns/            [新] 形態自己的執行紀錄
└── frontend/                 [新] 共用介面,以分頁呈現兩條線
```

| 區塊 | 職責 | 不做的事 |
|---|---|---|
| S3 後端 | 依凍結規格做資料、事件表、成本、推論、paper 流程 | 不讀寫 patterns 的任何東西 |
| patterns 後端 | 收盤後掃描、產生候選、計算停損與目標、寫事件日誌 | 不下單;不連 IBKR;不讀寫 S3 的任何東西 |
| frontend | 顯示兩個後端 API 回傳的內容 | 不含業務邏輯;不直接讀資料檔 |

S3 現有程式碼目前在根目錄的 `s3/`、`scripts/`、`tests/`。是否搬到 `s3/backend/` 尚未決定;決定之前不要搬動(審計紀錄與雜湊清單記錄的是現有路徑)。

## 5. 前端如何整合兩個後端

- 兩個後端各自是獨立的服務,各有自己的 API:`/api/s3/*` 與 `/api/patterns/*`。
- 前端每個分頁只呼叫自己那條線的 API。兩個後端之間不互相呼叫。
- 服務只綁定本機(`127.0.0.1`)。
- **S3 分頁只能顯示流程狀態**(日曆、檢查項目、紀錄),不得顯示任何回報、盈虧或累計結果。S3 的任何 API 輸出都必須經過 `s3/guard.py`。
- **patterns 分頁**顯示候選清單、階段、樞紐價、停損、目標價。2R / 3R 目標與預設風險上限只是算術參考,介面要如此標示。

## 6. 隔離規則(硬性)

1. **不互相匯入。** `patterns` 不得匯入 `s3` 的任何模組,反之亦然。要有一個測試強制檢查。
2. **資料分開。** patterns 只讀寫 `data/patterns/` 與 `logs/patterns/`,完全不讀 S3 的資料檔。另可唯讀自己的 patterns/config/。
3. **環境分開。** patterns 用自己的虛擬環境與鎖定檔。不得更改根目錄的 `requirements.lock` 與 `.venv`(S3 的可重現性依賴它們)。
4. **公佈日規則全 Repo 適用。** 不得計算、輸出、列印或繪出 CPI / 就業報告公佈日 QQQ 在 09:30 之後的回報、最高、最低、收盤價,或隔日可反推收盤的欄位。
   - 落實方式:S3 進行期間,patterns 的標的池排除 QQQ 及 Nasdaq-100 連結產品(至少 QQQ、TQQQ、SQQQ),並以測試強制。
5. **patterns 不碰交易。** 不連 TWS / IB Gateway,不送任何訂單(包含 paper)。
6. **時點規則。** 偵測器在第 t 根 K 線只能用到 t 為止的資料,不得重畫過去的轉折點。
7. **密鑰。** API key 與 Telegram token 只放環境變數,不寫入檔案、紀錄或輸出。

### 不得修改的既有內容
- `FINAL OUTPUT v2 - ...txt` 與 `START HERE - ...txt`。
- `data/raw/`、`data/cleaned/`、`data/forward/` 內的所有檔案。
- `logs/` 根層的 S3 紀錄:`trial_and_data_access_log.jsonl`、`raw_download_manifest.jsonl`、`freeze_archive_sha256.txt`、`env_manifest.json`。
- `s3/`、`scripts/`、`tests/` 的行為。為 patterns 工作時不得改動;S3 的全部測試必須原樣通過。
- S3 的規則 R1 至 R7(見 S3 規格第 3 節)繼續適用於 S3 的所有工作。

共用檔案(`pyproject.toml`、`.gitignore`)只可以新增內容,並且要先告知用戶。

## 7. 已確定與待確認

### 已確定(用戶已同意)
- 同一個 Repo;後端分開;前端整合,以分頁呈現。
- 形態後端的資料夾名稱是 `patterns/`。
- 第 6 節規則 1、2、3、4 的原則。
- patterns 先是觀察清單與風險計算工具,之後才以前瞻日誌做驗證;與交易執行分開。
- 時點規則;參數分為「操作設定」(可在介面調整)與「定義參數」(有版本,每個預設組鎖定)。
- 第一次 git commit 已完成(`ddcd1eb`,分支 `main`);已加 `.gitattributes`(`319c4e2`)。
- patterns 用獨立虛擬環境 `patterns/.venv` 與自己的鎖定檔;Python 3.13 加 pip,與 S3 相同(2026-11-25)。
- patterns 的測試設定放 `patterns/pyproject.toml`;隔離檢查全部放 `patterns/tests/`,不加進 S3 的 `tests/`(2026-11-25)。
- 第 6 節七條規則的強制方式採用 Claude Code 2026-11-25 提出的做法,細節寫進 patterns 規格。
- 第一批偵測器:Flat Base、Pocket Pivot、NR7 / Squeeze。VCP 之後以基礎元件組合而成。Cup & Handle 延後。
- 每日美股收盤後批次掃描。
- S3 不訂閱 Massive Developer(2026-11-15 的決定,上限每月 USD 20)。

### 待用戶確認(未確認前不要自行選擇)
1. **標的池:** 規則與門檻(E 建議:美國上市普通股與 ADR、股價 ≥ USD 10、50 日平均成交額門檻先高後低),以及排除清單的完整內容。
2. **Massive 方案:** E 建議先用免費 Basic,有需要才升級。
3. **S3 程式碼是否搬到 `s3/backend/`:** E 建議階段一收尾前不搬。
4. **frontend:** 技術選型;S3 分頁具體顯示什麼。
5. **patterns 計畫的六項修訂(E 提出,用戶未回覆):**
   - 事件日誌提前到第一階段,並加入 `FAILED`、`EXPIRED` 狀態。
   - `max_risk_pct` 只標示,不移動停損。
   - NR7 / Squeeze 作為標籤;Pocket Pivot 用獨立的單步事件。
   - 現在就列出全部定義參數。
   - 記錄突破後次日開盤價與據此重算的風險。
   - 排程以紐約時間為準。
6. **Telegram 通知**是否納入第一版。

### 開工前要在 patterns 規格內決定的技術事項(Claude Code 2026-11-25 提出)
1. **公佈日的成分股收盤價:** 個股收盤價加權後可大致反推 QQQ。E 建議:patterns 不計算、不輸出任何跨標的按日彙總的數值(指數回報、市場寬度等);並回報 B 備案。
2. **基準與標的類型:** E 建議第一階段不做相對強弱與大盤濾網,標的池只含普通股與 ADR,不含任何 ETF。
3. **Massive API key:** E 建議 patterns 用自己的環境變數名,值可以與 S3 相同;回補歷史時避開 S3 的下載。
4. **事件日誌的完整性:** E 建議不進 git,比照 S3 把 SHA-256 記在 `logs/patterns/`。
5. **價格調整:** E 建議本地存未調整價,另外套用拆股;不做股息調整。

## 8. 文件優先次序

- **S3:** S3 規格 > 進度報告內記錄的用戶答覆 > 本檔。
- **patterns:** `PATTERNS_SPEC.md`(核准之後)> 本檔。隔離規則以本檔第 6 節為準。
- 規格沒寫或標示待定的地方,停下來問用戶,不要自己選。

## 9. 工作方式

- 開工前先用幾句話說明你理解的範圍與步驟,等用戶確認。
- S3 的檢查:`pytest`(39 個測試)與 `ruff check`,用根目錄的 `.venv` 執行。跑 `pytest` 不要加 `-I`(會找不到 `s3` 套件)。
- 本檔內容有變動(狀態、決定、目錄)時,提醒用戶更新,不要自行改寫第 6、7 節。
