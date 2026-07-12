"""Diagnostic team aggregate layer.

This module collapses the compact per-battle diagnostic schema
(`BATTLE_FIELDS`, 83 columns) into one row per team. It is layer 2 of the
approved diagnostic pipeline: it does NOT write per-battle rows and does NOT
touch unit metrics or combat.

Design notes (streaming / memory bounded):

* The real production runner must feed battles one at a time into
  `TeamAggregator.update(row)` and then discard the per-battle row. Memory is
  bounded by the number of distinct teams, never by the number of battles.
* `aggregate_teams(rows)` is a thin convenience wrapper over `TeamAggregator`
  intended for tiny packets / validation only. It shares the exact same folding
  math as `update`, so the streaming path and the batch helper are equivalent by
  construction.

Naming: the existing `team_a` / `team_b` slot naming is preserved. `team_a` is
always the defender slot ("A"); `team_b` is always the attacker slot ("B"). Each
team is aggregated by identity (`team_id`); its defender-slot appearances feed
the `team_a_*` aggregates and its attacker-slot appearances feed the `team_b_*`
aggregates, so offense-vs-defense asymmetry stays visible. Numeric sums are
accumulated as `Decimal` so the result is exactly independent of battle order
(shuffle and serial/multiworker determinism).
"""

from __future__ import annotations

import csv
from decimal import Context, Decimal, Inexact, ROUND_HALF_EVEN
from pathlib import Path
from typing import Iterable

from .packet_runner import BATTLE_FIELDS, SIDE_METRIC_FIELDS

# team_a is always defender side "A"; team_b is always attacker side "B".
_SLOT_LETTER = {"team_a": "A", "team_b": "B"}
_OTHER_LETTER = {"team_a": "B", "team_b": "A"}

# Snapshot (non-additive) metrics get extra min/max beyond sum/avg.
_SNAP_MINMAX_FIELDS = ("shield_remaining_end",)
_SNAP_MAX_FIELDS = ("unique_targets",)

