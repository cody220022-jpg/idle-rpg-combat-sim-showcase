from __future__ import annotations

import csv
import json
import math
import sys
import tempfile
import time
import unittest
from decimal import Decimal, InvalidOperation
from pathlib import Path

import numpy as np

from .binary_unit_metrics import (
    battle_binary_manifest_path,
    export_binary_unit_metrics,
    export_binary_table,
    iter_binary_rows,
    iter_binary_unit_metric_rows,
    load_manifest,
    unit_metric_binary_manifest_path,
    write_command_reference,
)
from .config import BUFF_PCT, COOLDOWN, DOT_MULT, SKILLSETS
from .fast_numba_core import combine_team_arrays, numba_battle_result, numba_battle_row, numba_team_arrays, simulate_numba_battle
from .fast_numba_runner import DEFAULT_WORKERS, NUMBA_SIM_VERSION, PARITY_MAX_TICKS, run_packet
from .fast_packet_runner import run_packet as run_fast_packet
from .fast_opcode_core import M_CC_APPLICATIONS, M_COOLDOWN_FREEZES, M_HP_DAMAGE_DEALT, M_LOST_CC, compile_team, opcode_battle_row
from .fast_opcode_runner import config_snapshot as opcode_config_snapshot
from .packet_runner import ACTIVE_MODULES, BATTLE_FIELDS, EXPORTED_METRIC_FIELDS, UNIT_METRIC_FIELDS, TeamSpec, count_rows, legal_teams

TOL = 1e-6


def close(a: float, b: float, tol: float = TOL) -> bool:
    return abs(a - b) <= tol


def team(team_id: str, *modules: str) -> TeamSpec:
    return TeamSpec(team_id, tuple(modules), len(modules))


def compare_rows(expected: dict, actual: dict, ignored: set[str] | None = None) -> list[tuple[str, object, object]]:
    ignored = ignored or {"config_hash"}
    mismatches = []
    for field in BATTLE_FIELDS:
        if field in ignored:
            continue
        left = expected[field]
        right = actual[field]
        try:
            ok = math.isclose(float(left), float(right), rel_tol=0.0, abs_tol=TOL)
        except (TypeError, ValueError):
            ok = left == right
        if not ok:
            mismatches.append((field, left, right))
    return mismatches


def direct_numba_row(defender: TeamSpec, attacker: TeamSpec, max_ticks: int = PARITY_MAX_TICKS) -> dict:
    return numba_battle_row("direct", 1, defender, attacker, "hash", max_ticks)


def opcode_reference_row(defender: TeamSpec, attacker: TeamSpec, max_ticks: int = PARITY_MAX_TICKS) -> dict:
    return opcode_battle_row("direct", 1, compile_team(defender), compile_team(attacker), "hash", max_ticks)


def current_validated_baseline_path(packet: str) -> Path:
    """Current, retained public regression fixture."""
    return Path(__file__).resolve().parents[2] / "tests" / "fixtures" / f"packet_{packet}_ticks1000.csv"


def load_csv_rows(path: Path) -> list[dict[str, str]]:
    with path.open(newline="") as handle:
        return list(csv.DictReader(handle))


def normalized_rows(rows: list[dict[str, str]]) -> list[dict[str, str]]:
    return [{key: value for key, value in row.items() if key != "config_hash"} for row in rows]


def exact_numeric_rows(rows: list[dict[str, str]]) -> list[dict[str, str | Decimal]]:
    normalized = []
    for row in normalized_rows(rows):
        exact_row = {}
        for key, value in row.items():
            try:
                exact_row[key] = Decimal(value)
            except InvalidOperation:
                exact_row[key] = value
        normalized.append(exact_row)
    return normalized


def assert_unit_metrics_reconcile(testcase: unittest.TestCase, battle_rows: list[dict[str, str]], unit_rows: list[dict[str, str]]):
    by_battle = {int(row["battle_index"]): row for row in battle_rows}
    grouped: dict[tuple[int, str], list[dict[str, str]]] = {}
    for row in unit_rows:
        grouped.setdefault((int(row["battle_index"]), row["side"]), []).append(row)
    for battle_index, battle in by_battle.items():
        for side, prefix in (("A", "team_a"), ("B", "team_b")):
            side_rows = grouped[(battle_index, side)]
            for field in EXPORTED_METRIC_FIELDS:
                actual = sum(Decimal(row[field]) for row in side_rows)
                expected = Decimal(battle[f"{prefix}_{field}"])
                # Tolerance derived arithmetically (2026-07-23, unit metrics
                # at hundredths too): a side total at cents vs the sum of
                # per-unit cents differs by at most half a cent per unit plus
                # half a cent for the side rounding itself.
                bound = Decimal("0.005") * (len(side_rows) + 1)
                testcase.assertTrue(abs(actual - expected) <= bound, f"{battle_index} {side} {field}: {actual} != {expected}")
            hp_field = "team_a_hp_remaining" if side == "A" else "team_b_hp_remaining"
            hp_sum = sum(Decimal(row["hp_end"]) for row in side_rows if row["alive_end"] == "1")
            expected_hp = Decimal(battle[hp_field])
            # Same arithmetic bound for HP (per-unit cents vs side cents).
            hp_bound = Decimal("0.005") * (len(side_rows) + 1)
            testcase.assertTrue(abs(hp_sum - expected_hp) <= hp_bound, f"{battle_index} {side} hp_end: {hp_sum} != {expected_hp}")


