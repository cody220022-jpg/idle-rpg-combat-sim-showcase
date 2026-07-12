# Case-Study Pre-Numba Benchmark (E2): Legacy Engine vs Numba Core, Serial 3v3

- Date: 2026-07-06. Repo HEAD at run time: `35dd52d` (master).
- Task goal: execute evidence item **E2 of `CASE_STUDY_SIM.md`** exactly as
  written — measure the previously-unrecorded pre-Numba vs Numba speedup on
  the SAME current 7,056-row 3v3 packet, same 1,000-tick cap (the legacy cap
  is hard-fixed at 1000), both serial (workers=1). Machine otherwise idle.
- Version: v001. Output type: benchmark. Classification:
  `CURRENT_BENCHMARK_EVIDENCE` (performance-only; see `authority_status.md`).

## Measured result

| Engine | Command target | Engine-reported throughput | Engine-reported elapsed | Total wall (Measure-Command) |
| --- | --- | ---: | ---: | ---: |
| Legacy pure-Python (`packet_runner` / `engine.py`) | 3v3, workers=1, batch 1000 | 201.486472 rows/sec | 35.019721 s | 35.3328202 s |
| Numba core (`fast_numba_runner` / `fast_numba_core.py`) | 3v3, workers=1, max-ticks 1000, batch 20000 | 10,414.289775 rows/sec (warm) | 0.677531 s warm (+0.318922 s compile warmup) | 1.7414075 s |

- **Warm / engine-reported speedup: 51.69×** (10,414.289775 ÷ 201.486472 = 51.687).
- **Total-wall speedup: 20.29×** (35.3328202 ÷ 1.7414075 = 20.290) — includes
  interpreter startup and Numba cache-load/compile warmup on the Numba side.

## Workload equivalence

- Rows: 7,056 both engines. `tick_cap_rows`: 841 both engines.
- Total simulated ticks: legacy 2,729,464 vs numba 2,727,829 (−0.0599%).
- Team catalog (`packet_3v3_team_summary.csv`) and module catalog
  (`packet_3v3_module_summary.csv`) byte-identical across engines (SHA-256 in
  `file_manifest.md`). Note these are packet-definition catalogs, not result
  tables — their identity proves both engines ran the identical packet.

## Cross-engine row-level finding (reported, not resolved)

Per-battle rows are NOT identical across engines: `raw_outcome`/
`raw_winner_side` differ on **13 of 7,056 battles (0.184%)** — all near-tie
fights where the engines pick opposite winners — plus `tick_count` on 337
rows and broad metric-accounting differences. Full detail, per-row table, and
the authority context (AGENTS.md correctness-over-parity rule; corrected v005
baselines are the current correctness anchor, not legacy row parity) in
`cross_engine_row_comparison.md`. This does not affect the throughput
measurement; it is recorded because the case study must not imply row-exact
equivalence between the legacy reference and the current engine.
ROOT CAUSE RESOLVED 2026-07-10: all 13 flips are the Cody-approved v005
dead-taunter correction — see the dated addendum in
`cross_engine_row_comparison.md` for the full chain of custody.

## Files

Raw per-battle CSVs and flagged-replay JSONLs were deleted after hashing per
the No Leftover Task Output rule (regenerable via `commands_run.md`; hashes
and sizes preserved in `file_manifest.md`). Run summaries, config snapshots,
and catalogs retained.
