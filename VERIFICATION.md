# Verification and recent development evidence

Updated December 28, 2026.

## Public running example

The full runnable combat example here is the September 8, 2026 generic simulator baseline, publicly exported on September 13, with December generic target-selector additions. The small fixtures remain unchanged. Current independent components exported separately are listed below. It is intentionally separate from private game-specific production code.

On December 28 the following checks were run from the public repository using Python 3.9.13, NumPy 2.0.2 and Numba 0.60.0. Imports were checked to resolve to this public package, not the private simulator checkout. A fresh archive of the proposed public tree was built into a wheel and installed into an isolated local package directory using the pinned dependencies; all 166 tests (161 existing plus five new), the random parity run, and both example commands passed from the installed package. Dependency installation from the internet and macOS/Linux execution were not repeated in this Windows verification.

| Check | Result |
| --- | --- |
| Included validation suites documented in [RUNNING.md](RUNNING.md) | 161 passed |
| Seeded random comparison (seed 12345) | 1,000 battles; zero observable mismatches between the two Numba loops |
| New 1v1 per-battle CSV vs. included 500-tick fixture | 121 rows, 100 fields; every recorded cell matched |
| New 1v1 team-aggregate example | 121 battles, 11 team rows, 238 fields |
| Deliberate damage-formula fault | Detected by the expected assertion; original passed before and after restoration |
| Current reusable component checks | 5 passed, covering independent seed derivation, partition replay, Python/compiled PRNG parity, generic targeting and call-local buffer behavior |

The two-loop comparison checks outcomes and exact per-side HP totals, not unexposed per-unit HP. These checks validate a bounded implementation and output contract; they do not prove the current private game is complete or that every composition is balanced.

The setup and validation commands are in [RUNNING.md](RUNNING.md). After installing the public package, you can also run the examples using the module entry point:

```powershell
python -m idle_hero_sim.cli per-battle --packet 1v1 --workers 1 --output-dir ../sim-runs/battle-example
python -m idle_hero_sim.cli team-aggregate --packet 1v1 --workers 1 --output-dir ../sim-runs/team-example
```

Compare the generated per-battle CSV with [the retained fixture](tests/fixtures/packet_1v1_ticks500.csv), using `python -m tests.verify_example ../sim-runs/battle-example/packet_1v1_battles.csv`. This executable check also demonstrates a deliberate in-memory mutation caught by the original damage-formula assertion.

## Current reusable code (December 18 accepted source)

Four general-purpose components from the later accepted development source are now present. Seed-stream partitioning and native local buffers are unchanged copies. Only internal design references, comments and one hero-specific diagnostic label were generalized in the random and targeting routines; their behavior is unchanged. The general target selectors extend the original public implementation. The random and native helper modules are independently inspectable and testable, but are not wired into the September combat example as a claim to implement the whole newer private game.

Run `python -m unittest tests.test_current_components -v`. These tests derive seeds independently with standard hashes, compare whole and chunked generation, compare execution of the same random stream in Python and compiled code, check target ordering with synthetic units, and exercise native storage initialized afresh per call.

## Later project milestones (private validation, summarized)

These are dated results from the separate development and verification records, not results that this public snapshot can reproduce. The underlying private production code, game content and detailed evidence are not included.

- **September 8, 2026:** Four execution paths reproduced 353,760 battle rows each across 100 recorded fields without differences. The rule-derived verification gate reported 513 passed checks and detected all 154 deliberately seeded rule defects.
- **December 15, 2026:** An accepted balance checkpoint was rerun for all 9,018,009 ordered matchups. All starting random states were checked against the saved seed record and all 24,029 saved aggregate values matched. This was an exact aggregate comparison, not a comparison against unavailable historical per-fight traces. The frozen validation run recorded 893 passed checks across the rule and eight change-control suites; all 606 catalogued deliberate faults were detected. Earlier interrupted or failed attempts were excluded rather than credited as successful.
- **December 18, 2026:** A separately accepted roster integration reproduced 432,860 prior results across same-tier, holdout and cross-tier comparisons. The integration-specific suite passed 17 tests. Subsequent experimental roster work was not merged into that accepted checkpoint and is not claimed here.

## How I directed the work

I defined the simulation requirements and combat rules, used AI coding assistance to implement and revise the tools, and reviewed findings against the rules and evidence instead of relying on generated code alone. I required repeatable seeded runs, reference and optimized-path comparisons, deliberate defect checks, and separate records for implementation correctness and balance observations. When a verification check found a discrepancy or a test could not exercise compiled code, the result was investigated rather than counted as a pass.

The generic public snapshot lets a reviewer inspect and run a concrete example without exposing the project's private game content. The later milestones describe additional work, but do not imply that the newer private production code has been independently audited by the viewer.
