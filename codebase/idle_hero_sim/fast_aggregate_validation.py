"""Validation suite for the diagnostic team aggregate layer (`team_aggregate.py`).

This proves the streaming `TeamAggregator` / `aggregate_teams` collapse of the
compact 83-column per-battle diagnostic schema into one row per team is correct.

It deliberately validates against an *independent* re-grouping of the same
compact battle rows. The oracle in this file (`independent_aggregate`) uses a
collect-then-reduce structure (gather every appearance of a team into per-slot
lists, then reduce with plain `sum`/`min`/`max`/division). That is a different
code path from the production streaming fold, so agreement between the two is
real evidence, not a tautology.

Scope (approved first task only):
* Validation 1 - aggregate output equals an independent regroup of the compact
  per-battle diagnostic source, on the tiny 1v1 and 2v2 packets.
* Row-order shuffle invariance.
* Schema-key integrity (emitted dict keys are exactly `TEAM_AGGREGATE_FIELDS`).
* A small hand-computed semantic fixture (slot-based win routing + efficiency
  rates) as a ground-truth anchor independent of both code paths.

Out of scope here: runner flag, full-packet streaming integration, diagnostic
flags/severity/followups, targeted drilldown, multiworker determinism test.
"""

from __future__ import annotations

import csv
import json
import random
import sys
import time
import unittest
from decimal import Decimal
from pathlib import Path

from .packet_runner import BATTLE_FIELDS, SIDE_METRIC_FIELDS
from .team_aggregate import (
    TEAM_AGGREGATE_FIELDS,
    TeamAggregator,
    aggregate_teams,
)

# Tolerance for the quantized (rounded-to-6-places) avg / rate fields. The
# production layer quantizes with ROUND_HALF_EVEN to 1e-6, so the absolute gap
# versus an exact independent ratio is at most 0.5e-6; 1e-6 is a safe bound.
TOL = Decimal("0.000001")

_ZERO = Decimal("0")

# Slot -> winner letter that counts as a win / loss for that slot.
_SLOT_LETTER = {"team_a": "A", "team_b": "B"}
_OTHER_LETTER = {"team_a": "B", "team_b": "A"}

# Snapshot (non-additive) metrics that also carry min/max in the output.
_SNAP_MINMAX_FIELDS = ("shield_remaining_end",)
_SNAP_MAX_FIELDS = ("unique_targets",)

# Efficiency / rate field names emitted per slot (used only to classify a column
# as "quantized" for comparison strictness; the oracle recomputes the values).
_EFFICIENCY_NAMES = (
    "basic_rate",
    "forced_basic_rate",
    "cc_lockout_rate",
    "cast_rate",
    "hp_damage_share",
    "shield_damage_share",
    "dot_damage_share",
    "overheal_rate",
    "shield_waste_rate",
)

_OVERALL_RATE_FIELDS = (
    "win_rate",
    "loss_rate",
    "draw_rate",
    "tick_cap_rate",
    "avg_ticks",
    "survival_rate",
    "avg_alive_units",
    "avg_hp_remaining",
)

_IDENTITY_FIELDS = ("packet_name", "team_id", "team_modules", "team_role_shell")


def _dec(value) -> Decimal:
    if value is None or value == "":
        return _ZERO
    return Decimal(str(value))


def _ratio(num: Decimal, den: Decimal) -> Decimal:
    """Exact independent ratio, /0 guarded -> 0. Not quantized on purpose."""
    if den == 0:
        return _ZERO
    return num / den


def quantized_columns() -> set[str]:
    """The output columns the production layer rounds to 6 places."""
    cols: set[str] = set(_OVERALL_RATE_FIELDS)
    for prefix in ("team_a", "team_b"):
        for name in _OVERALL_RATE_FIELDS:
            cols.add(f"{prefix}_{name}")
        for metric in SIDE_METRIC_FIELDS:
            cols.add(f"{prefix}_{metric}_avg")
        for name in _EFFICIENCY_NAMES:
            cols.add(f"{prefix}_{name}")
    return cols


# ---------------------------------------------------------------------------
# Independent oracle (collect-then-reduce; deliberately not the streaming fold)
# ---------------------------------------------------------------------------


class _Bucket:
    """Holds every appearance for one team in one role (slot-A / slot-B / overall)."""

    def __init__(self) -> None:
        self.battles = 0
        self.wins = 0
        self.losses = 0
        self.draws = 0
        self.tcap = 0
        self.survived = 0
        self.ticks: list[int] = []
        self.alive: list[int] = []
        self.hp: list[Decimal] = []
        self.metric_vals: dict[str, list[Decimal]] = {m: [] for m in SIDE_METRIC_FIELDS}


