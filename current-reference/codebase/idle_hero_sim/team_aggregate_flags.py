"""Diagnostic team-aggregate flags layer (Layer 3).

This is the *diagnostic* flag layer. It runs on the finalized 210-column team
aggregate produced by ``team_aggregate.py`` (``TEAM_AGGREGATE_FIELDS``) and
surfaces *evidence markers* on suspicious teams/slots, then recommends targeted
per-battle diagnostic followups for an analyst to inspect.

These flags are DIAGNOSTIC EVIDENCE MARKERS, not final balance verdicts and not
coded cause explanations. Each flag answers only: *what* looks unusual, *where*
(which slot), *how severe* the signal is, and *what data to inspect next*. The
flag layer deliberately does NOT answer *why* it is happening, whether it is
actually bad, whether it is expected for a role shell / composition, or what (if
any) balance change is warranted -- those are causal / balance-design judgements
left to the analyst who reads the evidence. No flag text claims a cause or
recommends a fix; reason / followup strings are factual restatements of the
measured aggregate values plus the slot to inspect.

It is intentionally SEPARATE from the screening layer
(``fast_screening_runner.py``): screening does fast win-rate / counter / stall
*outcome* triage ("which teams are problems"); this layer adds slot-resolved
evidence markers and the targeted per-battle diagnostic to pull next, using the
rich aggregate. The two layers share naming conventions but no code.

Status: Phase-1 flag set implemented (provisional diagnostic signals). Each is a
neutral evidence marker on a single measured metric:

* ``STALL_TEAM``         - a slot reaches the tick cap in an unusually high share
                           of its battles.
* ``CC_LOCKED``          - a slot loses an unusually high share of its actions to
                           crowd control.
* ``FORCED_BASIC``       - a slot is limited to basic attacks in an unusually
                           high share of its actions.
* ``OVERHEAL_WASTE``     - a slot applies an unusually high share of its healing
                           as overheal.
* ``SHIELD_WASTE``       - a slot's shields expire/are overwritten before use in
                           an unusually high share.
* ``LOW_WIN_RATE_TEAM``  - a slot's win rate is unusually low (outcome evidence
                           only; this flag does NOT claim *why* the slot loses).
* ``OFFENSE_DEFENSE_ASYMMETRY`` - a team's offense and defense win rates differ
                           by an unusually large margin.

``LOW_WIN_RATE_TEAM`` replaces the earlier contribution-based ``DEAD_WEIGHT``
signal. The old design summed damage-dealt / healing-done / damage-prevented
averages into a "contribution" proxy and flagged low totals as non-contributing
units. That is unsafe in this combat system: a tank legitimately deals little
damage, a burst team legitimately heals little, a fast killer legitimately
prevents little, so "low contribution" is not evidence of a bad team. The
corrected signal is purely outcome-based (win rate) and makes no causal claim
about *why* a slot underperforms. Contribution columns remain in the aggregate
output for the analyst to inspect; they are simply no longer used to render a
team-quality verdict in the flag layer.

Design invariants (proven by ``team_aggregate_flags_validation.py``):

* Pure function of finalized aggregate rows. Every input column this layer reads
  is a member of ``TEAM_AGGREGATE_FIELDS`` (guarded at import via
  ``_FLAG_INPUT_FIELDS``). No combat, no per-battle rows, no unit metrics, no
  runner state, no screening state.
* Deterministic. All arithmetic uses ``Decimal`` over the exact 6-dp quantized
  values present in the aggregate; distribution statistics use a nearest-rank
  median (no interpolation); output rows use a total-order sort.
* Thresholds are PROVISIONAL diagnostic signals, not balance verdicts. They flag
  suspicious teams/mechanics for follow-up; they do not permanently define
  balance quality. The strategy is mixed:
    - packet-relative robust outlier (modified z-score / MAD) -- only when there
      are enough rows for the comparison to be meaningful,
    - absolute caps / floors as safety rails -- so a uniformly-bad packet still
      flags,
    - a battle-count floor gate -- so tiny-volume rates do not create noise.
  For small-N packets (e.g. 1v1) the absolute rails dominate because the robust
  statistic is disabled below ``MIN_ROWS_FOR_ROBUST``.

Slot semantics (the attacker/defender axis, baked into the aggregate schema):
``team_a_*`` is the team's DEFENSE slot (it was the defender, slot "A") and
``team_b_*`` is its OFFENSE slot (it was the attacker, slot "B"). Per-slot flags
(including ``LOW_WIN_RATE_TEAM``) run independently on each slot and record which
side fired in their ``slot`` column. ``OFFENSE_DEFENSE_ASYMMETRY`` is team-level
(it compares the two slots) and records the lower-win-rate side in ``slot``.
"""

