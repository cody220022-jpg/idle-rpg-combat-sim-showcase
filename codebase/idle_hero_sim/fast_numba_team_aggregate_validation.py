"""Validation suite for the diagnostic team-aggregate runner integration.

This proves the `fast_numba_runner` aggregate mode (`run_packet_team_aggregate`,
exposed on the CLI as `--emit-team-aggregate`) is a correct streaming front end
for the already-validated `team_aggregate.py` layer.

What it proves (tiny packets only):
* Runner equivalence - the `packet_<size>_team_aggregate.csv` produced by the
  streaming runner equals the validated `aggregate_teams` helper applied to the
  exact per-battle rows the runner would otherwise emit (read back from a normal
  `run_packet` run on the same packet / max_ticks). 1v1 and 2v2.
* Serial / multiworker determinism - aggregate mode runs battles through the
  worker pool when `workers>1`, so workers=1 and workers=2 must produce a
  byte-identical aggregate CSV. 1v1 and 2v2.
* Output contract - aggregate mode writes `packet_<size>_team_aggregate.csv` and
  the standard catalog/run metadata, but NO per-battle CSV, NO unit metrics
  (csv or binary), NO binary battle table, and NO flagged-replay file, and (with
  flags off) NO flag/followup CSVs. The run summary advertises
  battle_rows_emitted=False / unit_metrics_emitted=False / aggregate_flags_emitted=False.

Opt-in Layer-3 flag emission (`--emit-aggregate-flags`, off by default):
* Pure-layer equivalence - with `--emit-aggregate-flags` the runner additionally
  writes `packet_<size>_team_aggregate_flags.csv` and
  `packet_<size>_team_diagnostic_followups.csv`, and those are BYTE-IDENTICAL to
  the pure `flag_team_aggregate()` layer applied to the runner's own finalized
  aggregate rows (no reordering / post-processing / column drift). 1v1 and 2v2.
* Aggregate invariance - the 238-column `packet_<size>_team_aggregate.csv` is
  byte-identical with and without `--emit-aggregate-flags`. 1v1 and 2v2.
* Opt-in only - without `--emit-aggregate-flags` the two flag files are absent
  and the summary advertises aggregate_flags_emitted=False; passing
  `--emit-aggregate-flags` without `--emit-team-aggregate` is rejected.
* Flag determinism - the flag / followup CSVs are byte-identical for workers=1
  and workers=2 (the flag layer is a deterministic function of the
  order-independent finalized aggregate). 1v1 and 2v2.

Out of scope here: flag THRESHOLD/severity semantics (crafted-row coverage lives
in `team_aggregate_flags_validation.py`, the pure layer's own suite), targeted
drilldown, unit-metric changes, combat changes. The emitted flags are diagnostic
EVIDENCE markers only (not balance verdicts or fix recommendations) and stay
separate from screening. This suite does not touch the sharded worker path
(`--shard-worker-output`), which aggregate mode rejects.
"""

from __future__ import annotations

import csv
import json
import sys
import tempfile
import time
import unittest
from decimal import Decimal
from pathlib import Path

from .binary_unit_metrics import (
    battle_binary_manifest_path,
    unit_metric_binary_manifest_path,
)
from .fast_numba_runner import (
    NUMBA_SIM_VERSION,
    PARITY_MAX_TICKS,
    main,
    run_packet,
    run_packet_team_aggregate,
)
from .team_aggregate import TEAM_AGGREGATE_FIELDS, aggregate_teams
from .team_aggregate_flags import (
    FLAG_FIELDS,
    FOLLOWUP_FIELDS,
    flag_team_aggregate,
    write_flags_csv,
    write_followups_csv,
)

_IDENTITY_FIELDS = ("packet_name", "team_id", "team_modules", "team_role_shell")

# 1v1 all-vs-all over the 11 active modules => 11 teams; 2v2 legal teams => 55.
_EXPECTED_TEAMS = {"1v1": 11, "2v2": 55}
_EXPECTED_BATTLES = {"1v1": 121, "2v2": 3025}


def load_csv_rows(path: Path) -> list[dict[str, str]]:
    with path.open(newline="") as handle:
        return list(csv.DictReader(handle))


