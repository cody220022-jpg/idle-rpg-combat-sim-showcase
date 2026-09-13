"""ihbsim -- Idle Hero Balance Sim unified launcher.

ONE consistent way to launch every simulation mode.

WHAT THIS TOOL DOES NOT DO
--------------------------
It does **not** change any simulation. It does not touch the combat engine,
the data, the speeds, or any output file. Under the hood it simply runs the
exact same validated runner commands that already exist
(``python -m idle_hero_sim.fast_numba_runner ...`` and
``python -m idle_hero_sim.fast_screening_runner ...``). The only thing it
changes is the command you type. Each mode still writes exactly the files it
has always written -- nothing more, nothing less.

You can always see the real command it is about to run: pass ``--show-command``
to print the underlying ``python -m ...`` line (and it is echoed to stderr
before every run anyway).

THE MODES (sub-commands)
------------------------
  ihbsim screening       broad screening throughput (real packet or pseudo benchmark)
  ihbsim team-aggregate  diagnostic team-aggregate 238-column CSV
  ihbsim per-battle      diagnostic per-battle compact rows
  ihbsim unit-metrics    diagnostic per-unit metrics

UNIFORM OPTIONS (same name + meaning on every mode)
---------------------------------------------------
  --output-dir DIR    where outputs go (required; created if missing)
  --packet 3v3        run a single team size
  --all-team-sizes    run 1v1 through 5v5 together
  --workers N         parallelism; 1 = serial. Omit to use the runner default.
  --repeats N         run N times and report timing variance (default 1)
  --max-ticks N       combat tick cap
  --batch-size N      batch size
  --pseudo-modules N  pseudo-module count (screening / numba scaling benchmark)
  --max-rows N        row cap (per single packet)
  --collect-timing    write the extra timing summary

Anything omitted falls back to the underlying runner's own default, so an
omitted flag reproduces the legacy command exactly.

ESCAPE HATCH
------------
Anything after a literal ``--`` is forwarded verbatim to the underlying runner,
so no capability is ever lost::

    ihbsim per-battle --packet 3v3 --output-dir out -- --progress-every 5000
"""

from __future__ import annotations

import argparse
import json
import statistics
import subprocess
import sys
from pathlib import Path

# Underlying runner modules (unchanged, validated).
NUMBA_RUNNER = "idle_hero_sim.fast_numba_runner"
SCREENING_RUNNER = "idle_hero_sim.fast_screening_runner"

# Throughput keys we look for in a run's summary JSON, in priority order.
THROUGHPUT_KEYS = (
    "battles_per_second_warm",
    "rows_per_second_warm",
    "battles_per_second",
    "rows_per_second",
    "battles_per_second_overall",
    "rows_per_second_overall",
)

PACKET_CHOICES = ["1v1", "2v2", "3v3", "4v4", "5v5"]


def _die(message: str) -> "NoReturn":  # noqa: F821 - typing only
    raise SystemExit(f"ihbsim: {message}")


def _quote(token: str) -> str:
    return f'"{token}"' if (" " in token or "\t" in token) else token


def _format_command(runner_module: str, runner_argv: list[str]) -> str:
    cmd = [sys.executable, "-m", runner_module, *runner_argv]
    return " ".join(_quote(c) for c in cmd)


# --------------------------------------------------------------------------- #
# Argv builders: translate the uniform ihbsim flags into the *exact* legacy
# argv for the underlying runner. We only ever pass through flags the user set,
# plus the mode-defining flags, so omitting a flag reproduces the legacy
# default byte-for-byte.
# --------------------------------------------------------------------------- #
def _selection_args(args: argparse.Namespace) -> list[str]:
    if args.all_team_sizes:
        return ["--all-team-sizes"]
    if args.packet:
        return ["--packet", args.packet]
    _die("specify --packet XvX or --all-team-sizes")


def _numba_common(args: argparse.Namespace) -> list[str]:
    out: list[str] = []
    if args.workers is not None:
        out += ["--workers", str(args.workers)]
    if args.max_ticks is not None:
        out += ["--max-ticks", str(args.max_ticks)]
    if args.batch_size is not None:
        out += ["--batch-size", str(args.batch_size)]
    if args.pseudo_modules is not None:
        out += ["--benchmark-pseudo-modules", str(args.pseudo_modules)]
    if args.collect_timing:
        out += ["--collect-timing"]
    return out


