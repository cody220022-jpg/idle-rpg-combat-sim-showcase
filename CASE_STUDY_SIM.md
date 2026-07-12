# Case Study — Batch-Screening a Numba Combat Simulator for Idle-RPG Balance

**Status: RESOLVED DRAFT (2026-07-05, resolved 2026-07-06), pending Cody
review.** Written per `CASE_STUDY_BRIEF.md`. Every number in this document is
quoted verbatim from a named in-repo source. All former [TO MEASURE] /
[TO PRODUCE] items are resolved: tags now read **[EXISTS]** (pre-existing
evidence, path cited), **[MEASURED 2026-07-06]**, or **[PRODUCED 2026-07-06]**
(artifact paths cited). The blurb (section 6) stays empty until Cody supplies
his own words. Environment note: matplotlib 3.9.4 was added to the venv on
2026-07-06 strictly after all benchmark/data runs completed; the pinned stack
was verified unchanged (numba 0.60.0 / numpy 2.0.2 / llvmlite 0.43.0) and all
8 validation suites were re-run GREEN (129 tests) before the install was
treated as accepted.

Vocabulary mapping (the brief uses names from an earlier repo iteration):
- brief's `simulate_numba_screening_packet` → actual code:
  `simulate_numba_screening_summary` in `codebase/idle_hero_sim/fast_numba_core.py`,
  driven by `codebase/idle_hero_sim/fast_screening_runner.py`
- brief's "retained_changes docs" →
  `outputs/fast_simulator_v001_full_optimization_sweep_v001/retained_changes.md`
  (and `rejected_attempts.md` alongside it)

---

## 1. Problem statement

An idle-RPG auto-battler is being designed in which combat resolves with no
player input mid-fight. Hero kits are priced by a stat-weight budget (HP 1,
ATK 30, DEF 30, Speed 15 weight per point; `AGENTS.md` "Stat Weight Context";
implemented verbatim as `STAT_WEIGHTS` with `CORE_BUDGET = 2623.401` in
`codebase/idle_hero_sim/config.py`). The balance question the simulator exists
to answer, in plain terms:

> **Do equal-budget kits actually produce fair fights — and which team
> compositions dominate, get dominated, or stall the game out?**

Playtesting cannot answer this. The current 9-module pool already produces
40,185 ordered team pairings across 1v1–5v5 (81 + 1,296 + 7,056 + 15,876 +
15,876; `fast_simulator_rule_checklist_v005.md` PERF-002). The design-target
25-module Epic pool projects to **2,988,200,025 battles** — ~74,360× larger
than any real balance-valid run to date (PERF-002). So the simulator is a
headless, deterministic battle engine plus a batch-screening pipeline that
turns "is this fair?" into overnight-computable evidence.

It has already answered real balance questions:
- Found that one module ("Fast Taunt Tank") appeared in 25 of the top 25
  dominance-risk teams, drove a kit rework, and verified the fix with
  controlled A/B packets: 66 → 36 → 27 dominant teams
  (`outputs/step4_5v5_counter_dominance_analysis_v001/`,
  `outputs/step4_5v5_fast_taunt_rework_control_analysis_v001/`).
- Localized stall risk to support-heavy shells rather than the whole game
  (`outputs/targeted_sustain_stall_review_v001/`).
- Surfaced a combat-length design risk: standard-shell mirrors average
  288.603588 ticks (`outputs/normal_shell_combat_length_audit_v001/summary.md`).

## 2. Constraints

- **Solo developer.** Cody Flanagan — AS in Game Design (Full Sail, complete),
  bachelor's in systems design underway — building this as a portfolio
  differentiator for junior systems/QA design roles. Implementation was driven
  through AI coding agents (Codex, Claude Code) operating under a written
  governance file (`AGENTS.md`); every decision, approval, and gate verdict is
  Cody's, and every agent action is logged in `AGENT_LOG.md`.
- **Timeline.** ~7 weeks: first commit 2026-05-17 (`e345d82`) through
  2026-07-04 (`ff8069e`), alongside coursework.
- **Hardware.** One consumer laptop: i9-14900HX, 32GB RAM, RTX 4070 (per
  `CASE_STUDY_BRIEF.md`; benchmark evidence folders record "logical
  processors: 32" via `[Environment]::ProcessorCount`,
  e.g. `outputs/exact_pseudo_packet_builder_step02_9module_serial_v001/system_monitor_summary.md`).
  The GPU is unused — the pipeline is CPU-only by design.