class FastNumbaValidationTests(unittest.TestCase):
    def test_12_dmg008_numba_matches_opcode_on_shield_pair_matchups(self):
        """DMG-008 conformance transfer (ruled 3a/16a): the opcode engine is
        hand-anchored by fast_opcode_validation test_09; numba must match it
        exactly on 2v2 matchups where two shield modules coexist on one team
        (the pre-fix behavior overwrote cross-module)."""
        scenarios = [
            (team("coex_d1", "HP Shield Tank", "Shield/HoT Support"), team("coex_a1", "Basic DPS", "Speed DPS")),
            (team("coex_d2", "DEF Shield Taunt Tank", "HP Shield Tank"), team("coex_a2", "Basic DPS", "Single-Target Burst DPS")),
            (team("coex_d3", "Basic DPS", "Speed DPS"), team("coex_a3", "HP Shield Tank", "Shield/HoT Support")),
        ]
        for defender, attacker in scenarios:
            with self.subTest(d=defender.team_id, a=attacker.team_id):
                expected = opcode_reference_row(defender, attacker)
                actual = direct_numba_row(defender, attacker)
                self.assertEqual(compare_rows(expected, actual), [])

    def test_11_loop011_numba_matches_opcode_on_support_death_matchups(self):
        """LOOP-011 conformance transfer (ruled 4a, 2026-07-16): the opcode
        engine is hand-anchored by fast_opcode_validation test_07; numba must
        match it exactly on 2v2 matchups engineered so the Shield/HoT Support
        side dies while HoTs / durationless shields persist."""
        scenarios = [
            (team("own_d1", "Shield/HoT Support", "Basic Tank"), team("own_a1", "Single-Target Burst DPS", "Basic DPS")),
            (team("own_d2", "Shield/HoT Support", "HP Shield Tank"), team("own_a2", "Basic DPS", "Speed DPS")),
            (team("own_d3", "Basic DPS", "Single-Target Burst DPS"), team("own_a3", "Shield/HoT Support", "Basic Support")),
        ]
        for defender, attacker in scenarios:
            with self.subTest(d=defender.team_id, a=attacker.team_id):
                expected = opcode_reference_row(defender, attacker)
                actual = direct_numba_row(defender, attacker)
                self.assertEqual(compare_rows(expected, actual), [])

    def test_10_loop004_formation_order_breaks_same_team_full_tie(self):
        """LOOP-004 ladder final level (ruled 2026-07-16), hand-derived:
        defender (Basic DPS back-top rank 6 idx 0, Basic Support middle-top
        rank 3 idx 1, both Speed 25) - the Support must take tick 1's action
        (s1 cast), not the list-order DPS."""
        arrays = combine_team_arrays(
            numba_team_arrays(team("tie_d", "Basic DPS", "Basic Support")),
            numba_team_arrays(team("tie_a", "DEF Shield Taunt Tank", "HP Shield Tank")),
        )
        result = simulate_numba_battle(*arrays[:2], 1, *arrays[3:])
        skill_casts = result[5]
        self.assertEqual(int(skill_casts[1][0]), 1)
        self.assertEqual(int(skill_casts[0][0]), 0)


    def test_01_static_registry_defaults_packet_counts_and_schema(self):
        self.assertEqual(ACTIVE_MODULES, [
            "Basic Tank",
            "DEF Shield Taunt Tank",
            "HP Shield Tank",
            "Basic DPS",
            "Single-Target Burst DPS",
            "Speed DPS",
            "Basic Support",
            "High-ATK Healer",
            "Shield/HoT Support",
            "Fast Taunt Tank",
            "DoT DPS",
        ])
        self.assertIn("Fast Taunt Tank", SKILLSETS)
        self.assertIn("DoT DPS", SKILLSETS)
        self.assertEqual(DEFAULT_WORKERS, 1)
        self.assertEqual(COOLDOWN, 5)
        self.assertTrue(close(BUFF_PCT, 0.15))
        self.assertTrue(close(DOT_MULT, 0.20))
        rows = {row["packet_name"]: row for row in count_rows()}
        self.assertEqual(rows["1v1_all_vs_all"]["expected_rows"], 121)
        self.assertEqual(rows["2v2_all_vs_all"]["expected_rows"], 3025)
        self.assertEqual(rows["3v3_all_vs_all"]["expected_rows"], 27225)
        self.assertEqual(rows["4v4_all_vs_all"]["expected_rows"], 108900)
        self.assertEqual(rows["5v5_all_vs_all"]["expected_rows"], 213444)
        self.assertEqual(rows["pure_duplicate_control_vs_legal_field"]["expected_rows"], 924)
        row = direct_numba_row(team("d", "Basic DPS"), team("a", "Basic Tank"), max_ticks=1)
        self.assertEqual(list(row.keys()), BATTLE_FIELDS)

    def test_02_effective_atk_and_direct_damage_exact_first_action(self):
        defender = team("d", "Basic DPS")
        attacker = team("a", "Basic Tank")
        result = numba_battle_result(defender, attacker, 1)
        metrics = result[4]
        atk = 67.7711925
        target_def = 13.991471999999998
        expected_eff = max(atk - target_def * 0.5, atk * 0.10)
        self.assertTrue(close(metrics[0, M_HP_DAMAGE_DEALT], expected_eff * 1.7))

    def test_03_direct_numba_matches_opcode_for_core_mechanic_scenarios(self):
        scenarios = [
            ("damage", team("d", "Basic DPS"), team("a", "Basic Tank")),
            ("raw_shield_overflow", team("d", "HP Shield Tank"), team("a", "Basic DPS")),
            ("def_shield_taunt", team("d", "DEF Shield Taunt Tank"), team("a", "Basic DPS")),
            ("healing_overheal", team("d", "High-ATK Healer"), team("a", "Basic DPS")),
            ("hot_and_linked_shield", team("d", "Shield/HoT Support"), team("a", "Basic DPS")),
            ("buff_debuff_expiration", team("d", "Basic Support"), team("a", "Basic Tank")),
            ("speed_accumulator", team("d", "Speed DPS"), team("a", "Basic DPS")),
            ("dot_active_direct", team("d", "DoT DPS"), team("a", "Basic Tank")),
            ("fast_taunt_active_direct", team("d", "Fast Taunt Tank"), team("a", "Basic DPS")),
            ("aoe_multi_target", team("d", "Basic DPS", "Speed DPS"), team("a", "Basic Tank", "Basic Support")),
            ("lowest_hp_and_high_atk", team("d", "Single-Target Burst DPS", "Basic DPS"), team("a", "Basic Tank", "High-ATK Healer")),
        ]
        for name, defender, attacker in scenarios:
            with self.subTest(name=name):
                expected = opcode_reference_row(defender, attacker)
                actual = direct_numba_row(defender, attacker)
                self.assertEqual(compare_rows(expected, actual), [])

    def test_04_no_immediate_dot_tick_and_later_dot_ticks(self):
        defender = team("d", "DoT DPS")
        attacker = team("a", "Basic Tank")
        first_tick = direct_numba_row(defender, attacker, max_ticks=1)
        self.assertEqual(first_tick["team_a_dot_applications"], 1.0)
        self.assertEqual(first_tick["team_a_dot_ticks"], 0.0)
        self.assertEqual(first_tick["team_a_dot_damage"], 0.0)
        later = direct_numba_row(defender, attacker, max_ticks=10)
        self.assertGreater(later["team_a_dot_ticks"], 0.0)
        self.assertGreater(later["team_a_dot_damage"], 0.0)

    def test_05_taunt_cc_cooldown_freeze_and_basic_fallback_metrics(self):
        taunt = direct_numba_row(team("d", "DEF Shield Taunt Tank"), team("a", "Basic DPS"), max_ticks=20)
        self.assertGreater(taunt["team_a_taunt_applications"], 0.0)
        self.assertGreater(taunt["team_b_forced_basics"], 0.0)
        self.assertGreater(taunt["team_b_cooldown_freezes"], 0.0)
        arrays = combine_team_arrays(numba_team_arrays(team("d", "Basic DPS")), numba_team_arrays(team("a", "Basic DPS")))
        skills = arrays[-1].copy()
        skills[0, 0, 2] = 0.0
        skills[0, 0, 13] = 1.0
        skills[0, 0, 14] = 1.0
        skills[0, 0, 23] = 0.0
        cc_result = simulate_numba_battle(*arrays[:2], 3, *arrays[3:-1], skills)
        metrics = cc_result[4]
        self.assertGreater(metrics[0, M_CC_APPLICATIONS], 0.0)
        self.assertGreater(metrics[1, M_LOST_CC], 0.0)
        self.assertGreater(metrics[1, M_COOLDOWN_FREEZES], 0.0)
        fallback = direct_numba_row(team("d", "Basic DPS"), team("a", "Basic Tank"), max_ticks=12)
        self.assertGreater(fallback["team_a_basics"], 0.0)

    def test_06_full_1v1_serial_multiworker_and_current_baseline_parity(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            serial_dir = root / "serial"
            multi_dir = root / "multi"
            fast_unit_dir = root / "fast_unit_metrics"
            serial_unit_dir = root / "serial_unit_metrics"
            multi_unit_dir = root / "multi_unit_metrics"
            sharded_unit_dir = root / "sharded_unit_metrics"
            binary_unit_dir = root / "binary_unit_metrics"
            binary_sharded_unit_dir = root / "binary_sharded_unit_metrics"
            full_binary_dir = root / "full_binary_metrics"
            serial = run_packet(serial_dir, "1v1", max_ticks=PARITY_MAX_TICKS, workers=1, batch_size=7, progress_every=0)
            multi = run_packet(multi_dir, "1v1", max_ticks=PARITY_MAX_TICKS, workers=2, batch_size=11, progress_every=0)
            fast_unit = run_fast_packet(fast_unit_dir, "1v1", max_ticks=PARITY_MAX_TICKS, workers=1, batch_size=7, progress_every=0, emit_unit_metrics=True)
            # F7e made binary the Mode-4 default; these calls assert the CSV path, so they pin csv explicitly.
            unit_serial = run_packet(serial_unit_dir, "1v1", max_ticks=PARITY_MAX_TICKS, workers=1, batch_size=7, progress_every=0, emit_unit_metrics=True, unit_metric_format="csv")
            unit_multi = run_packet(multi_unit_dir, "1v1", max_ticks=PARITY_MAX_TICKS, workers=2, batch_size=11, progress_every=0, emit_unit_metrics=True, unit_metric_format="csv")
            sharded_unit = run_packet(sharded_unit_dir, "1v1", max_ticks=PARITY_MAX_TICKS, workers=2, batch_size=11, progress_every=0, emit_unit_metrics=True, unit_metric_format="csv", shard_worker_output=True)
            binary_unit = run_packet(binary_unit_dir, "1v1", max_ticks=PARITY_MAX_TICKS, workers=1, batch_size=7, progress_every=0, emit_unit_metrics=True, unit_metric_format="binary")
            binary_sharded_unit = run_packet(binary_sharded_unit_dir, "1v1", max_ticks=PARITY_MAX_TICKS, workers=2, batch_size=11, progress_every=0, emit_unit_metrics=True, unit_metric_format="binary", shard_worker_output=True)
            full_binary = run_packet(full_binary_dir, "1v1", max_ticks=PARITY_MAX_TICKS, workers=1, batch_size=7, progress_every=0, emit_unit_metrics=True, battle_output_format="binary", unit_metric_format="binary")
            serial_rows = load_csv_rows(serial_dir / "packet_1v1_battles.csv")
            multi_rows = load_csv_rows(multi_dir / "packet_1v1_battles.csv")
            baseline_rows = load_csv_rows(current_validated_baseline_path("1v1"))
            serial_unit_exists = (serial_dir / "packet_1v1_unit_metrics.csv").exists()
            multi_unit_exists = (multi_dir / "packet_1v1_unit_metrics.csv").exists()
            unit_serial_exists = (serial_unit_dir / "packet_1v1_unit_metrics.csv").exists()
            unit_multi_exists = (multi_unit_dir / "packet_1v1_unit_metrics.csv").exists()
            sharded_unit_exists = (sharded_unit_dir / "packet_1v1_unit_metrics.csv").exists()
            binary_unit_csv_exists = (binary_unit_dir / "packet_1v1_unit_metrics.csv").exists()
            binary_sharded_unit_csv_exists = (binary_sharded_unit_dir / "packet_1v1_unit_metrics.csv").exists()
            binary_manifest_path = unit_metric_binary_manifest_path(binary_unit_dir, "1v1")
            binary_sharded_manifest_path = unit_metric_binary_manifest_path(binary_sharded_unit_dir, "1v1")
            full_binary_battle_csv_exists = (full_binary_dir / "packet_1v1_battles.csv").exists()
            full_binary_unit_csv_exists = (full_binary_dir / "packet_1v1_unit_metrics.csv").exists()
            full_binary_battle_manifest_path = battle_binary_manifest_path(full_binary_dir, "1v1")
            full_binary_unit_manifest_path = unit_metric_binary_manifest_path(full_binary_dir, "1v1")
            full_binary_battle_manifest_exists = full_binary_battle_manifest_path.exists()
            full_binary_unit_manifest_exists = full_binary_unit_manifest_path.exists()
            binary_manifest_exists = binary_manifest_path.exists()
            binary_sharded_manifest_exists = binary_sharded_manifest_path.exists()
            fast_unit_rows = load_csv_rows(fast_unit_dir / "packet_1v1_unit_metrics.csv")
            unit_serial_rows = load_csv_rows(serial_unit_dir / "packet_1v1_unit_metrics.csv")
            unit_multi_rows = load_csv_rows(multi_unit_dir / "packet_1v1_unit_metrics.csv")
            sharded_unit_rows = load_csv_rows(sharded_unit_dir / "packet_1v1_unit_metrics.csv")
            binary_unit_rows = list(iter_binary_unit_metric_rows(binary_manifest_path))
            binary_sharded_unit_rows = list(iter_binary_unit_metric_rows(binary_sharded_manifest_path))
            full_binary_battle_rows = list(iter_binary_rows(full_binary_battle_manifest_path))
            full_binary_unit_rows = list(iter_binary_unit_metric_rows(full_binary_unit_manifest_path))
            binary_manifest, _ = load_manifest(binary_manifest_path)
            binary_sharded_manifest, _ = load_manifest(binary_sharded_manifest_path)
            full_binary_battle_manifest, _ = load_manifest(full_binary_battle_manifest_path)
            full_binary_unit_manifest, _ = load_manifest(full_binary_unit_manifest_path)
            binary_export_path = root / "binary_export_basic_dps.csv"
            binary_export_count = export_binary_unit_metrics(
                binary_manifest_path,
                binary_export_path,
                columns=["battle_index", "unit_id", "module", "damage_dealt", "shield_created"],
                filters={"module": "Basic DPS"},
            )
            binary_export_rows = load_csv_rows(binary_export_path)
            binary_battle_export_path = root / "binary_battle_team_export.csv"
            binary_battle_export_count = export_binary_table(
                full_binary_battle_manifest_path,
                binary_battle_export_path,
                columns=["battle_index", "team_a_id", "team_b_id", "team_a_damage_dealt", "team_b_damage_dealt"],
                filters={"__team_id_any": "1v1_T0001"},
            )
            binary_battle_export_rows = load_csv_rows(binary_battle_export_path)
            binary_battle_range_export_path = root / "binary_battle_range_export.csv"
            binary_battle_range_export_count = export_binary_table(
                full_binary_battle_manifest_path,
                binary_battle_range_export_path,
                filters={"__module_any": "Basic DPS"},
                battle_start=1,
                battle_end=20,
            )
            command_reference_path = root / "binary_import_commands.md"
            write_command_reference(binary_manifest_path, command_reference_path)
            command_reference_text = command_reference_path.read_text()
            battle_command_reference_path = root / "binary_battle_import_commands.md"
            write_command_reference(full_binary_battle_manifest_path, battle_command_reference_path)
            battle_command_reference_text = battle_command_reference_path.read_text()
            unit_serial_battle_rows = load_csv_rows(serial_unit_dir / "packet_1v1_battles.csv")
            unit_multi_battle_rows = load_csv_rows(multi_unit_dir / "packet_1v1_battles.csv")
            sharded_unit_battle_rows = load_csv_rows(sharded_unit_dir / "packet_1v1_battles.csv")
            serial_replays = [
                {key: value for key, value in json.loads(line).items() if key != "config_hash"}
                for line in (serial_dir / "packet_1v1_flagged_replays.jsonl").read_text().splitlines()
            ]
            multi_replays = [
                {key: value for key, value in json.loads(line).items() if key != "config_hash"}
                for line in (multi_dir / "packet_1v1_flagged_replays.jsonl").read_text().splitlines()
            ]
            sharded_unit_replays = [
                {key: value for key, value in json.loads(line).items() if key != "config_hash"}
                for line in (sharded_unit_dir / "packet_1v1_flagged_replays.jsonl").read_text().splitlines()
            ]
            self.assertEqual(
                (serial_dir / "packet_1v1_team_catalog.csv").read_bytes(),
                (multi_dir / "packet_1v1_team_catalog.csv").read_bytes(),
            )
            self.assertEqual(
                (serial_dir / "packet_1v1_module_summary.csv").read_bytes(),
                (multi_dir / "packet_1v1_module_summary.csv").read_bytes(),
            )

        self.assertEqual(serial["rows_written"], 121)
        self.assertEqual(multi["rows_written"], 121)
        self.assertFalse(serial_unit_exists)
        self.assertFalse(multi_unit_exists)
        self.assertTrue(unit_serial_exists)
        self.assertTrue(unit_multi_exists)
        self.assertTrue(sharded_unit_exists)
        self.assertFalse(binary_unit_csv_exists)
        self.assertFalse(binary_sharded_unit_csv_exists)
        self.assertFalse(full_binary_battle_csv_exists)
        self.assertFalse(full_binary_unit_csv_exists)
        self.assertTrue(binary_manifest_exists)
        self.assertTrue(binary_sharded_manifest_exists)
        self.assertTrue(full_binary_battle_manifest_exists)
        self.assertTrue(full_binary_unit_manifest_exists)
        self.assertEqual(fast_unit["unit_metric_rows_written"], 242)
        self.assertEqual(unit_serial["unit_metrics_emitted"], True)
        self.assertEqual(unit_multi["unit_metrics_emitted"], True)
        self.assertEqual(sharded_unit["unit_metrics_emitted"], True)
        self.assertEqual(binary_unit["unit_metrics_emitted"], True)
        self.assertEqual(binary_unit["unit_metric_format"], "binary")
        self.assertEqual(binary_sharded_unit["unit_metric_format"], "binary")
        self.assertEqual(full_binary["battle_output_format"], "binary")
        self.assertEqual(full_binary["unit_metric_format"], "binary")
        self.assertEqual(sharded_unit["shard_worker_output"], True)
        self.assertEqual(binary_sharded_unit["shard_worker_output"], True)
        self.assertEqual(unit_serial["unit_metric_rows_written"], 242)
        self.assertEqual(unit_multi["unit_metric_rows_written"], 242)
        self.assertEqual(sharded_unit["unit_metric_rows_written"], 242)
        self.assertEqual(binary_unit["unit_metric_rows_written"], 242)
        self.assertEqual(binary_sharded_unit["unit_metric_rows_written"], 242)
        self.assertEqual(full_binary["rows_written"], 121)
        self.assertEqual(full_binary["unit_metric_rows_written"], 242)
        stable_summary_fields = (
            "simulator_core",
            "packet",
            "max_ticks",
            "rows_written",
            "tick_cap_rows",
            "csv_output_included",
            "classification_included",
        )
        self.assertEqual(
            {field: serial[field] for field in stable_summary_fields},
            {field: multi[field] for field in stable_summary_fields},
        )
        self.assertEqual(list(serial_rows[0].keys()), BATTLE_FIELDS)
        self.assertEqual([int(row["battle_index"]) for row in serial_rows], list(range(1, 122)))
        self.assertEqual([int(row["battle_index"]) for row in multi_rows], list(range(1, 122)))
        self.assertEqual([int(row["battle_index"]) for row in baseline_rows], list(range(1, 122)))
        self.assertEqual(list(baseline_rows[0].keys()), BATTLE_FIELDS)
        self.assertEqual(normalized_rows(serial_rows), normalized_rows(multi_rows))
        self.assertEqual(exact_numeric_rows(serial_rows), exact_numeric_rows(baseline_rows))
        self.assertEqual(serial_replays, multi_replays)
        # --- Correctness gate (regression guard for the tick-cap positional bug:
        # `values[19]` vs `values[13]`). Self-consistency (serial == multi) is NOT
        # enough -- a stale positional index is wrong *deterministically*, so a
        # serial==multi check passes while the counter and the flagged-replay set
        # are both wrong. Tie both to the NAMED `tick_cap_reached` column across the
        # normal (serial/multi) and sharded-worker (sharded_unit) paths. ---
        named_capped_indices = sorted(
            int(row["battle_index"]) for row in serial_rows if float(row["tick_cap_reached"]) != 0
        )
        self.assertGreater(
            len(named_capped_indices), 0, "expected some tick-capped battles at PARITY_MAX_TICKS (gate must not pass vacuously)"
        )
        self.assertEqual(
            sorted(int(float(r["battle_index"])) for r in serial_replays),
            named_capped_indices,
            "flagged replays must be exactly the battles whose tick_cap_reached column is set",
        )
        self.assertTrue(
            all(float(r["tick_cap_reached"]) != 0 for r in serial_replays),
            "every flagged replay row must itself have tick_cap_reached set",
        )
        self.assertEqual(int(serial["tick_cap_rows"]), len(named_capped_indices), "serial tick_cap_rows vs named tick_cap_reached count")
        self.assertEqual(int(multi["tick_cap_rows"]), len(named_capped_indices), "multi tick_cap_rows vs named tick_cap_reached count")
        self.assertEqual(int(sharded_unit["tick_cap_rows"]), len(named_capped_indices), "sharded tick_cap_rows vs named tick_cap_reached count")
        self.assertEqual(list(unit_serial_rows[0].keys()), UNIT_METRIC_FIELDS)
        self.assertEqual(binary_manifest["fields"], UNIT_METRIC_FIELDS)
        self.assertEqual(binary_manifest["field_count"], len(UNIT_METRIC_FIELDS))
        self.assertEqual(binary_manifest["row_count"], 242)
        self.assertEqual(binary_sharded_manifest["fields"], UNIT_METRIC_FIELDS)
        self.assertEqual(binary_sharded_manifest["row_count"], 242)
        self.assertEqual(full_binary_battle_manifest["fields"], BATTLE_FIELDS)
        self.assertEqual(full_binary_battle_manifest["row_count"], 121)
        self.assertEqual(full_binary_unit_manifest["fields"], UNIT_METRIC_FIELDS)
        self.assertEqual(full_binary_unit_manifest["row_count"], 242)
        self.assertEqual(exact_numeric_rows(unit_serial_rows), exact_numeric_rows(fast_unit_rows))
        self.assertEqual(exact_numeric_rows(unit_serial_rows), exact_numeric_rows(unit_multi_rows))
        self.assertEqual(exact_numeric_rows(unit_serial_rows), exact_numeric_rows(sharded_unit_rows))
        self.assertEqual(exact_numeric_rows(unit_serial_rows), exact_numeric_rows(binary_unit_rows))
        self.assertEqual(exact_numeric_rows(binary_unit_rows), exact_numeric_rows(binary_sharded_unit_rows))
        self.assertEqual(exact_numeric_rows(serial_rows), exact_numeric_rows(full_binary_battle_rows))
        self.assertEqual(exact_numeric_rows(unit_serial_rows), exact_numeric_rows(full_binary_unit_rows))
        self.assertGreater(binary_export_count, 0)
        self.assertEqual(list(binary_export_rows[0].keys()), ["battle_index", "unit_id", "module", "damage_dealt", "shield_created"])
        self.assertTrue(all(row["module"] == "Basic DPS" for row in binary_export_rows))
        for field in UNIT_METRIC_FIELDS:
            self.assertIn(f"unit_metrics_field_{field}.csv", command_reference_text)
        for module in ACTIVE_MODULES:
            self.assertIn(f'--module "{module}"', command_reference_text)
            self.assertIn(f'--module "{module}"', battle_command_reference_text)
        self.assertGreater(binary_battle_export_count, 0)
        self.assertTrue(all("1v1_T0001" in (row["team_a_id"], row["team_b_id"]) for row in binary_battle_export_rows))
        self.assertGreater(binary_battle_range_export_count, 0)
        self.assertIn('--team-id "1v1_T0001"', battle_command_reference_text)
        self.assertEqual(normalized_rows(unit_multi_battle_rows), normalized_rows(sharded_unit_battle_rows))
        self.assertEqual(serial_replays, sharded_unit_replays)
        assert_unit_metrics_reconcile(self, unit_serial_battle_rows, unit_serial_rows)
        assert_unit_metrics_reconcile(self, unit_multi_battle_rows, unit_multi_rows)
        assert_unit_metrics_reconcile(self, sharded_unit_battle_rows, sharded_unit_rows)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            workers4_dir = root / "pseudo12_workers4"
            workers8_dir = root / "pseudo12_workers8"
            workers8_sharded_dir = root / "pseudo12_workers8_sharded"
            workers4 = run_packet(
                workers4_dir,
                "1v1",
                max_ticks=PARITY_MAX_TICKS,
                workers=4,
                batch_size=13,
                progress_every=0,
                pseudo_module_count=12,
                emit_unit_metrics=True,
                unit_metric_format="csv",
            )
            workers8 = run_packet(
                workers8_dir,
                "1v1",
                max_ticks=PARITY_MAX_TICKS,
                workers=8,
                batch_size=17,
                progress_every=0,
                pseudo_module_count=12,
                emit_unit_metrics=True,
                unit_metric_format="csv",
            )
            workers8_sharded = run_packet(
                workers8_sharded_dir,
                "1v1",
                max_ticks=PARITY_MAX_TICKS,
                workers=8,
                batch_size=17,
                progress_every=0,
                pseudo_module_count=12,
                emit_unit_metrics=True,
                unit_metric_format="csv",
                shard_worker_output=True,
            )
            workers4_rows = load_csv_rows(workers4_dir / "packet_1v1_battles.csv")
            workers8_rows = load_csv_rows(workers8_dir / "packet_1v1_battles.csv")
            workers8_sharded_rows = load_csv_rows(workers8_sharded_dir / "packet_1v1_battles.csv")
            workers4_unit_rows = load_csv_rows(workers4_dir / "packet_1v1_unit_metrics.csv")
            workers8_unit_rows = load_csv_rows(workers8_dir / "packet_1v1_unit_metrics.csv")
            workers8_sharded_unit_rows = load_csv_rows(workers8_sharded_dir / "packet_1v1_unit_metrics.csv")
            workers4_replays = [
                {key: value for key, value in json.loads(line).items() if key != "config_hash"}
                for line in (workers4_dir / "packet_1v1_flagged_replays.jsonl").read_text().splitlines()
            ]
            workers8_replays = [
                {key: value for key, value in json.loads(line).items() if key != "config_hash"}
                for line in (workers8_dir / "packet_1v1_flagged_replays.jsonl").read_text().splitlines()
            ]
            workers8_sharded_replays = [
                {key: value for key, value in json.loads(line).items() if key != "config_hash"}
                for line in (workers8_sharded_dir / "packet_1v1_flagged_replays.jsonl").read_text().splitlines()
            ]
        self.assertEqual(workers4["rows_written"], 144)
        self.assertEqual(workers8["rows_written"], 144)
        self.assertEqual(workers4["unit_metric_rows_written"], 288)
        self.assertEqual(workers8["unit_metric_rows_written"], 288)
        self.assertEqual(workers8_sharded["rows_written"], 144)
        self.assertEqual(workers8_sharded["unit_metric_rows_written"], 288)
        self.assertEqual(workers8_sharded["shard_worker_output"], True)
        self.assertEqual([int(row["battle_index"]) for row in workers4_rows], list(range(1, 145)))
        self.assertEqual([int(row["battle_index"]) for row in workers8_rows], list(range(1, 145)))
        self.assertEqual(normalized_rows(workers4_rows), normalized_rows(workers8_rows))
        self.assertEqual(normalized_rows(workers8_rows), normalized_rows(workers8_sharded_rows))
        self.assertEqual(exact_numeric_rows(workers4_unit_rows), exact_numeric_rows(workers8_unit_rows))
        self.assertEqual(exact_numeric_rows(workers8_unit_rows), exact_numeric_rows(workers8_sharded_unit_rows))
        assert_unit_metrics_reconcile(self, workers4_rows, workers4_unit_rows)
        assert_unit_metrics_reconcile(self, workers8_rows, workers8_unit_rows)
        assert_unit_metrics_reconcile(self, workers8_sharded_rows, workers8_sharded_unit_rows)
        self.assertEqual(workers4_replays, workers8_replays)
        self.assertEqual(workers8_replays, workers8_sharded_replays)

    def test_07_config_snapshot_provenance_matches_opcode_contract_shape(self):
        snapshot = opcode_config_snapshot()
        self.assertEqual(snapshot["source_version_label"], "fast_simulator_rule_checklist_v005.md")
        self.assertEqual(snapshot["parity_max_ticks"], PARITY_MAX_TICKS)

    def test_08_overflow_guards_raise_before_buffer_corruption(self):
        """The fixed effect/shield buffers must raise at capacity, not corrupt.

        `_add_effect` / `_apply_shield` write at the running count with no
        bounds check (njit-compiled code does not bounds-check); before these
        guards the 129th concurrent effect or 65th shield silently corrupted
        adjacent arrays. Current 11-module content never approaches the caps
        (combat bytes unchanged - proven by packet byte-diff at guard
        introduction), but future uncapped-stacking hero kits will reach them.
        """
        import numpy as np

        from .fast_numba_core import (
            MAX_EFFECTS,
            MAX_SHIELDS,
            MAX_UNITS,
            _add_effect,
            _apply_shield,
        )
        from .fast_opcode_core import E_DOT, METRIC_COUNT, STAT_NONE

        e_i = {name: np.zeros(MAX_EFFECTS, dtype=np.int64) for name in
               ("kind", "key", "source", "target", "duration", "created",
                "stat", "taunter", "id")}
        e_f = {name: np.zeros(MAX_EFFECTS, dtype=np.float64) for name in ("pct", "value")}
        atk_mod = np.zeros(MAX_UNITS, dtype=np.float64)
        def_mod = np.zeros(MAX_UNITS, dtype=np.float64)

        def add_one(count, next_id):
            return _add_effect(
                E_DOT, 0, 0, 1, 3, STAT_NONE, 0.0, 0.0, -1, 1, next_id, count,
                e_i["kind"], e_i["key"], e_i["source"], e_i["target"],
                e_i["duration"], e_i["created"], e_i["stat"], e_f["pct"],
                e_f["value"], e_i["taunter"], e_i["id"], atk_mod, def_mod,
            )

        count, next_id = 0, 1
        for _ in range(MAX_EFFECTS):
            count, next_id = add_one(count, next_id)
        self.assertEqual(count, MAX_EFFECTS)
        with self.assertRaises(RuntimeError):
            add_one(count, next_id)

        s_i = {name: np.zeros(MAX_SHIELDS, dtype=np.int64) for name in
               ("key", "source", "target", "created", "duration")}
        s_f = {name: np.zeros(MAX_SHIELDS, dtype=np.float64) for name in
               ("remaining", "initial", "linked_hot", "linked_def")}
        metrics = np.zeros((MAX_UNITS, METRIC_COUNT), dtype=np.float64)

        def shield_one(count, key):
            return _apply_shield(
                0, 1, key, 10.0, 5, 0.0, 0.0, 1, metrics, count,
                s_i["key"], s_i["source"], s_i["target"], s_f["remaining"],
                s_f["initial"], s_i["created"], s_i["duration"],
                s_f["linked_hot"], s_f["linked_def"],
            )

        count = 0
        for key in range(MAX_SHIELDS):
            count = shield_one(count, key)  # distinct keys -> no overwrites
        self.assertEqual(count, MAX_SHIELDS)
        with self.assertRaises(RuntimeError):
            shield_one(count, MAX_SHIELDS)

    def test_09_range_task_enumeration_and_fold_match_batch_path(self):
        """Range-based team-aggregate task generation (Track A5 / PERF-004)
        must be a pure re-encoding of the per-battle task stream.

        Proves, on the real 1v1 packet: (a) every NumbaIndexRangeTask slice
        derives exactly the (defender_idx, attacker_idx, battle_index) triples
        numba_index_tasks yields at those grid positions, for several chunk
        sizes including non-divisors and chunk > total; (b) the range worker
        fold (run_numba_range_task_aggregate) merged across an arbitrary
        contiguous partition reproduces the batch worker fold
        (run_numba_index_task_batch_aggregate) over the whole packet
        byte-for-byte at the finalized-CSV level, including battle and
        tick-cap counts."""
        from .fast_numba_runner import (
            numba_index_range_tasks,
            numba_index_tasks,
            run_numba_index_task_batch_aggregate,
            run_numba_range_task_aggregate,
        )
        from .fast_aggregate_validation import render_rows_csv as _render

        packet = "1v1"
        config_hash = "test09"
        max_ticks = PARITY_MAX_TICKS
        all_tasks = list(numba_index_tasks(packet, config_hash, max_ticks=max_ticks))
        total = len(all_tasks)
        team_count = int(math.isqrt(total))
        self.assertEqual(team_count * team_count, total)

        expected_triples = [
            (t.defender_idx, t.attacker_idx, t.battle_index) for t in all_tasks
        ]
        for chunk in (1, 7, 120, 121, 500):
            derived = []
            ranges = list(
                numba_index_range_tasks(packet, config_hash, max_ticks, total, chunk)
            )
            self.assertEqual(ranges[0].start_index, 0)
            self.assertEqual(ranges[-1].end_index, total)
            for r in ranges:
                for grid_index in range(r.start_index, r.end_index):
                    defender_idx, attacker_idx = divmod(grid_index, team_count)
                    derived.append((defender_idx, attacker_idx, grid_index + 1))
            self.assertEqual(derived, expected_triples, f"chunk={chunk}")

        batch_agg, batch_battles, batch_tcap = run_numba_index_task_batch_aggregate(
            all_tasks
        )
        merged = None
        range_battles = 0
        range_tcap = 0
        for r in numba_index_range_tasks(packet, config_hash, max_ticks, total, 25):
            partial, battles, tcap = run_numba_range_task_aggregate(r)
            range_battles += battles
            range_tcap += tcap
            if merged is None:
                merged = partial
            else:
                merged.merge(partial)
        self.assertEqual(range_battles, batch_battles)
        self.assertEqual(range_tcap, batch_tcap)
        self.assertEqual(
            _render(merged.finalize()), _render(batch_agg.finalize())
        )

    def test_13_subset_index_enumeration_and_folds_match_references(self):
        """TARGETED either-side subset wiring (PERF-004 capability-gap closer;
        Cody rulings 2026-08-03: both target forms, either-side only).

        (a) the production EitherSideIndex agrees with the committed PROTOTYPE
        (independent second transcription, MOD-020 pattern) over an exhaustive
        small-universe sweep: EVERY membership mask through 6 teams, positions
        and split-range reassembly included; (b) on the real 1v1 packet,
        module- and team-id-driven masks enumerate exactly the naive
        full-grid-filter oracle; (c) the subset BATCHED kernel fold (+ absorb)
        reproduces the subset serial fold byte-for-byte at the finalized-CSV
        level; (d) the ALL-TEAMS mask through the subset batched path
        reproduces the full-grid batched fold byte-for-byte (degenerate-mask
        identity)."""
        from .subset_packet_index import (
            EitherSideIndex,
            SubsetSpec,
            naive_filtered_pairs,
            resolve_subset_mask,
        )
        from .subset_packet_index_prototype import (
            CanonicalEitherSideIndex as ProtoIndex,
            split_ranges,
        )
        from .fast_numba_runner import (
            _aggregate_column_split,
            _merge_partial_bundles,
            diagnostic_packet_teams,
            numba_subset_index_tasks,
            numba_subset_range_tasks,
            run_numba_index_tasks_aggregate,
            run_numba_range_task_aggregate_batched,
            run_numba_subset_range_task_aggregate_batched,
            NumbaIndexRangeTask,
        )
        from .team_aggregate import (
            TeamAggregator,
            absorb_numba_cent_partials,
            absorb_numba_partials,
        )
        from .fast_aggregate_validation import render_rows_csv as _render

        # (a) production == prototype, exhaustively through 6 teams.
        masks_checked = 0
        for team_count in range(7):
            for bits in range(1 << team_count):
                mask = [bool(bits & (1 << i)) for i in range(team_count)]
                proto = ProtoIndex(mask)
                prod = EitherSideIndex(np.array(mask, dtype=np.bool_))
                self.assertEqual(prod.total_rows, proto.total_rows)
                self.assertEqual(prod.closed_form_total, proto.closed_form_total)
                expected = [
                    (p.defender_index, p.attacker_index, p.full_grid_index)
                    for p in proto.iter_range(0, proto.total_rows)
                ]
                self.assertEqual(
                    list(prod.iter_pairs(0, prod.total_rows)), expected
                )
                for parts in range(1, min(team_count + 3, 6)):
                    rebuilt = []
                    for start, end in split_ranges(prod.total_rows, parts):
                        rebuilt.extend(prod.iter_pairs(start, end))
                    self.assertEqual(rebuilt, expected)
                masks_checked += 1
        self.assertEqual(masks_checked, sum(1 << n for n in range(7)))

        # (b) real 1v1: module- and id-driven masks == naive oracle.
        teams = diagnostic_packet_teams("1v1")
        by_modules = SubsetSpec.build(modules=(teams[2].modules[0], teams[5].modules[0]))
        by_ids = SubsetSpec.build(team_ids=(teams[3].team_id, teams[7].team_id))
        for spec in (by_modules, by_ids):
            mask, _mods, _ids = resolve_subset_mask(teams, spec)
            index = EitherSideIndex(mask)
            derived = [(d, a) for d, a, _f in index.iter_pairs(0, index.total_rows)]
            self.assertEqual(derived, naive_filtered_pairs(mask))
            # battle_index preserves the FULL-GRID derivation contract.
            for d, a, full in index.iter_pairs(0, index.total_rows):
                self.assertEqual(full, d * len(teams) + a)

        # (c) subset batched kernel fold == subset serial fold, byte-level.
        def _batched_subset_rows(spec: SubsetSpec, chunk: int):
            mask, _m, _i = resolve_subset_mask(teams, spec)
            index = EitherSideIndex(mask)
            merged_agg = TeamAggregator()
            merged_bundle = None
            battles = 0
            for task in numba_subset_range_tasks(
                "1v1", "test13", PARITY_MAX_TICKS, index.total_rows, chunk,
                0, spec.modules, spec.team_ids,
            ):
                agg, bundle, task_battles, _tc = (
                    run_numba_subset_range_task_aggregate_batched(task)
                )
                merged_agg.merge(agg)
                battles += task_battles
                if merged_bundle is None:
                    merged_bundle = bundle
                else:
                    _merge_partial_bundles(merged_bundle, bundle)
            int_names, float_names, _ic, _fc, _sc, _uc = _aggregate_column_split()
            absorb_numba_partials(
                merged_agg, "1v1", teams, int_names,
                merged_bundle[0], merged_bundle[1], merged_bundle[2],
                merged_bundle[3], merged_bundle[4], merged_bundle[5],
                merged_bundle[6],
            )
            absorb_numba_cent_partials(
                merged_agg, "1v1", teams, float_names,
                merged_bundle[7], merged_bundle[8], merged_bundle[9],
                merged_bundle[10], merged_bundle[11], merged_bundle[12],
                merged_bundle[1],
            )
            return battles, _render(merged_agg.finalize())

        spec = by_ids
        mask, _m, _i = resolve_subset_mask(teams, spec)
        index = EitherSideIndex(mask)
        serial_agg, serial_battles, _tcap = run_numba_index_tasks_aggregate(
            "1v1",
            numba_subset_index_tasks("1v1", index, "test13", PARITY_MAX_TICKS),
            workers=1,
            chunksize=25,
        )
        for chunk in (7, 32, 500):
            batched_battles, batched_rows = _batched_subset_rows(spec, chunk)
            self.assertEqual(batched_battles, serial_battles)
            self.assertEqual(batched_battles, index.total_rows)
            self.assertEqual(batched_rows, _render(serial_agg.finalize()))

        # (d) ALL-TEAMS mask via the subset batched path == full-grid batched.
        all_spec = SubsetSpec.build(team_ids=tuple(t.team_id for t in teams))
        total = len(teams) * len(teams)
        full_agg = TeamAggregator()
        full_bundle = None
        for start in range(0, total, 25):
            end = min(start + 25, total)
            agg, bundle, _b, _tc = run_numba_range_task_aggregate_batched(
                NumbaIndexRangeTask("1v1", start, end, "test13", PARITY_MAX_TICKS)
            )
            full_agg.merge(agg)
            if full_bundle is None:
                full_bundle = bundle
            else:
                _merge_partial_bundles(full_bundle, bundle)
        int_names, float_names, _ic, _fc, _sc, _uc = _aggregate_column_split()
        absorb_numba_partials(
            full_agg, "1v1", teams, int_names,
            full_bundle[0], full_bundle[1], full_bundle[2], full_bundle[3],
            full_bundle[4], full_bundle[5], full_bundle[6],
        )
        absorb_numba_cent_partials(
            full_agg, "1v1", teams, float_names,
            full_bundle[7], full_bundle[8], full_bundle[9], full_bundle[10],
            full_bundle[11], full_bundle[12], full_bundle[1],
        )
        all_battles, all_rows = _batched_subset_rows(all_spec, 25)
        self.assertEqual(all_battles, total)
        self.assertEqual(all_rows, _render(full_agg.finalize()))


def run_validation_report(output_dir: str | Path):
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(FastNumbaValidationTests)
    started = time.perf_counter()
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    elapsed = time.perf_counter() - started
    total = result.testsRun
    failures = [{"test": str(test), "traceback": tb} for test, tb in result.failures + result.errors]
    report = {
        "simulator_core": NUMBA_SIM_VERSION,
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
    (output_dir / "fast_numba_validation_report.json").write_text(json.dumps(report, indent=2))
    lines = [
        "# Fast Numba Validation Report",
        "",
        f"Simulator core: {NUMBA_SIM_VERSION}",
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
        lines.append("All direct Numba validation tests passed.")
    (output_dir / "fast_numba_validation_report.md").write_text("\n".join(lines) + "\n")
    return report


if __name__ == "__main__":
    validation = run_validation_report(Path(__file__).resolve().parents[1] / "fast_numba_validation_outputs")
    sys.exit(0 if validation["success"] else 1)