def _maybe_max_rows(args: argparse.Namespace, flag: str) -> list[str]:
    if args.max_rows is None:
        return []
    if args.all_team_sizes:
        _die("--max-rows is not supported with --all-team-sizes")
    return [flag, str(args.max_rows)]


def build_team_aggregate(args: argparse.Namespace) -> tuple[str, list[str]]:
    argv = ["--mode", "run-packet", "--emit-team-aggregate"]
    argv += _selection_args(args)
    argv += _numba_common(args)
    argv += _maybe_max_rows(args, "--max-rows")
    if args.flags:
        argv += ["--emit-aggregate-flags"]
    if args.subset_modules:
        argv += ["--subset-modules", args.subset_modules]
    if args.subset_teams:
        argv += ["--subset-teams", args.subset_teams]
    if args.subset_teams_file:
        argv += ["--subset-teams-file", args.subset_teams_file]
    return NUMBA_RUNNER, argv


def build_per_battle(args: argparse.Namespace) -> tuple[str, list[str]]:
    argv = ["--mode", "run-packet"]
    argv += _selection_args(args)
    argv += _numba_common(args)
    argv += _maybe_max_rows(args, "--max-rows")
    if args.shards:
        argv += ["--shard-worker-output"]
    if args.format:
        argv += ["--battle-output-format", args.format]
    return NUMBA_RUNNER, argv


def build_unit_metrics(args: argparse.Namespace) -> tuple[str, list[str]]:
    argv = ["--mode", "run-packet", "--emit-unit-metrics"]
    argv += _selection_args(args)
    argv += _numba_common(args)
    argv += _maybe_max_rows(args, "--max-rows")
    if args.shards:
        argv += ["--shard-worker-output"]
    if args.format:
        argv += ["--unit-metric-format", args.format]
    return NUMBA_RUNNER, argv


def build_screening(args: argparse.Namespace) -> tuple[str, list[str]]:
    # Resolve execution-mode. "auto" derives it from --workers so the screening
    # surface matches the numba surface (workers==1 => serial, else parallel).
    if args.execution_mode == "auto":
        exec_mode = None
        if args.workers is not None and args.workers != 1:
            exec_mode = "multiprocessing"
    else:
        exec_mode = args.execution_mode

    def exec_args() -> list[str]:
        out: list[str] = []
        if exec_mode is not None:
            out += ["--execution-mode", exec_mode]
        if args.workers is not None:
            out += ["--workers", str(args.workers)]
        return out

    def shared_tail() -> list[str]:
        out: list[str] = []
        if args.max_ticks is not None:
            out += ["--max-ticks", str(args.max_ticks)]
        if args.batch_size is not None:
            out += ["--batch-size", str(args.batch_size)]
        if args.collect_timing:
            out += ["--collect-timing"]
        return out

    # 1) Exact pseudo packet across team sizes (the screening throughput
    #    evidence path).
    if args.all_team_sizes:
        argv = ["--mode", "run-pseudo-benchmark", "--all-team-sizes"]
        if args.pseudo_modules is not None:
            argv += ["--benchmark-pseudo-modules", str(args.pseudo_modules)]
        if args.team_sizes:
            argv += ["--team-sizes", args.team_sizes]
        argv += exec_args()
        argv += shared_tail()
        if args.metadata_only:
            argv += ["--metadata-only"]
        return SCREENING_RUNNER, argv

    # 2) Bounded single-team pseudo benchmark.
    if args.pseudo_modules is not None:
        argv = [
            "--mode",
            "run-pseudo-benchmark",
            "--benchmark-pseudo-modules",
            str(args.pseudo_modules),
            "--team-size",
            str(args.team_size),
        ]
        if args.metadata_only:
            argv += ["--metadata-only"]
        else:
            if args.max_rows is None:
                _die(
                    "screening single-team pseudo benchmark needs --max-rows "
                    "(bounded benchmark), or use --all-team-sizes / --metadata-only"
                )
            argv += ["--max-benchmark-rows", str(args.max_rows)]
        argv += exec_args()
        argv += shared_tail()
        return SCREENING_RUNNER, argv

    # 3) Real broad screening of one packet.
    if not args.packet:
        _die(
            "screening: specify --packet XvX (real screening), or "
            "--all-team-sizes / --pseudo-modules for a pseudo benchmark"
        )
    argv = ["--mode", "run-packet", "--packet", args.packet]
    argv += exec_args()
    if args.aggregation_mode is not None:
        argv += ["--aggregation-mode", args.aggregation_mode]
    if args.aggregation_chunk_size is not None:
        argv += ["--aggregation-chunk-size", str(args.aggregation_chunk_size)]
    if args.include_compact_battle_results:
        argv += ["--include-compact-battle-results"]
    argv += shared_tail()
    return SCREENING_RUNNER, argv