def independent_aggregate(rows) -> dict[str, dict]:
    """Re-group compact battle rows by team via a separate collect-then-reduce
    path and emit one output dict per team, keyed by team_id."""
    teams: dict[str, dict] = {}

    for row in rows:
        winner = row["raw_winner_side"]
        ticks = int(row["tick_count"])
        tcap = int(row["tick_cap_reached"])

        for slot in ("team_a", "team_b"):
            team_id = row[f"{slot}_id"]
            rec = teams.get(team_id)
            if rec is None:
                rec = {
                    "packet_name": row["packet_name"],
                    "team_modules": row[f"{slot}_modules"],
                    "team_role_shell": row[f"{slot}_role_shell"],
                    "team_a": _Bucket(),
                    "team_b": _Bucket(),
                    "overall": _Bucket(),
                }
                teams[team_id] = rec
            else:
                # A team's composition must not change between its slot-A and
                # slot-B appearances; assert so a data surprise is loud.
                assert rec["team_modules"] == row[f"{slot}_modules"], team_id
                assert rec["team_role_shell"] == row[f"{slot}_role_shell"], team_id

            won = winner == _SLOT_LETTER[slot]
            lost = winner == _OTHER_LETTER[slot]
            alive = int(row[f"{slot}_alive"])
            hp = _dec(row[f"{slot}_hp_remaining"])

            for key in (slot, "overall"):
                b = rec[key]
                b.battles += 1
                if won:
                    b.wins += 1
                elif lost:
                    b.losses += 1
                else:
                    b.draws += 1
                b.tcap += tcap
                if alive > 0:
                    b.survived += 1
                b.ticks.append(ticks)
                b.alive.append(alive)
                b.hp.append(hp)

            slot_bucket = rec[slot]
            for metric in SIDE_METRIC_FIELDS:
                slot_bucket.metric_vals[metric].append(_dec(row[f"{slot}_{metric}"]))

    return {team_id: _emit(team_id, rec) for team_id, rec in teams.items()}


def _emit(team_id: str, rec: dict) -> dict:
    row: dict = {
        "packet_name": rec["packet_name"],
        "team_id": team_id,
        "team_modules": rec["team_modules"],
        "team_role_shell": rec["team_role_shell"],
    }
    _emit_overall(row, rec["overall"])
    _emit_slot(row, "team_a", rec["team_a"])
    _emit_slot(row, "team_b", rec["team_b"])
    return row


def _emit_overall(row: dict, b: _Bucket) -> None:
    n = Decimal(b.battles)
    row["battles_total"] = b.battles
    row["wins_total"] = b.wins
    row["losses_total"] = b.losses
    row["draws_total"] = b.draws
    row["win_rate"] = _ratio(Decimal(b.wins), n)
    row["loss_rate"] = _ratio(Decimal(b.losses), n)
    row["draw_rate"] = _ratio(Decimal(b.draws), n)
    row["tick_cap_count"] = b.tcap
    row["tick_cap_rate"] = _ratio(Decimal(b.tcap), n)
    row["avg_ticks"] = _ratio(Decimal(sum(b.ticks)), n)
    row["min_ticks"] = min(b.ticks) if b.ticks else 0
    row["max_ticks"] = max(b.ticks) if b.ticks else 0
    row["survived_count"] = b.survived
    row["survival_rate"] = _ratio(Decimal(b.survived), n)
    row["avg_alive_units"] = _ratio(Decimal(sum(b.alive)), n)
    row["avg_hp_remaining"] = _ratio(sum(b.hp, _ZERO), n)
    row["min_hp_remaining"] = min(b.hp) if b.hp else _ZERO
    row["max_hp_remaining"] = max(b.hp) if b.hp else _ZERO