from __future__ import annotations

import csv
from decimal import Decimal, ROUND_HALF_EVEN
from pathlib import Path
from typing import Iterable, NamedTuple

from .team_aggregate import TEAM_AGGREGATE_FIELDS

# ---------------------------------------------------------------------------
# Provisional thresholds (diagnostic signals, NOT balance verdicts)
# ---------------------------------------------------------------------------

# Per-slot "high rate" absolute safety rails. A slot whose rate is at/above its
# cap is flagged in any packet regardless of the packet distribution. Values are
# provisional and defined locally so the diagnostic layer stays decoupled from
# screening (STALL matches fast_screening_runner.STALL_TICK_CAP_RATE == 0.20 by
# intent only).
STALL_TICK_CAP_CAP = Decimal("0.20")
CC_LOCKOUT_CAP = Decimal("0.30")
FORCED_BASIC_CAP = Decimal("0.30")
OVERHEAL_WASTE_CAP = Decimal("0.50")
SHIELD_WASTE_CAP = Decimal("0.50")

# LOW_WIN_RATE_TEAM absolute rail: a slot whose win rate is at/below this floor
# wins an unusually low share of its battles. Outcome evidence only -- it marks
# *that* the slot underperforms, never *why*. Provisional.
LOW_WIN_RATE_FLOOR = Decimal("0.20")

# OFFENSE_DEFENSE_ASYMMETRY absolute rail: an absolute offense-vs-defense
# win-rate gap at/above this is a large, suspicious asymmetry. Provisional.
ASYMMETRY_WIN_RATE_GAP_CAP = Decimal("0.40")

# Floor gate: ignore a slot whose battle count is below this (too few battles for
# the rate to be a meaningful signal). All-vs-all slots have many battles, so this
# only guards tiny / filtered inputs.
MIN_BATTLES = 5
STALL_MIN_BATTLES = MIN_BATTLES  # back-compat alias (shared floor for all flags)

# Packet-relative robust outlier logic is only used when the packet has at least
# this many rows. Below it, small-N behaviour falls back to absolute rails only
# (1v1 = 11 teams -> rails only; 2v2 = 55 teams -> robust + rails).
MIN_ROWS_FOR_ROBUST = 12

# Modified z-score (Iglewicz-Hoaglin) outlier cut and saturation point.
ROBUST_Z_CUT = Decimal("3.0")
ROBUST_Z_SAT = Decimal("6.0")
# Scales MAD to a normal-consistent sigma estimate: 0.6745 = Phi^-1(0.75).
_MOD_Z_CONST = Decimal("0.6745")

# ---------------------------------------------------------------------------
# Output schemas
# ---------------------------------------------------------------------------

# One row per (team, flag, slot) that fired. Mirrors screening's problem-flag
# columns (packet_name/flag_type/severity/team_id/evidence_metric/evidence_value/
# threshold/recommended_followup) and adds the diagnostic-specific `slot`,
# `threshold_basis`, and team identity columns.
FLAG_FIELDS = [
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
]

# One row per (problem team, flag, slot): the recommended targeted per-battle
# diagnostic. Scope is a FILTER expression, not an enumerated opponent battle
# index -- the team aggregate has no per-matchup matrix, so naming specific
# battles is delegated to the targeted-rerun layer (kept independent of
# screening's enumerated counter/tick-cap targets).
FOLLOWUP_FIELDS = [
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
]