- **Toolchain.** Python, numba 0.60.0 / numpy 2.0.2 / llvmlite 0.43.0 (pinned
  venv; `outputs/fast_simulator_v001_full_optimization_sweep_v001/startup_state.md`).
- **Runtime budget as a design rule.** Any balancing-readiness packet must
  finish in ≤ 6 hours = 21,600 s (`fast_simulator_rule_checklist_v005.md`
  PERF-001). That converts design scope directly into engineering targets:
  25-module screening requires 138,342.594 rows/sec (PERF-003); the
  team-aggregate diagnostic's recommended scope requires 82,145.038 rows/sec
  (PERF-004).
- **Mobile-idle design context.** Crit and accuracy/evasion RNG layers are
  deferred by explicit scope rules (`AGENTS.md` "Hard Scope Limits"), so
  current combat is fully deterministic — which is what makes exact parity
  and byte-identity usable as validation instruments rather than aspirations.

## 3. Approach / architecture (as implemented, verified against code)

### 3.1 Four engines, each kept as a check on the next

| Engine | File | Nature |
| --- | --- | --- |
| Legacy reference | `codebase/idle_hero_sim/engine.py` | Pure-Python dataclass `BattleEngine` (no numpy/numba imports) |
| Fast pure-Python | `codebase/idle_hero_sim/fast_engine.py` | List-based rewrite, still pre-Numba |
| Opcode | `codebase/idle_hero_sim/fast_opcode_core.py` | Pure Python; compiles every skill into a 24-field numeric tuple (`compile_skill`/`compile_team`) |
| Numba core | `codebase/idle_hero_sim/fast_numba_core.py` | `@njit(cache=True)` array kernels |

The opcode compiler is the bridge: `fast_numba_core.numba_team_arrays` calls
`fast_opcode_core.compile_team` and unpacks the same 24-field skill tuples
into numpy arrays (`SKILL_WIDTH = 24`). The legacy engine's 39-test suite
(`validation.py`) still runs — the slow engine is retained as a trust anchor,
not deleted.

### 3.2 Dual battle loops + parity harness

`fast_numba_core.py` contains two `@njit(cache=True)` loops:
- `simulate_numba_battle` — full diagnostics (per-unit HP, 26 per-unit
  metrics, skill casts, target counts, deaths).
- `simulate_numba_screening_summary` — returns only
  (tick, alive counts, per-side HP): the screening throughput path.

`tests/parity_test.py` locks them together: `--mode legal-5v5` runs all
C(9,5) = 126 legal teams × 126 ordered = **15,876 pairings** and asserts
identical wins / tick-cap / ticks-elapsed / per-side HP sums with exact float
equality; `--mode random --battles 1000 --seed 12345` fuzzes with legal random
teams. Recorded status: PASS, 0 mismatches on both
(`outputs/CURRENT_OUTPUTS_README.md`, authority map). Scope honesty, stated in
the test's own docstring: it proves the two loops agree *with each other*;
formula-vs-docs correctness is covered by the separate validation suites.

### 3.3 Determinism as an instrument

The core has no randomness (no `random`/`seed` usage in
`fast_numba_core.py`); speed uses a tick-based accumulator (each tick
`acc += speed`; highest accumulator acts; actor's accumulator decreases by the
sum of alive units' speeds; ties break by speed then Team A priority —
`fast_numba_core.py` lines ~812–834). Deterministic combat means any two runs
of the same packet must be *byte-identical* — so byte-diffs and SHA-256
hashes are used throughout as cheap, absolute regression proofs.

### 3.4 Scaling machinery

- **Multiprocessing by contiguous ranges.** The screening runner splits the
  row space with `split_row_ranges`, executes ranges in a
  `ProcessPoolExecutor`, and the reducer *rejects* non-contiguous or
  incomplete coverage (`fast_screening_runner.py` ~769–809). Worker counts are
  an explicit allowlist {1, 2, 4, 8, 12, 16, 20, 24}.
- **Numba cache discipline.** Dispatcher arguments count as "dynamic globals"
  and disable Numba disk caching, forcing full JIT recompiles in every spawned
  worker — the helper-injection design was reworked ("Path A") specifically to
  keep both loops cacheable (`fast_numba_core.py` comment, lines ~672–675).