class FastNumbaTeamAggregateValidationTests(unittest.TestCase):
    # -- helpers ------------------------------------------------------------

    def _assert_runner_equals_helper(self, packet: str):
        """Run normal + aggregate mode on `packet`; prove the aggregate CSV equals
        the validated helper applied to the runner's own per-battle CSV."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            normal_dir = root / "normal"
            aggregate_dir = root / "aggregate"
            batch = 7 if packet == "1v1" else 11
            run_packet(
                normal_dir, packet, max_ticks=PARITY_MAX_TICKS, workers=1, batch_size=batch, progress_every=0
            )
            summary = run_packet_team_aggregate(
                aggregate_dir, packet, max_ticks=PARITY_MAX_TICKS, workers=1, batch_size=batch, progress_every=0
            )
            battle_rows = load_csv_rows(normal_dir / f"packet_{packet}_battles.csv")
            aggregate_path = aggregate_dir / f"packet_{packet}_team_aggregate.csv"
            with aggregate_path.open(newline="") as handle:
                reader = csv.DictReader(handle)
                header = reader.fieldnames
                actual_rows = list(reader)

        # The independent expectation is the validated batch helper over the
        # exact per-battle rows the runner produced (read back as CSV strings).
        expected_rows = aggregate_teams(battle_rows)

        self.assertEqual(header, TEAM_AGGREGATE_FIELDS, f"{packet}: aggregate header")
        self.assertEqual(len(actual_rows), _EXPECTED_TEAMS[packet], f"{packet}: team count")
        self.assertEqual(int(summary["battles_processed"]), _EXPECTED_BATTLES[packet], f"{packet}: battles")
        self.assertEqual(int(summary["team_rows_written"]), _EXPECTED_TEAMS[packet], f"{packet}: team rows")

        expected_by_id = {row["team_id"]: row for row in expected_rows}
        actual_by_id = {row["team_id"]: row for row in actual_rows}
        self.assertEqual(set(actual_by_id), set(expected_by_id), f"{packet}: team_id set")
        # finalize() / the runner must emit teams sorted by team_id.
        self.assertEqual(
            [row["team_id"] for row in actual_rows], sorted(actual_by_id), f"{packet}: sort order"
        )
        for team_id, expected in expected_by_id.items():
            got = actual_by_id[team_id]
            self.assertEqual(set(got), set(TEAM_AGGREGATE_FIELDS), f"{packet}/{team_id}: keys")
            for field in TEAM_AGGREGATE_FIELDS:
                where = f"{packet}/{team_id}/{field}"
                if field in _IDENTITY_FIELDS:
                    self.assertEqual(got[field], str(expected[field]), where)
                else:
                    # Exact (not tolerance): the runner streams the same battle
                    # values the helper batches, so every sum / rate must match
                    # to the last digit.
                    self.assertEqual(
                        Decimal(got[field]),
                        Decimal(str(expected[field])),
                        f"{where}: {got[field]} vs {expected[field]}",
                    )

    # -- runner equals validated helper -------------------------------------

    def test_01_runner_aggregate_matches_helper_1v1(self):
        self._assert_runner_equals_helper("1v1")

    def test_02_runner_aggregate_matches_helper_2v2(self):
        self._assert_runner_equals_helper("2v2")

    # -- serial / multiworker determinism -----------------------------------

    def test_03_serial_vs_multiworker_determinism(self):
        for packet in ("1v1", "2v2"):
            with self.subTest(packet=packet):
                with tempfile.TemporaryDirectory() as tmp:
                    root = Path(tmp)
                    serial_dir = root / "serial"
                    multi_dir = root / "multi"
                    run_packet_team_aggregate(
                        serial_dir, packet, max_ticks=PARITY_MAX_TICKS, workers=1, batch_size=7, progress_every=0
                    )
                    run_packet_team_aggregate(
                        multi_dir, packet, max_ticks=PARITY_MAX_TICKS, workers=2, batch_size=11, progress_every=0
                    )
                    serial_csv = (serial_dir / f"packet_{packet}_team_aggregate.csv").read_bytes()
                    multi_csv = (multi_dir / f"packet_{packet}_team_aggregate.csv").read_bytes()
                self.assertEqual(serial_csv, multi_csv, f"{packet}: serial vs multiworker aggregate differs")

    # -- output contract ----------------------------------------------------

    def test_04_no_per_battle_or_unit_outputs(self):
        packet = "1v1"
        with tempfile.TemporaryDirectory() as tmp:
            aggregate_dir = Path(tmp) / "aggregate"
            summary = run_packet_team_aggregate(
                aggregate_dir, packet, max_ticks=PARITY_MAX_TICKS, workers=1, batch_size=7, progress_every=0
            )
            present = {
                "team_aggregate": (aggregate_dir / f"packet_{packet}_team_aggregate.csv").exists(),
                "team_catalog": (aggregate_dir / f"packet_{packet}_team_catalog.csv").exists(),  # A3 rename (12c)
                "module_summary": (aggregate_dir / f"packet_{packet}_module_summary.csv").exists(),
                "run_summary": (aggregate_dir / f"packet_{packet}_run_summary.json").exists(),
            }
            absent = {
                "battles_csv": (aggregate_dir / f"packet_{packet}_battles.csv").exists(),
                "unit_metrics_csv": (aggregate_dir / f"packet_{packet}_unit_metrics.csv").exists(),
                "flagged_replays": (aggregate_dir / f"packet_{packet}_flagged_replays.jsonl").exists(),
                "worker_shards": (aggregate_dir / "_worker_shards").exists(),
                "binary_battle_manifest": battle_binary_manifest_path(aggregate_dir, packet).exists(),
                "binary_unit_manifest": unit_metric_binary_manifest_path(aggregate_dir, packet).exists(),
                # Layer-3 flag files are opt-in only: they must be ABSENT unless
                # --emit-aggregate-flags is set.
                "aggregate_flags_csv": (aggregate_dir / f"packet_{packet}_team_aggregate_flags.csv").exists(),
                "diagnostic_followups_csv": (aggregate_dir / f"packet_{packet}_team_diagnostic_followups.csv").exists(),
            }

        for name, exists in present.items():
            self.assertTrue(exists, f"expected {name} to be written in aggregate mode")
        for name, exists in absent.items():
            self.assertFalse(exists, f"{name} must NOT be written in aggregate mode")

        self.assertEqual(summary["mode"], "team-aggregate")
        self.assertFalse(summary["battle_rows_emitted"])
        self.assertFalse(summary["unit_metrics_emitted"])
        self.assertFalse(summary["csv_output_included"])
        self.assertFalse(summary["aggregate_flags_emitted"])
        self.assertEqual(int(summary["flag_rows_written"]), 0)
        self.assertEqual(int(summary["followup_rows_written"]), 0)
        self.assertEqual(int(summary["team_rows_written"]), _EXPECTED_TEAMS[packet])

    # -- opt-in Layer-3 flag emission ---------------------------------------

    def _assert_runner_flags_equal_pure(self, packet: str):
        """With --emit-aggregate-flags, the runner-emitted flag/followup CSVs must
        be byte-identical to the pure ``flag_team_aggregate`` layer applied to the
        runner's own finalized aggregate rows (read back from the aggregate CSV)."""
        batch = 7 if packet == "1v1" else 11
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            aggregate_dir = root / "aggregate"
            summary = run_packet_team_aggregate(
                aggregate_dir,
                packet,
                max_ticks=PARITY_MAX_TICKS,
                workers=1,
                batch_size=batch,
                progress_every=0,
                emit_aggregate_flags=True,
            )
            aggregate_path = aggregate_dir / f"packet_{packet}_team_aggregate.csv"
            flags_path = aggregate_dir / f"packet_{packet}_team_aggregate_flags.csv"
            followups_path = aggregate_dir / f"packet_{packet}_team_diagnostic_followups.csv"
            self.assertTrue(flags_path.exists(), f"{packet}: flags CSV written")
            self.assertTrue(followups_path.exists(), f"{packet}: followups CSV written")

            # Independent expectation: the pure layer over the runner's own
            # finalized aggregate rows (CSV round-trip; the layer parses str and
            # Decimal/int identically).
            rows = load_csv_rows(aggregate_path)
            expected_flags, expected_followups = flag_team_aggregate(rows)

            # Re-serialize the pure output and require BYTE equality with the
            # runner output -- this catches any reordering, post-processing, or
            # column drift the runner might have introduced.
            expect_dir = root / "expected"
            expect_dir.mkdir()
            exp_flags = expect_dir / "flags.csv"
            exp_followups = expect_dir / "followups.csv"
            write_flags_csv(exp_flags, expected_flags)
            write_followups_csv(exp_followups, expected_followups)

            self.assertEqual(
                flags_path.read_bytes(), exp_flags.read_bytes(), f"{packet}: flags CSV != pure flag_team_aggregate"
            )
            self.assertEqual(
                followups_path.read_bytes(),
                exp_followups.read_bytes(),
                f"{packet}: followups CSV != pure flag_team_aggregate",
            )

        # The run summary must advertise the opt-in and counts that match.
        self.assertTrue(summary["aggregate_flags_emitted"], f"{packet}: aggregate_flags_emitted")
        self.assertEqual(int(summary["flag_rows_written"]), len(expected_flags), f"{packet}: flag_rows_written")
        self.assertEqual(
            int(summary["followup_rows_written"]), len(expected_followups), f"{packet}: followup_rows_written"
        )
        # One followup per flag.
        self.assertEqual(len(expected_flags), len(expected_followups), f"{packet}: flag/followup 1:1")

    def test_05_runner_flags_equal_pure_layer_1v1(self):
        self._assert_runner_flags_equal_pure("1v1")

    def test_06_runner_flags_equal_pure_layer_2v2(self):
        self._assert_runner_flags_equal_pure("2v2")

    def test_07_emitted_flag_followup_headers(self):
        """Emitted flag/followup CSVs carry exactly FLAG_FIELDS / FOLLOWUP_FIELDS."""
        packet = "1v1"
        with tempfile.TemporaryDirectory() as tmp:
            aggregate_dir = Path(tmp) / "aggregate"
            run_packet_team_aggregate(
                aggregate_dir,
                packet,
                max_ticks=PARITY_MAX_TICKS,
                workers=1,
                batch_size=7,
                progress_every=0,
                emit_aggregate_flags=True,
            )
            flags_path = aggregate_dir / f"packet_{packet}_team_aggregate_flags.csv"
            followups_path = aggregate_dir / f"packet_{packet}_team_diagnostic_followups.csv"
            with flags_path.open(newline="") as handle:
                self.assertEqual(csv.DictReader(handle).fieldnames, FLAG_FIELDS, "flags header")
            with followups_path.open(newline="") as handle:
                self.assertEqual(csv.DictReader(handle).fieldnames, FOLLOWUP_FIELDS, "followups header")

    def test_08_aggregate_csv_unchanged_with_and_without_flags(self):
        """The 238-column aggregate CSV must be byte-identical whether or not the
        opt-in flag files are emitted; the flag files appear only with the opt-in."""
        for packet in ("1v1", "2v2"):
            with self.subTest(packet=packet):
                batch = 7 if packet == "1v1" else 11
                with tempfile.TemporaryDirectory() as tmp:
                    root = Path(tmp)
                    no_flags = root / "no_flags"
                    with_flags = root / "with_flags"
                    run_packet_team_aggregate(
                        no_flags, packet, max_ticks=PARITY_MAX_TICKS, workers=1, batch_size=batch, progress_every=0
                    )
                    run_packet_team_aggregate(
                        with_flags,
                        packet,
                        max_ticks=PARITY_MAX_TICKS,
                        workers=1,
                        batch_size=batch,
                        progress_every=0,
                        emit_aggregate_flags=True,
                    )
                    base_csv = (no_flags / f"packet_{packet}_team_aggregate.csv").read_bytes()
                    flagged_csv = (with_flags / f"packet_{packet}_team_aggregate.csv").read_bytes()
                    self.assertEqual(base_csv, flagged_csv, f"{packet}: aggregate CSV changed when flags emitted")
                    # opt-in files exist only on the flagged side
                    self.assertFalse(
                        (no_flags / f"packet_{packet}_team_aggregate_flags.csv").exists(), f"{packet}: stray flags"
                    )
                    self.assertFalse(
                        (no_flags / f"packet_{packet}_team_diagnostic_followups.csv").exists(),
                        f"{packet}: stray followups",
                    )
                    self.assertTrue(
                        (with_flags / f"packet_{packet}_team_aggregate_flags.csv").exists(), f"{packet}: flags present"
                    )
                    self.assertTrue(
                        (with_flags / f"packet_{packet}_team_diagnostic_followups.csv").exists(),
                        f"{packet}: followups present",
                    )

    def test_09_flags_serial_vs_multiworker_determinism(self):
        """Flag/followup CSVs must be byte-identical for workers=1 and workers=2."""
        for packet in ("1v1", "2v2"):
            with self.subTest(packet=packet):
                with tempfile.TemporaryDirectory() as tmp:
                    root = Path(tmp)
                    serial_dir = root / "serial"
                    multi_dir = root / "multi"
                    run_packet_team_aggregate(
                        serial_dir,
                        packet,
                        max_ticks=PARITY_MAX_TICKS,
                        workers=1,
                        batch_size=7,
                        progress_every=0,
                        emit_aggregate_flags=True,
                    )
                    run_packet_team_aggregate(
                        multi_dir,
                        packet,
                        max_ticks=PARITY_MAX_TICKS,
                        workers=2,
                        batch_size=11,
                        progress_every=0,
                        emit_aggregate_flags=True,
                    )
                    for name in (
                        f"packet_{packet}_team_aggregate_flags.csv",
                        f"packet_{packet}_team_diagnostic_followups.csv",
                    ):
                        serial_bytes = (serial_dir / name).read_bytes()
                        multi_bytes = (multi_dir / name).read_bytes()
                        self.assertEqual(serial_bytes, multi_bytes, f"{packet}/{name}: serial vs multiworker differs")

    def test_10_emit_aggregate_flags_requires_team_aggregate(self):
        """--emit-aggregate-flags without --emit-team-aggregate is rejected (the
        flag layer needs finalized aggregate rows that only aggregate mode produces)."""
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "out"
            with self.assertRaises(SystemExit):
                main(
                    [
                        "--mode",
                        "run-packet",
                        "--packet",
                        "1v1",
                        "--emit-aggregate-flags",
                        "--output-dir",
                        str(out),
                        "--max-ticks",
                        str(PARITY_MAX_TICKS),
                    ]
                )
            # The gate fires before any battle run, so no flag files are produced.
            self.assertFalse((out / "packet_1v1_team_aggregate_flags.csv").exists())