BUILDERS = {
    "screening": build_screening,
    "team-aggregate": build_team_aggregate,
    "per-battle": build_per_battle,
    "unit-metrics": build_unit_metrics,
}


# --------------------------------------------------------------------------- #
# Execution + the uniform --repeats variance harness.
# --------------------------------------------------------------------------- #
def _run_once(runner_module: str, runner_argv: list[str], *, echo: bool = True) -> int:
    cmd = [sys.executable, "-m", runner_module, *runner_argv]
    if echo:
        print(">>> " + _format_command(runner_module, runner_argv), file=sys.stderr)
    return subprocess.run(cmd).returncode


def _summary_order_key(path: Path) -> tuple:
    name = path.name
    return (
        0 if "combined" in name else 1,
        0 if "run_summary" in name else 1,
        name,
    )


def _extract_throughput(run_dir: Path) -> tuple[str | None, float | None, str | None]:
    candidates = sorted(run_dir.glob("*summary*.json"), key=_summary_order_key)
    for path in candidates:
        try:
            data = json.loads(path.read_text())
        except (OSError, ValueError):
            continue
        if not isinstance(data, dict):
            continue
        for key in THROUGHPUT_KEYS:
            value = data.get(key)
            if isinstance(value, (int, float)):
                return key, float(value), path.name
    return None, None, None


def _variance_stats(values: list[float]) -> dict:
    if not values:
        return {}
    count = len(values)
    mean = statistics.fmean(values)
    if count > 1:
        stdev = statistics.stdev(values)
        variance = statistics.variance(values)
    else:
        stdev = 0.0
        variance = 0.0
    return {
        "n": count,
        "mean": mean,
        "stdev": stdev,
        "variance": variance,
        "min": min(values),
        "max": max(values),
        "spread": max(values) - min(values),
        "cv_percent": (stdev / mean * 100.0) if mean else None,
    }


def _print_variance_table(results: list[dict], stats: dict) -> None:
    print("", file=sys.stderr)
    print("ihbsim benchmark (timing variance)", file=sys.stderr)
    print("-" * 52, file=sys.stderr)
    for record in results:
        value = record["throughput"]
        shown = f"{value:,.3f}" if isinstance(value, (int, float)) else "n/a"
        print(
            f"  run {record['run']:>2}: {shown:>18}  "
            f"[{record.get('throughput_key') or '?'}]",
            file=sys.stderr,
        )
    print("-" * 52, file=sys.stderr)
    if stats:
        print(f"  n        : {stats['n']}", file=sys.stderr)
        print(f"  mean     : {stats['mean']:,.3f}", file=sys.stderr)
        print(f"  stdev    : {stats['stdev']:,.3f}", file=sys.stderr)
        print(f"  variance : {stats['variance']:,.3f}", file=sys.stderr)
        print(f"  min/max  : {stats['min']:,.3f} / {stats['max']:,.3f}", file=sys.stderr)
        print(f"  spread   : {stats['spread']:,.3f}", file=sys.stderr)
        cv = stats.get("cv_percent")
        if cv is not None:
            print(f"  cv       : {cv:.4f}%", file=sys.stderr)
    print("", file=sys.stderr)