# Flag-type identifiers.
STALL_FLAG_TYPE = "STALL_TEAM"
CC_LOCKED_FLAG_TYPE = "CC_LOCKED"
FORCED_BASIC_FLAG_TYPE = "FORCED_BASIC"
OVERHEAL_WASTE_FLAG_TYPE = "OVERHEAL_WASTE"
SHIELD_WASTE_FLAG_TYPE = "SHIELD_WASTE"
LOW_WIN_RATE_FLAG_TYPE = "LOW_WIN_RATE_TEAM"
OFFENSE_DEFENSE_ASYMMETRY_FLAG_TYPE = "OFFENSE_DEFENSE_ASYMMETRY"

# slot label -> aggregate column prefix. team_a = DEFENSE slot, team_b = OFFENSE.
_SLOTS = (("defense", "team_a"), ("offense", "team_b"))

# ---------------------------------------------------------------------------
# Aggregate-only input guard
# ---------------------------------------------------------------------------

# Per-slot rate suffixes consumed by the "high rate" flag family.
_RATE_SUFFIXES = (
    "tick_cap_rate",
    "cc_lockout_rate",
    "forced_basic_rate",
    "overheal_rate",
    "shield_waste_rate",
)

# Every aggregate column this layer reads. Guarded below: the diagnostic flags
# must depend ONLY on finalized team-aggregate fields. ``{prefix}_win_rate`` is
# consumed by both LOW_WIN_RATE_TEAM (per slot) and OFFENSE_DEFENSE_ASYMMETRY
# (the gap between slots).
_FLAG_INPUT_FIELDS = tuple(
    ["packet_name", "team_id", "team_modules", "team_role_shell"]
    + [f"{prefix}_battles" for _slot, prefix in _SLOTS]
    + [f"{prefix}_win_rate" for _slot, prefix in _SLOTS]
    + [f"{prefix}_{suffix}" for _slot, prefix in _SLOTS for suffix in _RATE_SUFFIXES]
)

# STALL-only subset kept for back-compat with the original validation import.
_STALL_INPUT_FIELDS = (
    "packet_name",
    "team_id",
    "team_modules",
    "team_role_shell",
    "team_a_tick_cap_rate",
    "team_a_battles",
    "team_b_tick_cap_rate",
    "team_b_battles",
)

_missing_inputs = [f for f in _FLAG_INPUT_FIELDS if f not in TEAM_AGGREGATE_FIELDS]
assert not _missing_inputs, (
    "team_aggregate_flags reads non-aggregate fields (must be a pure function of "
    f"TEAM_AGGREGATE_FIELDS): {_missing_inputs}"
)

# ---------------------------------------------------------------------------
# Decimal helpers
# ---------------------------------------------------------------------------

_QUANT = Decimal("0.000001")
_ZERO = Decimal("0")
_ONE = Decimal("1")


def _dec(value) -> Decimal:
    """Parse a CSV string / Decimal / int into an exact Decimal ("" / None -> 0)."""
    if value is None or value == "":
        return _ZERO
    return Decimal(str(value))


def _q(value: Decimal) -> Decimal:
    return value.quantize(_QUANT, rounding=ROUND_HALF_EVEN)


def _clamp01(value: Decimal) -> Decimal:
    if value < _ZERO:
        return _ZERO
    if value > _ONE:
        return _ONE
    return value


def _median(values: list[Decimal]) -> Decimal:
    """Nearest-rank median (no interpolation for odd N; exact mean of the two
    central order statistics for even N). Deterministic."""
    ordered = sorted(values)
    n = len(ordered)
    mid = n // 2
    if n % 2 == 1:
        return ordered[mid]
    return (ordered[mid - 1] + ordered[mid]) / 2


def _mad(values: list[Decimal], med: Decimal) -> Decimal:
    """Median absolute deviation about ``med``."""
    return _median([abs(v - med) for v in values])


def _robust_distribution(values: list[Decimal]):
    """Return ``(median, mad, eligible)`` for a column over the packet.
    ``eligible`` is False for small-N packets or zero-spread columns, in which
    case only the absolute rail applies (small-N -> rails dominate)."""
    if len(values) < MIN_ROWS_FOR_ROBUST:
        return None, None, False
    med = _median(values)
    mad = _mad(values, med)
    if mad <= _ZERO:
        return med, mad, False
    return med, mad, True


