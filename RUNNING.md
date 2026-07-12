# Running the simulators — `ihbsim` cheat-sheet

`ihbsim` ("Idle Hero Balance Sim") is **one consistent way to launch every
simulation mode**. You type the same shape of command for every mode; only the
mode name and a couple of mode-specific options change.

> **It does not change any simulation.** Under the hood `ihbsim` runs the exact
> same validated runner commands that already existed
> (`python -m idle_hero_sim.fast_numba_runner ...` /
> `... fast_screening_runner ...`). The combat, the data, the speeds, and every
> output file are unchanged. The *only* thing that changes is the command you
> type. This was proven by running each mode the old way and the `ihbsim` way
> and byte-diffing the outputs: every data file was identical; only wall-clock
> timing numbers and timestamps differed (those vary run-to-run anyway).

---

## 0. One-time setup (already done in this repo)

`ihbsim` is installed as a real command inside the project virtual environment:

```bash
.venv/Scripts/python.exe -m pip install -e . --no-build-isolation --no-deps
```

- `-e` = editable: it points at `codebase/idle_hero_sim`, so editing the code
  updates the command immediately. No rebuild needed.
- `--no-deps` = it never touches the pinned `numba` / `numpy` / `llvmlite`
  versions.

After install you can run the command two ways:

- **Activate the venv**, then just type `ihbsim ...`
- Or call it directly without activating: `.venv/Scripts/ihbsim.exe ...`

The old way of launching still works exactly as before:
`PYTHONPATH=codebase .venv/Scripts/python.exe -m idle_hero_sim.<runner> ...`

---

## 1. The four modes

| Mode | Command | What it writes |
|---|---|---|
| Diagnostic team-aggregate | `ihbsim team-aggregate ...` | `packet_<size>_team_aggregate.csv` (210 columns) |
| Diagnostic per-battle | `ihbsim per-battle ...` | per-battle compact rows (`packet_<size>_battles.csv`) |
| Diagnostic unit-metrics | `ihbsim unit-metrics ...` | `packet_<size>_unit_metrics.csv` |
| Broad screening | `ihbsim screening ...` | screening summaries / throughput evidence |

See every flag for a mode with:

```bash
ihbsim <mode> --help
```

---

## 2. Uniform options (same name + meaning on every mode)

| Option | Meaning |
|---|---|
| `--output-dir DIR` | Where outputs go (required; created if missing). |
| `--packet 3v3` | Run one team size. |
| `--all-team-sizes` | Run 1v1 through 5v5 together. |
| `--workers N` | Parallel workers; `1` = serial. Omit to use the runner's own default. |
| `--repeats N` | Run N times and report timing variance. Default `1` (single run). |
| `--max-ticks N` | Combat tick cap. |
| `--batch-size N` | Batch size. |
| `--pseudo-modules N` | Pseudo-module count (screening pseudo benchmark / numba scaling benchmark). |
| `--max-rows N` | Row cap for a single packet. |
| `--collect-timing` | Also write the extra timing-summary file. |
| `--show-command` | Print the underlying `python -m ...` command and exit (run nothing). |

**Anything you omit falls back to the underlying runner's own default**, so an
omitted flag reproduces the legacy command exactly.

---

## 3. Copy-paste examples

Replace `<name>` with a descriptive folder name. Examples write under `outputs/`.

### Team-aggregate (diagnostic 210-column CSV)
```bash
# all sizes, serial (the balance-valid default)
ihbsim team-aggregate --all-team-sizes --workers 1 --output-dir outputs/<name>

# a single packet
ihbsim team-aggregate --packet 3v3 --output-dir outputs/<name>

# also emit the opt-in Layer-3 flag CSVs
ihbsim team-aggregate --all-team-sizes --workers 1 --flags --output-dir outputs/<name>
```
Legacy equivalent:
```bash
PYTHONPATH=codebase .venv/Scripts/python.exe -m idle_hero_sim.fast_numba_runner \
  --mode run-packet --emit-team-aggregate --all-team-sizes --workers 1 --output-dir outputs/<name>
```