- **Exact pseudo packets.** Performance scaling is tested with pseudo packets
  built from duplicated, re-labeled real modules; expected row counts are
  enforced exactly (`comb(n, k)²` per size, RuntimeError on mismatch) and all
  outputs are stamped "PERFORMANCE-ONLY. NOT BALANCE-VALID."
  (`fast_screening_runner.py` `run_exact_pseudo_packet`). Proven ceiling:
  pseudo-19 = **151,202,323 battles at 125,282.528164 rows/sec in 20.114846
  minutes** (workers=24;
  `outputs/exact_pseudo_16_19_code_validation_and_monitoring_v001/benchmark_results.csv`).
- **Worker selection is measured, never assumed.** Ladders run under a fixed
  rule — accept-faster / repeat-first-failure / stop-second-failure — with a
  3-repeat variance harness (`ihbsim --repeats N` writes
  `benchmark_variance.json` with mean/stdev/CV). Selections are per-packet-size
  and recorded in the living manifest (`outputs/CURRENT_OUTPUTS_README.md`).

### 3.5 The diagnostic stack (what a designer actually reads)

`fast_numba_runner.py` provides layered outputs: per-battle 83-column compact
rows (CSV or binary `.npz` shards with manifests and a filtered export tool,
`binary_unit_metrics.py`), per-unit metrics, and a 210-column **team-aggregate
fold** (`team_aggregate.py`): per-team win rates, tick stats, survival, and
32 side-metric sums. The fold accumulates in exact decimal arithmetic — a
dedicated `Context(prec=50)` with the `Inexact` trap armed, so any precision
overflow raises loudly instead of silently rounding — and supports worker-side
sharded folding with a commutative-monoid merge, making results identical at
any worker count. Proven: in the worker-ladder run of 2026-07-04, all 12 runs
across serial/w4/w8 produced a single SHA-256 per packet, 5/5 packets
(`outputs/team_aggregate_worker_ladder_09_v001/`). An opt-in flags layer marks
STALL teams via an absolute tick-cap threshold (0.20) plus a robust
modified-z outlier gate (`team_aggregate_flags.py`) — framed in the log, in
Cody's words, as "diagnostic signals, not final balance verdicts."

Kernel guardrails: fixed njit buffers carry overflow guards
(`MAX_EFFECTS = 128`, `MAX_SHIELDS = 64`) that raise before silent memory
corruption, tested by filling both buffers to capacity
(`fast_numba_validation.py` test_08).

### 3.6 Gate criteria workflow

Every task ends in a **GREEN / YELLOW / RED** verdict under written rules
(`AGENTS.md` "Decision Rules"): RED blocks all simulator and balance progress;
YELLOW permits only narrow review. A checklist authority file
(`fast_simulator_rule_checklist_v005.md`) must be consulted before any
simulator change, and "checklist/source-rule failures override parity with
buggy implementations" — correctness beats matching old outputs. Evidence
lives in named output folders with required metadata
(`summary.md` / `commands_run.md` / `file_manifest.md` / `authority_status.md`),
indexed by a living authority manifest. Validation state at the last full
gate: **129 tests across 8 suites, GREEN** (`AGENT_LOG.md`, 2026-07-03/04
entries; re-confirmed 2026-07-06 after the matplotlib install — all 8 suites
re-run, 129 tests OK, per-suite reports in `codebase/*_validation_outputs/`
and the gate note in
`outputs/case_study_charts_5v5_winrate_tickdist_v001/commands_run.md`;
suites: validation 39, fast_validation 13, fast_opcode_validation 5,
fast_numba_validation 8, fast_aggregate_validation 12,
fast_numba_team_aggregate_validation 10, team_aggregate_flags_validation 35,
exact_pseudo_contract_validation 7).

## 4. Evidence list (executable as written)

> Note: any command below that generates output creates a new `outputs/`
> folder governed by the repo's evidence-preservation rules — classify or
> delete per `AGENTS.md` after use. All commands run from repo root.

**E1. Throughput progression table [EXISTS — assemble from cited sources].**
The recorded engine-generation numbers, each with its context (they are NOT
one benchmark — packet definitions and worker counts differ; E2 provides the
clean comparison):