def _benchmark(
    runner_module: str,
    base_argv: list[str],
    output_dir: Path,
    repeats: int,
) -> int:
    output_dir.mkdir(parents=True, exist_ok=True)
    results: list[dict] = []
    for index in range(1, repeats + 1):
        run_dir = output_dir / f"run_{index:02d}"
        argv = [*base_argv, "--output-dir", str(run_dir)]
        print(f"[ihbsim] repeat {index}/{repeats} -> {run_dir}", file=sys.stderr)
        code = _run_once(runner_module, argv)
        if code != 0:
            print(
                f"[ihbsim] repeat {index} exited with code {code}; aborting benchmark",
                file=sys.stderr,
            )
            return code
        key, value, summary_file = _extract_throughput(run_dir)
        results.append(
            {
                "run": index,
                "dir": str(run_dir),
                "throughput_key": key,
                "throughput": value,
                "summary_file": summary_file,
            }
        )
        shown = f"{value:,.3f}" if isinstance(value, (int, float)) else "n/a"
        print(f"[ihbsim] repeat {index} throughput: {shown} [{key}]", file=sys.stderr)

    values = [r["throughput"] for r in results if isinstance(r["throughput"], (int, float))]
    stats = _variance_stats(values)
    report = {
        "tool": "ihbsim",
        "repeats": repeats,
        "runner_module": runner_module,
        "base_argv": base_argv,
        "throughput_unit": results[0]["throughput_key"] if results else None,
        "runs": results,
        "variance": stats,
    }
    report_path = output_dir / "benchmark_variance.json"
    report_path.write_text(json.dumps(report, indent=2))
    _print_variance_table(results, stats)
    print(f"[ihbsim] wrote {report_path}", file=sys.stderr)
    return 0