# ---------------------------------------------------------------------------
# Outlier severity (the [0,1] distance-past-threshold scale, both directions)
# ---------------------------------------------------------------------------


def _high_outlier(value: Decimal, cap: Decimal, med, mad, eligible: bool):
    """High-direction test: fire when ``value`` is at/above an absolute cap OR a
    robust high-outlier. Returns ``(fired, severity, basis, threshold)``.

    Severity is the distance past whichever threshold drove the flag, on a
    saturating [0,1] scale; ``value``/``cap`` are assumed bounded in [0,1] so the
    absolute severity ``(value-cap)/(1-cap)`` is well-defined. On a tie the
    absolute cap is reported (worst-case, packet-independent)."""
    cap_fired = value >= cap
    z = _ZERO
    robust_fired = False
    robust_threshold = None
    if eligible:
        z = _MOD_Z_CONST * (value - med) / mad
        robust_fired = z >= ROBUST_Z_CUT
        robust_threshold = med + (ROBUST_Z_CUT / _MOD_Z_CONST) * mad
    if not (cap_fired or robust_fired):
        return False, _ZERO, None, None
    sev_abs = _clamp01((value - cap) / (_ONE - cap)) if cap_fired else _ZERO
    sev_z = _clamp01((z - ROBUST_Z_CUT) / (ROBUST_Z_SAT - ROBUST_Z_CUT)) if robust_fired else _ZERO
    if sev_z > sev_abs:
        return True, sev_z, "robust_z", robust_threshold
    return True, sev_abs, "absolute_cap", cap


def _low_outlier(value: Decimal, floor: Decimal, med, mad, eligible: bool):
    """Low-direction test: fire when ``value`` is at/below an absolute floor OR a
    robust low-outlier. Returns ``(fired, severity, basis, threshold)``.

    Absolute severity is ``(floor-value)/floor`` (saturating [0,1]); for an
    unbounded-below metric the floor must be > 0. On a tie the absolute floor is
    reported."""
    floor_fired = value <= floor
    z = _ZERO
    robust_fired = False
    robust_threshold = None
    if eligible:
        z = _MOD_Z_CONST * (value - med) / mad
        robust_fired = z <= -ROBUST_Z_CUT
        robust_threshold = med - (ROBUST_Z_CUT / _MOD_Z_CONST) * mad
    if not (floor_fired or robust_fired):
        return False, _ZERO, None, None
    if floor_fired and floor > _ZERO:
        sev_abs = _clamp01((floor - value) / floor)
    elif floor_fired:
        sev_abs = _ONE if value <= _ZERO else _ZERO
    else:
        sev_abs = _ZERO
    sev_z = _clamp01((-z - ROBUST_Z_CUT) / (ROBUST_Z_SAT - ROBUST_Z_CUT)) if robust_fired else _ZERO
    if sev_z > sev_abs:
        return True, sev_z, "robust_z", robust_threshold
    return True, sev_abs, "absolute_floor", floor


def _make_flag(
    row: dict,
    flag_type: str,
    slot: str,
    *,
    severity: Decimal,
    evidence_metric: str,
    evidence_value: Decimal,
    threshold: Decimal,
    basis: str,
    reason: str,
    followup: str,
) -> dict:
    return {
        "packet_name": row.get("packet_name", ""),
        "team_id": row.get("team_id", ""),
        "team_modules": row.get("team_modules", ""),
        "team_role_shell": row.get("team_role_shell", ""),
        "flag_type": flag_type,
        "slot": slot,
        "severity": _q(severity),
        "evidence_metric": evidence_metric,
        "evidence_value": _q(evidence_value),
        "threshold": _q(threshold),
        "threshold_basis": basis,
        "reason": reason,
        "recommended_followup": followup,
    }


# ---------------------------------------------------------------------------
# High per-slot rate family (STALL / CC_LOCKED / FORCED_BASIC / OVERHEAL / SHIELD)
# ---------------------------------------------------------------------------


