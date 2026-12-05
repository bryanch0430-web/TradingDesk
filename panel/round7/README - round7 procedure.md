# 第 7 輪程序(E 起草,2026-12-05)

用戶在 2026-12-05 決定開第 7 輪。範圍小:只處理第 6 輪留下的未決項目(見 `panel/round6/RoleE - round6 report.txt` 第 10 節)。不提出新策略,不做任何測試,不改程式碼、規格或 `CLAUDE.md`。

除下面寫明的之外,沿用 `panel/round6/README - round6 procedure for Claude Code.md` 第 3 至 6 節與 `panel/E_ROLE.md`。

## 1. 次序、通道與每次送出的檔案

次序不可以改:A 要用 F 的回覆;B 要核對 A 的完整規格;D 攻擊 A 與 B。C 今輪沒有參與。

| 次序 | 角色 | 通道 | 任務單 | 附件(全文,依這個次序放在任務單之前或之後,照第 6 輪的做法:背景資料、任務單、附件) |
|---|---|---|---|---|
| 1 | F | `antigravity-cli`(Gemini;空白資料夾) | `task_F_round7.txt` | `00_context_pack.txt` |
| 2 | A | Claude Code 子代理(讀一個由程式合成的資料包) | `task_A_round7.txt` | `00_context_pack.txt`、`round6/RoleA - round5.txt`、`round6/RoleB - round5.txt`、兩份舊的第 6 輪文件、第 6 輪 A、B、C、D、F(三部分)的回覆、第 7 輪 F 的回覆 |
| 3 | B 第 1 部分 | `poe` MCP,`gpt-5.4` | `task_B1_round7.txt` | `00_context_pack.txt`、`round6/RoleB - round5.txt`、第 6 輪 B 的回覆、第 7 輪 A 的回覆 |
| 4 | B 第 2 部分 | `poe` MCP,`gpt-5.4` | `task_B2_round7.txt` | `00_context_pack.txt`、第 6 輪 B、D、F(三部分)的回覆、第 7 輪 F、A 的回覆 |
| 5 | D | Claude Code 子代理(同上) | `task_D_round7.txt` | `00_context_pack.txt`、第 6 輪 D 的回覆、第 7 輪 F、A、B(兩部分)的回覆、`round6/independent review of RoleE - round6.txt`、`round6/RoleE - round6 response to review.txt` |

B 分兩次呼叫的原因:B 要讀 A 的完整規格,單次的輸入與輸出都會比第 6 輪長很多;第 6 輪 Poe 上的長呼叫曾經被切斷並重複扣點。

## 2. 存檔

- 回覆存成 `panel/round7/replies/Role<X> - round7.txt`(B 是 `RoleB - round7 (part 1).txt`、`(part 2).txt`),開頭四行照第 6 輪 README 第 4 節。
- 每次呼叫在 `panel/round7/log.jsonl` 加一行。
- 傳輸錯誤可以重試一次;任何一個角色失敗兩次就停下來告訴用戶。Poe 的呼叫如果失敗,先告訴用戶再決定是否重試(每次失敗都可能扣點)。

## 3. 之後

照 `panel/E_ROLE.md` 第 5 節第 4 至 8 步:E 的整合報告(`RoleE - round7 report.txt`)、最終輸出草稿(以根目錄 v2 為底本,用程式修補)、獨立覆核、E 的回應、Z 解說、提交 `panel/`。

## 4. 已知的偏離(與第 6 輪相同,已在第 6 輪報告披露)

- Claude Code 沒有不帶工具的子代理類型:A、D、覆核者與 Z 都要用讀檔工具讀資料包;工具會自動放入專案的 `CLAUDE.md`。
- F 由 Gemini 代行,與 C 同屬 Google 系。