| Stage | Recorded throughput | Context | Source |
| --- | ---: | --- | --- |
| Legacy engine | 660.838939 rows/sec | old 27,225-row 3v3, workers=16 | `outputs/packet_runner_worker_benchmark_v001/benchmark_summary.csv` |
| Legacy engine 5v5 | 450.798618 rows/sec | old 213,444-row 5v5, workers=16 | `outputs/baseline_packet_5v5_v001/packet_5v5_run_summary.json` |
| Pure-Python fast engine | 221.150321 rows/sec | replacement gate, workers=8, FAIL vs 1,500 target | `outputs/fast_simulator_v001_full_replacement_gate/full_gate_summary.md` |
| First Numba core | 1,893.58491 rows/sec | 40,185 rows, serial, warm | `outputs/fast_simulator_v001_numba_core_v001/performance_summary.csv` |
| After optimization sweep | 5,859.926966 rows/sec (+29.90%) | same packets, serial | `outputs/fast_simulator_v001_full_optimization_sweep_v001/final_metrics.md` |
| Current validated diagnostic | 6,837.618763 rows/sec | 40,185 rows, serial, warm | `outputs/validated_baseline_and_current_benchmark_v001/` |
| Current screening | 14,651.214682 rows/sec | 40,185 rows, serial | `outputs/screening_mode_validation_and_real_serial_baseline_v001/` |
| Screening MP peak (pseudo-19) | 125,282.528164 rows/sec | 151,202,323 rows, workers=24 | `outputs/exact_pseudo_16_19_code_validation_and_monitoring_v001/benchmark_results.csv` |

**E2. Pre-Numba speedup, apples-to-apples — [MEASURED 2026-07-06].**
No legacy-vs-Numba comparison existed before this measurement (verified: all
preserved legacy timings use the old packet definitions and workers=16; no
serial legacy rows/sec existed). Measured on the same 7,056-row 3v3 packet,
same 1,000-tick cap (the legacy cap is hard-fixed), both serial, machine
otherwise idle, HEAD `35dd52d`:

| | Legacy pure-Python | Numba core | Speedup |
| --- | ---: | ---: | ---: |
| Engine-reported throughput | 201.486472 rows/sec | 10,414.289775 rows/sec (warm) | **51.69×** |
| Total wall (Measure-Command) | 35.3328202 s | 1.7414075 s (incl. 0.318922 s compile warmup) | **20.29×** |

Workload equivalence: 7,056 rows and 841 tick_cap_rows on both engines;
total simulated ticks 2,729,464 vs 2,727,829 (−0.0599%); packet catalogs
byte-identical. Honesty note: per-battle rows are NOT identical across
engines — the legacy reference disagrees with the current engine on 13/7,056
near-tie outcomes (0.184%); the current engine's correctness authority is the
validation suites + corrected v005 baselines, not legacy row parity. Root
cause (records trace, 2026-07-10): all 13 flips are the Cody-approved v005
dead-taunter correction (checklist LOOP-008 — when a taunter is dead, the
Taunt is removed and the taunted unit acts normally; legacy `engine.py`
instead leaves the unit taunted with frozen cooldowns until expiry). Chain of
custody: divergence caught and implementation HALTED for a decision
(`outputs/fast_simulator_v001_opcode_core_v001/dead_taunter_investigation.md`)
→ recorded Cody decision ("v005 is authoritative for dead-taunter behavior",
`accepted_v005_dead_taunter_mismatches.csv`) → corrected baselines committed
`ce03001` → formal authority approval `6b2d72c`
(`outputs/fast_simulator_v001_corrected_v005_baselines/cody_v005_baseline_authority_approval.md`,
Status: APPROVED_BY_CODY, 2026-05-20). The 13 rows are a subset of the 450
dead-taunter-corrected 3v3 rows in `v005_dead_taunter_corrected_rows.csv`
(old/corrected tick counts match the 13 flips exactly), and 13/13 flip
battles contain the taunting module (DEF Shield Taunt Tank). Full evidence:
`outputs/case_study_prenumba_benchmark_3v3_v001/` (`benchmark_results.md`,
`cross_engine_row_comparison.md` incl. the 2026-07-10 root-cause addendum).

Commands as executed:

```powershell
# legacy pure-Python engine (packet_runner has no ihbsim wrapper)
$env:PYTHONPATH="C:\IdleHeroRPG_Codex\codebase"
.\.venv\Scripts\python.exe -m idle_hero_sim.packet_runner --mode run-packet `
  --output-dir outputs\case_study_prenumba_benchmark_3v3_v001\legacy_serial `
  --packet 3v3 --workers 1 --batch-size 1000 --progress-every 0

# Numba core, identical packet + tick cap (default is 500, so 1000 must be forced)
.\.venv\Scripts\python.exe -m codebase.idle_hero_sim.fast_numba_runner --mode run-packet `
  --output-dir outputs\case_study_prenumba_benchmark_3v3_v001\numba_serial `
  --packet 3v3 --max-ticks 1000 --workers 1 --batch-size 20000 --progress-every 0
```

Speedup = `rows_per_second_warm` (numba `packet_3v3_run_summary.json`) ÷
`rows_per_second` (legacy summary); total-wall from `Measure-Command` around
each full command (the legacy engine has no JIT compile phase; warm-vs-total
is the honest footnote, hence both numbers above).

**E3. 5v5 win-rate heatmap — [PRODUCED 2026-07-06].** Data produced by the
command below (15,876 matchup rows, serial, 10,935.321253 rows/sec warm) into
`outputs/case_study_screening_evidence_5v5_v001/`; chart rendered by
`tools/case_study_charts.py` as
`outputs/case_study_charts_5v5_winrate_tickdist_v001/winrate_heatmap_5v5.png`
— a 126×126 attacker-vs-defender outcome matrix, axes sorted by the runner's
own per-team `win_rate`; cell states match the data exactly: attacker clear
4,171 / defender hold by elimination 4,123 / defender hold unresolved at the
500-tick cap 7,582. Data command:

```powershell
.\.venv\Scripts\python.exe -m codebase.idle_hero_sim.fast_screening_runner --mode run-packet `
  --packet 5v5 --include-compact-battle-results `
  --output-dir outputs\case_study_screening_evidence_5v5_v001
```

(The original charting caveat — no plotting code or library anywhere in repo
or venv — was resolved 2026-07-06: `tools/case_study_charts.py` added,
matplotlib 3.9.4 installed under the pin-check + full-suite gate described in
the status block.)

**E4. Tick-distribution histogram — [PRODUCED 2026-07-06].** Data produced by
the command below (15,876 rows, serial, 7,140.301895 rows/sec warm, default
max_ticks 500) into `outputs/case_study_perbattle_evidence_5v5_v001/`; chart
rendered by `tools/case_study_charts.py` as
`outputs/case_study_charts_5v5_winrate_tickdist_v001/tick_distribution_5v5.png`.
Measured in this packet (from the `tick_cap_reached` flag): 7,582 of 15,876
battles at cap (47.8%); the annotation also cites the recorded all-size
context below. Data command:

```powershell
.\.venv\Scripts\python.exe -m codebase.idle_hero_sim.fast_numba_runner --mode run-packet `
  --packet 5v5 --output-dir outputs\case_study_perbattle_evidence_5v5_v001