class _RateFlagSpec(NamedTuple):
    flag_type: str
    rate_suffix: str  # aggregate column suffix, e.g. "tick_cap_rate"
    metric_noun: str  # reason-text noun, e.g. "tick-cap rate"
    cap: Decimal
    phrase: dict  # slot -> neutral evidence phrase (no cause, no fix)
    followup_noun: str  # e.g. "tick-cap"
    scope_noun: str  # e.g. "tick-cap battles"
    # When True the underlying metric is an UNBOUNDED ratio (value may exceed
    # 1.0), so the absolute-cap severity must use the ratio-anchored saturating
    # form ``(value-cap)/value`` instead of the bounded ``(value-cap)/(1-cap)``.
    # This preserves a ranking gradient above 1.0 instead of clamping to 1.000.
    unbounded_ratio: bool = False


# NOTE: every ``phrase`` below is a NEUTRAL restatement of the measured metric +
# the slot to inspect. It must NOT name a cause (over-tuning, oppression,
# starvation, etc.) or recommend a fix (buff/nerf). Those are analyst judgements.
_RATE_FLAG_SPECS = (
    _RateFlagSpec(
        flag_type=STALL_FLAG_TYPE,
        rate_suffix="tick_cap_rate",
        metric_noun="tick-cap rate",
        cap=STALL_TICK_CAP_CAP,
        phrase={
            "defense": "defender reaches the tick cap in an unusually high share of its battles",
            "offense": "attacker reaches the tick cap in an unusually high share of its battles",
        },
        followup_noun="tick-cap",
        scope_noun="tick-cap battles",
    ),
    _RateFlagSpec(
        flag_type=CC_LOCKED_FLAG_TYPE,
        rate_suffix="cc_lockout_rate",
        metric_noun="CC-lockout rate",
        cap=CC_LOCKOUT_CAP,
        phrase={
            "defense": "defender loses an unusually high share of its actions to crowd control",
            "offense": "attacker loses an unusually high share of its actions to crowd control",
        },
        followup_noun="CC-lockout",
        scope_noun="CC-affected battles",
    ),
    _RateFlagSpec(
        flag_type=FORCED_BASIC_FLAG_TYPE,
        rate_suffix="forced_basic_rate",
        metric_noun="forced-basic rate",
        cap=FORCED_BASIC_CAP,
        phrase={
            "defense": "defender is limited to basic attacks in an unusually high share of its actions",
            "offense": "attacker is limited to basic attacks in an unusually high share of its actions",
        },
        followup_noun="forced-basic",
        scope_noun="forced-basic battles",
    ),
    _RateFlagSpec(
        flag_type=OVERHEAL_WASTE_FLAG_TYPE,
        rate_suffix="overheal_rate",
        metric_noun="overheal rate",
        cap=OVERHEAL_WASTE_CAP,
        phrase={
            "defense": "defender applies an unusually high share of its healing as overheal",
            "offense": "attacker applies an unusually high share of its healing as overheal",
        },
        followup_noun="overheal",
        scope_noun="healing battles",
        # overheal_rate == overhealing / healing_done is an UNBOUNDED ratio
        # (observed up to ~10x), so it needs the ratio-anchored severity form.
        unbounded_ratio=True,
    ),
    _RateFlagSpec(
        flag_type=SHIELD_WASTE_FLAG_TYPE,
        rate_suffix="shield_waste_rate",
        metric_noun="shield-waste rate",
        cap=SHIELD_WASTE_CAP,
        phrase={
            "defense": "defender's shields expire or are overwritten before use in an unusually high share",
            "offense": "attacker's shields expire or are overwritten before use in an unusually high share",
        },
        followup_noun="shield-waste",
        scope_noun="shielding battles",
    ),
)


def _rate_reason(slot: str, spec: _RateFlagSpec, value: Decimal, basis: str, threshold: Decimal, n: int) -> str:
    if basis == "absolute_cap":
        basis_desc = f"absolute cap {_q(threshold)}"
    else:
        basis_desc = f"packet robust-z cutoff {_q(threshold)}"
    return (
        f"{slot} {spec.metric_noun} {_q(value)} >= {basis_desc} "
        f"(n={n} battles): {spec.phrase[slot]}"
    )