def run_validation_report(output_dir: str | Path):
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(FastNumbaTeamAggregateValidationTests)
    started = time.perf_counter()
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    elapsed = time.perf_counter() - started
    total = result.testsRun
    failures = [{"test": str(test), "traceback": tb} for test, tb in result.failures + result.errors]
    report = {
        "layer": "diagnostic_team_aggregate_runner_integration",
        "simulator_core": NUMBA_SIM_VERSION,
        "source_module": "fast_numba_runner.py (run_packet_team_aggregate / --emit-team-aggregate [+ --emit-aggregate-flags])",
        "output_schema_columns": len(TEAM_AGGREGATE_FIELDS),
        "tests_run": total,
        "passed": total - len(failures),
        "failures": len(failures),
        "success": result.wasSuccessful(),
        "elapsed_seconds": round(elapsed, 6),
        "parity_max_ticks": PARITY_MAX_TICKS,
        "failure_details": failures,
    }
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "fast_numba_team_aggregate_validation_report.json").write_text(json.dumps(report, indent=2))
    lines = [
        "# Diagnostic Team Aggregate Runner Integration Validation Report",
        "",
        f"Simulator core: {NUMBA_SIM_VERSION}",
        f"Output schema columns: {len(TEAM_AGGREGATE_FIELDS)}",
        f"Tests run: {total}",
        f"Passed: {total - len(failures)}",
        f"Failures/errors: {len(failures)}",
        f"Success: {result.wasSuccessful()}",
        f"Elapsed seconds: {elapsed:.6f}",
        f"Parity max_ticks: {PARITY_MAX_TICKS}",
    ]
    if failures:
        lines.append("")
        lines.append("## Failures")
        for failure in failures:
            lines.append(f"- {failure['test']}")
    else:
        lines.append("")
        lines.append("All team aggregate runner integration tests passed.")
    (output_dir / "fast_numba_team_aggregate_validation_report.md").write_text("\n".join(lines) + "\n")
    return report


if __name__ == "__main__":
    validation = run_validation_report(
        Path(__file__).resolve().parents[1] / "fast_numba_team_aggregate_validation_outputs"
    )
    sys.exit(0 if validation["success"] else 1)