# --------------------------------------------------------------------------- #
# Argument parser.
# --------------------------------------------------------------------------- #
def _common_parent() -> argparse.ArgumentParser:
    parent = argparse.ArgumentParser(add_help=False)
    group = parent.add_argument_group("uniform options (identical on every mode)")
    selection = group.add_mutually_exclusive_group()
    selection.add_argument(
        "--packet", choices=PACKET_CHOICES, help="Run a single team size (e.g. 3v3)."
    )
    selection.add_argument(
        "--all-team-sizes",
        action="store_true",
        help="Run 1v1 through 5v5 together in one run.",
    )
    group.add_argument(
        "--output-dir",
        type=Path,
        required=True,
        help="Directory for outputs (created if missing).",
    )
    group.add_argument(
        "--workers",
        type=int,
        default=None,
        help="Parallel workers; 1 = serial. Omit to use the runner default.",
    )
    group.add_argument(
        "--repeats",
        type=int,
        default=1,
        help="Run N times and report timing variance. Default 1 (single run, "
        "identical to the legacy command; output goes straight to --output-dir).",
    )
    group.add_argument("--max-ticks", type=int, default=None, help="Combat tick cap.")
    group.add_argument("--batch-size", type=int, default=None, help="Batch size.")
    group.add_argument(
        "--pseudo-modules",
        type=int,
        default=None,
        help="Pseudo-module count (screening pseudo benchmark / numba scaling benchmark).",
    )
    group.add_argument(
        "--max-rows", type=int, default=None, help="Row cap for a single packet."
    )
    group.add_argument(
        "--collect-timing",
        action="store_true",
        help="Write the extra timing summary file.",
    )
    group.add_argument(
        "--show-command",
        action="store_true",
        help="Print the underlying 'python -m ...' command and exit without running it.",
    )
    return parent


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="ihbsim",
        description=(
            "Idle Hero Balance Sim -- one consistent launcher for every "
            "simulation mode. It changes only the command you type, never any "
            "simulation output."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Examples:\n"
            "  ihbsim team-aggregate --all-team-sizes --workers 1 --output-dir out/ta\n"
            "  ihbsim team-aggregate --all-team-sizes --workers 1 --repeats 5 --output-dir out/ta_bench\n"
            "  ihbsim per-battle --packet 3v3 --output-dir out/pb\n"
            "  ihbsim unit-metrics --packet 3v3 --output-dir out/um\n"
            "  ihbsim screening --all-team-sizes --pseudo-modules 19 --workers 24 --output-dir out/scr\n"
            "\nUse 'ihbsim <mode> --help' for the flags of a specific mode."
        ),
    )
    parent = _common_parent()
    sub = parser.add_subparsers(dest="command", required=True, metavar="<mode>")

    # team-aggregate
    p_ta = sub.add_parser(
        "team-aggregate",
        parents=[parent],
        help="diagnostic team-aggregate 238-column CSV",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        description="Diagnostic team-aggregate mode (writes packet_<size>_team_aggregate.csv).",
    )
    p_ta.add_argument(
        "--flags",
        action="store_true",
        help="Also write the opt-in Layer-3 aggregate flag CSVs "
        "(--emit-aggregate-flags). Evidence markers only.",
    )
    p_ta.add_argument(
        "--subset-modules",
        default="",
        help="TARGETED either-side subset by module name(s), comma-separated "
        "(PERF-004 subset wiring): only battles where either side contains a "
        "named module.",
    )
    p_ta.add_argument(
        "--subset-teams",
        default="",
        help="TARGETED either-side subset by canonical team id(s), "
        "comma-separated (e.g. 5v5_T0087) — the Mode-1 screening hand-off. "
        "Combinable with --subset-modules (union).",
    )
    p_ta.add_argument(
        "--subset-teams-file",
        default="",
        help="File of team ids, one per line ('#' comments ignored). Merged "
        "with --subset-teams.",
    )

    # per-battle
    p_pb = sub.add_parser(
        "per-battle",
        parents=[parent],
        help="diagnostic per-battle compact rows",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        description="Diagnostic per-battle compact rows (the numba runner default mode).",
    )
    p_pb.add_argument(
        "--shards",
        action="store_true",
        help="Shard worker output (--shard-worker-output).",
    )
    p_pb.add_argument(
        "--format",
        choices=["csv", "binary"],
        default=None,
        help="Per-battle output format (--battle-output-format).",
    )

    # unit-metrics
    p_um = sub.add_parser(
        "unit-metrics",
        parents=[parent],
        help="diagnostic per-unit metrics",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        description="Diagnostic per-unit metrics (--emit-unit-metrics).",
    )
    p_um.add_argument(
        "--shards",
        action="store_true",
        help="Shard worker output (--shard-worker-output).",
    )
    p_um.add_argument(
        "--format",
        choices=["csv", "binary"],
        default=None,
        help="Unit-metric output format (--unit-metric-format).",
    )

    # screening
    p_scr = sub.add_parser(
        "screening",
        parents=[parent],
        help="broad screening throughput (real packet or pseudo benchmark)",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        description=(
            "Broad screening. Three ways to call it:\n"
            "  --packet XvX                      real broad screening of one packet\n"
            "  --all-team-sizes --pseudo-modules N  exact pseudo packet across sizes (throughput evidence)\n"
            "  --pseudo-modules N --max-rows R   bounded single-team pseudo benchmark"
        ),
    )
    p_scr.add_argument(
        "--execution-mode",
        choices=["auto", "serial", "multiprocessing"],
        default="auto",
        help="auto (default) derives from --workers (1=serial, else multiprocessing).",
    )
    p_scr.add_argument(
        "--aggregation-mode",
        choices=["legacy", "compact"],
        default=None,
        help="Screening aggregation mode (runner default: legacy).",
    )
    p_scr.add_argument(
        "--aggregation-chunk-size",
        type=int,
        default=None,
        help="Force deterministic chunk-local aggregation (compact mode).",
    )
    p_scr.add_argument(
        "--team-size",
        type=int,
        default=5,
        help="Team size for a single-team pseudo benchmark (default 5).",
    )
    p_scr.add_argument(
        "--team-sizes",
        default=None,
        help="Comma-separated team sizes for the exact pseudo packet (default 1,2,3,4,5).",
    )
    p_scr.add_argument(
        "--include-compact-battle-results",
        action="store_true",
        help="Opt in to compact per-battle rows (real screening only).",
    )
    p_scr.add_argument(
        "--metadata-only",
        action="store_true",
        help="Write pseudo packet metadata without running battles.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    raw = list(sys.argv[1:] if argv is None else argv)

    # Split off an optional verbatim passthrough after a literal '--'.
    passthrough: list[str] = []
    if "--" in raw:
        index = raw.index("--")
        passthrough = raw[index + 1 :]
        raw = raw[:index]

    parser = build_parser()
    args = parser.parse_args(raw)

    builder = BUILDERS[args.command]
    runner_module, base_argv = builder(args)
    base_argv += passthrough

    if args.repeats < 1:
        parser.error("--repeats must be >= 1")

    if args.show_command:
        full = [*base_argv, "--output-dir", str(args.output_dir)]
        print(_format_command(runner_module, full))
        return 0

    if args.repeats == 1:
        full = [*base_argv, "--output-dir", str(args.output_dir)]
        return _run_once(runner_module, full)

    return _benchmark(runner_module, base_argv, args.output_dir, args.repeats)


if __name__ == "__main__":
    sys.exit(main())
