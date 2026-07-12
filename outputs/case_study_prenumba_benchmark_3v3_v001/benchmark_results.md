# Benchmark Results — E2 Pre-Numba vs Numba, Serial 3v3 (2026-07-06, HEAD 35dd52d)

Same current 7,056-row 3v3 packet, tick cap 1000 both sides, workers=1 both
sides, machine otherwise idle. One run per engine (E2 as written).

| Engine | Rows | tick_cap_rows | Engine-reported rows/sec | Engine-reported elapsed (s) | Compile warmup (s) | Total wall (s) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Legacy pure-Python (`idle_hero_sim.packet_runner`, workers=1, batch 1000) | 7,056 | 841 | 201.486472 | 35.019721 | n/a | 35.3328202 |
| Numba core (`fast_numba_runner`, workers=1, max-ticks 1000, batch 20000) | 7,056 | 841 | 10,414.289775 (warm) | 0.677531 (warm) | 0.318922 | 1.7414075 |

- Warm / engine-reported speedup: **51.69×** (10,414.289775 ÷ 201.486472 = 51.687)
- Total-wall speedup: **20.29×** (35.3328202 ÷ 1.7414075 = 20.290)
- Workload equivalence: total simulated ticks 2,729,464 (legacy) vs 2,727,829
  (numba), −0.0599%; identical packet catalogs (SHA-256 match).
- Row-level caveat: see `cross_engine_row_comparison.md` (13/7,056 outcome
  flips between engines on near-tie battles; performance claim unaffected).