def _emit_slot(row: dict, prefix: str, b: _Bucket) -> None:
    n = Decimal(b.battles)
    row[f"{prefix}_battles"] = b.battles
    row[f"{prefix}_wins"] = b.wins
    row[f"{prefix}_losses"] = b.losses
    row[f"{prefix}_draws"] = b.draws
    row[f"{prefix}_win_rate"] = _ratio(Decimal(b.wins), n)
    row[f"{prefix}_loss_rate"] = _ratio(Decimal(b.losses), n)
    row[f"{prefix}_draw_rate"] = _ratio(Decimal(b.draws), n)
    row[f"{prefix}_tick_cap_count"] = b.tcap
    row[f"{prefix}_tick_cap_rate"] = _ratio(Decimal(b.tcap), n)
    row[f"{prefix}_avg_ticks"] = _ratio(Decimal(sum(b.ticks)), n)
    row[f"{prefix}_min_ticks"] = min(b.ticks) if b.ticks else 0
    row[f"{prefix}_max_ticks"] = max(b.ticks) if b.ticks else 0
    row[f"{prefix}_survived_count"] = b.survived
    row[f"{prefix}_survival_rate"] = _ratio(Decimal(b.survived), n)
    row[f"{prefix}_avg_alive_units"] = _ratio(Decimal(sum(b.alive)), n)
    row[f"{prefix}_avg_hp_remaining"] = _ratio(sum(b.hp, _ZERO), n)
    row[f"{prefix}_min_hp_remaining"] = min(b.hp) if b.hp else _ZERO
    row[f"{prefix}_max_hp_remaining"] = max(b.hp) if b.hp else _ZERO

    totals: dict[str, Decimal] = {}
    for metric in SIDE_METRIC_FIELDS:
        vals = b.metric_vals[metric]
        total = sum(vals, _ZERO)
        totals[metric] = total
        row[f"{prefix}_{metric}_sum"] = total
        row[f"{prefix}_{metric}_avg"] = _ratio(total, n)
    for metric in _SNAP_MINMAX_FIELDS:
        vals = b.metric_vals[metric]
        row[f"{prefix}_{metric}_min"] = min(vals) if vals else _ZERO
        row[f"{prefix}_{metric}_max"] = max(vals) if vals else _ZERO
    for metric in _SNAP_MAX_FIELDS:
        vals = b.metric_vals[metric]
        row[f"{prefix}_{metric}_max"] = max(vals) if vals else _ZERO

    actions = totals["actions"]
    damage = totals["damage_dealt"]
    casts = totals["skill_casts_s1"] + totals["skill_casts_s2"] + totals["skill_casts_ult"]
    row[f"{prefix}_basic_rate"] = _ratio(totals["basics"], actions)
    row[f"{prefix}_forced_basic_rate"] = _ratio(totals["forced_basics"], actions)
    row[f"{prefix}_cc_lockout_rate"] = _ratio(totals["lost_actions_cc"], actions)
    row[f"{prefix}_cast_rate"] = _ratio(casts, actions)
    row[f"{prefix}_hp_damage_share"] = _ratio(totals["hp_damage_dealt"], damage)
    row[f"{prefix}_shield_damage_share"] = _ratio(totals["shield_damage_dealt"], damage)
    row[f"{prefix}_dot_damage_share"] = _ratio(totals["dot_damage"], damage)
    row[f"{prefix}_overheal_rate"] = _ratio(totals["overhealing"], totals["healing_done"])
    row[f"{prefix}_shield_waste_rate"] = _ratio(
        totals["shield_expired"] + totals["shield_overwritten"], totals["shield_created"]
    )


# ---------------------------------------------------------------------------
# Helpers shared by the tests
# ---------------------------------------------------------------------------


def repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def baseline_path(packet: str) -> Path:
    """Current, retained public regression fixture."""
    return Path(__file__).resolve().parents[2] / "tests" / "fixtures" / f"packet_{packet}_ticks500.csv"


def load_compact_rows(packet: str) -> list[dict[str, str]]:
    path = baseline_path(packet)
    if not path.exists():
        raise FileNotFoundError(f"Missing compact baseline CSV: {path}")
    with path.open(newline="") as handle:
        rows = list(csv.DictReader(handle))
    # TRANSITION SHIM (D6 schema v2, 2026-07-16; removed at the item-13
    # re-anchoring): committed fixture CSVs keep pre-D6 columns. Side-level
    # shield absorption maps 1:1 onto damage_absorbed_by_shield; the retired
    # duplicate is dropped; columns new in schema v2 are zero-filled (the
    # oracle and the aggregator read the same input, so equality is intact).
    translated = []
    for row in rows:
        out = {}
        for key, value in row.items():
            if key.endswith("_shield_consumed"):
                out[key.replace("_shield_consumed", "_damage_absorbed_by_shield")] = value
            elif key.endswith("_damage_prevented"):
                continue
            else:
                out[key] = value
        for prefix in ("team_a", "team_b"):
            for metric in SIDE_METRIC_FIELDS:
                out.setdefault(f"{prefix}_{metric}", "0")
        # Schema v2 base columns (F7d): winner id derives exactly from stored
        # outcome + ids; HP percentages are not derivable from stored rows and
        # zero-fill (the aggregator does not consume them).
        winner_side = out.get("raw_winner_side", "")
        out.setdefault("winner_team_id", out.get("team_a_id", "") if winner_side == "A" else out.get("team_b_id", "") if winner_side == "B" else "")
        out.setdefault("team_a_hp_remaining_pct", "0")
        out.setdefault("team_b_hp_remaining_pct", "0")
        translated.append(out)
    return translated


