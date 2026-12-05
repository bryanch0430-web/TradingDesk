# 專案總覽:S3 事件研究 + patterns 形態觀察清單

> 給 Claude Code 與其他 LLM:開始任何工作前先讀完本檔。
> 本檔是導覽,不是規格。與規格衝突時以規格為準(見第 8 節)。
> 最後更新:2026-12-04(第六版:patterns 已上線、本機介面已建立、美股 23/5 交易的影響)。由整合主席 E 維護。
> 2026-12-05 補充:新增第 10 節(`panel/` 與 E 工作階段)。其餘內容未更新。
> 狀態會過期:S3 進度以 `reports/stage1_progress_2026-11-14.md` 為準。

## 1. 這個 Repo 是什麼

兩條互相獨立的工作線,放在同一個 Repo:

| | S3(事件研究) | patterns(形態觀察清單) |
|---|---|---|
| 目的 | 檢驗一個預先登記的假設:CPI / 就業報告公佈日,QQQ 開市跳空的當日延續 | 每日美股收盤後掃描,列出可量化形態的候選,並計算停損與目標價 |
| 性質 | 研究協議加前瞻 paper 程序,不是實盤策略 | 觀察清單工具;之後累積前瞻日誌才做驗證 |
| 規格 | `FINAL OUTPUT v2 - S3 research protocol and Claude Code task list.txt`(已凍結) | `PATTERNS_SPEC.md` v1.0(已核准,定義參數 `v1` 已凍結) |
| 狀態 | 階段一完成;階段二至四未解鎖 | 2026-11-30 上線,每個交易日手動執行 `run` |
| 下單 | 只有 paper 帳戶的流程演練 | 永不下單 |

兩條線之間沒有任何資料或邏輯往來。patterns 不是 S3 的濾網,S3 也不使用任何形態訊號。

另有一個只在本機執行的唯讀介面(`s3api/`、`patternsapi/`、`frontend/`),只顯示兩條線的狀態,不下單、不做新計算。

## 2. 目前狀態(2026-12-04)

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
- 規格 v1.0 已核准;2026-11-30 上線;每個交易日手動執行 `run`(台北下午;必須在下一個交易日紐約 09:30 之前完成,事件才算前瞻)。
- 已處理的交易日:11-30、12-01、12-02。上線日 11-30 的 53 筆事件因為第一次 `run` 晚了一天而標為 `late`,不納入日後驗證。
- 3.8 的更正監察至今沒有發現任何一筆資料被更正(已比對 11-24、11-25、11-27)。
- 階段二(排程、通知)未開始,要另寫規格。

### 美股 23/5 交易(紐約時間 2026-12-06 21:00 起)
E 於 2026-12-04 查證(來源:Nasdaq 23/5 資訊頁、Massive 部落格公告):
- Nasdaq 與 NYSE Arca 加開 21:00 至 04:00 的夜盤(週日至週四)。正常時段 09:30 至 16:00 與開市、收市競價不變。夜盤成交算入下一個交易日。
- Massive 的日線:開高低收仍只計正常時段;日成交量改為計入全部 23 小時;日線時間戳 `t` 由午夜改為「對應交易日」,確切數值尚未公佈;12-07 之前的資料不改。
- **對 patterns(要處理):**
  - `patterns_core/grouped.py` 的到齊檢查以 `t` 的紐約日期核對。新的 `t` 若落在前一晚,所有交易日都會被判為 `DATA_NOT_READY`,`run` 會停住。處理 12-07 這個交易日之前要先修正(只改資料層,不改定義)。
  - 成交量口徑由 12-07 起改變,影響 `vol_ratio`、`vol_dryup` 與 Pocket Pivot 的比較,之後約 50 個交易日新舊口徑混在同一個回看視窗內。定義 `v1` 不改;日後驗證要以這一天分段。
- **對 S3(未評估):** 前瞻確認期會全部落在 23/5 之下,開發樣本全部在之前。是否影響假設與 σ_g 的口徑,要由 A、B 判斷;yfinance、Nasdaq 網站與 IBKR 的日線口徑有沒有變,要由 F 查證。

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

1. **每個交易日:** 台北下午執行 patterns 的 `run`,當晚 22:30(夏令時間 21:30)之前完成。
2. **處理 12-07 這個交易日之前:** 依 Massive 公佈的新 `t` 值修正 patterns 的到齊檢查,補測試(見第 2 節)。
3. **本機介面:** 處理 `reports/review_report_local_app_2026-12-04_E.md` 的 HIGH 與 MEDIUM 項目。
4. **S3:** 用戶把以下事項交給 A、B:官方競價價來源摘要、paper 競價單的結果(MOO 與 MOC 都被接受並成交,與原先「paper 不支援競價單」的假設不同)、23/5 交易的影響。另欠 A 的第 6 輪修訂(C2 / C3)、佣金方案、IBKR 截單偏移。
5. **patterns 階段二**(排程、通知):另寫規格,用戶核准後才做。

## 4. 目錄結構與職責

