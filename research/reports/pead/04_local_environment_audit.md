# 04 Local environment audit

Agents D1, D2; checked by V_local: 18 of 18 claims upheld. Evidence: `research/agents/{D1_livefiles,D2_swing,V_local}/REPORT.md`.

## "live files untouched: False"
**False alarm.** The message came from a one-off script of 2026-12-28 00:51 (Taipei) that compared size and time of three desk database files.
Opening an SQLite database read-only touches its helper file `desk.db-shm`; the script then saw a new time. The effect was reproduced on a made-up database.
`desk.db` and its log kept size and time from 2026-12-25. No code file was in the check. Production code equals git HEAD except for one comment line in `start_app.ps1`.
What cannot be proven: that the database content was identical, because no hash was taken before the run.

## Swing test V1 and V2, recomputed with separate code
| | Published | Recomputed |
|---|---|---|
| V1 | 79 trades, +0.33% before cost, t 1.39 | +0.3328%, t 1.388 |
| V2 | 78 trades, +0.27%, t 1.13 | +0.2720%, t 1.128 |
| V1 after commission | -0.58% | -0.5838% |

- Neither passes the gate (t of 1.65).
- The -0.58% belongs to positions of USD 64 to 319, **not** to HK$10,000 positions. On the same trades at USD 1,280 the commission would be 0.16%, not 1.15%.
- V1 minus V2 is small against its noise: the choice between them is not supported by the data.

## Protection of live files in this project
Hashes of 383 tracked files (event_desk, s3, scripts, tests, patterns, APIs, frontend, configuration) and 2 untracked files were taken before the work and are compared at the end.
All work is in a separate worktree. No program of the desk was started and no broker was contacted.