def zero_battle_row(**overrides) -> dict:
    """Build a full compact battle row (all BATTLE_FIELDS present) for fixtures.

    Numeric fields default to "0"; string identity/outcome fields default to "".
    """
    string_fields = {
        "packet_name",
        "team_a_id",
        "team_b_id",
        "defender_side",
        "attacker_side",
        "team_a_modules",
        "team_b_modules",
        "team_a_role_shell",
        "team_b_role_shell",
        "raw_outcome",
        "raw_winner_side",
        "winner_team_id",
        "config_hash",
    }
    row = {field: ("" if field in string_fields else "0") for field in BATTLE_FIELDS}
    for key, value in overrides.items():
        if key not in row:
            raise KeyError(f"unknown battle field: {key}")
        row[key] = str(value)
    return row


def render_rows_csv(rows) -> str:
    """Serialize finalized aggregate rows exactly as `write_team_aggregate_csv`.

    Uses the same `csv.DictWriter` + `TEAM_AGGREGATE_FIELDS` the production writer
    uses, so the returned text is byte-for-byte what lands on disk. Decimal cells
    are written via `str(Decimal)`, which preserves representation (trailing
    zeros / exponent) -- so comparing two renders catches a divergence that a
    value-only `Decimal ==` comparison would silently pass."""
    import io

    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=TEAM_AGGREGATE_FIELDS)
    writer.writeheader()
    for row in rows:
        writer.writerow(row)
    return buf.getvalue()