```text
repo/
├── CLAUDE.md                 本檔
├── PATTERNS_SPEC.md          patterns 規格 v1.0(已核准)
├── .gitattributes            `* -text`:checkout 時不改動任何位元組
├── FINAL OUTPUT v2 - ...txt  S3 規格(唯讀)
├── START HERE - ...txt       S3 開工提示(唯讀)
├── pyproject.toml            S3 的專案設定
├── requirements.lock         S3 的鎖定檔
├── s3/                       S3 後端套件
├── scripts/                  S3 腳本
├── tests/                    S3 測試
├── reports/                  S3 報告;另有本機介面的審閱說明與審閱報告
├── logs/                     S3 審計紀錄、雜湊清單與執行輸出
├── data/raw|cleaned|forward  S3 資料(不進 git)
│
├── patterns/                 形態後端:偵測、參數、風險計算、掃描、指令列
├── patterns/tests/           形態測試(含隔離規則的檢查)
├── patterns/pyproject.toml   形態自己的設定;不動根目錄的設定
├── data/patterns/            形態自己的價格快取、事件日誌與報表(不進 git)
├── logs/patterns/            形態自己的執行紀錄(進 git)
│
├── s3api/                    S3 唯讀狀態 API(127.0.0.1:8001;自己的 .venv 與鎖定檔)
├── patternsapi/              patterns 唯讀 API(127.0.0.1:8002;自己的 .venv 與鎖定檔)
├── frontend/                 共用介面(React + Vite,127.0.0.1:5173),以分頁呈現兩條線
├── start_app.ps1             一鍵啟動三個服務
└── .claude/launch.json       預覽設定
```

| 區塊 | 職責 | 不做的事 |
|---|---|---|
| S3 後端 | 依凍結規格做資料、事件表、成本、推論、paper 流程 | 不讀寫 patterns 的任何東西 |
| patterns 後端 | 收盤後掃描、產生候選、計算停損與目標、寫事件日誌 | 不下單;不連 IBKR;不讀寫 S3 的任何東西 |
| s3api | 把 S3 的流程狀態以唯讀 API 提供給介面;每個回應經 `s3/guard.py` | 不寫入;不連 IBKR;不輸出價格、回報、盈虧;不匯入 patterns |
| patternsapi | 把現有的觀察清單報表與執行紀錄以唯讀 API 提供給介面 | 不做新計算;不寫入;不連網路;不輸出結果欄位;不匯入 `s3` |
| frontend | 顯示兩個 API 回傳的內容 | 不含業務邏輯;不直接讀資料檔;不以市場數值做任何計算 |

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
- 同一個 Repo;後端分開;前端整合,以分頁呈現。S3 現有程式碼留在根目錄,不搬動。
- 第 6 節七條規則,以及它們的強制方式(細節在 patterns 規格第 11 節)。
- patterns 是觀察清單與風險計算工具,以前瞻日誌做日後驗證;與交易執行分開。
- patterns 的規格 v1.0、定義參數 `v1`、試行標的池、免費的 Massive Basic 方案、上線日 2026-11-30(細節見 `PATTERNS_SPEC.md`)。
- patterns、s3api、patternsapi 各用自己的虛擬環境與鎖定檔;根目錄的 `.venv` 與 `requirements.lock` 只屬於 S3。
- 本機介面的技術選型:FastAPI 加 React(Vite)(2026-12-03)。
- S3 的 paper 落單腳本改連 IB Gateway 的 paper 埠(2026-11-26;IBHK 帳戶的 TWS 閒置會上鎖)。
- S3 不訂閱 Massive Developer(2026-11-15 的決定,上限每月 USD 20)。

### 待用戶確認或待處理(未確認前不要自行選擇)
1. **本機介面審閱的後續:** `reports/review_report_local_app_2026-12-04_E.md` 內各項要不要修、次序如何。
2. **23/5 交易:** patterns 到齊檢查的修正方式(等 Massive 公佈新的 `t` 值);S3 部分等 A、B、F。
3. **patterns 階段二:** 排程、通知(含 Telegram)要另寫規格。
4. **patterns 試行標的池是否切換到 `universe_v2`:** 只可以切換一次,由用戶決定時間。
5. **S3 階段二的前置條件:** 佣金方案、IBKR 截單偏移、B 對官方競價價來源的裁決、A 對 C2 / C3 的鎖定。
6. **向 B 備案:** patterns 規則 P5 與公佈日輸出的問題(見 patterns 規格第 13 節第 8 項),尚未交給 B。

## 8. 文件優先次序

- **S3:** S3 規格 > 進度報告內記錄的用戶答覆 > 本檔。
- **patterns:** `PATTERNS_SPEC.md`(核准之後)> 本檔。隔離規則以本檔第 6 節為準。
- 規格沒寫或標示待定的地方,停下來問用戶,不要自己選。

## 9. 工作方式

- 開工前先用幾句話說明你理解的範圍與步驟,等用戶確認。
- S3 的檢查:`pytest`(目前 49 個測試)與 `ruff check`,用根目錄的 `.venv` 執行。跑 `pytest` 不要加 `-I`(會找不到 `s3` 套件)。各 API 與 patterns 的測試指令見第 2 節與審閱說明。
- 本檔內容有變動(狀態、決定、目錄)時,提醒用戶更新,不要自行改寫第 6、7 節。

## 10. 多角色審議(`panel/`)與 E 工作階段

- `panel/` 存放多角色審議的任務單、各角色回覆原文與整合主席 E 的報告。
- 自 2026-12-05 起,E 由 Claude Code 的工作階段兼任(用戶決定;模型 Fable)。規則與交接在 `panel/E_ROLE.md`。
- 用戶說「以 E 身份」時進入 **E 模式**:只可以寫入 `panel/`,不寫程式、不跑測試、不讀 `data/`,不代任何角色作答。
- **實作模式**下不可以修改 `panel/` 內的任何檔案。兩種模式的切換要由用戶說出。
- E 的每份整合報告與最終輸出草稿,都要由 E 自行開一個全新、獨立的子代理覆核一次;覆核結果原文存檔,未有共識的項目交用戶決定。
- 對用戶的回覆與報告一律用繁體中文。
- E 的報告不等於解鎖:S3 任何階段的測試都要等用戶核准,而且佣金方案要先確認。
