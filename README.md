# Idle-RPG Combat Simulator — AI-Directed Engineering Showcase

**Cody Flanagan** · systems design & AI-directed engineering
Portfolio pieces: [the simulator case study](https://www.artstation.com/artwork/mOq0Le) · [the balance-design case study](https://www.artstation.com/artwork/2LxZev)

This is the public mirror of a private working repository: a headless,
deterministic combat simulator and batch-screening balance pipeline whose
implementation was executed by AI coding agents under my direction, inside a
written governance system of gates, checklists, logs, and evidence records.
This mirror exists so the portfolio's claims can be **checked, not trusted**.

Start here:

| Document | What it is |
| --- | --- |
| [CASE_STUDY_AIOPS.md](CASE_STUDY_AIOPS.md) | The governance/verification system — what each mechanism catches, with documented incidents |
| [CASE_STUDY_SIM.md](CASE_STUDY_SIM.md) | The master case study — every number at full precision with its evidence source |
| [CASE_STUDY_PORTFOLIO.md](CASE_STUDY_PORTFOLIO.md) | The condensed game-design portfolio version (as published) |
| [AGENTS.md](AGENTS.md) | The agent operating protocol itself (two design sections redacted — see below) |
| [AGENT_LOG.md](AGENT_LOG.md) | The full task-by-task agent record: goals, commands, findings, verdicts, corrections |
| [RUNNING.md](RUNNING.md) | The `ihbsim` CLI cheat-sheet — generate fresh packets and CSVs yourself |

## Check the claims yourself

**Claim → evidence, no simulator needed:**

| Portfolio claim | Proof in this repo |
| --- | --- |
| Dual battle loops agree exactly (15,876 legal matchups + 1,000 seeded, 0 mismatches) | [`outputs/case_study_parity_capture_legal5v5_random1000_v001/parity_console_output.txt`](outputs/case_study_parity_capture_legal5v5_random1000_v001/parity_console_output.txt) |
| ~52× measured speedup (legacy vs Numba, same packet, both serial) | [`outputs/case_study_prenumba_benchmark_3v3_v001/benchmark_results.md`](outputs/case_study_prenumba_benchmark_3v3_v001/benchmark_results.md) |
| 13 cross-engine flips = one approved rule correction, full chain of custody | [`outputs/case_study_prenumba_benchmark_3v3_v001/cross_engine_row_comparison.md`](outputs/case_study_prenumba_benchmark_3v3_v001/cross_engine_row_comparison.md) |
| A spec divergence halted implementation until a human ruling | [`outputs/fast_simulator_v001_opcode_core_v001/dead_taunter_investigation.md`](outputs/fast_simulator_v001_opcode_core_v001/dead_taunter_investigation.md) → [`outputs/fast_simulator_v001_corrected_v005_baselines/cody_v005_baseline_authority_approval.md`](outputs/fast_simulator_v001_corrected_v005_baselines/cody_v005_baseline_authority_approval.md) |
| A failed architecture was refused at the gate, documented, then surpassed | [`outputs/compact_multiprocessing_failure_summary_v001.md`](outputs/compact_multiprocessing_failure_summary_v001.md) |
| The published heatmap/histogram come from real run data | [`outputs/case_study_screening_evidence_5v5_v001/`](outputs/case_study_screening_evidence_5v5_v001/), [`outputs/case_study_perbattle_evidence_5v5_v001/`](outputs/case_study_perbattle_evidence_5v5_v001/), charts + generator in [`tools/`](tools/) |

**Or run it (Python 3.9–3.12):**

```
pip install -e .
python -m codebase.idle_hero_sim.fast_numba_validation     # engine suite (8 tests)
python -m tests.parity_test --mode legal-5v5                # 15,876 matchups, exact equality
python -m tests.parity_test --mode random --battles 1000 --seed 12345
```

The install pins numba/numpy to the exact versions the recorded evidence was
produced with. The v005 baselines folder includes the 1v1 packet baseline the
engine suite's test 06 verifies against. First run pays ~30 seconds of one-time
compilation; after that runs are near-instant. Success looks like
`Ran 8 tests ... OK` from the engine suite and `0 mismatches` from parity.

Reproduce the measured speedup (both engines, same 7,056-battle packet — see
`CASE_STUDY_SIM.md` E2 for the exact recorded commands), regenerate the
charts (`python tools/case_study_charts.py` after the two data commands in
E3/E4), or run the full validation set — all eight suites are in
`codebase/idle_hero_sim/`. To generate fresh results yourself, `RUNNING.md`
documents the `ihbsim` command — e.g.
`ihbsim team-aggregate --packet 5v5 --flags --output-dir out` rebuilds the
dominance-flags table from the current config.

## What is deliberately NOT here

The private repository additionally contains the game's design documents
(hero roster, equipment, progression, economy), the full rule checklists,
and ~750 MB of raw run evidence. Those are the game's actual IP and stay
private; two sections of `AGENTS.md` and a handful of words in
`AGENT_LOG.md` are redacted with visible markers for the same reason. Commit
hashes cited inside the records refer to the private repository's history;
the documents that cite them are reproduced here unmodified. The nine-module
pool in this code is a placeholder **test rig** (publicly documented in the
portfolio pieces), not shipped hero content.

## Rights

Portfolio showcase only. **All rights reserved.** No license is granted for
reuse of the code, documents, or data. You are welcome to read, clone, and
run it to verify the portfolio's claims.
