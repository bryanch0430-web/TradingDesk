# D1: what "live files untouched: False" meant

Checked 2026-12-28, read only. M = `C:/Users/Bryan/Documents/S3-event-research`.
Transcript T = `C:/Users/Bryan/.claude/projects/C--Users-Bryan-Documents-S3-event-research/b7652f34-f947-4651-9194-b648cfcf02ad.jsonl`.
Times are Taipei (UTC+8) unless marked Z.
Everything below is CONFIRMED (I read the source or ran the code) unless it is marked UNCONFIRMED.

## Conclusion

The warning was a false alarm caused by the check itself. A test script opened the desk's database read-only, and that
alone makes SQLite touch its helper file `desk.db-shm`. The script then compared file times and reported a change.
The database file and its write-ahead log kept their size and time from 2026-12-25. No code file was part of the check.
Production code in the main checkout is byte-for-byte what git has, except one comment line in `start_app.ps1`.

## 1. Where the text comes from (CONFIRMED)

- A one-off script, `C:/Users/Bryan/AppData/Local/Temp/claude/s/989131402931/scratchpad/mine/rehearse.py`, written and
  run once at T:322 (2026-12-27T16:50:50Z). It printed the line at T:331 (16:51:04Z).
- Its job was "step 0" of the swing plan: rehearse the fee command `set_fees` on a copy of the desk database. It imported
  code from the `desk-practice-fees` worktree and read `M/data/desk/desk.db`.
- It is not a repository script. A text search of the main checkout, `swing-research` and `desk-practice-fees` finished with
  no match. Across all local branches only `research/NEXT_ACTIONS.md` and `research/RESEARCH_STATUS.md` on `research/pead`
  contain the text, and they only list the warning as an open question.

The check (lines 7, 8 and 32 of the script):

    def sig(): return {p.name: (p.stat().st_size, p.stat().st_mtime_ns) for p in live.parent.glob("desk.db*")}
    before = sig()
    ...
    print("live files untouched:", sig() == before)

It hashes nothing. It compares size and modified time of three files: `desk.db`, `desk.db-shm`, `desk.db-wal`.

## 2. Which file changed

| File | Modified, seen right after the run (T:351) | Now | In the 00:50:50-00:51:04 window? |
|---|---|---|---|
| `desk.db` | 12-25 17:46:37.2565, 13,299,712 bytes | same | no |
| `desk.db-wal` | 12-25 17:55:50.1895, 4,231,272 bytes | same | no |
| `desk.db-shm` | **12-28 00:51:02.0536**, 32,768 bytes | 12-28 01:21:11.7371, 32,768 bytes | **yes** |

- CONFIRMED: only `-shm` has a time inside the run. All three files were created before the run (12-08 and 12-16), so no
  file appeared either.
- `-shm` is SQLite's rebuildable index of the log and holds no trades or settings of its own (UNCONFIRMED here: general
  SQLite knowledge, not looked up).
- The later time, 01:21:11, matches a later read-only open by the same session: T:1019 was issued at 17:21:09.3Z with
  `mode=ro`, and the file time is 17:21:11.7Z. T:996 did the same 37 seconds earlier. The link is by timing.

## 3. Cause

| Possible cause | Verdict |
|---|---|
| Read-only open by the script itself | **Yes.** Timing fits, and it reproduces (below) |
| Running desk writing its output | No. The process list 13 seconds later (T:355) shows no desk worker or API. The database was last written on 12-25 |
| Desk tests running at the same time | No. Four `pytest` runs were active (T:286, T:355), but `event_desk/tests/conftest.py:61-95` sends every test to a temporary database, and no test file names the live one |
| Content edit of the database | No sign: size and time unchanged. There is no hash from before the run, so "content identical" cannot be proven |
| Line endings | No. The check never looked at a text file, and `.gitattributes` has `* -text` |
| Code edit | No. No code file was in the check |

Reproduction (CONFIRMED, `repro_shm.py`, synthetic database, same Python as the original run, SQLite 3.45.3). The
database is left as a killed program leaves it, with old file times:

| Trial | "live files untouched" | `desk.db` | `-wal` | `-shm` |
|---|---|---|---|---|
| nothing opened | True | same | same | same |
| `mode=ro` + backup, as in the original | **False** | same | same | time and content changed |
| `mode=ro` again | **False** | same | same | time changed only |
| `immutable=1` | True | same | same | same |

`immutable=1` is not a fix: it ignored the log and read 5,000 of 10,000 rows.
A better check hashes `desk.db` and `desk.db-wal` before and after, and reports `-shm` separately.

The original session reached the same answer in its own notes ("only `-shm` changed", T:858). The later session that
listed the item as unresolved had no access to this machine.

## 4. Production code against git (CONFIRMED)

`blobcheck.sh` hashes every tracked file with no line-ending filter and compares it with HEAD. It ignores timestamps.

| Checkout | Commit | Result |
|---|---|---|
| Main checkout, `event_desk/` | 40fc1ca | 169 of 169 identical |
| Main checkout, `s3/` | 40fc1ca | 13 of 13 identical |
| Main checkout, `patterns/` | 40fc1ca | 64 of 64 identical |
| Main checkout, `scripts/` | 40fc1ca | 17 of 17 identical |
| Main checkout, start and shutdown scripts | 40fc1ca | 5 of 6 identical; `start_app.ps1` differs |
| Main checkout, all tracked files | 40fc1ca | 605 of 610 identical; the 5 known files differ |
| `swing-research`, production paths | 410b080 | 381 of 381 identical |
| `desk-practice-fees`, production paths | a145067 | 383 of 383 identical |