```

Context numbers to annotate: at the current 500-tick cap, the real 9-module
all-size packet hits the cap on 15,309 of 40,185 battles (rate 0.380963;
`outputs/team_aggregate_worker_ladder_09_v001/benchmark_results.md`,
`outputs/exact_pseudo_multiprocessing_validation_v001/`).

**E5. Fast Taunt rework A/B table [EXISTS].** Original 2-turn kit → 1-turn
test → accepted rework: dominant/oppressive teams **66 → 36 → 27**; average
defender hold 69.0% → 61.6% → 59.9%; attacker clear 67.5% → 57.1% → 53.1%;
counter availability 31.0% → 38.4% → 40.1%; each control packet =
210 control teams × 462 opponents × 2 orientations = 194,040 battles.
Sources: `outputs/step4_5v5_fast_taunt_rework_control_analysis_v001/final_recommendation.md`,
`outputs/step4_fast_taunt_rework_source_update_v001/update_report.md` ("27 /
210 Fast Taunt-containing teams still remained dominant/oppressive in the
stripped generic module environment", status "YELLOW-pass provisional. Not
final locked balance."). Regenerable:
`.\.venv\Scripts\python.exe tools\run_step4_5v5_fast_taunt_rework_control.py`
(WARNING: overwrites its `outputs/step4_*` folder; no CLI args).

**E6. Stall / combat-length evidence [EXISTS].**
- Sustain/stall review: YELLOW, risk "concentrated, not global" in
  support-heavy shells; Fast Taunt Tank explicitly separated as
  "clear-pressure watch, not stall driver"
  (`outputs/targeted_sustain_stall_review_v001/sustain_stall_review_summary.md`).
- Normal-shell audit: standard-shell mirrors averaged 288.603588 ticks over
  5,184 rows with zero tick-caps
  (`outputs/normal_shell_combat_length_audit_v001/summary.md`) — with the
  recorded honesty ruling that its 200-tick target / 250-tick RED threshold
  are "not established in current source docs" and the packet is the older
  11-module baseline (`outputs/CURRENT_OUTPUTS_README.md`, balance-risk
  section). Present it as an open design risk, not a verdict.

**E7. STALL flag demo — [PRODUCED 2026-07-06].** Run into
`outputs/case_study_team_aggregate_flags_5v5_v001/`: 15,876 battles, 126 team
rows, 4,525.673964 battles/sec warm; emitted **541 flag rows**
(`packet_5v5_team_aggregate_flags.csv`) plus 541 followup rows
(`packet_5v5_team_diagnostic_followups.csv`). Command:

```powershell
.\.venv\Scripts\ihbsim.exe team-aggregate --packet 5v5 --flags `
  --output-dir outputs\case_study_team_aggregate_flags_5v5_v001
```

Thresholds to cite from code: `STALL_TICK_CAP_CAP = 0.20`,
`MIN_ROWS_FOR_ROBUST = 12`, `ROBUST_Z_CUT = 3.0`, `ROBUST_Z_SAT = 6.0`
(`codebase/idle_hero_sim/team_aggregate_flags.py`).

**E8. Parity proof (terminal capture) — [PRODUCED 2026-07-06].** Both modes
re-run and captured verbatim to
`outputs/case_study_parity_capture_legal5v5_random1000_v001/parity_console_output.txt`;
results identical to the recorded ones (below). Commands:

```powershell
.\.venv\Scripts\python.exe -m tests.parity_test --mode legal-5v5
.\.venv\Scripts\python.exe -m tests.parity_test --mode random --battles 1000 --seed 12345
```

Recorded results: PASS 15,876 battles / 0 mismatches; PASS 1,000 battles /
seed 12345 / 0 mismatches.

**E9. Worker-ladder evidence [EXISTS].**
- Team-aggregate ladder (2026-07-04): serial anchor mean 4,912.062667
  battles/sec (CV 0.8104%) → workers=4 mean 7,846.179114 (CV 0.5851%)
  accepted (+59.73%) → workers=8 failed twice (7,766.103328 / 7,760.391123) →
  selection **workers=4**, confidence YELLOW (near-tie); byte-identity 12/12
  runs, 5/5 packets (`outputs/team_aggregate_worker_ladder_09_v001/benchmark_results.md`).