def _rate_followup(slot: str, spec: _RateFlagSpec) -> str:
    return (
        f"targeted {spec.followup_noun} full-output rerun for this team's "
        f"{spec.scope_noun} ({slot} side)"
    )


def _rate_flag_rows(rows: list[dict], spec: _RateFlagSpec) -> list[dict]:
    """Evaluate one high-rate flag on every team / slot. Pure over ``rows``."""
    distributions = {}
    for slot, prefix in _SLOTS:
        field = f"{prefix}_{spec.rate_suffix}"
        distributions[slot] = _robust_distribution([_dec(r.get(field)) for r in rows])
    flags: list[dict] = []
    for row in rows:
        for slot, prefix in _SLOTS:
            n = int(_dec(row.get(f"{prefix}_battles")))
            if n < MIN_BATTLES:
                continue
            field = f"{prefix}_{spec.rate_suffix}"
            value = _dec(row.get(field))
            med, mad, eligible = distributions[slot]
            fired, severity, basis, threshold = _high_outlier(value, spec.cap, med, mad, eligible)
            if not fired:
                continue
            # Unbounded-ratio severity recalibration. _high_outlier assumes the
            # metric is bounded in [0,1], so its absolute-cap severity
            # (value-cap)/(1-cap) saturates to 1.000 for every value >= 1.0 and
            # loses all ranking gradient. For an unbounded ratio we re-anchor the
            # absolute-cap severity to (value-cap)/value == 1 - cap/value, a
            # deterministic monotone curve that saturates toward 1.0 without ever
            # clamping (value=cap -> 0, 1.0 -> 0.5, 2.0 -> 0.75, 10.0 -> ~0.95).
            # Keyed on the reported basis so the severity always matches the
            # threshold that fired: any value >= 1.0 always resolves to
            # absolute_cap (old sev_abs clamps to 1.0 >= any sev_z), so every
            # saturated case is covered; a robust-z fire keeps its own gradient.
            if spec.unbounded_ratio and basis == "absolute_cap" and value > _ZERO:
                severity = _clamp01((value - spec.cap) / value)
            flags.append(
                _make_flag(
                    row,
                    spec.flag_type,
                    slot,
                    severity=severity,
                    evidence_metric=field,
                    evidence_value=value,
                    threshold=threshold,
                    basis=basis,
                    reason=_rate_reason(slot, spec, value, basis, threshold, n),
                    followup=_rate_followup(slot, spec),
                )
            )
    return flags


# ---------------------------------------------------------------------------
# LOW_WIN_RATE_TEAM family (low-direction outlier on a slot's win rate)
# ---------------------------------------------------------------------------
#
# Outcome-based underperformance evidence. This flag fires when a slot's WIN RATE
# is unusually low (at/below an absolute floor, or a packet-relative robust low
# outlier). It is deliberately a pure OUTCOME signal: it reports *that* a slot
# wins an unusually low share of its battles and nothing about *why* (low damage,
# bad matchup, role shell, CC, etc. are analyst questions). It replaced the old
# contribution-based DEAD_WEIGHT verdict, which conflated legitimate tank/healer/
# burst roles with "non-contributing" units. The side noun in the reason text is
# purely locational (which slot to inspect), not a role claim.

# slot -> the locational side noun used in the (factual) reason text.
_SIDE_NOUN = {"defense": "defender", "offense": "attacker"}


def _low_win_rate_reason(slot: str, value: Decimal, basis: str, threshold: Decimal, n: int) -> str:
    if basis == "absolute_floor":
        basis_desc = f"absolute floor {_q(threshold)}"
    else:
        basis_desc = f"packet robust-z floor {_q(threshold)}"
    return (
        f"{slot} win rate {_q(value)} <= {basis_desc} (n={n} battles): "
        f"{_SIDE_NOUN[slot]} wins an unusually low share of its battles"
    )


