# Authority Status — case_study_prenumba_benchmark_3v3_v001

Classification: `CURRENT_BENCHMARK_EVIDENCE`

- Performance-only. Establishes the measured legacy-vs-Numba serial 3v3
  speedup for the portfolio case study (warm 51.69×, total-wall 20.29×,
  2026-07-06, HEAD `35dd52d`). Not balance authority, not combat-design
  authority, not a worker-selection recommendation.
- `cross_engine_row_comparison.md` is supporting audit-type evidence: it
  quantifies pre-existing legacy-reference row drift (13/7,056 outcome flips)
  and must NOT be read as a current-engine validation failure — current
  correctness authority remains the validation suites plus
  `outputs/fast_simulator_v001_corrected_v005_baselines/` per `AGENTS.md`
  (correctness-over-parity rule).
- The legacy engine remains reference-only; nothing in this folder changes
  runner defaults, proof-chain authority, or any recorded recommendation.
