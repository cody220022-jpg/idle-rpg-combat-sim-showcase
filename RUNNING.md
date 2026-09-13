# Run the combat simulator

Use Python 3.9–3.12 in an isolated environment. The package pins NumPy 2.0.2 and Numba 0.60.0. The first Numba run includes compilation.

## Set up on Windows

From this repository:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e .
```

Activate that environment before using `ihbsim`, or call `.\.venv\Scripts\ihbsim.exe` directly. On macOS/Linux, use the environment's `bin/` directory.

## Start small

```powershell
ihbsim team-aggregate --packet 1v1 --workers 1 --output-dir ../sim-runs/team-example
ihbsim per-battle --packet 1v1 --workers 1 --output-dir ../sim-runs/battle-example
ihbsim team-aggregate --help
```

Use a different output directory for each comparison. The commands above write beside the repository, keeping the source tree clear.

| Mode | Useful output |
| --- | --- |
| `team-aggregate` | Per-team summaries across matchups |
| `per-battle` | A compact record for each battle |
| `unit-metrics` | Measurements for individual units |
| `screening` | Broad matchup and team summaries |

`--packet` selects a team size; `--workers` controls parallelism; `--max-ticks` sets the battle cap. Use `--show-command` to inspect the underlying command. A row-limited run is a diagnostic sample, not a full balance comparison.

## Run the included validation

After installing the package, run this from the repository:

```powershell
python -m unittest idle_hero_sim.validation idle_hero_sim.fast_validation idle_hero_sim.fast_numba_validation idle_hero_sim.fast_opcode_validation idle_hero_sim.fast_aggregate_validation idle_hero_sim.fast_numba_team_aggregate_validation idle_hero_sim.team_aggregate_flags_validation idle_hero_sim.config_provenance_validation idle_hero_sim.exact_pseudo_contract_validation
python -m tests.parity_test --mode random --battles 1000 --seed 12345
```

These tests exercise the included public code and retained fixtures. They cover deterministic mechanics, serial/parallel comparisons, output contracts and registry checks. They do not establish that every team composition is balanced or replace the private design-intent proof suite.