- Pseudo screening ladders 9→14 (`outputs/CURRENT_OUTPUTS_README.md` "Worker
  Ladders" table): selections serial → w8 → w8 → w20 → w24 → w24, peaking at
  146,526.256118 rows/sec (module 14, w24).

**E10. Precision-guard discovery [EXISTS — the numerical-correctness story].**
The 2026-07-03 log entries record: the default 28-digit Decimal context was
*already* silently rounding at 5v5 scale — exactly 1 cell of 26,460 differed
once guarded (5v5 `team_b_overhealing_sum`,
`28857.60366482613633673025658` rounded vs
`28857.60366482613633673025658242404` exact; relative error 8.4e-29) — and
the fix (prec=50 + Inexact trap) cost 21% serial throughput
(5,168.4 → 4,089.6 battles/s), accepted deliberately: correctness first.
The entry openly retracts the earlier claim ("the earlier claim 'sums are
still exact' was WRONG"; "pre-guard sharded==serial identity was partition
LUCK, not structure"). Source: `AGENT_LOG.md` 2026-07-03 entries; guard test:
`.\.venv\Scripts\python.exe -m codebase.idle_hero_sim.fast_aggregate_validation` (test_12).

**E11. Honest-failure artifact [EXISTS].** The compact-multiprocessing attempt
was benchmarked, failed its own performance guards (clean legacy
10,164.009572 vs dirty 8,647.967896 rows/sec; pseudo-15 2-worker sample timed
out ~304 s), was declared RED and **not committed** — and the write-up
includes root-cause analysis and a "What Must Not Be Repeated" list
(`outputs/compact_multiprocessing_failure_summary_v001.md`, next-architecture
plan alongside). The recovery arc ends at the pseudo-19 run in E1.

**E12. Scale demo (re-runnable, ~20 min) — [EXISTS].** Recorded evidence
stands; deliberately not re-run (Cody's direction, 2026-07-06). Re-run
command if ever wanted:

```powershell
.\.venv\Scripts\ihbsim.exe screening --all-team-sizes --pseudo-modules 19 --workers 24 `
  --output-dir outputs\case_study_pseudo19_scale_demo_v001
```

Recorded: 151,202,323 battles, 125,282.528164 rows/sec, 20.114846 minutes.

**E13. 210-column team-aggregate sample — [PRODUCED 2026-07-06]** (none
previously existed on disk; verified). Run into
`outputs/case_study_team_aggregate_sample_v001/`: 40,185 battles across
1v1–5v5, 381 team rows, workers=4 (the ladder-09 selection), 7,464.756264
battles/sec warm; the 5v5 CSV header verified at exactly 210 columns.
Command:

```powershell
.\.venv\Scripts\ihbsim.exe team-aggregate --all-team-sizes --workers 4 `
  --output-dir outputs\case_study_team_aggregate_sample_v001
```

## 5. Results — what a hiring systems designer should conclude

**Systems thinking.** The 6-hour budget rule converts design scope into
throughput targets (2,988,200,025 battles → 138,342.594 rows/sec), and every
architectural decision traces back to that arithmetic. Aggregation was
redesigned as a commutative-monoid fold so parallelism cannot change results —
an order-independence argument, proven by hashes, not asserted.

**Tooling judgment.** Right tool per layer: a slow pure-Python engine kept as
a trust anchor; Numba only where throughput demanded it, with its real
constraints engineered around (disk-cache/dispatcher interaction); binary
output added when CSV writing became the measured bottleneck; worker counts
selected by repeated measurement under a fixed decision rule instead of
defaults or guesses.

**Data-driven balancing.** The Fast Taunt arc is a complete balance loop:
broad screening → dominance analysis (66 oppressive teams, the module in
25/25 top risk teams) → kit rework → controlled 194,040-battle A/B packets →
quantified verdict (27 remaining, counter availability up 31.0% → 40.1%,
status YELLOW-provisional, not oversold). Stall findings ship as "diagnostic
signals, not final balance verdicts."

**Process discipline.** GREEN/YELLOW/RED gates with real consequences (RED
blocks progress); a written rule that correctness overrides parity with buggy
baselines; evidence folders with required metadata and a living authority
manifest; and honest self-corrections preserved in the permanent record — a
retracted exactness claim, a RED audit reclassified because its thresholds
were never authorized, and a failed architecture kept as a documented
anti-pattern rather than deleted. Distinctively: all of this was built by
directing AI coding agents under a written operating authority (`AGENTS.md`)
with logged, gated, human-approved changes — process design as a deliverable
in itself. *(Framing of this last point is Cody's call.)*

## 6. Portfolio blurb (~150 words) — AWAITING CODY'S WORDS

> **[BLURB SLOT — intentionally empty.]** To be drafted only from Cody's own
> words. Prompts to elicit them:
> - What are you proudest of in this project, in one sentence?
> - What would you tell another designer this pipeline lets you do that
>   playtesting can't?
> - What did you learn the hard way that you'd do again on purpose?

---

*Provenance: assembled 2026-07-05 from repo evidence only (code, `outputs/`
evidence folders, `AGENT_LOG.md`, `outputs/CURRENT_OUTPUTS_README.md`,
`fast_simulator_rule_checklist_v005.md`), per `CASE_STUDY_BRIEF.md`; resolved
2026-07-06 with measured (E2) and produced (E3, E4, E7, E8, E13, and the two
charts) artifacts at HEAD `35dd52d`. Numbers were verified against their cited
sources; the path-discovery step was done from the repo's own logs and
manifest at Cody's instruction.*
