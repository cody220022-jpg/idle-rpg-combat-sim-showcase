# Current generic simulator

Four generic execution paths (object, indexed, numeric opcode, and compiled Numba) share the current accepted December 18, 2026 neutral-fixture combat rules. The original eleven synthetic modules are included. The December engine's common rule paths have been extracted and the current shared changes have been integrated into the generic compiled kernel. Game-specific characters, action handlers, private rules, assets and production-only kernels are deliberately excluded.

The generic profile is deterministic and has no live-game progression or real-character roster. Its compiled broad screening and diagnostic paths are tested against each other; this is not a claim about the full private production game's performance or balance.

Use a separate Python 3.9-3.12 virtual environment from the historical simulator in the parent folder because both expose an `idle_hero_sim` package.

## Setup

Windows PowerShell:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e .
.\.venv\Scripts\Activate.ps1
```

macOS/Linux:

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -e .
source .venv/bin/activate
```

If activation is unavailable, use the direct virtual-environment Python executable and the equivalent `python -m idle_hero_sim.generic_cli` module command.

## Choose the generic roster and engine

```powershell
ihbsim-current --roster generic --engine object --mode run-packet --packet 1v1 --workers 1 --max-ticks 500 --output-dir ../generic-runs/object
ihbsim-current --roster generic --engine indexed --mode run-packet --packet 1v1 --workers 1 --max-ticks 500 --emit-unit-metrics --output-dir ../generic-runs/indexed
ihbsim-current --roster generic --engine opcode --mode run-packet --packet 1v1 --workers 1 --max-ticks 500 --output-dir ../generic-runs/opcode
ihbsim-current --roster generic --engine numba --mode run-packet --packet 1v1 --workers 1 --max-ticks 500 --emit-unit-metrics --unit-metric-format csv --output-dir ../generic-runs/numba
ihbsim-current --roster generic --engine numba --mode run-packet --packet 2v2 --workers 1 --max-ticks 500 --emit-team-aggregate --output-dir ../generic-runs/team-aggregate
ihbsim-current --roster generic --engine screening --mode run-packet --packet 2v2 --workers 1 --max-ticks 500 --include-compact-battle-results --output-dir ../generic-runs/screening
```

The examples above also work in POSIX shells from an activated environment. The first compiled run includes local compilation. The opcode runner supports per-battle output; object, indexed and Numba runners also support explicit unit metrics. The Numba runner supports streaming team aggregation; screening is compact outcome-oriented.

## Check it

```powershell
python -m unittest tests.test_current_rules tests.test_current_indexed_rules tests.test_current_opcode_rules tests.test_current_numba_rules tests.test_public_receipts -q
python -m tests.compare_random
python -m tests.parity_test --mode random --battles 1000 --seed 12345
python -m tests.parity_test --mode legal-5v5
```

The 49 included checks exercise current hand-derived behavior, exact four-path fixture replay and deliberate fault detection. The seeded canonical comparison independently reruns 1,000 rows across all four paths and compares a retained digest. The parity commands compare observable raw outcomes, action ticks and per-side HP across the two compiled loops; the legal 5v5 command is a complete 462 x 462 directed packet.

Read [VERIFICATION.md](VERIFICATION.md) for what was compared and what remains outside scope.