### Per-battle (diagnostic compact rows)
```bash
ihbsim per-battle --packet 3v3 --output-dir outputs/<name>
ihbsim per-battle --all-team-sizes --output-dir outputs/<name>
# advanced: shard worker output / binary format
ihbsim per-battle --packet 3v3 --shards --format binary --output-dir outputs/<name>
```
Legacy equivalent:
```bash
PYTHONPATH=codebase .venv/Scripts/python.exe -m idle_hero_sim.fast_numba_runner \
  --mode run-packet --packet 3v3 --output-dir outputs/<name>
```

### Unit-metrics (diagnostic per-unit metrics)
```bash
ihbsim unit-metrics --packet 3v3 --output-dir outputs/<name>
ihbsim unit-metrics --all-team-sizes --output-dir outputs/<name>
```
Legacy equivalent:
```bash
PYTHONPATH=codebase .venv/Scripts/python.exe -m idle_hero_sim.fast_numba_runner \
  --mode run-packet --emit-unit-metrics --packet 3v3 --output-dir outputs/<name>
```

### Screening (broad throughput)
```bash
# real broad screening of one packet
ihbsim screening --packet 3v3 --output-dir outputs/<name>

# pseudo throughput benchmark across team sizes (the evidence path)
ihbsim screening --all-team-sizes --pseudo-modules 19 --workers 24 --output-dir outputs/<name>

# bounded single-team pseudo benchmark
ihbsim screening --pseudo-modules 16 --team-size 5 --max-rows 1000000 --output-dir outputs/<name>
```
For screening, `--workers 1` runs serial and `--workers N>1` runs
multiprocessing automatically (override with `--execution-mode` if needed).

Legacy equivalents:
```bash
PYTHONPATH=codebase .venv/Scripts/python.exe -m idle_hero_sim.fast_screening_runner \
  --mode run-packet --packet 3v3 --output-dir outputs/<name>

PYTHONPATH=codebase .venv/Scripts/python.exe -m idle_hero_sim.fast_screening_runner \
  --mode run-pseudo-benchmark --all-team-sizes --benchmark-pseudo-modules 19 \
  --execution-mode multiprocessing --workers 24 --output-dir outputs/<name>
```

---

## 4. Benchmark / timing variance (`--repeats`)

`--repeats N` (N > 1) runs the mode N times and reports how stable the speed is.
Each run writes its normal outputs into `outputs/<name>/run_01`, `run_02`, ...,
and a `benchmark_variance.json` summary is written at the top level with
mean / stdev / variance / min / max / spread / CV%.

```bash
# team-aggregate, serial, all sizes, 5 repeats -> variance report
ihbsim team-aggregate --all-team-sizes --workers 1 --repeats 5 --output-dir outputs/<name>
```

`--repeats 1` (the default) writes straight into `--output-dir` with no extra
wrapper — identical to a single legacy run.

---

## 5. Handy tips

**See the real command without running it** (great for learning / debugging
which script does what):
```bash
ihbsim team-aggregate --all-team-sizes --workers 1 --output-dir outputs/x --show-command
# -> prints the exact  python -m idle_hero_sim.fast_numba_runner ...  line
```

**Escape hatch** — anything after a literal `--` is forwarded verbatim to the
underlying runner, so no rare flag is ever out of reach:
```bash
ihbsim per-battle --packet 3v3 --output-dir outputs/x -- --progress-every 5000
```

---

## 6. Revert (remove the installed command)

`ihbsim` is purely additive. To remove it completely:

```bash
.venv/Scripts/python.exe -m pip uninstall idle-hero-sim
```

The simulators and the legacy `python -m idle_hero_sim.<runner>` commands are
unaffected. Deleting `codebase/idle_hero_sim/cli.py` and `pyproject.toml`
removes every trace of the unification.