def _low_win_rate_flag_rows(rows: list[dict]) -> list[dict]:
    """Evaluate the low-win-rate signal on every team / slot. Pure over ``rows``."""
    distributions = {}
    for slot, prefix in _SLOTS:
        distributions[slot] = _robust_distribution(
            [_dec(r.get(f"{prefix}_win_rate")) for r in rows]
        )
    flags: list[dict] = []
    for row in rows:
        for slot, prefix in _SLOTS:
            n = int(_dec(row.get(f"{prefix}_battles")))
            if n < MIN_BATTLES:
                continue
            field = f"{prefix}_win_rate"
            value = _dec(row.get(field))
            med, mad, eligible = distributions[slot]
            fired, severity, basis, threshold = _low_outlier(
                value, LOW_WIN_RATE_FLOOR, med, mad, eligible
            )
            if not fired:
                continue
            flags.append(
                _make_flag(
                    row,
                    LOW_WIN_RATE_FLAG_TYPE,
                    slot,
                    severity=severity,
                    evidence_metric=field,
                    evidence_value=value,
                    threshold=threshold,
                    basis=basis,
                    reason=_low_win_rate_reason(slot, value, basis, threshold, n),
                    followup=(
                        "targeted low-win-rate full-output rerun for this team's "
                        f"{slot}-side battles"
                    ),
                )
            )
    return flags


# ---------------------------------------------------------------------------
# OFFENSE_DEFENSE_ASYMMETRY family (team-level offense-vs-defense win-rate gap)
# ---------------------------------------------------------------------------

_ASYMMETRY_PHRASE = (
    "team's offense-side and defense-side win rates differ by an unusually large "
    "margin; the {slot} side has the lower win rate to inspect"
)


def _asymmetry_reason(
    slot: str,
    a_wr: Decimal,
    b_wr: Decimal,
    a_n: int,
    b_n: int,
    abs_gap: Decimal,
    basis: str,
    threshold: Decimal,
) -> str:
    if basis == "absolute_cap":
        basis_desc = f"absolute cap {_q(threshold)}"
    else:
        basis_desc = f"packet robust-z cutoff {_q(threshold)}"
    return (
        f"offense/defense win-rate asymmetry: defense {_q(a_wr)} (n={a_n}) vs "
        f"offense {_q(b_wr)} (n={b_n}), gap {_q(abs_gap)} >= {basis_desc}: "
        + _ASYMMETRY_PHRASE.format(slot=slot)
    )


def _asymmetry_flag_rows(rows: list[dict]) -> list[dict]:
    # Distribution of the absolute gap over rows where BOTH slots were observed,
    # so unplayed-slot zeros never pollute the packet statistic.
    gaps: list[Decimal] = []
    for row in rows:
        a_n = int(_dec(row.get("team_a_battles")))
        b_n = int(_dec(row.get("team_b_battles")))
        if a_n >= MIN_BATTLES and b_n >= MIN_BATTLES:
            gaps.append(abs(_dec(row.get("team_b_win_rate")) - _dec(row.get("team_a_win_rate"))))
    med, mad, eligible = _robust_distribution(gaps)
    flags: list[dict] = []
    for row in rows:
        a_n = int(_dec(row.get("team_a_battles")))
        b_n = int(_dec(row.get("team_b_battles")))
        if a_n < MIN_BATTLES or b_n < MIN_BATTLES:
            continue
        a_wr = _dec(row.get("team_a_win_rate"))
        b_wr = _dec(row.get("team_b_win_rate"))
        abs_gap = abs(b_wr - a_wr)
        slot = "defense" if a_wr <= b_wr else "offense"  # the weaker (lower win-rate) side
        fired, severity, basis, threshold = _high_outlier(
            abs_gap, ASYMMETRY_WIN_RATE_GAP_CAP, med, mad, eligible
        )
        if not fired:
            continue
        flags.append(
            _make_flag(
                row,
                OFFENSE_DEFENSE_ASYMMETRY_FLAG_TYPE,
                slot,
                severity=severity,
                evidence_metric="win_rate_off_minus_def_gap_abs",
                evidence_value=abs_gap,
                threshold=threshold,
                basis=basis,
                reason=_asymmetry_reason(slot, a_wr, b_wr, a_n, b_n, abs_gap, basis, threshold),
                followup=(
                    "targeted offense-vs-defense full-output rerun for this team's "
                    f"offense vs defense battles ({slot} side)"
                ),
            )
        )
    return flags