# Efficiency / rate fields derived per slot from that slot's metric sums.
_EFFICIENCY_FIELDS = (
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

_QUANT = Decimal("0.000001")
_ZERO = Decimal("0")

# Accumulation guard context. Exact Decimal addition grows digits with packet
# scale, and the default 28-digit context was MEASURED at exactly 28/28
# significant digits on the real 9-module all-size packet (2026-07-03; see the
# AGENT_LOG entry for that date) - zero headroom. All fold/merge accumulations
# therefore run in this dedicated context: prec=50 keeps every realistic sum
# exact (results are identical to the default context whenever the exact sum
# fits in 28 digits, which is why current output bytes are unchanged), and the
# Inexact trap turns any future precision overflow into a LOUD error instead of
# a silent ROUND_HALF_EVEN that would break sharded-vs-serial byte identity.
# Emission-path arithmetic (_rate division, _q quantize, and the derived-rate
# operand additions inside _emit_slot) intentionally stays on the default
# context: finalize() runs ONCE on merged totals identically regardless of
# partitioning, and rounding there is by design.
_FOLD_CTX = Context(prec=50)
_FOLD_CTX.traps[Inexact] = True


def _add(a: Decimal, b: Decimal) -> Decimal:
    """Guarded exact accumulation add (see the `_FOLD_CTX` note above)."""
    return _FOLD_CTX.add(a, b)


# ---------------------------------------------------------------------------
# Positional fast-path indices (production runner hot path)
# ---------------------------------------------------------------------------
# The production runner yields each battle as a BATTLE_FIELDS-ordered *values*
# tuple. `update_values` folds that tuple directly, avoiding a per-battle dict
# and avoiding rebuilding the f-string column keys every battle. These indices
# are computed once from BATTLE_FIELDS; values[i] is exactly
# dict(zip(BATTLE_FIELDS, values))[BATTLE_FIELDS[i]], so the positional fold
# reads the identical objects the dict path reads -> byte-identical output by
# construction. The dict-based `update` is retained UNCHANGED for the CSV /
# validation / batch-helper path.
_FIELD_INDEX = {name: i for i, name in enumerate(BATTLE_FIELDS)}

_A_LETTER = _SLOT_LETTER["team_a"]  # "A"
_B_LETTER = _SLOT_LETTER["team_b"]  # "B"

_I_PACKET_NAME = _FIELD_INDEX["packet_name"]
_I_WINNER = _FIELD_INDEX["raw_winner_side"]
_I_TICK_CAP = _FIELD_INDEX["tick_cap_reached"]
_I_TICK_COUNT = _FIELD_INDEX["tick_count"]
_I_A_ID = _FIELD_INDEX["team_a_id"]
_I_A_MODULES = _FIELD_INDEX["team_a_modules"]
_I_A_ROLE = _FIELD_INDEX["team_a_role_shell"]
_I_A_ALIVE = _FIELD_INDEX["team_a_alive"]
_I_A_HP = _FIELD_INDEX["team_a_hp_remaining"]
_I_B_ID = _FIELD_INDEX["team_b_id"]
_I_B_MODULES = _FIELD_INDEX["team_b_modules"]
_I_B_ROLE = _FIELD_INDEX["team_b_role_shell"]
_I_B_ALIVE = _FIELD_INDEX["team_b_alive"]
_I_B_HP = _FIELD_INDEX["team_b_hp_remaining"]

# (metric, value-index) pairs, precomputed once per slot so the f-string column
# key is built at import time instead of once per battle.
_METRIC_IDX_A = tuple((m, _FIELD_INDEX[f"team_a_{m}"]) for m in SIDE_METRIC_FIELDS)
_METRIC_IDX_B = tuple((m, _FIELD_INDEX[f"team_b_{m}"]) for m in SIDE_METRIC_FIELDS)
_SNAP_MINMAX_IDX_A = tuple((m, _FIELD_INDEX[f"team_a_{m}"]) for m in _SNAP_MINMAX_FIELDS)
_SNAP_MINMAX_IDX_B = tuple((m, _FIELD_INDEX[f"team_b_{m}"]) for m in _SNAP_MINMAX_FIELDS)
_SNAP_MAX_IDX_A = tuple((m, _FIELD_INDEX[f"team_a_{m}"]) for m in _SNAP_MAX_FIELDS)
_SNAP_MAX_IDX_B = tuple((m, _FIELD_INDEX[f"team_b_{m}"]) for m in _SNAP_MAX_FIELDS)


def _dec(value) -> Decimal:
    """Parse a CSV string or numeric value into an exact Decimal."""
    if value is None or value == "":
        return _ZERO
    return Decimal(str(value))


def _q(value: Decimal) -> Decimal:
    return value.quantize(_QUANT, rounding=ROUND_HALF_EVEN)


def _rate(num, den) -> Decimal:
    """Aggregate rate = summed numerator / summed denominator, /0 guarded -> 0."""
    num = Decimal(num)
    den = Decimal(den)
    if den == 0:
        return _q(_ZERO)
    return _q(num / den)


def _or_zero(value):
    return _ZERO if value is None else value


def _min(cur, val):
    return val if cur is None or val < cur else cur


def _max(cur, val):
    return val if cur is None or val > cur else cur


def _min_opt(a, b):
    """Combine two optional minimums (None = absent slot).

    Twin of `_min` for the merge path, where *both* operands may be None. On a
    tie it keeps `a` (the merge target), mirroring `_min` keeping `cur`. Because
    the extremum is an actual battle value and equal values share one Decimal
    representation, the tie-break choice never changes the emitted bytes."""
    if a is None:
        return b
    if b is None:
        return a
    return b if b < a else a


def _max_opt(a, b):
    """Combine two optional maximums (None = absent slot). See `_min_opt`."""
    if a is None:
        return b
    if b is None:
        return a
    return b if b > a else a


# ---------------------------------------------------------------------------
# Output schema
# ---------------------------------------------------------------------------

_IDENTITY_FIELDS = ["packet_name", "team_id", "team_modules", "team_role_shell"]

_OVERALL_FIELDS = [
    "battles_total",
    "wins_total",
    "losses_total",
    "draws_total",
    "win_rate",
    "loss_rate",
    "draw_rate",
    "tick_cap_count",
    "tick_cap_rate",
    "avg_ticks",
    "min_ticks",
    "max_ticks",
    "survived_count",
    "survival_rate",
    "avg_alive_units",
    "avg_hp_remaining",
    "min_hp_remaining",
    "max_hp_remaining",
]


def _slot_outcome_fields(prefix: str) -> list[str]:
    return [
        f"{prefix}_battles",
        f"{prefix}_wins",
        f"{prefix}_losses",
        f"{prefix}_draws",
        f"{prefix}_win_rate",
        f"{prefix}_loss_rate",
        f"{prefix}_draw_rate",
        f"{prefix}_tick_cap_count",
        f"{prefix}_tick_cap_rate",
        f"{prefix}_avg_ticks",
        f"{prefix}_min_ticks",
        f"{prefix}_max_ticks",
        f"{prefix}_survived_count",
        f"{prefix}_survival_rate",
        f"{prefix}_avg_alive_units",
        f"{prefix}_avg_hp_remaining",
        f"{prefix}_min_hp_remaining",
        f"{prefix}_max_hp_remaining",
    ]


def _slot_metric_fields(prefix: str) -> list[str]:
    cols: list[str] = []
    for metric in SIDE_METRIC_FIELDS:
        cols.append(f"{prefix}_{metric}_sum")
        cols.append(f"{prefix}_{metric}_avg")
    for metric in _SNAP_MINMAX_FIELDS:
        cols.append(f"{prefix}_{metric}_min")
        cols.append(f"{prefix}_{metric}_max")
    for metric in _SNAP_MAX_FIELDS:
        cols.append(f"{prefix}_{metric}_max")
    return cols


def _slot_efficiency_fields(prefix: str) -> list[str]:
    return [f"{prefix}_{name}" for name in _EFFICIENCY_FIELDS]


TEAM_AGGREGATE_FIELDS: list[str] = (
    _IDENTITY_FIELDS
    + _OVERALL_FIELDS
    + _slot_outcome_fields("team_a")
    + _slot_outcome_fields("team_b")
    + _slot_metric_fields("team_a")
    + _slot_metric_fields("team_b")
    + _slot_efficiency_fields("team_a")
    + _slot_efficiency_fields("team_b")
)


# ---------------------------------------------------------------------------
# Accumulators
# ---------------------------------------------------------------------------


class _Acc:
    """Per-slot (or overall) accumulator. Outcome fields are used by all three
    buckets; metric fields are only folded for the team_a / team_b slot buckets."""

    __slots__ = (
        "battles",
        "wins",
        "losses",
        "draws",
        "tcap",
        "survived",
        "ticks_sum",
        "ticks_min",
        "ticks_max",
        "alive_sum",
        "hp_sum",
        "hp_min",
        "hp_max",
        "sums",
        "mins",
        "maxs",
    )

    def __init__(self) -> None:
        self.battles = 0
        self.wins = 0
        self.losses = 0
        self.draws = 0
        self.tcap = 0
        self.survived = 0
        self.ticks_sum = 0
        self.ticks_min = None
        self.ticks_max = None
        self.alive_sum = 0
        self.hp_sum = _ZERO
        self.hp_min = None
        self.hp_max = None
        self.sums = {metric: _ZERO for metric in SIDE_METRIC_FIELDS}
        self.mins: dict[str, Decimal] = {}
        self.maxs: dict[str, Decimal] = {}


class _TeamRecord:
    __slots__ = ("packet_name", "team_id", "modules", "role_shell", "a", "b", "overall")

    def __init__(self, packet_name: str, team_id: str, modules: str, role_shell: str) -> None:
        self.packet_name = packet_name
        self.team_id = team_id
        self.modules = modules
        self.role_shell = role_shell
        self.a = _Acc()
        self.b = _Acc()
        self.overall = _Acc()


def _fold_outcome(acc: _Acc, *, won: bool, lost: bool, tcap: int, ticks: int, alive: int, hp: Decimal) -> None:
    acc.battles += 1
    if won:
        acc.wins += 1
    elif lost:
        acc.losses += 1
    else:
        acc.draws += 1
    acc.tcap += tcap
    if alive > 0:
        acc.survived += 1
    acc.ticks_sum += ticks
    acc.ticks_min = _min(acc.ticks_min, ticks)
    acc.ticks_max = _max(acc.ticks_max, ticks)
    acc.alive_sum += alive
    acc.hp_sum = _add(acc.hp_sum, hp)
    acc.hp_min = _min(acc.hp_min, hp)
    acc.hp_max = _max(acc.hp_max, hp)


def _fold_metrics(acc: _Acc, row: dict, prefix: str) -> None:
    for metric in SIDE_METRIC_FIELDS:
        acc.sums[metric] = _add(acc.sums[metric], _dec(row[f"{prefix}_{metric}"]))
    for metric in _SNAP_MINMAX_FIELDS:
        value = _dec(row[f"{prefix}_{metric}"])
        acc.mins[metric] = _min(acc.mins.get(metric), value)
        acc.maxs[metric] = _max(acc.maxs.get(metric), value)
    for metric in _SNAP_MAX_FIELDS:
        value = _dec(row[f"{prefix}_{metric}"])
        acc.maxs[metric] = _max(acc.maxs.get(metric), value)


def _fold_metrics_values(acc: _Acc, values, metric_idx, snap_minmax_idx, snap_max_idx) -> None:
    """Positional twin of `_fold_metrics`.

    Identical fold, reading `values[idx]` instead of `row[f"{prefix}_{metric}"]`.
    The precomputed (metric, idx) pairs select the same column the dict path
    selects, so the same objects are accumulated in the same order -> identical
    Decimal results."""
    sums = acc.sums
    for metric, idx in metric_idx:
        sums[metric] = _add(sums[metric], _dec(values[idx]))
    for metric, idx in snap_minmax_idx:
        value = _dec(values[idx])
        acc.mins[metric] = _min(acc.mins.get(metric), value)
        acc.maxs[metric] = _max(acc.maxs.get(metric), value)
    for metric, idx in snap_max_idx:
        value = _dec(values[idx])
        acc.maxs[metric] = _max(acc.maxs.get(metric), value)


def _merge_acc(dst: _Acc, src: _Acc) -> None:
    """Merge accumulator `src` into `dst` in place (commutative-monoid combine).

    Every field combines associatively/commutatively: counts and sums ADD,
    extrema COMBINE. Integer counters add exactly. Decimal sums add exactly
    under the dedicated guarded fold context (`_FOLD_CTX`, prec=50 with the
    Inexact trap set, so precision overflow raises instead of silently
    rounding), and the result exponent is `min` of the operand exponents, so
    the merged Decimal is the *same value with the same representation* the
    serial fold would produce. Extrema keep an actual battle value, so combining
    partials reproduces the serial extremum byte-for-byte."""
    dst.battles += src.battles
    dst.wins += src.wins
    dst.losses += src.losses
    dst.draws += src.draws
    dst.tcap += src.tcap
    dst.survived += src.survived
    dst.ticks_sum += src.ticks_sum
    dst.ticks_min = _min_opt(dst.ticks_min, src.ticks_min)
    dst.ticks_max = _max_opt(dst.ticks_max, src.ticks_max)
    dst.alive_sum += src.alive_sum
    dst.hp_sum = _add(dst.hp_sum, src.hp_sum)
    dst.hp_min = _min_opt(dst.hp_min, src.hp_min)
    dst.hp_max = _max_opt(dst.hp_max, src.hp_max)

    dst_sums = dst.sums
    for metric, value in src.sums.items():
        dst_sums[metric] = _add(dst_sums[metric], value)
    dst_mins = dst.mins
    for metric, value in src.mins.items():
        dst_mins[metric] = _min_opt(dst_mins.get(metric), value)
    dst_maxs = dst.maxs
    for metric, value in src.maxs.items():
        dst_maxs[metric] = _max_opt(dst_maxs.get(metric), value)


# ---------------------------------------------------------------------------
# Aggregator
# ---------------------------------------------------------------------------


class TeamAggregator:
    """Streaming, memory-bounded team aggregator.

    Feed one compact battle row at a time via `update(row)`; the per-battle row
    can be discarded immediately afterward. Call `finalize()` once to obtain the
    one-row-per-team output (sorted by `team_id`, so the result is independent of
    the order battles were fed in)."""

    def __init__(self) -> None:
        self._teams: dict[str, _TeamRecord] = {}

    def _record(self, team_id: str, packet_name: str, modules: str, role_shell: str) -> _TeamRecord:
        record = self._teams.get(team_id)
        if record is None:
            record = _TeamRecord(packet_name, team_id, modules, role_shell)
            self._teams[team_id] = record
        return record

    def update(self, row: dict) -> None:
        packet_name = row["packet_name"]
        winner = row["raw_winner_side"]
        tcap = int(row["tick_cap_reached"])
        ticks = int(row["tick_count"])

        # Defender occupies slot A -> team_a_* columns.
        rec_a = self._record(row["team_a_id"], packet_name, row["team_a_modules"], row["team_a_role_shell"])
        won_a = winner == _SLOT_LETTER["team_a"]
        lost_a = winner == _OTHER_LETTER["team_a"]
        alive_a = int(row["team_a_alive"])
        hp_a = _dec(row["team_a_hp_remaining"])
        _fold_outcome(rec_a.a, won=won_a, lost=lost_a, tcap=tcap, ticks=ticks, alive=alive_a, hp=hp_a)
        _fold_outcome(rec_a.overall, won=won_a, lost=lost_a, tcap=tcap, ticks=ticks, alive=alive_a, hp=hp_a)
        _fold_metrics(rec_a.a, row, "team_a")

        # Attacker occupies slot B -> team_b_* columns.
        rec_b = self._record(row["team_b_id"], packet_name, row["team_b_modules"], row["team_b_role_shell"])
        won_b = winner == _SLOT_LETTER["team_b"]
        lost_b = winner == _OTHER_LETTER["team_b"]
        alive_b = int(row["team_b_alive"])
        hp_b = _dec(row["team_b_hp_remaining"])
        _fold_outcome(rec_b.b, won=won_b, lost=lost_b, tcap=tcap, ticks=ticks, alive=alive_b, hp=hp_b)
        _fold_outcome(rec_b.overall, won=won_b, lost=lost_b, tcap=tcap, ticks=ticks, alive=alive_b, hp=hp_b)
        _fold_metrics(rec_b.b, row, "team_b")

    def update_values(self, values) -> None:
        """Positional fast path for the production runner.

        Equivalent to `update(dict(zip(BATTLE_FIELDS, values)))` but skips the
        per-battle dict construction and the per-battle f-string key building.
        It reads the identical objects (values[i] == dict[BATTLE_FIELDS[i]]) and
        folds them in the identical order (slot A before slot B; metrics in
        SIDE_METRIC_FIELDS order), so the finalized output is byte-identical to
        the dict path by construction."""
        packet_name = values[_I_PACKET_NAME]
        winner = values[_I_WINNER]
        tcap = int(values[_I_TICK_CAP])
        ticks = int(values[_I_TICK_COUNT])

        # Defender occupies slot A -> team_a_* columns.
        rec_a = self._record(values[_I_A_ID], packet_name, values[_I_A_MODULES], values[_I_A_ROLE])
        won_a = winner == _A_LETTER
        lost_a = winner == _B_LETTER
        alive_a = int(values[_I_A_ALIVE])
        hp_a = _dec(values[_I_A_HP])
        _fold_outcome(rec_a.a, won=won_a, lost=lost_a, tcap=tcap, ticks=ticks, alive=alive_a, hp=hp_a)
        _fold_outcome(rec_a.overall, won=won_a, lost=lost_a, tcap=tcap, ticks=ticks, alive=alive_a, hp=hp_a)
        _fold_metrics_values(rec_a.a, values, _METRIC_IDX_A, _SNAP_MINMAX_IDX_A, _SNAP_MAX_IDX_A)

        # Attacker occupies slot B -> team_b_* columns.
        rec_b = self._record(values[_I_B_ID], packet_name, values[_I_B_MODULES], values[_I_B_ROLE])
        won_b = winner == _B_LETTER
        lost_b = winner == _A_LETTER
        alive_b = int(values[_I_B_ALIVE])
        hp_b = _dec(values[_I_B_HP])
        _fold_outcome(rec_b.b, won=won_b, lost=lost_b, tcap=tcap, ticks=ticks, alive=alive_b, hp=hp_b)
        _fold_outcome(rec_b.overall, won=won_b, lost=lost_b, tcap=tcap, ticks=ticks, alive=alive_b, hp=hp_b)
        _fold_metrics_values(rec_b.b, values, _METRIC_IDX_B, _SNAP_MINMAX_IDX_B, _SNAP_MAX_IDX_B)

    def merge(self, other: "TeamAggregator") -> "TeamAggregator":
        """Fold another aggregator's partial team state into this one, in place.

        This is the parent-side reduce for the sharded runner: each worker folds
        its own slice of battles into a private `TeamAggregator` and returns it;
        the parent merges the partials and calls `finalize()` once on the merged
        state. Because the accumulator is a commutative monoid and `finalize()`
        runs a single time on the merged totals, the result is identical to
        feeding every battle through one aggregator serially -- independent of
        how battles were partitioned across workers.

        `other` is consumed (its records may be adopted by reference); callers
        must not reuse it after merging. Returns `self` for chaining."""
        for team_id, other_rec in other._teams.items():
            rec = self._teams.get(team_id)
            if rec is None:
                # Team seen only by `other`: adopt its record. The record's
                # accumulators are already this team's exact partial total, so
                # no per-field combine is needed.
                self._teams[team_id] = other_rec
                continue
            _merge_acc(rec.a, other_rec.a)
            _merge_acc(rec.b, other_rec.b)
            _merge_acc(rec.overall, other_rec.overall)
        return self

    def finalize(self) -> list[dict]:
        return [self._build_row(self._teams[team_id]) for team_id in sorted(self._teams)]

    # -- row building -------------------------------------------------------

    def _build_row(self, record: _TeamRecord) -> dict:
        row: dict = {
            "packet_name": record.packet_name,
            "team_id": record.team_id,
            "team_modules": record.modules,
            "team_role_shell": record.role_shell,
        }
        self._emit_overall(row, record.overall)
        self._emit_slot(row, "team_a", record.a)
        self._emit_slot(row, "team_b", record.b)
        return row

    def _emit_overall(self, row: dict, acc: _Acc) -> None:
        n = acc.battles
        row["battles_total"] = n
        row["wins_total"] = acc.wins
        row["losses_total"] = acc.losses
        row["draws_total"] = acc.draws
        row["win_rate"] = _rate(acc.wins, n)
        row["loss_rate"] = _rate(acc.losses, n)
        row["draw_rate"] = _rate(acc.draws, n)
        row["tick_cap_count"] = acc.tcap
        row["tick_cap_rate"] = _rate(acc.tcap, n)
        row["avg_ticks"] = _rate(acc.ticks_sum, n)
        row["min_ticks"] = _or_zero(acc.ticks_min) if acc.ticks_min is not None else 0
        row["max_ticks"] = acc.ticks_max if acc.ticks_max is not None else 0
        row["survived_count"] = acc.survived
        row["survival_rate"] = _rate(acc.survived, n)
        row["avg_alive_units"] = _rate(acc.alive_sum, n)
        row["avg_hp_remaining"] = _rate(acc.hp_sum, n)
        row["min_hp_remaining"] = _or_zero(acc.hp_min)
        row["max_hp_remaining"] = _or_zero(acc.hp_max)

    def _emit_slot(self, row: dict, prefix: str, acc: _Acc) -> None:
        n = acc.battles
        row[f"{prefix}_battles"] = n
        row[f"{prefix}_wins"] = acc.wins
        row[f"{prefix}_losses"] = acc.losses
        row[f"{prefix}_draws"] = acc.draws
        row[f"{prefix}_win_rate"] = _rate(acc.wins, n)
        row[f"{prefix}_loss_rate"] = _rate(acc.losses, n)
        row[f"{prefix}_draw_rate"] = _rate(acc.draws, n)
        row[f"{prefix}_tick_cap_count"] = acc.tcap
        row[f"{prefix}_tick_cap_rate"] = _rate(acc.tcap, n)
        row[f"{prefix}_avg_ticks"] = _rate(acc.ticks_sum, n)
        row[f"{prefix}_min_ticks"] = acc.ticks_min if acc.ticks_min is not None else 0
        row[f"{prefix}_max_ticks"] = acc.ticks_max if acc.ticks_max is not None else 0
        row[f"{prefix}_survived_count"] = acc.survived
        row[f"{prefix}_survival_rate"] = _rate(acc.survived, n)
        row[f"{prefix}_avg_alive_units"] = _rate(acc.alive_sum, n)
        row[f"{prefix}_avg_hp_remaining"] = _rate(acc.hp_sum, n)
        row[f"{prefix}_min_hp_remaining"] = _or_zero(acc.hp_min)
        row[f"{prefix}_max_hp_remaining"] = _or_zero(acc.hp_max)

        sums = acc.sums
        for metric in SIDE_METRIC_FIELDS:
            row[f"{prefix}_{metric}_sum"] = sums[metric]
            row[f"{prefix}_{metric}_avg"] = _rate(sums[metric], n)
        for metric in _SNAP_MINMAX_FIELDS:
            row[f"{prefix}_{metric}_min"] = _or_zero(acc.mins.get(metric))
            row[f"{prefix}_{metric}_max"] = _or_zero(acc.maxs.get(metric))
        for metric in _SNAP_MAX_FIELDS:
            row[f"{prefix}_{metric}_max"] = _or_zero(acc.maxs.get(metric))

        actions = sums["actions"]
        damage = sums["damage_dealt"]
        casts = sums["skill_casts_s1"] + sums["skill_casts_s2"] + sums["skill_casts_ult"]
        row[f"{prefix}_basic_rate"] = _rate(sums["basics"], actions)
        row[f"{prefix}_forced_basic_rate"] = _rate(sums["forced_basics"], actions)
        row[f"{prefix}_cc_lockout_rate"] = _rate(sums["lost_actions_cc"], actions)
        row[f"{prefix}_cast_rate"] = _rate(casts, actions)
        row[f"{prefix}_hp_damage_share"] = _rate(sums["hp_damage_dealt"], damage)
        row[f"{prefix}_shield_damage_share"] = _rate(sums["shield_damage_dealt"], damage)
        row[f"{prefix}_dot_damage_share"] = _rate(sums["dot_damage"], damage)
        row[f"{prefix}_overheal_rate"] = _rate(sums["overhealing"], sums["healing_done"])
        row[f"{prefix}_shield_waste_rate"] = _rate(
            sums["shield_expired"] + sums["shield_overwritten"], sums["shield_created"]
        )


def aggregate_teams(rows: Iterable[dict]) -> list[dict]:
    """Pure batch helper over `TeamAggregator` for tiny packets / validation.

    Not for full-packet production use: the production runner should stream rows
    through `TeamAggregator.update` so the per-battle rows are never all held in
    memory at once."""
    aggregator = TeamAggregator()
    for row in rows:
        aggregator.update(row)
    return aggregator.finalize()


def write_team_aggregate_csv(path: Path, rows: Iterable[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=TEAM_AGGREGATE_FIELDS)
        writer.writeheader()
        for row in rows:
            writer.writerow(row)