class AggregateValidationTests(unittest.TestCase):
    # -- comparison helpers -------------------------------------------------

    def assert_rows_match(self, produced: list[dict], oracle: dict[str, dict], label: str):
        quantized = quantized_columns()
        produced_by_id = {row["team_id"]: row for row in produced}
        self.assertEqual(
            set(produced_by_id), set(oracle), f"{label}: team_id set mismatch"
        )
        # finalize() must return teams sorted by team_id.
        self.assertEqual(
            [row["team_id"] for row in produced],
            sorted(oracle),
            f"{label}: output not sorted by team_id",
        )
        for team_id, expected in oracle.items():
            got = produced_by_id[team_id]
            self.assertEqual(
                set(got), set(TEAM_AGGREGATE_FIELDS), f"{label}/{team_id}: key set"
            )
            for field in TEAM_AGGREGATE_FIELDS:
                where = f"{label}/{team_id}/{field}"
                if field in _IDENTITY_FIELDS:
                    self.assertEqual(got[field], expected[field], where)
                elif field in quantized:
                    diff = abs(Decimal(str(got[field])) - Decimal(str(expected[field])))
                    self.assertLessEqual(diff, TOL, f"{where}: {got[field]} vs {expected[field]}")
                else:
                    self.assertEqual(
                        Decimal(str(got[field])),
                        Decimal(str(expected[field])),
                        f"{where}: {got[field]} vs {expected[field]}",
                    )

    # -- schema integrity ---------------------------------------------------

    def test_01_schema_shape_and_no_duplicates(self):
        self.assertEqual(
            len(TEAM_AGGREGATE_FIELDS),
            len(set(TEAM_AGGREGATE_FIELDS)),
            "duplicate column in TEAM_AGGREGATE_FIELDS",
        )
        self.assertEqual(TEAM_AGGREGATE_FIELDS[:4], list(_IDENTITY_FIELDS))
        # 4 identity + 18 overall + 2*18 slot outcomes + 2*(39*2 + 1*2 + 1) metric
        #   + 2*9 efficiency = 238 (schema v2, D6 ruling 2026-07-16: +6 side
        #   metrics = +24 columns over the historical 210; then TGT-017
        #   forced_target_uses, Cody ruling 2026-07-18, +1 side metric = +4
        #   columns because _slot_metric_fields emits _sum and _avg per metric
        #   for each of team_a and team_b).
        self.assertEqual(len(TEAM_AGGREGATE_FIELDS), 238)

    def test_02_emitted_keys_exactly_match_schema(self):
        produced = aggregate_teams(load_compact_rows("1v1"))
        self.assertTrue(produced)
        for row in produced:
            self.assertEqual(set(row), set(TEAM_AGGREGATE_FIELDS))

    # -- aggregate equals independent regroup -------------------------------

    def test_03_aggregate_equals_independent_regroup_1v1(self):
        rows = load_compact_rows("1v1")
        produced = aggregate_teams(rows)
        oracle = independent_aggregate(rows)
        # 1v1 all-vs-all over the 9 active modules => 9 distinct teams.
        self.assertEqual(len(produced), 11)
        self.assert_rows_match(produced, oracle, "1v1")

    def test_04_aggregate_equals_independent_regroup_2v2(self):
        rows = load_compact_rows("2v2")
        produced = aggregate_teams(rows)
        oracle = independent_aggregate(rows)
        # 2v2 legal teams => 36 distinct teams.
        self.assertEqual(len(produced), 55)
        self.assert_rows_match(produced, oracle, "2v2")

    # -- order independence -------------------------------------------------

    def test_05_row_order_shuffle_invariance(self):
        for packet in ("1v1", "2v2"):
            rows = load_compact_rows(packet)
            base = aggregate_teams(rows)
            shuffled = list(rows)
            random.Random(20260622).shuffle(shuffled)
            other = aggregate_teams(shuffled)
            self.assertEqual(
                [r["team_id"] for r in base],
                [r["team_id"] for r in other],
                f"{packet}: order changed team ordering",
            )
            for a, b in zip(base, other):
                self.assertEqual(a, b, f"{packet}: shuffle changed aggregate for {a['team_id']}")

    def test_06_streaming_update_matches_batch_helper(self):
        rows = load_compact_rows("1v1")
        batch = aggregate_teams(rows)
        agg = TeamAggregator()
        # Feed in reverse order to exercise the streaming path independently.
        for row in reversed(rows):
            agg.update(row)
        streamed = agg.finalize()
        self.assertEqual(batch, streamed)

    # -- hand-computed semantic anchor --------------------------------------

    def test_07_hand_computed_slot_routing_and_rates(self):
        # T1 defends (slot A) and wins; then T1 attacks (slot B) and loses.
        row1 = zero_battle_row(
            packet_name="fix",
            team_a_id="T1",
            team_b_id="T2",
            team_a_modules="MA",
            team_b_modules="MB",
            team_a_role_shell="RA",
            team_b_role_shell="RB",
            raw_winner_side="A",
            tick_count=10,
            tick_cap_reached=0,
            team_a_alive=2,
            team_b_alive=0,
            team_a_hp_remaining=100,
            team_b_hp_remaining=0,
            team_a_actions=10,
            team_a_basics=4,
            team_a_forced_basics=1,
            team_a_lost_actions_cc=2,
            team_a_skill_casts_s1=3,
            team_a_skill_casts_s2=2,
            team_a_skill_casts_ult=1,
            team_a_damage_dealt=200,
            team_a_hp_damage_dealt=150,
            team_a_shield_damage_dealt=50,
            team_a_healing_done=100,
            team_a_overhealing=30,
            team_a_dot_damage=20,
            team_a_shield_created=40,
            team_a_shield_expired=10,
            team_a_shield_overwritten=5,
            team_a_shield_remaining_end=15,
            team_a_unique_targets=2,
        )
        row2 = zero_battle_row(
            packet_name="fix",
            team_a_id="T2",
            team_b_id="T1",
            team_a_modules="MB",
            team_b_modules="MA",
            team_a_role_shell="RB",
            team_b_role_shell="RA",
            raw_winner_side="A",  # T2 (slot A) wins => T1 (slot B) loses
            tick_count=20,
            tick_cap_reached=1,
            team_a_alive=3,
            team_b_alive=0,
            team_a_hp_remaining=300,
            team_b_hp_remaining=0,
        )
        produced = {row["team_id"]: row for row in aggregate_teams([row1, row2])}
        self.assertEqual(sorted(produced), ["T1", "T2"])
        t1 = produced["T1"]

        # Identity carried from first appearance.
        self.assertEqual(t1["team_modules"], "MA")
        self.assertEqual(t1["team_role_shell"], "RA")

        # Overall: 2 battles, 1 win (slot-A), 1 loss (slot-B), no draws.
        self.assertEqual(t1["battles_total"], 2)
        self.assertEqual(t1["wins_total"], 1)
        self.assertEqual(t1["losses_total"], 1)
        self.assertEqual(t1["draws_total"], 0)
        self._close(t1["win_rate"], "0.5")
        self._close(t1["loss_rate"], "0.5")
        self.assertEqual(t1["tick_cap_count"], 1)
        self._close(t1["tick_cap_rate"], "0.5")
        self._close(t1["avg_ticks"], "15")
        self.assertEqual(t1["min_ticks"], 10)
        self.assertEqual(t1["max_ticks"], 20)
        self.assertEqual(t1["survived_count"], 1)
        self._close(t1["survival_rate"], "0.5")
        self._close(t1["avg_alive_units"], "1")
        self._close(t1["avg_hp_remaining"], "50")
        self._exact(t1["min_hp_remaining"], "0")
        self._exact(t1["max_hp_remaining"], "100")

        # Slot A bucket = only the defended (won) battle.
        self.assertEqual(t1["team_a_battles"], 1)
        self.assertEqual(t1["team_a_wins"], 1)
        self.assertEqual(t1["team_a_losses"], 0)
        self._close(t1["team_a_win_rate"], "1")
        self._exact(t1["team_a_actions_sum"], "10")
        self._exact(t1["team_a_damage_dealt_sum"], "200")
        self._close(t1["team_a_actions_avg"], "10")
        self._close(t1["team_a_basic_rate"], "0.4")
        self._close(t1["team_a_forced_basic_rate"], "0.1")
        self._close(t1["team_a_cc_lockout_rate"], "0.2")
        self._close(t1["team_a_cast_rate"], "0.6")
        self._close(t1["team_a_hp_damage_share"], "0.75")
        self._close(t1["team_a_shield_damage_share"], "0.25")
        self._close(t1["team_a_dot_damage_share"], "0.1")
        self._close(t1["team_a_overheal_rate"], "0.3")
        self._close(t1["team_a_shield_waste_rate"], "0.375")
        self._exact(t1["team_a_shield_remaining_end_min"], "15")
        self._exact(t1["team_a_shield_remaining_end_max"], "15")
        self._exact(t1["team_a_unique_targets_max"], "2")

        # Slot B bucket = only the attacked (lost) battle, all metrics zero.
        self.assertEqual(t1["team_b_battles"], 1)
        self.assertEqual(t1["team_b_wins"], 0)
        self.assertEqual(t1["team_b_losses"], 1)
        self._exact(t1["team_b_actions_sum"], "0")
        self._close(t1["team_b_basic_rate"], "0")  # 0/0 guarded
        self._close(t1["team_b_overheal_rate"], "0")

    # -- positional fast path equals dict path ------------------------------

    def test_09_positional_update_values_matches_dict_update(self):
        """The production runner folds via `TeamAggregator.update_values(values)`
        (positional) instead of `update(dict(zip(BATTLE_FIELDS, values)))`. Prove
        the two paths are byte-identical: feed the SAME rows, one path as dicts
        and the other as BATTLE_FIELDS-ordered tuples, and require identical
        finalized output (values[i] is exactly dict[BATTLE_FIELDS[i]])."""
        for packet in ("1v1", "2v2"):
            rows = load_compact_rows(packet)
            dict_agg = TeamAggregator()
            pos_agg = TeamAggregator()
            for row in rows:
                values = tuple(row[name] for name in BATTLE_FIELDS)
                dict_agg.update(row)
                pos_agg.update_values(values)
            self.assertEqual(
                dict_agg.finalize(),
                pos_agg.finalize(),
                f"{packet}: update_values diverged from dict update",
            )

        # Edge fixture: zero metrics + empty-string identity/outcome fields,
        # both slots, tick-cap set; exercises the "" -> 0 path in _dec on the
        # positional tuple and both winner letters.
        fixture = [
            zero_battle_row(
                packet_name="fix", team_a_id="T1", team_b_id="T2",
                team_a_modules="MA", team_b_modules="MB",
                team_a_role_shell="RA", team_b_role_shell="RB",
                raw_winner_side="A", tick_count=10, tick_cap_reached=0,
                team_a_alive=2, team_b_alive=0,
                team_a_hp_remaining=100, team_b_hp_remaining=0,
                team_a_actions=10, team_a_damage_dealt=200,
                team_a_shield_remaining_end=15, team_a_unique_targets=2,
            ),
            zero_battle_row(
                packet_name="fix", team_a_id="T2", team_b_id="T1",
                team_a_modules="MB", team_b_modules="MA",
                team_a_role_shell="RB", team_b_role_shell="RA",
                raw_winner_side="B", tick_count=20, tick_cap_reached=1,
                team_a_alive=0, team_b_alive=3,
                team_a_hp_remaining=0, team_b_hp_remaining=300,
            ),
        ]
        dict_agg = TeamAggregator()
        pos_agg = TeamAggregator()
        for row in fixture:
            values = tuple(row[name] for name in BATTLE_FIELDS)
            dict_agg.update(row)
            pos_agg.update_values(values)
        self.assertEqual(
            dict_agg.finalize(), pos_agg.finalize(), "fixture: update_values diverged"
        )

    # -- sharded fold + parent merge equals serial fold ---------------------

    def _fold_sharded(self, rows, k, assign):
        """Fold `rows` into `k` private aggregators (`assign(i,row)->shard idx`),
        then merge the partials in the parent. Also fold a second, independent
        copy and merge it in REVERSE shard order; require both to agree, proving
        the merge is order-independent (workers finish in arbitrary order)."""
        shards = [TeamAggregator() for _ in range(k)]
        for i, row in enumerate(rows):
            shards[assign(i, row)].update(row)
        forward = TeamAggregator()
        for shard in shards:
            forward.merge(shard)
        out = forward.finalize()

        shards_r = [TeamAggregator() for _ in range(k)]
        for i, row in enumerate(rows):
            shards_r[assign(i, row)].update(row)
        reverse = TeamAggregator()
        for shard in reversed(shards_r):
            reverse.merge(shard)
        self.assertEqual(out, reverse.finalize(), f"merge order changed result (k={k})")
        return out

    def test_10_sharded_fold_then_merge_matches_serial(self):
        """The sharded runner folds disjoint battle slices into private
        aggregators and merges the partials in the parent. Prove that is
        byte-identical to a single serial fold of every battle -- for any
        partition into k shards, both interleaved (round-robin, like task
        striping) and contiguous (block, like chunked task batches), and
        regardless of merge order. This is the correctness guarantee that lets
        the mode parallelize across workers without changing one output byte."""
        for packet in ("1v1", "2v2"):
            rows = load_compact_rows(packet)
            serial = TeamAggregator()
            for row in rows:
                serial.update(row)
            serial_rows = serial.finalize()
            serial_csv = render_rows_csv(serial_rows)

            n = len(rows)
            for k in (1, 2, 3, 7, 24):
                block = (n + k - 1) // k  # ceil; max index = (n-1)//block <= k-1
                partitions = {
                    "round-robin": (lambda i, r, k=k: i % k),
                    "contiguous": (lambda i, r, block=block: i // block),
                }
                for label, assign in partitions.items():
                    sharded_rows = self._fold_sharded(rows, k, assign)
                    where = f"{packet}/k={k}/{label}"
                    # Value identity (per-field Decimal ==).
                    self.assertEqual(serial_rows, sharded_rows, f"{where}: values")
                    # Byte identity (exact CSV representation, catches trailing
                    # zeros / exponent drift that Decimal == would mask).
                    self.assertEqual(
                        serial_csv, render_rows_csv(sharded_rows), f"{where}: CSV bytes"
                    )

    def test_11_merge_hand_fixture_disjoint_overlap_and_empty(self):
        """Hermetic merge proof on a hand-built packet. Covers the branches the
        real-packet test exercises only incidentally: a team seen in exactly one
        shard (the `rec is None` adoption path), snapshot min/max ties combined
        across shards, k > battle count (empty shards as monoid identity), and
        overlapping teams folded in different shards. Every k must reproduce the
        serial fold byte-for-byte."""
        def battle(pkt, a_id, b_id, winner, ticks, hp_a, hp_b, dmg_a, shield_a, ut_a):
            return zero_battle_row(
                packet_name=pkt, team_a_id=a_id, team_b_id=b_id,
                team_a_modules=a_id, team_b_modules=b_id,
                team_a_role_shell="r", team_b_role_shell="r",
                raw_winner_side=winner, tick_count=ticks, tick_cap_reached=0,
                team_a_alive=(1 if hp_a else 0), team_b_alive=(1 if hp_b else 0),
                team_a_hp_remaining=hp_a, team_b_hp_remaining=hp_b,
                team_a_actions=10, team_a_basics=4, team_a_damage_dealt=dmg_a,
                team_a_hp_damage_dealt=dmg_a, team_a_healing_done=10,
                team_a_shield_remaining_end=shield_a, team_a_unique_targets=ut_a,
            )

        rows = [
            battle("m", "T1", "T2", "A", 5, 10, 0, 100, 3, 2),
            battle("m", "T2", "T1", "B", 8, 0, 20, 40, 3, 1),   # tie at shield=3
            battle("m", "T1", "T3", "A", 5, 30, 0, 70, 7, 3),
            battle("m", "T3", "T1", "A", 12, 5, 0, 55, 1, 2),
            battle("m", "T4", "T2", "B", 9, 0, 15, 25, 9, 4),   # T4 may land alone
            battle("m", "T2", "T4", "A", 6, 22, 0, 33, 3, 1),   # tie at shield=3
        ]
        serial = TeamAggregator()
        for row in rows:
            serial.update(row)
        serial_rows = serial.finalize()
        serial_csv = render_rows_csv(serial_rows)

        n = len(rows)
        for k in (1, 2, 3, n, n + 2):  # n+2 => two always-empty shards
            shards = [TeamAggregator() for _ in range(k)]
            for i, row in enumerate(rows):
                shards[i % k].update(row)
            parent = TeamAggregator()
            for shard in shards:
                parent.merge(shard)
            merged_rows = parent.finalize()
            self.assertEqual(serial_rows, merged_rows, f"k={k}: values")
            self.assertEqual(serial_csv, render_rows_csv(merged_rows), f"k={k}: CSV bytes")

    def _close(self, got, expected):
        self.assertLessEqual(abs(Decimal(str(got)) - Decimal(expected)), TOL, f"{got} vs {expected}")

    def _exact(self, got, expected):
        self.assertEqual(Decimal(str(got)), Decimal(expected), f"{got} vs {expected}")

    # -- CSV writer round-trip ----------------------------------------------

    def test_12_precision_guard_exact_beyond_default_context_and_inexact_trap(self):
        """The fold must stay EXACT past the default 28-digit Decimal context.

        Measured 2026-07-03: real 9-module packet sums reach exactly 28/28
        significant digits under the default context - zero headroom. The
        guarded fold context (`_FOLD_CTX`, prec=50, Inexact trapped) must:
        (a) keep sums exact where the default context would silently round,
        (b) raise Inexact rather than round if a sum ever exceeds prec=50, and
        (c) carry that exactness end-to-end through update -> finalize.
        """
        from decimal import Decimal as D, Inexact

        from .team_aggregate import _FOLD_CTX, _add

        # (a) 31-significant-digit exact sum built the way REAL packets build
        # them (tiny scientific-notation float values folded into large totals):
        # the default 28-digit context rounds this (losing the trailing 1); the
        # guarded context keeps it exact.
        exact = _add(D("1E+5"), D("1E-25"))
        self.assertEqual(exact, D("100000.0000000000000000000000001"))
        self.assertNotEqual(D("1E+5") + D("1E-25"), exact,
                            "default context should have rounded (guard is pointless if not)")

        # (b) beyond prec=50 the guard must raise, never silently round.
        self.assertTrue(_FOLD_CTX.traps[Inexact])
        with self.assertRaises(Inexact):
            _add(D("1E+50"), D("1"))

        # (c) end-to-end: a >28-digit exact metric sum survives
        # update -> finalize unrounded (values sized so the emit-path 6dp
        # quantize of the avg stays within its own default-context bounds,
        # as real packet values always are).
        aggregator = TeamAggregator()
        aggregator.update(zero_battle_row(
            packet_name="precision_guard", team_a_id="T_GUARD", team_b_id="OPP1",
            raw_winner_side="A", tick_count="1", team_a_damage_dealt="1E+5",
        ))
        aggregator.update(zero_battle_row(
            packet_name="precision_guard", team_a_id="T_GUARD", team_b_id="OPP2",
            raw_winner_side="A", tick_count="1", team_a_damage_dealt="1E-25",
        ))
        rows = {row["team_id"]: row for row in aggregator.finalize()}
        self.assertEqual(
            rows["T_GUARD"]["team_a_damage_dealt_sum"],
            D("100000.0000000000000000000000001"),
            "fold lost precision on a >28-digit exact sum",
        )

    def test_08_csv_writer_round_trip(self):
        import tempfile

        from .team_aggregate import write_team_aggregate_csv

        produced = aggregate_teams(load_compact_rows("1v1"))
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "packet_1v1_team_aggregate.csv"
            write_team_aggregate_csv(path, produced)
            with path.open(newline="") as handle:
                reader = csv.DictReader(handle)
                self.assertEqual(reader.fieldnames, TEAM_AGGREGATE_FIELDS)
                written = list(reader)
        self.assertEqual(len(written), len(produced))
        # Values survive the round-trip (compare as Decimals; identity as str).
        produced_by_id = {row["team_id"]: row for row in produced}
        for csv_row in written:
            original = produced_by_id[csv_row["team_id"]]
            for field in TEAM_AGGREGATE_FIELDS:
                if field in _IDENTITY_FIELDS:
                    self.assertEqual(csv_row[field], str(original[field]), field)
                else:
                    self.assertEqual(
                        Decimal(csv_row[field]), Decimal(str(original[field])), field
                    )


def run_validation_report(output_dir: str | Path):
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(AggregateValidationTests)
    started = time.perf_counter()
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    elapsed = time.perf_counter() - started
    total = result.testsRun
    failures = [{"test": str(test), "traceback": tb} for test, tb in result.failures + result.errors]
    report = {
        "layer": "diagnostic_team_aggregate",
        "source_module": "team_aggregate.py",
        "output_schema_columns": len(TEAM_AGGREGATE_FIELDS),
        "tests_run": total,
        "passed": total - len(failures),
        "failures": len(failures),
        "success": result.wasSuccessful(),
        "elapsed_seconds": round(elapsed, 6),
        "failure_details": failures,
    }
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "fast_aggregate_validation_report.json").write_text(json.dumps(report, indent=2))
    lines = [
        "# Diagnostic Team Aggregate Validation Report",
        "",
        f"Output schema columns: {len(TEAM_AGGREGATE_FIELDS)}",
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
        lines.append("All team aggregate validation tests passed.")
    (output_dir / "fast_aggregate_validation_report.md").write_text("\n".join(lines) + "\n")
    return report


if __name__ == "__main__":
    validation = run_validation_report(
        Path(__file__).resolve().parents[1] / "fast_aggregate_validation_outputs"
    )
    sys.exit(0 if validation["success"] else 1)
