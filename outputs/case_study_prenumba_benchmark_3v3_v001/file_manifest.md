# File Manifest — case_study_prenumba_benchmark_3v3_v001

Task: CASE_STUDY_SIM.md evidence item E2 (pre-Numba vs Numba serial 3v3
benchmark). Date 2026-07-06. HEAD `35dd52d`. Version v001. Output type:
benchmark (+ cross-engine comparison support). Classification:
`CURRENT_BENCHMARK_EVIDENCE` — see `authority_status.md`.

## Retained files

| Path | Role |
| --- | --- |
| `summary.md` | Task goal, measured speedups, workload equivalence, finding pointer |
| `commands_run.md` | Exact commands incl. Measure-Command wall times |
| `benchmark_results.md` | Result table (duplicate of summary table for standard filename) |
| `cross_engine_row_comparison.md` | Row-level legacy-vs-numba comparison + 13 outcome-diff rows + authority context; incl. ADDENDUM 2026-07-10 resolving the root cause (v005 dead-taunter correction, full approval chain) |
| `file_manifest.md` | This file |
| `authority_status.md` | Classification declaration |
| `legacy_serial/packet_3v3_run_summary.json` | Legacy engine self-reported timing (201.486472 rows/sec, 35.019721 s) |
| `legacy_serial/config_snapshot.json`, `config_snapshot_hash.txt` | Legacy run config provenance |
| `legacy_serial/packet_3v3_team_summary.csv`, `packet_3v3_module_summary.csv` | Packet catalogs (byte-identical to numba side) |
| `legacy_serial/run_manifest.md`, `packet_integrity_summary.md`, `technical_run_status.md`, `screening_output_notes.md`, `code_diff_summary.md` | Legacy runner standard metadata |
| `numba_serial/packet_3v3_run_summary.json` | Numba self-reported timing (10,414.289775 rows/sec warm, 0.677531 s warm, 0.318922 s compile warmup) |
| `numba_serial/config_snapshot.json`, `config_snapshot_hash.txt` | Numba run config provenance |
| `numba_serial/packet_3v3_team_summary.csv`, `packet_3v3_module_summary.csv` | Packet catalogs (byte-identical to legacy side) |
| `numba_serial/run_manifest.md` | Numba runner standard metadata |

## Deleted after hashing (regenerable via commands_run.md)

| Path | Size (bytes) | SHA-256 |
| --- | ---: | --- |
| `legacy_serial/packet_3v3_battles.csv` | 5,024,460 | `26da34baba6ac087c7daae710b12e0e2a5258ad1003551312249e1445cbb7ab2` |
| `numba_serial/packet_3v3_battles.csv` | 5,623,833 | `80d322c563bd9cdabba92e07042b787cebbbd4299781e656989ee3c4928f52fd` |
| `legacy_serial/packet_3v3_flagged_replays.jsonl` | 2,409,394 | `8e200eb0d06d898f7ba6a4cd9baa3f4665383d0a8fc56343bd50556779d96bf2` |
| `numba_serial/packet_3v3_flagged_replays.jsonl` | 2,472,683 | `1c7d723930c0e5a8eb17588dc78fab933c38e452f9763208586a0298a2fb6258` |

## Retained-catalog hashes (cross-engine identity proof)

| File (both engines) | SHA-256 |
| --- | --- |
| `packet_3v3_team_summary.csv` | `e5c41169faec562d91be9e01e832531db1a9341b86759dc44a03babe2b7b565a` |
| `packet_3v3_module_summary.csv` | `b294478fdb39fc6d2106fa0e5dd618c94be11affbcd6ba2110df6b856605c6f3` |
