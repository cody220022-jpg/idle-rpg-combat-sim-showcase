"""Validation suite for the diagnostic team-aggregate flags layer (Layer 3).

This proves the full PHASE-1 FLAG SET in ``team_aggregate_flags.py`` --
``STALL_TEAM``, ``CC_LOCKED``, ``FORCED_BASIC``, ``OVERHEAL_WASTE``,
``SHIELD_WASTE``, ``LOW_WIN_RATE_TEAM`` and ``OFFENSE_DEFENSE_ASYMMETRY`` -- is a
correct, deterministic, pure function of finalized team-aggregate rows. It uses
*crafted* aggregate rows (not a live simulation) so every fire / no-fire
decision, severity value, sort position and output string is checked against an
independently hand-computed expectation.

What it proves:
* Field contracts -- the flag / followup schemas, every flag-type identifier and
  the provisional thresholds are stable, and the aggregate-only input set is a
  subset of ``TEAM_AGGREGATE_FIELDS``.
* High-rate family (STALL/CC/FORCED_BASIC/OVERHEAL/SHIELD) -- each per-slot rate
  fires at/over its absolute cap in a small-N packet and stays silent below it,
  on both the defense (``team_a_*``) and offense (``team_b_*``) slots, with a
  battle-count floor gate and a packet-relative modified-z/MAD case.
* LOW_WIN_RATE_TEAM -- a slot whose WIN RATE is at/below the absolute floor
  fires (outcome evidence only); a slot with zero contribution (damage/healing/
  mitigation) but a healthy win rate does NOT fire -- proving the corrected
  design no longer treats low contribution as a team-quality verdict; a
  packet-relative low-outlier above the floor fires on the robust statistic;
  floor-gated below the battle floor.
* OFFENSE_DEFENSE_ASYMMETRY -- a team whose offense/defense win-rate gap is
  at/over the cap fires with the weaker side recorded in ``slot``; both slots
  must clear the battle floor; a packet-relative gap outlier fires.
* Severity scale + ordering -- [0,1] distance-past-threshold severity and the
  ``(-severity, flag_type, slot, team_id)`` total order are exact, deterministic
  across flag types and byte-stable across repeated CSV writes.
* Purity -- output depends ONLY on aggregate fields (junk keys are ignored) and
  reason / followup text is a deterministic template of aggregate values.

Out of scope: the runner wiring (not done yet), combat, and screening.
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

from .team_aggregate import TEAM_AGGREGATE_FIELDS
from .team_aggregate_flags import (
    ASYMMETRY_WIN_RATE_GAP_CAP,
    CC_LOCKED_FLAG_TYPE,
    CC_LOCKOUT_CAP,
    FLAG_FIELDS,
    FOLLOWUP_FIELDS,
    FORCED_BASIC_CAP,
    FORCED_BASIC_FLAG_TYPE,
    LOW_WIN_RATE_FLAG_TYPE,
    LOW_WIN_RATE_FLOOR,
    MIN_BATTLES,
    MIN_ROWS_FOR_ROBUST,
    OFFENSE_DEFENSE_ASYMMETRY_FLAG_TYPE,
    OVERHEAL_WASTE_CAP,
    OVERHEAL_WASTE_FLAG_TYPE,
    SHIELD_WASTE_CAP,
    SHIELD_WASTE_FLAG_TYPE,
    STALL_FLAG_TYPE,
    STALL_MIN_BATTLES,
    STALL_TICK_CAP_CAP,
    _FLAG_INPUT_FIELDS,
    _STALL_INPUT_FIELDS,
    flag_team_aggregate,
    write_flags_csv,
    write_followups_csv,
)

# Aggregate columns the crafted rows drive directly.
_DEF_RATE = "team_a_tick_cap_rate"
_DEF_BATTLES = "team_a_battles"
_OFF_RATE = "team_b_tick_cap_rate"
_OFF_BATTLES = "team_b_battles"

# slot label -> aggregate column prefix (team_a = defense, team_b = offense).
_SLOT_PREFIX = {"defense": "team_a", "offense": "team_b"}

# Healthy per-slot baseline WIN RATE written into every crafted row so the
# LOW_WIN_RATE_TEAM flag does NOT fire merely because a slot has battles set. The
# value is uniform across rows, so the LOW_WIN_RATE robust statistic is also
# degenerate (MAD 0 -> ineligible); only a row that explicitly lowers its win
# rate can fire. LOW_WIN_RATE tests override this via ``_winrate_row``.
_HEALTHY_WIN_RATE = "0.50"

# Per-slot rate column suffix and 6-dp absolute cap string for each high-rate
# flag (independently restated here, not imported from the module under test).
_RATE_SUFFIX = {
    CC_LOCKED_FLAG_TYPE: "cc_lockout_rate",
    FORCED_BASIC_FLAG_TYPE: "forced_basic_rate",
    OVERHEAL_WASTE_FLAG_TYPE: "overheal_rate",
    SHIELD_WASTE_FLAG_TYPE: "shield_waste_rate",
}
_RATE_CAP_STR = {
    CC_LOCKED_FLAG_TYPE: "0.300000",
    FORCED_BASIC_FLAG_TYPE: "0.300000",
    OVERHEAL_WASTE_FLAG_TYPE: "0.500000",
    SHIELD_WASTE_FLAG_TYPE: "0.500000",
}


def _blank_row(team_id: str, packet: str = "1v1", modules: str = "m", role_shell: str = "r") -> dict:
    """A full 210-column aggregate row, all metrics zeroed, identity set, with a
    healthy baseline win rate on both slots (see ``_HEALTHY_WIN_RATE``)."""
    row = {field: "0" for field in TEAM_AGGREGATE_FIELDS}
    row["packet_name"] = packet
    row["team_id"] = team_id
    row["team_modules"] = modules
    row["team_role_shell"] = role_shell
    row["team_a_win_rate"] = _HEALTHY_WIN_RATE
    row["team_b_win_rate"] = _HEALTHY_WIN_RATE
    return row


def _set_defense(row: dict, rate: str, battles: int = 9) -> dict:
    row[_DEF_RATE] = rate
    row[_DEF_BATTLES] = str(battles)
    return row


def _set_offense(row: dict, rate: str, battles: int = 9) -> dict:
    row[_OFF_RATE] = rate
    row[_OFF_BATTLES] = str(battles)
    return row


def _def_row(team_id: str, rate: str, battles: int = 9) -> dict:
    return _set_defense(_blank_row(team_id), rate, battles)


def _rate_row(team_id: str, flag_type: str, slot: str, rate: str, battles: int = 9) -> dict:
    """A row that activates one slot for one high-rate flag family."""
    row = _blank_row(team_id)
    prefix = _SLOT_PREFIX[slot]
    row[f"{prefix}_battles"] = str(battles)
    row[f"{prefix}_{_RATE_SUFFIX[flag_type]}"] = rate
    return row


def _winrate_row(team_id: str, slot: str, val: str, battles: int = 9) -> dict:
    """A row that activates one slot with an explicit win rate -- used to drive
    LOW_WIN_RATE_TEAM. The other slot stays unobserved (battles 0 -> floor-gated)
    at the healthy baseline win rate."""
    row = _blank_row(team_id)
    prefix = _SLOT_PREFIX[slot]
    row[f"{prefix}_battles"] = str(battles)
    row[f"{prefix}_win_rate"] = val
    return row


def _zero_contribution(row: dict) -> dict:
    """Drive every contribution axis (damage / healing / mitigation) to zero on
    both slots. Used to prove the corrected design ignores contribution when
    deciding a team-quality flag."""
    for prefix in ("team_a", "team_b"):
        row[f"{prefix}_damage_dealt_avg"] = "0"
        row[f"{prefix}_healing_done_avg"] = "0"
        row[f"{prefix}_damage_prevented_avg"] = "0"
    return row


def _asym_row(
    team_id: str, def_wr: str, off_wr: str, def_battles: int = 9, off_battles: int = 9
) -> dict:
    """A row with both slots observed and explicit per-slot win rates -- used to
    drive OFFENSE_DEFENSE_ASYMMETRY. Win rates are kept above the LOW_WIN_RATE
    floor so that flag does not co-fire."""
    row = _blank_row(team_id)
    row["team_a_battles"] = str(def_battles)
    row["team_b_battles"] = str(off_battles)
    row["team_a_win_rate"] = def_wr
    row["team_b_win_rate"] = off_wr
    return row


class TeamAggregateFlagsValidationTests(unittest.TestCase):
    # -- field contracts ----------------------------------------------------

    def test_01_field_contracts(self):
        self.assertEqual(
            FLAG_FIELDS,
            [
                "packet_name",
                "team_id",
                "team_modules",
                "team_role_shell",
                "flag_type",
                "slot",
                "severity",
                "evidence_metric",
                "evidence_value",
                "threshold",
                "threshold_basis",
                "reason",
                "recommended_followup",
            ],
        )
        self.assertEqual(
            FOLLOWUP_FIELDS,
            [
                "packet_name",
                "problem_team_id",
                "problem_team_modules",
                "problem_team_role_shell",
                "flag_type",
                "slot",
                "severity",
                "reason",
                "recommended_scope",
                "recommended_diagnostic_mode",
                "recommended_packet",
            ],
        )
        self.assertEqual(STALL_FLAG_TYPE, "STALL_TEAM")
        # Every Phase-1 flag-type identifier is stable.
        self.assertEqual(CC_LOCKED_FLAG_TYPE, "CC_LOCKED")
        self.assertEqual(FORCED_BASIC_FLAG_TYPE, "FORCED_BASIC")
        self.assertEqual(OVERHEAL_WASTE_FLAG_TYPE, "OVERHEAL_WASTE")
        self.assertEqual(SHIELD_WASTE_FLAG_TYPE, "SHIELD_WASTE")
        self.assertEqual(LOW_WIN_RATE_FLAG_TYPE, "LOW_WIN_RATE_TEAM")
        self.assertEqual(OFFENSE_DEFENSE_ASYMMETRY_FLAG_TYPE, "OFFENSE_DEFENSE_ASYMMETRY")
        # Provisional thresholds are locked by contract (change deliberately).
        self.assertEqual(STALL_TICK_CAP_CAP, Decimal("0.20"))
        self.assertEqual(CC_LOCKOUT_CAP, Decimal("0.30"))
        self.assertEqual(FORCED_BASIC_CAP, Decimal("0.30"))
        self.assertEqual(OVERHEAL_WASTE_CAP, Decimal("0.50"))
        self.assertEqual(SHIELD_WASTE_CAP, Decimal("0.50"))
        self.assertEqual(LOW_WIN_RATE_FLOOR, Decimal("0.20"))
        self.assertEqual(ASYMMETRY_WIN_RATE_GAP_CAP, Decimal("0.40"))
        # Purity guarantee: every input column is a real aggregate column.
        self.assertTrue(set(_STALL_INPUT_FIELDS) <= set(TEAM_AGGREGATE_FIELDS))
        self.assertTrue(set(_FLAG_INPUT_FIELDS) <= set(TEAM_AGGREGATE_FIELDS))

    # -- absolute cap firing (small-N -> caps dominate) ---------------------

    def test_02_absolute_cap_fires_small_n(self):
        rows = [
            _def_row("A", "0.40"),
            _def_row("B", "0.05"),
            _def_row("C", "0.05"),
        ]
        flags, _followups = flag_team_aggregate(rows)
        self.assertEqual(len(flags), 1)
        flag = flags[0]
        self.assertEqual(flag["team_id"], "A")
        self.assertEqual(flag["flag_type"], STALL_FLAG_TYPE)
        self.assertEqual(flag["slot"], "defense")
        self.assertEqual(flag["threshold_basis"], "absolute_cap")
        self.assertEqual(flag["evidence_metric"], _DEF_RATE)
        self.assertEqual(str(flag["evidence_value"]), "0.400000")
        self.assertEqual(str(flag["threshold"]), "0.200000")
        # severity = (0.40 - 0.20) / (1 - 0.20) = 0.25.
        self.assertEqual(str(flag["severity"]), "0.250000")

    def test_03_below_cap_no_fire_small_n(self):
        rows = [_def_row("A", "0.10"), _def_row("B", "0.10"), _def_row("C", "0.10")]
        flags, followups = flag_team_aggregate(rows)
        self.assertEqual(flags, [])
        self.assertEqual(followups, [])

    def test_04_boundary_at_cap_small_n(self):
        rows = [_def_row("A", "0.20"), _def_row("B", "0.05"), _def_row("C", "0.05")]
        flags, _followups = flag_team_aggregate(rows)
        self.assertEqual(len(flags), 1)
        flag = flags[0]
        self.assertEqual(flag["team_id"], "A")
        self.assertEqual(flag["threshold_basis"], "absolute_cap")
        # Exactly at the cap -> fires with zero distance-past-threshold severity.
        self.assertEqual(str(flag["severity"]), "0.000000")
        self.assertEqual(str(flag["evidence_value"]), "0.200000")

    def test_05_floor_gate_blocks_low_battle_slots(self):
        # Same over-cap rate, but battle count below the floor gate -> ignored.
        rows = [
            _set_defense(_blank_row("A"), "0.40", battles=STALL_MIN_BATTLES - 1),
            _def_row("B", "0.05"),
            _def_row("C", "0.05"),
        ]
        flags, _followups = flag_team_aggregate(rows)
        self.assertEqual(flags, [])
        # One more battle (at the floor) and it fires.
        rows[0][_DEF_BATTLES] = str(STALL_MIN_BATTLES)
        flags, _followups = flag_team_aggregate(rows)
        self.assertEqual(len(flags), 1)
        self.assertIn("n=5 battles", flags[0]["reason"])

    # -- offense / defense separation ---------------------------------------

    def test_06_offense_defense_separation(self):
        a = _set_offense(_set_defense(_blank_row("A"), "0.05"), "0.50")
        b = _set_offense(_set_defense(_blank_row("B"), "0.50"), "0.05")
        c = _set_offense(_set_defense(_blank_row("C"), "0.05"), "0.05")
        flags, _followups = flag_team_aggregate([a, b, c])
        self.assertEqual(len(flags), 2)
        by_key = {(f["team_id"], f["slot"]): f for f in flags}
        self.assertEqual(set(by_key), {("A", "offense"), ("B", "defense")})
        self.assertEqual(by_key[("A", "offense")]["evidence_metric"], _OFF_RATE)
        self.assertEqual(by_key[("B", "defense")]["evidence_metric"], _DEF_RATE)
        # Equal severity -> deterministic tie-break puts defense before offense.
        self.assertEqual([(f["team_id"], f["slot"]) for f in flags], [("B", "defense"), ("A", "offense")])

    # -- packet-relative robust outlier -------------------------------------

    def test_07_packet_relative_robust_fire_large_n(self):
        normals = [
            "0.02", "0.03", "0.04", "0.05", "0.06", "0.07",
            "0.08", "0.03", "0.04", "0.05", "0.06", "0.07",
        ]  # 12 in-distribution rows
        rows = [_def_row(f"t{i:02d}", rate) for i, rate in enumerate(normals)]
        rows.append(_def_row("t99", "0.18"))  # outlier, still BELOW the 0.20 cap
        self.assertGreaterEqual(len(rows), MIN_ROWS_FOR_ROBUST)

        flags, _followups = flag_team_aggregate(rows)
        self.assertEqual(len(flags), 1, "only the robust outlier should fire")
        flag = flags[0]
        self.assertEqual(flag["team_id"], "t99")
        self.assertEqual(flag["slot"], "defense")
        self.assertEqual(flag["threshold_basis"], "robust_z")
        self.assertEqual(str(flag["evidence_value"]), "0.180000")
        # median=0.05, MAD=0.02 -> z = 0.6745 * 0.13 / 0.02 = 4.38425.
        # severity = (4.38425 - 3) / (6 - 3) = 0.461417 (6dp, half-even).
        self.assertEqual(str(flag["severity"]), "0.461417")
        # robust threshold = 0.05 + (3 / 0.6745) * 0.02 = 0.138955 (6dp).
        self.assertEqual(str(flag["threshold"]), "0.138955")
        self.assertIn("packet robust-z cutoff 0.138955", flag["reason"])

        # Deterministic: same input -> identical output.
        flags2, _ = flag_team_aggregate(rows)
        self.assertEqual(flags, flags2)

    def test_08_small_n_disables_robust(self):
        normals = ["0.02", "0.03", "0.04", "0.05", "0.06", "0.07", "0.08", "0.03", "0.04", "0.05"]
        rows = [_def_row(f"t{i:02d}", rate) for i, rate in enumerate(normals)]
        rows.append(_def_row("t99", "0.18"))  # same outlier, below cap
        self.assertLess(len(rows), MIN_ROWS_FOR_ROBUST)
        flags, followups = flag_team_aggregate(rows)
        self.assertEqual(flags, [], "robust stat must be disabled below MIN_ROWS_FOR_ROBUST")
        self.assertEqual(followups, [])

    # -- severity ordering + determinism ------------------------------------

    def test_09_severity_ordering_and_determinism(self):
        rows = [
            _set_offense(_set_defense(_blank_row("A"), "0.80"), "0.30"),
            _def_row("B", "0.40"),
            _def_row("C", "0.30"),
            _def_row("D", "0.40"),
        ]
        flags, followups = flag_team_aggregate(rows)
        ordered = [(f["team_id"], f["slot"], str(f["severity"])) for f in flags]
        self.assertEqual(
            ordered,
            [
                ("A", "defense", "0.750000"),  # (0.80-0.20)/0.80
                ("B", "defense", "0.250000"),  # (0.40-0.20)/0.80, B < D
                ("D", "defense", "0.250000"),
                ("C", "defense", "0.125000"),  # (0.30-0.20)/0.80, defense < offense
                ("A", "offense", "0.125000"),
            ],
        )
        # Followups carry the same priority order and 1:1 mapping.
        self.assertEqual(
            [(f["problem_team_id"], f["slot"]) for f in followups],
            [(t, s) for t, s, _sev in ordered],
        )

        # Byte-stable CSV across repeated writes (determinism on disk).
        with tempfile.TemporaryDirectory() as tmp:
            p1 = Path(tmp) / "flags1.csv"
            p2 = Path(tmp) / "flags2.csv"
            write_flags_csv(p1, flags)
            write_flags_csv(p2, flag_team_aggregate(rows)[0])
            self.assertEqual(p1.read_bytes(), p2.read_bytes())

    # -- followups derived from flags ---------------------------------------

    def test_10_followups_match_flags(self):
        rows = [_def_row("A", "0.40"), _def_row("B", "0.05"), _def_row("C", "0.05")]
        flags, followups = flag_team_aggregate(rows)
        self.assertEqual(len(followups), len(flags))
        flag, followup = flags[0], followups[0]
        self.assertEqual(followup["problem_team_id"], flag["team_id"])
        self.assertEqual(followup["problem_team_modules"], flag["team_modules"])
        self.assertEqual(followup["problem_team_role_shell"], flag["team_role_shell"])
        self.assertEqual(followup["flag_type"], flag["flag_type"])
        self.assertEqual(followup["slot"], flag["slot"])
        self.assertEqual(followup["severity"], flag["severity"])
        self.assertEqual(followup["reason"], flag["reason"])
        self.assertEqual(followup["recommended_packet"], flag["packet_name"])
        self.assertEqual(followup["recommended_scope"], "this team's tick-cap battles, defense side")
        self.assertEqual(followup["recommended_diagnostic_mode"], "full-output targeted rerun")

    # -- purity: only aggregate fields drive output -------------------------

    def test_11_only_aggregate_fields_used(self):
        base = _def_row("A", "0.40")
        clean = [base, _def_row("B", "0.05")]
        polluted = [dict(base, junk_col="999", another="hax"), _def_row("B", "0.05")]
        clean_flags, clean_follow = flag_team_aggregate(clean)
        poll_flags, poll_follow = flag_team_aggregate(polluted)
        self.assertEqual(clean_flags, poll_flags)
        self.assertEqual(clean_follow, poll_follow)

    def test_12_reason_is_pure_template(self):
        rows = [_def_row("A", "0.40"), _def_row("B", "0.05"), _def_row("C", "0.05")]
        flags, followups = flag_team_aggregate(rows)
        self.assertEqual(
            flags[0]["reason"],
            "defense tick-cap rate 0.400000 >= absolute cap 0.200000 (n=9 battles): "
            "defender reaches the tick cap in an unusually high share of its battles",
        )
        self.assertEqual(
            flags[0]["recommended_followup"],
            "targeted tick-cap full-output rerun for this team's tick-cap battles (defense side)",
        )
        # Offense template (separate phrase + side).
        off = _set_offense(_blank_row("Z"), "0.40")
        oflags, _ = flag_team_aggregate([off, _def_row("Y", "0.05"), _def_row("X", "0.05")])
        self.assertEqual(
            oflags[0]["reason"],
            "offense tick-cap rate 0.400000 >= absolute cap 0.200000 (n=9 battles): "
            "attacker reaches the tick cap in an unusually high share of its battles",
        )
        self.assertEqual(
            oflags[0]["recommended_followup"],
            "targeted tick-cap full-output rerun for this team's tick-cap battles (offense side)",
        )

    # -- writer schema contract ---------------------------------------------

    def test_13_writers_emit_declared_schema(self):
        rows = [_def_row("A", "0.40"), _def_row("B", "0.05"), _def_row("C", "0.05")]
        flags, followups = flag_team_aggregate(rows)
        with tempfile.TemporaryDirectory() as tmp:
            flag_path = Path(tmp) / "flags.csv"
            follow_path = Path(tmp) / "followups.csv"
            write_flags_csv(flag_path, flags)
            write_followups_csv(follow_path, followups)
            with flag_path.open(newline="") as handle:
                reader = csv.DictReader(handle)
                self.assertEqual(reader.fieldnames, FLAG_FIELDS)
                flag_rows = list(reader)
            with follow_path.open(newline="") as handle:
                reader = csv.DictReader(handle)
                self.assertEqual(reader.fieldnames, FOLLOWUP_FIELDS)
                follow_rows = list(reader)
        self.assertEqual(len(flag_rows), 1)
        self.assertEqual(len(follow_rows), 1)
        self.assertEqual(flag_rows[0]["severity"], "0.250000")
        self.assertEqual(flag_rows[0]["evidence_value"], "0.400000")

    # -- high-rate family: CC_LOCKED / FORCED_BASIC / OVERHEAL / SHIELD ------

    def test_14_rate_flags_fire_absolute_cap_small_n(self):
        # Each new rate flag fires past its own cap on either slot (small-N ->
        # caps dominate). Expected severity is per-case: the bounded-rate flags
        # (CC / FORCED / SHIELD) use (value-cap)/(1-cap) == 0.5 at the chosen
        # fire values, while OVERHEAL is an UNBOUNDED ratio and uses the
        # ratio-anchored form (value-cap)/value == (0.75-0.50)/0.75 == 0.333333.
        cases = [
            (CC_LOCKED_FLAG_TYPE, "0.65", "0.500000"),
            (FORCED_BASIC_FLAG_TYPE, "0.65", "0.500000"),
            (OVERHEAL_WASTE_FLAG_TYPE, "0.75", "0.333333"),
            (SHIELD_WASTE_FLAG_TYPE, "0.75", "0.500000"),
        ]
        for flag_type, fire, exp_severity in cases:
            for slot in ("defense", "offense"):
                with self.subTest(flag_type=flag_type, slot=slot):
                    rows = [
                        _rate_row("A", flag_type, slot, fire),
                        _rate_row("B", flag_type, slot, "0.01"),
                        _rate_row("C", flag_type, slot, "0.01"),
                    ]
                    flags, _followups = flag_team_aggregate(rows)
                    self.assertEqual(len(flags), 1)
                    flag = flags[0]
                    self.assertEqual(flag["flag_type"], flag_type)
                    self.assertEqual(flag["team_id"], "A")
                    self.assertEqual(flag["slot"], slot)
                    self.assertEqual(flag["threshold_basis"], "absolute_cap")
                    prefix = _SLOT_PREFIX[slot]
                    self.assertEqual(flag["evidence_metric"], f"{prefix}_{_RATE_SUFFIX[flag_type]}")
                    self.assertEqual(str(flag["threshold"]), _RATE_CAP_STR[flag_type])
                    self.assertEqual(str(flag["severity"]), exp_severity)

    def test_15_rate_flags_no_fire_below_cap_small_n(self):
        cases = [
            (CC_LOCKED_FLAG_TYPE, "0.29"),
            (FORCED_BASIC_FLAG_TYPE, "0.29"),
            (OVERHEAL_WASTE_FLAG_TYPE, "0.49"),
            (SHIELD_WASTE_FLAG_TYPE, "0.49"),
        ]
        for flag_type, below in cases:
            for slot in ("defense", "offense"):
                with self.subTest(flag_type=flag_type, slot=slot):
                    rows = [_rate_row(t, flag_type, slot, below) for t in ("A", "B", "C")]
                    flags, followups = flag_team_aggregate(rows)
                    self.assertEqual(flags, [])
                    self.assertEqual(followups, [])

    def test_16_rate_flag_floor_gate(self):
        rows = [
            _rate_row("A", CC_LOCKED_FLAG_TYPE, "defense", "0.65", battles=MIN_BATTLES - 1),
            _rate_row("B", CC_LOCKED_FLAG_TYPE, "defense", "0.01"),
            _rate_row("C", CC_LOCKED_FLAG_TYPE, "defense", "0.01"),
        ]
        flags, _followups = flag_team_aggregate(rows)
        self.assertEqual(flags, [])
        rows[0]["team_a_battles"] = str(MIN_BATTLES)
        flags, _followups = flag_team_aggregate(rows)
        self.assertEqual(len(flags), 1)
        self.assertEqual(flags[0]["flag_type"], CC_LOCKED_FLAG_TYPE)
        self.assertIn("n=5 battles", flags[0]["reason"])

    def test_17_rate_flag_robust_fire_large_n(self):
        # Same modified-z/MAD math as the STALL robust test, but on the overheal
        # column with the outlier (0.18) BELOW the 0.50 overheal cap.
        normals = [
            "0.02", "0.03", "0.04", "0.05", "0.06", "0.07",
            "0.08", "0.03", "0.04", "0.05", "0.06", "0.07",
        ]
        rows = [_rate_row(f"t{i:02d}", OVERHEAL_WASTE_FLAG_TYPE, "defense", r) for i, r in enumerate(normals)]
        rows.append(_rate_row("t99", OVERHEAL_WASTE_FLAG_TYPE, "defense", "0.18"))
        self.assertGreaterEqual(len(rows), MIN_ROWS_FOR_ROBUST)
        flags, _followups = flag_team_aggregate(rows)
        self.assertEqual(len(flags), 1)
        flag = flags[0]
        self.assertEqual(flag["flag_type"], OVERHEAL_WASTE_FLAG_TYPE)
        self.assertEqual(flag["team_id"], "t99")
        self.assertEqual(flag["threshold_basis"], "robust_z")
        self.assertEqual(str(flag["evidence_value"]), "0.180000")
        self.assertEqual(str(flag["severity"]), "0.461417")
        self.assertEqual(str(flag["threshold"]), "0.138955")
        self.assertIn("packet robust-z cutoff 0.138955", flag["reason"])
        self.assertIn("overheal rate", flag["reason"])

    def test_18_rate_flag_reason_and_followup_strings(self):
        expected = {
            (CC_LOCKED_FLAG_TYPE, "defense"): (
                "defense CC-lockout rate 0.650000 >= absolute cap 0.300000 (n=9 battles): "
                "defender loses an unusually high share of its actions to crowd control",
                "targeted CC-lockout full-output rerun for this team's CC-affected battles (defense side)",
            ),
            (CC_LOCKED_FLAG_TYPE, "offense"): (
                "offense CC-lockout rate 0.650000 >= absolute cap 0.300000 (n=9 battles): "
                "attacker loses an unusually high share of its actions to crowd control",
                "targeted CC-lockout full-output rerun for this team's CC-affected battles (offense side)",
            ),
            (FORCED_BASIC_FLAG_TYPE, "defense"): (
                "defense forced-basic rate 0.650000 >= absolute cap 0.300000 (n=9 battles): "
                "defender is limited to basic attacks in an unusually high share of its actions",
                "targeted forced-basic full-output rerun for this team's forced-basic battles (defense side)",
            ),
            (FORCED_BASIC_FLAG_TYPE, "offense"): (
                "offense forced-basic rate 0.650000 >= absolute cap 0.300000 (n=9 battles): "
                "attacker is limited to basic attacks in an unusually high share of its actions",
                "targeted forced-basic full-output rerun for this team's forced-basic battles (offense side)",
            ),
            (OVERHEAL_WASTE_FLAG_TYPE, "defense"): (
                "defense overheal rate 0.750000 >= absolute cap 0.500000 (n=9 battles): "
                "defender applies an unusually high share of its healing as overheal",
                "targeted overheal full-output rerun for this team's healing battles (defense side)",
            ),
            (OVERHEAL_WASTE_FLAG_TYPE, "offense"): (
                "offense overheal rate 0.750000 >= absolute cap 0.500000 (n=9 battles): "
                "attacker applies an unusually high share of its healing as overheal",
                "targeted overheal full-output rerun for this team's healing battles (offense side)",
            ),
            (SHIELD_WASTE_FLAG_TYPE, "defense"): (
                "defense shield-waste rate 0.750000 >= absolute cap 0.500000 (n=9 battles): "
                "defender's shields expire or are overwritten before use in an unusually high share",
                "targeted shield-waste full-output rerun for this team's shielding battles (defense side)",
            ),
            (SHIELD_WASTE_FLAG_TYPE, "offense"): (
                "offense shield-waste rate 0.750000 >= absolute cap 0.500000 (n=9 battles): "
                "attacker's shields expire or are overwritten before use in an unusually high share",
                "targeted shield-waste full-output rerun for this team's shielding battles (offense side)",
            ),
        }
        fire = {
            CC_LOCKED_FLAG_TYPE: "0.65",
            FORCED_BASIC_FLAG_TYPE: "0.65",
            OVERHEAL_WASTE_FLAG_TYPE: "0.75",
            SHIELD_WASTE_FLAG_TYPE: "0.75",
        }
        for (flag_type, slot), (exp_reason, exp_followup) in expected.items():
            with self.subTest(flag_type=flag_type, slot=slot):
                rows = [
                    _rate_row("A", flag_type, slot, fire[flag_type]),
                    _rate_row("B", flag_type, slot, "0.01"),
                    _rate_row("C", flag_type, slot, "0.01"),
                ]
                flags, _followups = flag_team_aggregate(rows)
                self.assertEqual(len(flags), 1)
                self.assertEqual(flags[0]["reason"], exp_reason)
                self.assertEqual(flags[0]["recommended_followup"], exp_followup)

    # -- OVERHEAL_WASTE unbounded-ratio severity gradient -------------------
    # overheal_rate == overhealing / healing_done is an UNBOUNDED ratio (it can
    # exceed 1.0). The absolute-cap severity therefore uses the ratio-anchored
    # form (value-cap)/value == 1 - cap/value instead of the bounded
    # (value-cap)/(1-cap), which would clamp every value >= 1.0 to 1.000 and
    # erase the ranking gradient. These tests pin that gradient down.

    def test_18a_overheal_severity_gradient_above_one_not_saturated(self):
        # Distinct overheal rates -- including several ABOVE 1.0 -- must yield
        # distinct, non-clamped severities on the ratio-anchored curve.
        # severity == (value - 0.50) / value.
        cases = [
            ("A", "0.50", "0.000000"),   # exactly at the cap -> zero distance
            ("B", "0.75", "0.333333"),
            ("C", "1.00", "0.500000"),
            ("D", "2.00", "0.750000"),
            ("E", "5.00", "0.900000"),
            ("F", "10.00", "0.950000"),
        ]
        rows = [_rate_row(tid, OVERHEAL_WASTE_FLAG_TYPE, "defense", val) for tid, val, _ in cases]
        flags, followups = flag_team_aggregate(rows)
        by_team = {f["team_id"]: f for f in flags}
        # Every crafted row fires (value >= cap) on the absolute-cap basis.
        self.assertEqual(len(flags), len(cases))
        self.assertEqual(len(followups), len(cases))
        for tid, _val, exp_sev in cases:
            with self.subTest(team_id=tid):
                self.assertEqual(by_team[tid]["threshold_basis"], "absolute_cap")
                self.assertEqual(str(by_team[tid]["severity"]), exp_sev)
        # The four values >= 1.0 produce FOUR distinct severities, none clamped
        # to 1.000000 -- this is the saturation regression guard.
        above_one = [str(by_team[t]["severity"]) for t in ("C", "D", "E", "F")]
        self.assertEqual(len(set(above_one)), 4)
        self.assertNotIn("1.000000", above_one)
        for sev in (str(by_team[t]["severity"]) for t in by_team):
            self.assertNotEqual(sev, "1.000000")

    def test_18b_overheal_severity_strictly_increases_with_evidence(self):
        # Worse overheal evidence -> strictly higher severity, across the whole
        # range (below 1.0 and far above it, up to the ~10x packet maximum).
        ramp = ["0.55", "0.70", "0.90", "1.00", "1.50", "3.00", "6.00", "10.117998"]
        rows = [_rate_row(f"t{i:02d}", OVERHEAL_WASTE_FLAG_TYPE, "defense", v) for i, v in enumerate(ramp)]
        flags, _ = flag_team_aggregate(rows)
        self.assertEqual(len(flags), len(ramp))
        # Sort the fired flags by their (distinct) evidence ratio, then confirm
        # severity is strictly increasing in lock-step -- a pure ranking gradient.
        pairs = sorted((float(f["evidence_value"]), float(f["severity"])) for f in flags)
        sev_in_value_order = [sev for _val, sev in pairs]
        for lower, higher in zip(sev_in_value_order, sev_in_value_order[1:]):
            self.assertLess(lower, higher)
        # Even the ~10x maximum stays strictly below the 1.000 ceiling.
        self.assertLess(max(sev_in_value_order), 1.0)

    def test_18c_overheal_threshold_firing_unchanged(self):
        # The severity recalibration must NOT move the firing threshold: still
        # no fire just below the cap, and a clean absolute-cap fire AT the cap
        # with threshold == cap and severity == 0 (zero distance past the cap).
        below = [_rate_row(t, OVERHEAL_WASTE_FLAG_TYPE, "defense", "0.49") for t in ("A", "B", "C")]
        self.assertEqual(flag_team_aggregate(below), ([], []))
        at_cap = [
            _rate_row("A", OVERHEAL_WASTE_FLAG_TYPE, "defense", "0.50"),
            _rate_row("B", OVERHEAL_WASTE_FLAG_TYPE, "defense", "0.01"),
            _rate_row("C", OVERHEAL_WASTE_FLAG_TYPE, "defense", "0.01"),
        ]
        flags, _ = flag_team_aggregate(at_cap)
        self.assertEqual(len(flags), 1)
        self.assertEqual(flags[0]["team_id"], "A")
        self.assertEqual(flags[0]["threshold_basis"], "absolute_cap")
        self.assertEqual(str(flags[0]["threshold"]), "0.500000")
        self.assertEqual(str(flags[0]["severity"]), "0.000000")

    def test_18d_overheal_severity_deterministic(self):
        # Identical input -> byte-identical flags, including the new severities.
        rows = [
            _rate_row("A", OVERHEAL_WASTE_FLAG_TYPE, "defense", "10.117998"),
            _rate_row("B", OVERHEAL_WASTE_FLAG_TYPE, "defense", "2.00"),
            _rate_row("C", OVERHEAL_WASTE_FLAG_TYPE, "offense", "1.30"),
        ]
        first, fu_first = flag_team_aggregate(rows)
        second, fu_second = flag_team_aggregate(rows)
        self.assertEqual(first, second)
        self.assertEqual(fu_first, fu_second)
        with tempfile.TemporaryDirectory() as tmp:
            p1 = Path(tmp) / "a.csv"
            p2 = Path(tmp) / "b.csv"
            write_flags_csv(p1, first)
            write_flags_csv(p2, second)
            self.assertEqual(p1.read_bytes(), p2.read_bytes())

    def test_18e_overheal_text_factual_not_causal(self):
        # The recalibration changes only the numeric severity; reason/followup
        # text must stay a factual restatement of the measured ratio, with no
        # causal claim or balance-fix recommendation -- even for a >> 1.0 ratio.
        rows = [
            _rate_row("A", OVERHEAL_WASTE_FLAG_TYPE, "defense", "5.00"),
            _rate_row("B", OVERHEAL_WASTE_FLAG_TYPE, "defense", "0.01"),
            _rate_row("C", OVERHEAL_WASTE_FLAG_TYPE, "defense", "0.01"),
        ]
        flags, followups = flag_team_aggregate(rows)
        self.assertEqual(len(flags), 1)
        flag = flags[0]
        # Exact factual restatement: prints the measured ratio and the cap basis.
        self.assertEqual(
            flag["reason"],
            "defense overheal rate 5.000000 >= absolute cap 0.500000 (n=9 battles): "
            "defender applies an unusually high share of its healing as overheal",
        )
        self.assertEqual(
            flag["recommended_followup"],
            "targeted overheal full-output rerun for this team's healing battles (defense side)",
        )
        # No causal-claim / balance-verdict vocabulary in any emitted text.
        forbidden = (
            "buff", "nerf", "over-tuned", "overtuned", "oppress", "starv",
            "should", "recommend", "increase", "decrease", "too strong",
            "too weak", "broken", "fix ", "imbalanc", "must ", "needs to",
        )
        for field in ("reason", "recommended_followup"):
            text = (flag[field] + " " + followups[0]["reason"]).lower()
            for term in forbidden:
                self.assertNotIn(term, text)

    # -- LOW_WIN_RATE_TEAM (outcome-based, NOT contribution-based) -----------

    def test_19_low_win_rate_fires_absolute_floor_small_n(self):
        rows = [
            _winrate_row("A", "defense", "0.10"),  # win rate at/below the 0.20 floor
            _winrate_row("B", "defense", "0.50"),
            _winrate_row("C", "defense", "0.50"),
        ]
        flags, _followups = flag_team_aggregate(rows)
        self.assertEqual(len(flags), 1)
        flag = flags[0]
        self.assertEqual(flag["flag_type"], LOW_WIN_RATE_FLAG_TYPE)
        self.assertEqual(flag["team_id"], "A")
        self.assertEqual(flag["slot"], "defense")
        self.assertEqual(flag["threshold_basis"], "absolute_floor")
        self.assertEqual(flag["evidence_metric"], "team_a_win_rate")
        self.assertEqual(str(flag["evidence_value"]), "0.100000")
        self.assertEqual(str(flag["threshold"]), "0.200000")
        # severity = (0.20 - 0.10) / 0.20 = 0.5 (distance past the floor).
        self.assertEqual(str(flag["severity"]), "0.500000")
        # Reason / followup are factual outcome evidence -- no causal claim.
        self.assertEqual(
            flag["reason"],
            "defense win rate 0.100000 <= absolute floor 0.200000 (n=9 battles): "
            "defender wins an unusually low share of its battles",
        )
        self.assertEqual(
            flag["recommended_followup"],
            "targeted low-win-rate full-output rerun for this team's defense-side battles",
        )
        # Offense slot fires on its own win-rate column (slot separation).
        off = [_winrate_row(t, "offense", r) for t, r in (("A", "0.10"), ("B", "0.50"), ("C", "0.50"))]
        oflags, _ = flag_team_aggregate(off)
        self.assertEqual(len(oflags), 1)
        self.assertEqual(oflags[0]["slot"], "offense")
        self.assertEqual(oflags[0]["evidence_metric"], "team_b_win_rate")
        self.assertEqual(
            oflags[0]["reason"],
            "offense win rate 0.100000 <= absolute floor 0.200000 (n=9 battles): "
            "attacker wins an unusually low share of its battles",
        )
        self.assertEqual(
            oflags[0]["recommended_followup"],
            "targeted low-win-rate full-output rerun for this team's offense-side battles",
        )

    def test_20_low_contribution_is_not_a_team_quality_flag(self):
        # CORRECTION PROOF: contribution stats (damage / healing / mitigation) no
        # longer drive a team-quality verdict. Both rows have ZERO contribution on
        # every axis but a healthy win rate -> NO flag. A legitimate tank, pure
        # healer or fast-kill burst slot is no longer mislabelled "dead weight".
        tank = _zero_contribution(_winrate_row("TANK", "defense", "0.50"))
        burst = _zero_contribution(_winrate_row("BURST", "offense", "0.55"))
        flags, followups = flag_team_aggregate([tank, burst])
        self.assertEqual(flags, [])
        self.assertEqual(followups, [])
        # Contrast: the SAME zero-contribution row flags ONLY once its OUTCOME (win
        # rate) drops below the floor -- proving the trigger is outcome, not
        # contribution, and that the flag is LOW_WIN_RATE_TEAM (not DEAD_WEIGHT).
        tank["team_a_win_rate"] = "0.10"
        flags, _ = flag_team_aggregate([tank, burst])
        self.assertEqual(len(flags), 1)
        self.assertEqual(flags[0]["flag_type"], LOW_WIN_RATE_FLAG_TYPE)
        self.assertEqual(flags[0]["team_id"], "TANK")
        self.assertEqual(flags[0]["slot"], "defense")
        self.assertEqual(str(flags[0]["evidence_value"]), "0.100000")

    def test_21_low_win_rate_floor_gate(self):
        rows = [
            _winrate_row("A", "defense", "0.10", battles=MIN_BATTLES - 1),
            _winrate_row("B", "defense", "0.50"),
            _winrate_row("C", "defense", "0.50"),
        ]
        flags, _followups = flag_team_aggregate(rows)
        self.assertEqual(flags, [])
        rows[0]["team_a_battles"] = str(MIN_BATTLES)
        flags, _followups = flag_team_aggregate(rows)
        self.assertEqual(len(flags), 1)
        self.assertEqual(flags[0]["flag_type"], LOW_WIN_RATE_FLAG_TYPE)
        self.assertIn("n=5 battles", flags[0]["reason"])

    def test_22_low_win_rate_robust_fire_large_n(self):
        # 12 in-distribution win rates (median 0.60, MAD 0.05) plus a robust low
        # outlier (0.275) that is still ABOVE the absolute floor, so only the
        # robust statistic drives the flag.
        normals = [
            "0.525", "0.55", "0.55", "0.575", "0.575", "0.60",
            "0.60", "0.625", "0.625", "0.65", "0.65", "0.675",
        ]
        rows = [_winrate_row(f"t{i:02d}", "defense", v) for i, v in enumerate(normals)]
        rows.append(_winrate_row("t99", "defense", "0.275"))
        self.assertGreaterEqual(len(rows), MIN_ROWS_FOR_ROBUST)
        flags, _followups = flag_team_aggregate(rows)
        self.assertEqual(len(flags), 1)
        flag = flags[0]
        self.assertEqual(flag["flag_type"], LOW_WIN_RATE_FLAG_TYPE)
        self.assertEqual(flag["team_id"], "t99")
        self.assertEqual(flag["slot"], "defense")
        self.assertEqual(flag["threshold_basis"], "robust_z")
        self.assertEqual(flag["evidence_metric"], "team_a_win_rate")
        self.assertEqual(str(flag["evidence_value"]), "0.275000")
        # z = 0.6745 * (0.275 - 0.60) / 0.05 = -4.38425; severity = (4.38425-3)/3.
        self.assertEqual(str(flag["severity"]), "0.461417")
        # robust floor = 0.60 - (3 / 0.6745) * 0.05 = 0.377613 (6dp).
        self.assertEqual(str(flag["threshold"]), "0.377613")
        self.assertIn("packet robust-z floor 0.377613", flag["reason"])
        # Deterministic: same input -> identical output.
        flags2, _ = flag_team_aggregate(rows)
        self.assertEqual(flags, flags2)

    # -- OFFENSE_DEFENSE_ASYMMETRY ------------------------------------------

    def test_23_asymmetry_fires_absolute_cap_small_n(self):
        rows = [
            _asym_row("A", "0.35", "0.95"),  # gap 0.60, defense weaker (both above floor)
            _asym_row("B", "0.50", "0.50"),  # gap 0
            _asym_row("C", "0.50", "0.50"),
        ]
        flags, _followups = flag_team_aggregate(rows)
        self.assertEqual(len(flags), 1)
        flag = flags[0]
        self.assertEqual(flag["flag_type"], OFFENSE_DEFENSE_ASYMMETRY_FLAG_TYPE)
        self.assertEqual(flag["team_id"], "A")
        self.assertEqual(flag["slot"], "defense")
        self.assertEqual(flag["threshold_basis"], "absolute_cap")
        self.assertEqual(flag["evidence_metric"], "win_rate_off_minus_def_gap_abs")
        self.assertEqual(str(flag["evidence_value"]), "0.600000")
        self.assertEqual(str(flag["threshold"]), "0.400000")
        # severity = (0.60 - 0.40) / (1 - 0.40) = 0.333333 (6dp).
        self.assertEqual(str(flag["severity"]), "0.333333")

    def test_24_asymmetry_slot_is_weaker_side(self):
        # Defense stronger than offense -> the weaker OFFENSE side is recorded.
        # Both win rates stay above the LOW_WIN_RATE floor (no co-fire).
        flags, _followups = flag_team_aggregate([_asym_row("A", "0.95", "0.25")])
        self.assertEqual(len(flags), 1)
        self.assertEqual(flags[0]["slot"], "offense")
        self.assertEqual(str(flags[0]["evidence_value"]), "0.700000")
        self.assertEqual(str(flags[0]["severity"]), "0.500000")

    def test_25_asymmetry_no_fire_below_cap(self):
        rows = [_asym_row("A", "0.40", "0.70"), _asym_row("B", "0.50", "0.50")]  # gap 0.30
        flags, followups = flag_team_aggregate(rows)
        self.assertEqual(flags, [])
        self.assertEqual(followups, [])

    def test_26_asymmetry_floor_gate_requires_both_slots(self):
        # Big gap, but the defense slot is below the battle floor -> excluded.
        # Win rates stay above the LOW_WIN_RATE floor, so only asymmetry can fire.
        row = _asym_row("A", "0.35", "0.95", def_battles=MIN_BATTLES - 1, off_battles=9)
        flags, _followups = flag_team_aggregate([row])
        self.assertEqual(flags, [])
        row["team_a_battles"] = str(MIN_BATTLES)
        flags, _followups = flag_team_aggregate([row])
        self.assertEqual(len(flags), 1)
        self.assertEqual(flags[0]["flag_type"], OFFENSE_DEFENSE_ASYMMETRY_FLAG_TYPE)

    def test_27_asymmetry_robust_fire_large_n(self):
        # Same modified-z/MAD math as the STALL robust test, on the off-vs-def
        # win-rate gap. Defense win-rate is a constant 0.50 and offense is
        # 0.50 + g, so the absolute gap is g, the weaker slot is always defense,
        # and both win rates stay above the LOW_WIN_RATE floor (no co-fire).
        gaps = [
            "0.02", "0.03", "0.04", "0.05", "0.06", "0.07",
            "0.08", "0.03", "0.04", "0.05", "0.06", "0.07",
        ]
        base = Decimal("0.50")
        rows = [_asym_row(f"t{i:02d}", "0.50", str(base + Decimal(g))) for i, g in enumerate(gaps)]
        rows.append(_asym_row("t99", "0.50", str(base + Decimal("0.18"))))  # gap outlier, below 0.40 cap
        self.assertGreaterEqual(len(rows), MIN_ROWS_FOR_ROBUST)
        flags, _followups = flag_team_aggregate(rows)
        self.assertEqual(len(flags), 1)
        flag = flags[0]
        self.assertEqual(flag["flag_type"], OFFENSE_DEFENSE_ASYMMETRY_FLAG_TYPE)
        self.assertEqual(flag["team_id"], "t99")
        self.assertEqual(flag["slot"], "defense")
        self.assertEqual(flag["threshold_basis"], "robust_z")
        self.assertEqual(str(flag["evidence_value"]), "0.180000")
        self.assertEqual(str(flag["severity"]), "0.461417")
        self.assertEqual(str(flag["threshold"]), "0.138955")
        self.assertIn("packet robust-z cutoff 0.138955", flag["reason"])

    def test_28_asymmetry_reason_and_followup_strings(self):
        rows = [
            _asym_row("A", "0.35", "0.95"),  # gap 0.60, defense lower (both above floor)
            _asym_row("B", "0.50", "0.50"),
            _asym_row("C", "0.50", "0.50"),
        ]
        flags, followups = flag_team_aggregate(rows)
        self.assertEqual(len(flags), 1)
        self.assertEqual(
            flags[0]["reason"],
            "offense/defense win-rate asymmetry: defense 0.350000 (n=9) vs offense 0.950000 "
            "(n=9), gap 0.600000 >= absolute cap 0.400000: team's offense-side and defense-side "
            "win rates differ by an unusually large margin; the defense side has the lower win "
            "rate to inspect",
        )
        self.assertEqual(
            flags[0]["recommended_followup"],
            "targeted offense-vs-defense full-output rerun for this team's offense vs defense "
            "battles (defense side)",
        )
        self.assertEqual(
            followups[0]["recommended_scope"],
            "this team's offense vs defense battles (defense is the lower-win-rate side)",
        )

    # -- cross-flag determinism + purity ------------------------------------

    def test_29_cross_flag_severity_ordering_and_determinism(self):
        # One team per flag type, with distinct, hand-computed severities, so the
        # global (-severity, flag_type, slot, team_id) order is unambiguous.
        lw = _winrate_row("LW", "defense", "0.00")                        # LOW_WIN_RATE 1.0
        st = _set_defense(_blank_row("ST"), "0.80")                       # STALL 0.75
        cc = _rate_row("CC", CC_LOCKED_FLAG_TYPE, "defense", "0.65")      # CC_LOCKED 0.5
        asym = _asym_row("AS", "0.35", "0.95")                            # ASYMMETRY 0.333333
        packet = [lw, st, cc, asym]
        flags, followups = flag_team_aggregate(packet)
        ordered = [(f["flag_type"], f["team_id"], f["slot"], str(f["severity"])) for f in flags]
        self.assertEqual(
            ordered,
            [
                (LOW_WIN_RATE_FLAG_TYPE, "LW", "defense", "1.000000"),
                (STALL_FLAG_TYPE, "ST", "defense", "0.750000"),
                (CC_LOCKED_FLAG_TYPE, "CC", "defense", "0.500000"),
                (OFFENSE_DEFENSE_ASYMMETRY_FLAG_TYPE, "AS", "defense", "0.333333"),
            ],
        )
        # Followups carry the same priority order and 1:1 mapping.
        self.assertEqual(
            [(f["flag_type"], f["problem_team_id"], f["slot"]) for f in followups],
            [(ft, t, s) for ft, t, s, _sev in ordered],
        )
        # Deterministic + byte-stable on disk.
        flags2, _ = flag_team_aggregate(packet)
        self.assertEqual(flags, flags2)
        with tempfile.TemporaryDirectory() as tmp:
            p1 = Path(tmp) / "flags1.csv"
            p2 = Path(tmp) / "flags2.csv"
            write_flags_csv(p1, flags)
            write_flags_csv(p2, flag_team_aggregate(packet)[0])
            self.assertEqual(p1.read_bytes(), p2.read_bytes())

    def test_30_new_flags_only_use_aggregate_fields(self):
        lw = _winrate_row("LW", "defense", "0.10")
        asym = _asym_row("AS", "0.35", "0.95")
        clean = [lw, asym]
        polluted = [dict(lw, junk_col="999", hax="x"), dict(asym, junk_col="1", more="y")]
        self.assertEqual(flag_team_aggregate(clean), flag_team_aggregate(polluted))


def run_validation_report(output_dir: str | Path):
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(TeamAggregateFlagsValidationTests)
    started = time.perf_counter()
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    elapsed = time.perf_counter() - started
    total = result.testsRun
    failures = [{"test": str(test), "traceback": tb} for test, tb in result.failures + result.errors]
    flag_types = [
        STALL_FLAG_TYPE,
        CC_LOCKED_FLAG_TYPE,
        FORCED_BASIC_FLAG_TYPE,
        OVERHEAL_WASTE_FLAG_TYPE,
        SHIELD_WASTE_FLAG_TYPE,
        LOW_WIN_RATE_FLAG_TYPE,
        OFFENSE_DEFENSE_ASYMMETRY_FLAG_TYPE,
    ]
    report = {
        "layer": "diagnostic_team_aggregate_flags",
        "slice": "Phase-1 flag set (7 flag types)",
        "source_module": "team_aggregate_flags.py (flag_team_aggregate)",
        "flag_types": flag_types,
        "provisional_thresholds": {
            "STALL_TICK_CAP_CAP": str(STALL_TICK_CAP_CAP),
            "CC_LOCKOUT_CAP": str(CC_LOCKOUT_CAP),
            "FORCED_BASIC_CAP": str(FORCED_BASIC_CAP),
            "OVERHEAL_WASTE_CAP": str(OVERHEAL_WASTE_CAP),
            "SHIELD_WASTE_CAP": str(SHIELD_WASTE_CAP),
            "LOW_WIN_RATE_FLOOR": str(LOW_WIN_RATE_FLOOR),
            "ASYMMETRY_WIN_RATE_GAP_CAP": str(ASYMMETRY_WIN_RATE_GAP_CAP),
        },
        "min_battles_floor": STALL_MIN_BATTLES,
        "min_rows_for_robust": MIN_ROWS_FOR_ROBUST,
        "flag_schema_columns": len(FLAG_FIELDS),
        "followup_schema_columns": len(FOLLOWUP_FIELDS),
        "tests_run": total,
        "passed": total - len(failures),
        "failures": len(failures),
        "success": result.wasSuccessful(),
        "elapsed_seconds": round(elapsed, 6),
        "failure_details": failures,
    }
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "team_aggregate_flags_validation_report.json").write_text(json.dumps(report, indent=2))
    lines = [
        "# Diagnostic Team Aggregate Flags Validation Report",
        "",
        "Slice: Phase-1 flag set (7 flag types)",
        f"Flag types: {', '.join(flag_types)}",
        f"Flag schema columns: {len(FLAG_FIELDS)}",
        f"Followup schema columns: {len(FOLLOWUP_FIELDS)}",
        f"Min battles floor: {STALL_MIN_BATTLES}",
        f"Min rows for robust: {MIN_ROWS_FOR_ROBUST}",
        f"Tests run: {total}",
        f"Passed: {total - len(failures)}",
        f"Failures/errors: {len(failures)}",
        f"Success: {result.wasSuccessful()}",
        f"Elapsed seconds: {elapsed:.6f}",
    ]
    if failures:
        lines.append("")
        lines.append("## Failures")
        for failure in failures:
            lines.append(f"- {failure['test']}")
    else:
        lines.append("")
        lines.append("All diagnostic team aggregate flags tests passed.")
    (output_dir / "team_aggregate_flags_validation_report.md").write_text("\n".join(lines) + "\n")
    return report


if __name__ == "__main__":
    validation = run_validation_report(
        Path(__file__).resolve().parents[1] / "team_aggregate_flags_validation_outputs"
    )
    sys.exit(0 if validation["success"] else 1)