# ---------------------------------------------------------------------------
# Followups
# ---------------------------------------------------------------------------

# Per-flag-type recommended targeted-rerun scope (a FILTER, not an enumerated
# opponent battle index). ``{slot}`` is substituted from the flag.
_SCOPE_TEMPLATE = {
    STALL_FLAG_TYPE: "this team's tick-cap battles, {slot} side",
    CC_LOCKED_FLAG_TYPE: "this team's CC-affected battles, {slot} side",
    FORCED_BASIC_FLAG_TYPE: "this team's forced-basic battles, {slot} side",
    OVERHEAL_WASTE_FLAG_TYPE: "this team's healing battles, {slot} side",
    SHIELD_WASTE_FLAG_TYPE: "this team's shielding battles, {slot} side",
    LOW_WIN_RATE_FLAG_TYPE: "this team's {slot}-side battles (unusually low win rate)",
    OFFENSE_DEFENSE_ASYMMETRY_FLAG_TYPE: "this team's offense vs defense battles ({slot} is the lower-win-rate side)",
}


def _followup_from_flag(flag: dict) -> dict:
    return {
        "packet_name": flag["packet_name"],
        "problem_team_id": flag["team_id"],
        "problem_team_modules": flag["team_modules"],
        "problem_team_role_shell": flag["team_role_shell"],
        "flag_type": flag["flag_type"],
        "slot": flag["slot"],
        "severity": flag["severity"],
        "reason": flag["reason"],
        "recommended_scope": _SCOPE_TEMPLATE[flag["flag_type"]].format(slot=flag["slot"]),
        "recommended_diagnostic_mode": "full-output targeted rerun",
        "recommended_packet": flag["packet_name"],
    }


# ---------------------------------------------------------------------------
# Public entry + writers
# ---------------------------------------------------------------------------


def _flag_sort_key(flag: dict):
    return (-_dec(flag["severity"]), flag["flag_type"], flag["slot"], str(flag["team_id"]))


def _followup_sort_key(followup: dict):
    return (
        -_dec(followup["severity"]),
        followup["flag_type"],
        followup["slot"],
        str(followup["problem_team_id"]),
    )


def flag_team_aggregate(rows: Iterable[dict]) -> tuple[list[dict], list[dict]]:
    """Pure entry point: finalized aggregate rows -> ``(flag_rows, followup_rows)``.

    Evaluates the full Phase-1 diagnostic flag set. ``rows`` is an iterable of
    dicts keyed by ``TEAM_AGGREGATE_FIELDS``; values may be ``Decimal``/``int``
    (fresh from ``team_aggregate.finalize``) or ``str`` (CSV round-trip) -- both
    are parsed exactly. Output rows are sorted by ``(-severity, flag_type, slot,
    team_id)`` for a deterministic, priority-ordered listing.
    """
    rows = list(rows)
    flag_rows: list[dict] = []
    for spec in _RATE_FLAG_SPECS:
        flag_rows.extend(_rate_flag_rows(rows, spec))
    flag_rows.extend(_low_win_rate_flag_rows(rows))
    flag_rows.extend(_asymmetry_flag_rows(rows))
    flag_rows.sort(key=_flag_sort_key)
    followup_rows = [_followup_from_flag(flag) for flag in flag_rows]
    followup_rows.sort(key=_followup_sort_key)
    return flag_rows, followup_rows


def write_flags_csv(path, flag_rows: Iterable[dict]) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=FLAG_FIELDS)
        writer.writeheader()
        for row in flag_rows:
            writer.writerow({key: row[key] for key in FLAG_FIELDS})


def write_followups_csv(path, followup_rows: Iterable[dict]) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=FOLLOWUP_FIELDS)
        writer.writeheader()
        for row in followup_rows:
            writer.writerow({key: row[key] for key in FOLLOWUP_FIELDS})