- The main checkout is on `event-desk/ai-trigger-v5`. `git diff main HEAD` on production paths is empty, so the desk's
  code equals local `main` and the local copy of `origin/main` (bb880bb). I did not contact GitHub.
- No tracked file is hidden from git with an assume-unchanged or skip-worktree flag.
- No file in the production folders or start scripts has a modified time after 2026-12-28 00:00.
- Two untracked scripts sit in `scripts/`: `s3_h0_dev_gate.py` and `s7b_power_synthetic.py`. Both match the hashes
  recorded in the audit log on 2026-12-06Z, so they have not changed since they ran.
- Five old `agent-*` worktrees hold 13 uncommitted `event_desk` files from 2026-12-10. Each is an exact copy of content
  already committed on `main` in 2e6dedd. They are leftovers and the desk does not use them.

## 5. The five modified files in the main checkout

All were last modified between 12-07 and 12-15, well before the warning. Nothing was reverted.

| File | Modified | What changed |
|---|---|---|
| `start_app.ps1` | 12-10 | One comment line: the example path now says `market-lab`. No effect on behaviour |
| `CLAUDE.md` | 12-10 | A dated note on the renames to `market-lab` and `event_desk`, and the folder tree in section 4 |
| `.claude/launch.json` | 12-15 | Two Python paths now point to `Documents/market-lab/...`; two preview entries added (ports 8013, 5174) |
| `logs/freeze_archive_sha256.txt` | 12-07 | One line added: the hash of `s3_h0_dev_ledger.csv`. No old line changed |
| `logs/trial_and_data_access_log.jsonl` | 12-07 | Three lines added: a synthetic power run, the H0 pre-registration seal, and the H0 development run. No old line changed |

Two things for the user to decide:

1. **`launch.json` points to a folder that does not exist.** `C:/Users/Bryan/Documents/market-lab` is absent, so the
   `s3api` and `patternsapi` preview entries cannot find Python. I did not start them. The desk's start scripts are not affected.
2. **S3 audit records are not in git.** The added log lines, the hash line, the H0 pre-registration, its result file and the
   two scripts have been uncommitted since 12-07. The log says that run was the first contact with post-event returns
   and followed a user decision. I did not verify that decision. The pre-registration, the result file and `s3_h0_dev_gate.py` are on no
   branch of this repository (`git log --all`); I do not know whether another backup exists.

The recorded `s3` package hash changed between the 12-03 and 12-06 log lines (d883055b... to 475f81e3...). Two commits to
`s3/` on 12-03 and 12-04 (5d1c48e, 0f0df86) fall in between, and the hash of today's `s3/` equals the later value.

Untracked reports and documents (12-07 to 12-20): `Astra-6.3.md`, `transfer.md`, four `docs/system_architecture_*` files,
`reports/eod_exit_review_brief_2026-12-20.md`, `reports/h0_*`, `reports/s7b_power_synthetic.json`, and `logs/desk/`.

## 6. Limits, and things I must disclose

- **Recent single-stock numbers seen by accident (protocol rule 3).** The old session's output next to the warning held a
  stock-screen table. I saw recent prices for PBF, AAP, PARR, VSH and NCLH, volatility and liquidity statistics for AA, SM,
  YPF, CVI, BLDR, GL, ETSY and RNG, and statistic rows for XYZ and TSLA. I carried on instead of stopping at once.
  No earnings date and no post-earnings return was among them, and I used none of it.
  The exact figures are in `PRICES_SEEN_do_not_open.txt`, kept apart so this report is safe to read. The same table is in T
  (T:324, T:333 and nearby) and in the harness copy
  `C:/Users/Bryan/.claude/projects/C--Users-Bryan-Documents-S3-event-research/ec30dd5b-beae-4544-b716-5dfd3d3c7cc3/tool-results/bb7rz4sti.txt`.
  Other agents should not open these.
- I did not open the live `desk.db`, because that would touch `-shm` again. My final file listing shows it still at 01:21:11.
- I briefly wrote two text files to `/tmp`, outside my allowed folders, and deleted them.
- Not checked: contents of the desk database; ignored files such as `data/desk/.env`; Excel workbooks; the H0 result file and
  ledger (they hold QQQ returns); the other archived hashes in `freeze_archive_sha256.txt`; the state of GitHub.
- Today I found no desk process, and nothing on ports 8001, 8002, 8003 or 5173. IB Gateway is running on port 4002; I did not connect.
- The original process list was filtered by command line, so "no desk process" means none matched that filter.

## 7. Files in this folder

- `repro_shm.py`: the reproduction. `blobcheck.sh`: the git comparison.
- `show_lines.py`, `calls_between.py`: transcript readers. `PRICES_SEEN_do_not_open.txt`: the rule 3 record.
- Synthetic database: `C:/Users/Bryan/Documents/S3-event-research/.claude/worktrees/pead/data/research/agents/D1_livefiles/synthetic/`.
