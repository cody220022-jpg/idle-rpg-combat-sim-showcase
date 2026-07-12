# Commands Run (E2 — pre-Numba benchmark, 2026-07-06, HEAD 35dd52d)

All from repo root `C:\IdleHeroRPG_Codex`, PowerShell, machine otherwise idle.

## 1. Legacy engine (pure Python), serial 3v3

```powershell
$env:PYTHONPATH="C:\IdleHeroRPG_Codex\codebase"
$t = Measure-Command { .\.venv\Scripts\python.exe -m idle_hero_sim.packet_runner --mode run-packet --output-dir outputs\case_study_prenumba_benchmark_3v3_v001\legacy_serial --packet 3v3 --workers 1 --batch-size 1000 --progress-every 0 }
# wall_seconds_total: 35.3328202
```

## 2. Numba core, serial 3v3, tick cap forced to 1000 for parity with the legacy fixed cap

```powershell
$t = Measure-Command { .\.venv\Scripts\python.exe -m codebase.idle_hero_sim.fast_numba_runner --mode run-packet --output-dir outputs\case_study_prenumba_benchmark_3v3_v001\numba_serial --packet 3v3 --max-ticks 1000 --workers 1 --batch-size 20000 --progress-every 0 }
# wall_seconds_total: 1.7414075
```

## 3. Comparison / verification (read-only, venv python + sha256sum)

- SHA-256 of all six output CSVs/JSONLs (recorded in `file_manifest.md`).
- Header diff of the two `packet_3v3_battles.csv` (identical, 83 columns).
- Field-by-field compare of all 7,056 row pairs (csv module): differing-column
  counts and the 13 outcome-diff rows in `cross_engine_row_comparison.md`.
- Total-tick sums per engine (2,729,464 vs 2,727,829).

## 4. Post-hash slimming

Deleted after hashing (regenerable by the commands above):
`legacy_serial/packet_3v3_battles.csv`, `numba_serial/packet_3v3_battles.csv`,
`legacy_serial/packet_3v3_flagged_replays.jsonl`,
`numba_serial/packet_3v3_flagged_replays.jsonl`.
