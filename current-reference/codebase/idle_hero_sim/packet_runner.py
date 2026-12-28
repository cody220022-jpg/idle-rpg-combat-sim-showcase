from __future__ import annotations

import argparse
import csv
import hashlib
import json
import multiprocessing as mp
import subprocess
import sys
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from functools import cached_property
from itertools import combinations, product
from pathlib import Path
from typing import Iterable

from .config import MODULE_PCTS, SKILLSETS, SPEC_VERSION, make_template
from .config_provenance import combat_config, combat_hash_of, config_hash_of, provenance
from .engine import BattleEngine, make_unit
from .models import Metrics
from .run_reports import DEFAULT_MAX_FLAGGED_REPLAYS, FlaggedReplayWriter, write_run_reports, write_schema_catalog

SOURCE_VERSION_LABEL = "Generic fixture registry"
CODE_VERSION_LABEL = SPEC_VERSION
# LOOP-002/PKT-013 (ruled F5, 2026-07-16): broad-screening default tick cap is
# 500; 1000 is the parity/diagnostic override passed explicitly by callers.
# (Formerly TICK_CAP = 1000 hardcoded with no CLI override.)
DEFAULT_MAX_TICKS = 500
PARITY_MAX_TICKS = 1000

# PKT-022 (ruled F1, 2026-07-16): refuse accidental huge runs.
LARGE_RUN_ROW_THRESHOLD = 10_000_000


def guard_large_run(expected_rows: int, allow_large_run: bool) -> None:
    if expected_rows > LARGE_RUN_ROW_THRESHOLD and not allow_large_run:
        raise ValueError(
            f"large-run guard (PKT-022): {expected_rows} expected rows exceeds "
            f"{LARGE_RUN_ROW_THRESHOLD}; pass --allow-large-run to proceed deliberately"
        )
ATTACKER_SIDE = "B"
DEFENDER_SIDE = "A"

EXPORTED_METRIC_FIELDS = [
    "actions",
    "basics",
    "forced_basics",
    "lost_actions_cc",
    "cooldown_freezes",
    "skill_casts_s1",
    "skill_casts_s2",
    "skill_casts_ult",
    "damage_dealt",
    "hp_damage_dealt",
    "shield_damage_dealt",
    "damage_taken",
    "healing_done",
    "overhealing",
    "hot_healing",
    "shield_created",
    "damage_absorbed_by_shield",
    "shield_expired",
    "shield_overwritten",
    "shield_remaining_end",
    "damage_prevented_by_def",
    "dot_applications",
    "dot_ticks",
    "dot_damage",
    "buff_applications",
    "debuff_applications",
    "taunt_applications",
    "taunt_forced_basics_caused",
    "cc_applications",
    "targets_selected",
    "default_target_uses",
    "conditional_target_uses",
    "aoe_target_count",
    "invalid_target_attempts",
    "damage_prevented_total",
    "target_events",
    "unique_targets",
    # TGT-017 forced-targeting accounting (Cody ruling 2026-07-18). APPENDED,
    # not inserted: the numba side-total indices are positional, so adding it
    # last leaves every earlier column where it was.
    "forced_target_uses",
]

SIDE_METRIC_FIELDS = EXPORTED_METRIC_FIELDS + ["death_count"]

# L6 (ruled 2026-07-16): workers default 1 everywhere for now. Once benching
# completes and each mode's ladder exists, the default becomes packet-size- and
# ladder-driven (Cody note recorded in AGENTS.md and the findings ledger).
DEFAULT_WORKERS = 1

from .config import ACTIVE_NAMES as ACTIVE_MODULES

from .config import CONTROL_NAMES as PURE_DUPLICATE_CONTROL_MODULES

# Occupied slots for Step 4 packet construction. Packet teams keep their module
# list identity order, but positions are assigned by role priority.
FORMATION_SLOTS = [
    ("front", "middle"),
    ("back", "top"),
    ("back", "bottom"),
    ("middle", "top"),
    ("middle", "bottom"),
]

ROLE_SLOT_PRIORITIES = {
    "Tank": [
        ("front", "middle"),
        ("middle", "top"),
        ("middle", "bottom"),
        ("back", "top"),
        ("back", "bottom"),
    ],
    "Support": [
        ("middle", "top"),
        ("middle", "bottom"),
        ("back", "top"),
        ("back", "bottom"),
        ("front", "middle"),
    ],
    "DPS": [
        ("back", "top"),
        ("back", "bottom"),
        ("middle", "top"),
        ("middle", "bottom"),
        ("front", "middle"),
    ],
}

ROLE_ASSIGNMENT_ORDER = ("Tank", "Support", "DPS")


@dataclass(frozen=True)
class TeamSpec:
    team_id: str
    modules: tuple[str, ...]
    team_size: int
    is_control: bool = False

    @cached_property
    def roles(self) -> tuple[str, ...]:
        return tuple(make_template(module).role for module in self.modules)

    @cached_property
    def role_shell(self) -> str:
        counts = {"Tank": 0, "DPS": 0, "Support": 0}
        for role in self.roles:
            counts[role] += 1
        return f"T{counts['Tank']}-D{counts['DPS']}-S{counts['Support']}"

    @cached_property
    def modules_label(self) -> str:
        return "|".join(self.modules)

    @cached_property
    def roles_label(self) -> str:
        return "|".join(self.roles)

    @cached_property
    def formation_slots(self) -> tuple[tuple[str, str], ...]:
        return assign_formation_slots(self)

    @cached_property
    def formation_slots_label(self) -> str:
        return "|".join(f"{row}:{lane}" for row, lane in self.formation_slots)


def legal_teams(team_size: int) -> list[TeamSpec]:
    if team_size < 1 or team_size > 5:
        raise ValueError("team_size must be 1 through 5")
    teams = []
    for idx, modules in enumerate(combinations(ACTIVE_MODULES, team_size), start=1):
        teams.append(TeamSpec(f"{team_size}v{team_size}_T{idx:04d}", tuple(modules), team_size))
    return teams


def require_fixture_mode(feature):
    """ROSTER-001: retired content has no production fallback."""
    from .config import VALIDATION_FIXTURES
    if not VALIDATION_FIXTURES:
        raise ValueError(f"{feature} requires neutral fixture mode")


def pure_duplicate_control_team() -> TeamSpec:
    require_fixture_mode("generic duplicate control")
    return TeamSpec("control_pure_duplicate_basic_5v5", tuple(PURE_DUPLICATE_CONTROL_MODULES), 5, True)


def assign_formation_slots(team: TeamSpec) -> tuple[tuple[str, str], ...]:
    assigned: list[tuple[str, str] | None] = [None] * team.team_size
    occupied: set[tuple[str, str]] = set()

    for role in ROLE_ASSIGNMENT_ORDER:
        role_indexes = [idx for idx, current_role in enumerate(team.roles) if current_role == role]
        for idx in role_indexes:
            for slot in ROLE_SLOT_PRIORITIES[role]:
                if slot not in occupied:
                    assigned[idx] = slot
                    occupied.add(slot)
                    break
            if assigned[idx] is None:
                raise ValueError(f"No formation slot available for {team.team_id} index {idx}")

    if any(slot is None for slot in assigned):
        raise ValueError(f"Incomplete formation assignment for {team.team_id}")
    if len(occupied) != team.team_size:
        raise ValueError(f"Formation collision for {team.team_id}")
    return tuple(slot for slot in assigned if slot is not None)


def ordered_matrix(teams: list[TeamSpec]) -> Iterable[tuple[TeamSpec, TeamSpec]]:
    return product(teams, teams)


def control_vs_field_matrix(field_teams: list[TeamSpec]) -> Iterable[tuple[TeamSpec, TeamSpec]]:
    control = pure_duplicate_control_team()
    for team in field_teams:
        yield control, team
        yield team, control


def make_units(team_a: TeamSpec, team_b: TeamSpec):
    units = []
    for side, team in (("A", team_a), ("B", team_b)):
        for idx, (module, (row, lane)) in enumerate(zip(team.modules, team.formation_slots)):
            uid = f"{side}{idx + 1}_{module.replace('/', '_').replace(' ', '_')}"
            units.append(make_unit(uid, make_template(module), side, row=row, lane=lane))
    return units


def interpret_result(engine: BattleEngine) -> dict[str, str | int | float]:
    alive_a = [u for u in engine.units if u.alive and u.team == "A"]
    alive_b = [u for u in engine.units if u.alive and u.team == "B"]
    if alive_a and alive_b:
        raw_outcome = "tick_cap_unresolved"
        raw_winner_side = ""
    elif alive_a:
        raw_outcome = "team_b_eliminated"
        raw_winner_side = "A"
    elif alive_b:
        raw_outcome = "team_a_eliminated"
        raw_winner_side = "B"
    else:
        raw_outcome = "mutual_elimination"
        raw_winner_side = ""

    max_hp_a = sum(u.max_hp for u in engine.units if u.team == "A")
    max_hp_b = sum(u.max_hp for u in engine.units if u.team == "B")
    hp_a = sum(u.hp for u in alive_a)
    hp_b = sum(u.hp for u in alive_b)
    return {
        "raw_outcome": raw_outcome,
        "raw_winner_side": raw_winner_side,
        "tick_cap_reached": int(raw_outcome == "tick_cap_unresolved"),
        "team_a_alive": len(alive_a),
        "team_b_alive": len(alive_b),
        "team_a_hp_remaining": _rint2(hp_a),
        "team_b_hp_remaining": _rint2(hp_b),
        # F7d: percentage of the side's total starting HP still standing.
        "team_a_hp_remaining_pct": round(hp_a / max_hp_a, 6) if max_hp_a else 0.0,
        "team_b_hp_remaining_pct": round(hp_b / max_hp_b, 6) if max_hp_b else 0.0,
    }


def metric_value(metrics: Metrics, unit_id: str, field: str) -> int | float:
    if field.startswith("skill_casts_"):
        skill_key = field.removeprefix("skill_casts_")
        return metrics.skill_casts.get(unit_id, {}).get(skill_key, 0)
    if field == "target_events":
        return sum(metrics.target_counts.get(unit_id, {}).values())
    if field == "unique_targets":
        return len(metrics.target_counts.get(unit_id, {}))
    if field == "damage_prevented_total":
        # D6 derived: own shields' absorption + own DEF prevention.
        return metrics.damage_absorbed_by_shield.get(unit_id, 0) + metrics.damage_prevented_by_def.get(unit_id, 0)
    return getattr(metrics, field).get(unit_id, 0)


def side_metric_totals(engine: BattleEngine, side: str) -> dict[str, int | float]:
    unit_ids = [unit.id for unit in engine.units if unit.team == side]
    rows = {field: sum(metric_value(engine.metrics, unit_id, field) for unit_id in unit_ids) for field in EXPORTED_METRIC_FIELDS}
    rows["death_count"] = sum(1 for death in engine.metrics.deaths if engine.get_unit(death["unit"]) and engine.get_unit(death["unit"]).team == side)
    return rows


def _rint2(value):
    # Lazy import: binary_unit_metrics imports this module, so the authority
    # algorithm is bound at first call rather than at import.
    from .binary_unit_metrics import rint_hundredths
    return rint_hundredths(value)


def side_metric_columns(engine: BattleEngine) -> dict[str, int | float]:
    columns: dict[str, int | float] = {}
    totals_by_side: dict[str, dict[str, int | float]] = {}
    for prefix, side in (("team_a", "A"), ("team_b", "B")):
        if side not in totals_by_side:
            totals_by_side[side] = side_metric_totals(engine, side)
        totals = totals_by_side[side]
        from .binary_unit_metrics import round_recorded_metric
        for field in SIDE_METRIC_FIELDS:
            columns[f"{prefix}_{field}"] = round_recorded_metric(totals[field], field)
    return columns


def unit_metric_rows(packet_name: str, battle_index: int, engine: BattleEngine, defender_team_id: str = "", attacker_team_id: str = "") -> list[dict]:
    death_ticks = {death["unit"]: death["tick"] for death in engine.metrics.deaths}
    rows = []
    for unit in engine.units:
        row = {
            "packet_name": packet_name,
            "battle_index": battle_index,
            "unit_id": unit.id,
            "side": unit.team,
            "team_id": defender_team_id if unit.team == DEFENDER_SIDE else attacker_team_id,
            "team_role": "defender" if unit.team == DEFENDER_SIDE else "attacker",
            "module": unit.module,
            "role": unit.role,
            "row": unit.pos.row,
            "lane": unit.pos.lane,
            "alive_end": int(unit.alive),
            "death_tick": -1 if unit.alive else death_ticks.get(unit.id, -1),
            "hp_end": _rint2(unit.hp),
            "max_hp": _rint2(unit.max_hp),
        }
        for field in EXPORTED_METRIC_FIELDS:
            value = metric_value(engine.metrics, unit.id, field)
            row[field] = _rint2(value) if isinstance(value, float) else value
        rows.append(row)
    return rows


@dataclass(frozen=True)
class BattleTask:
    packet_name: str
    battle_index: int
    defender: TeamSpec
    attacker: TeamSpec
    config_hash: str
    emit_unit_metrics: bool = False
    # PKT-008 (ruled F5, 2026-07-16): the task carries its tick cap; no
    # module-global reads inside battle execution.
    max_ticks: int = DEFAULT_MAX_TICKS


def run_battle(
    packet_name: str,
    battle_index: int,
    defender: TeamSpec,
    attacker: TeamSpec,
    config_hash: str,
    emit_unit_metrics: bool = True,
    max_ticks: int = DEFAULT_MAX_TICKS,
    crit=None,
) -> tuple[dict, list[dict]]:
    from .roster_execution import context
    crit = context(packet_name,battle_index,max_ticks,crit,modules=defender.modules + attacker.modules)
    engine = BattleEngine(make_units(defender, attacker), include_self_as_ally=True, crit=crit)
    engine.run(max_ticks=max_ticks)
    result = interpret_result(engine)
    winner_side = result["raw_winner_side"]
    winner_team_id = defender.team_id if winner_side == "A" else attacker.team_id if winner_side == "B" else ""
    row = {
        "winner_team_id": winner_team_id,
        "packet_name": packet_name,
        "battle_index": battle_index,
        "team_a_id": defender.team_id,
        "team_b_id": attacker.team_id,
        "defender_side": DEFENDER_SIDE,
        "attacker_side": ATTACKER_SIDE,
        "team_a_modules": defender.modules_label,
        "team_b_modules": attacker.modules_label,
        "team_a_role_shell": defender.role_shell,
        "team_b_role_shell": attacker.role_shell,
        "tick_count": engine.tick,
        "config_hash": config_hash,
        **result,
        **side_metric_columns(engine),
    }
    battle_unit_rows = unit_metric_rows(packet_name, battle_index, engine, defender.team_id, attacker.team_id) if emit_unit_metrics else []
    return row, battle_unit_rows


def run_battle_task(task: BattleTask) -> tuple[dict, list[dict]]:
    return run_battle(
        task.packet_name,
        task.battle_index,
        task.defender,
        task.attacker,
        task.config_hash,
        emit_unit_metrics=task.emit_unit_metrics,
        max_ticks=task.max_ticks,
    )


def battle_row(packet_name: str, battle_index: int, defender: TeamSpec, attacker: TeamSpec, config_hash: str) -> dict:
    row, _ = run_battle(packet_name, battle_index, defender, attacker, config_hash)
    return row


BATTLE_FIELDS = [
    "packet_name",
    "battle_index",
    "team_a_id",
    "team_b_id",
    "defender_side",
    "attacker_side",
    "team_a_modules",
    "team_b_modules",
    "team_a_role_shell",
    "team_b_role_shell",
    "tick_count",
    "raw_outcome",
    "raw_winner_side",
    "tick_cap_reached",
    "team_a_alive",
    "team_b_alive",
    "team_a_hp_remaining",
    "team_b_hp_remaining",
    # Schema v2 (ruled F7d/S3, 2026-07-16): winner id + per-side HP% —
    # appended after the historical base block so values[13]-style index
    # references to earlier columns stay valid.
    "winner_team_id",
    "team_a_hp_remaining_pct",
    "team_b_hp_remaining_pct",
    "config_hash",
]

for _prefix in ("team_a", "team_b"):
    BATTLE_FIELDS.extend(f"{_prefix}_{field}" for field in SIDE_METRIC_FIELDS)


UNIT_METRIC_FIELDS = [
    "packet_name",
    "battle_index",
    "unit_id",
    "side",
    # Schema v2 (ruled F7e, 2026-07-16): owning team's id, unit role, and
    # the tick the unit died (-1 while alive; numeric so binary format holds it).
    "team_id",
    "team_role",
    "module",
    "role",
    "row",
    "lane",
    "alive_end",
    "death_tick",
    "hp_end",
    "max_hp",
] + EXPORTED_METRIC_FIELDS


def write_csv(path: Path, rows: Iterable[dict], fields: list[str]):
    if fields is BATTLE_FIELDS:
        # Cody ruling 2026-07-20 (extends OUT-0038 to battle rows): battle
        # cells render by DECLARED type so all four runners' battle CSVs are
        # byte-identical. Copies, so aliased replay rows keep their shape.
        from .binary_unit_metrics import coerce_battle_row_types
        rows = [coerce_battle_row_types(dict(row)) for row in rows]
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for row in rows:
            writer.writerow(row)


def team_catalog_rows(teams: list[TeamSpec]) -> list[dict]:
    rows = []
    for idx, team in enumerate(teams):
        rows.append(
            {
                "team_id": team.team_id,
                "team_index": idx,
                "team_size": team.team_size,
                "modules": team.modules_label,
                "roles": team.roles_label,
                "role_shell": team.role_shell,
                "has_duplicate_modules": int(len(set(team.modules)) != len(team.modules)),
                "is_control_team": int(team.is_control),
                "normal_legal_team": int(not team.is_control and len(set(team.modules)) == len(team.modules)),
                "formation_slots": team.formation_slots_label,
            }
        )
    return rows


TEAM_FIELDS = [
    "team_id",
    "team_index",
    "team_size",
    "modules",
    "roles",
    "role_shell",
    "has_duplicate_modules",
    "is_control_team",
    "normal_legal_team",
    "formation_slots",
]


def count_rows() -> list[dict]:
    rows = []
    total = 0
    for size in range(1, 6):
        team_count = len(legal_teams(size))
        expected = team_count * team_count
        total += expected
        rows.append(
            {
                "packet_name": f"{size}v{size}_all_vs_all",
                "team_size": size,
                "legal_team_count": team_count,
                "expected_rows": expected,
                "includes_mirrors": 1,
                "normal_packet": 1,
            }
        )
    rows.append(
        {
            "packet_name": "all_normal_packets_total",
            "team_size": "1-5",
            "legal_team_count": sum(len(legal_teams(size)) for size in range(1, 6)),
            "expected_rows": total,
            "includes_mirrors": 1,
            "normal_packet": 1,
        }
    )
    from .config import VALIDATION_FIXTURES
    if not VALIDATION_FIXTURES:
        return rows
    rows.append(
        {
            "packet_name": "pure_duplicate_control_vs_legal_field",
            "team_size": 5,
            "legal_team_count": len(legal_teams(5)),
            "expected_rows": len(legal_teams(5)) * 2,
            "includes_mirrors": 0,
            "normal_packet": 0,
        }
    )
    return rows


def validate_module_registry() -> None:
    """MOD-020 (ruled 16a, 2026-07-16; completed 2026-07-18 on Cody's ruling):
    registry validation before packet execution. Raises ValueError on any
    inconsistency.

    All TEN MOD-020 checks are implemented here. The locked values live in
    module_registry_spec.py — an independent transcription of the checklist —
    because a guard that compares config against config proves nothing. The
    proof suite measured the earlier version catching 1 of 7 seeded mutations,
    missing the two MOD-020 names outright ("fails loudly if a skill multiplier
    or target rule changes accidentally") plus the ACTIVE_MODULES ORDER, which
    is load-bearing because team IDs derive from it.

    VAL-004's locked-value checks land here too (added 2026-07-18). VAL-004
    requires static validation to FAIL on six seeded defects; the proof measured
    this guard catching four, with the default tick cap and the worker default
    passing silently. MOD-020 never named them, VAL-004 does, and one guard
    covering both beats two guards disagreeing about which owns what.
    """
    from .config import MODULE_IDS, SKILLSETS as _SKILLSETS, MODULE_PCTS as _PCTS
    from . import module_registry_spec as spec

    ids = list(MODULE_IDS.values())
    if len(ids) != len(set(ids)):
        raise ValueError("module registry: duplicate module IDs")
    if set(MODULE_IDS) != set(_PCTS):
        raise ValueError("module registry: MODULE_IDS and MODULE_PCTS name sets differ")
    # MOD-001 assigns IDs in MODULE_PCTS order, so the KEY ORDER is part of the
    # locked registry, not an implementation detail. Comparing sets alone let a
    # reordered registry pass as "fully restored" and corrupted a 40-run probe.
    if list(MODULE_IDS) != list(_PCTS):
        raise ValueError("module registry: MODULE_IDS order differs from MODULE_PCTS order")
    if set(MODULE_IDS) != set(_SKILLSETS):
        raise ValueError("module registry: MODULE_IDS and SKILLSETS name sets differ")
    for module in ACTIVE_MODULES:
        if module not in MODULE_IDS:
            raise ValueError(f"module registry: active module without ID: {module}")
    for module, skills in _SKILLSETS.items():
        if len(skills) != 3:
            raise ValueError(f"module registry: {module} must define exactly 3 skills")
        if [s.key for s in skills] != list(spec.SLOTS):
            raise ValueError(f"module registry: {module} skill slots must be s1/s2/ult in order")
    for module, (role, *_pcts) in _PCTS.items():
        if role not in ROLE_SLOT_PRIORITIES:
            raise ValueError(f"module registry: {module} role {role!r} has no formation priorities")

    # --- MOD-020 checks 1 + 2: the active list AND its locked order ---------
    if list(ACTIVE_MODULES) != list(spec.ACTIVE):
        raise ValueError(
            "module registry: ACTIVE_MODULES does not match the locked MOD-002 list/order "
            f"(team IDs derive from this order). expected {list(spec.ACTIVE)}, "
            f"got {list(ACTIVE_MODULES)}"
        )

    # --- checks 3 + 4: inactive modules defined, and kept out of the pool ----
    for module in spec.INACTIVE:
        if module not in MODULE_IDS or module not in _SKILLSETS:
            raise ValueError(f"module registry: defined-inactive module missing: {module}")
        if module in ACTIVE_MODULES:
            raise ValueError(f"module registry: inactive module in active pool: {module}")

    # --- check 5: active stat profiles match the locked MOD-004 table --------
    for module, expected in spec.PROFILES.items():
        actual = tuple(_PCTS[module])
        if actual != tuple(expected):
            raise ValueError(
                f"module registry: {module} stat profile drifted from the locked MOD-004 "
                f"values: expected {tuple(expected)}, got {actual}"
            )

    # --- check 6: raw Elite Level 1 stats match the locked MOD-005 table -----
    for module, (hp, atk, dfn, spd) in spec.RAW_ELITE_L1.items():
        tmpl = make_template(module)
        for label, want, got in (("HP", hp, tmpl.hp), ("ATK", atk, tmpl.atk),
                                 ("DEF", dfn, tmpl.defense), ("Speed", spd, tmpl.speed)):
            if abs(want - got) > spec.RAW_TOLERANCE:
                raise ValueError(
                    f"module registry: {module} raw Elite L1 {label} drifted from the locked "
                    f"MOD-005 value: expected {want}, got {got}"
                )

    # --- checks 7 + 8 + 9 + 10: skill packages, targeting, cooldowns, payload
    for module, slots in spec.SKILLS.items():
        compiled = {s.key: s for s in _SKILLSETS[module]}
        for slot, expected_fields in slots.items():
            skill = compiled[slot]
            if skill.cooldown != spec.LOCKED_COOLDOWN:            # check 9
                raise ValueError(
                    f"module registry: {module}.{slot} cooldown drifted: "
                    f"expected {spec.LOCKED_COOLDOWN}, got {skill.cooldown}"
                )
            if not skill.target_rule:                             # check 8
                raise ValueError(f"module registry: {module}.{slot} has no targeting rule")
            for field, want in expected_fields.items():           # check 7
                got = getattr(skill, field)
                same = (abs(want - got) <= 1e-9
                        if isinstance(want, (int, float)) and not isinstance(want, bool)
                        and isinstance(got, (int, float)) and not isinstance(got, bool)
                        else want == got)
                if not same:
                    raise ValueError(
                        f"module registry: {module}.{slot}.{field} drifted from its locked "
                        f"MOD-007..017 definition: expected {want!r}, got {got!r}"
                    )
            # check 10: the payload must actually do something implemented
            has_payload = (skill.damage_mult > 0 or skill.heal_mult > 0
                           or skill.shield_kind is not None or skill.hot_total_mult > 0
                           or skill.applies_dot or skill.applies_taunt or skill.applies_cc
                           or skill.atk_buff or skill.def_buff or skill.def_debuff)
            if not has_payload:
                raise ValueError(f"module registry: {module}.{slot} has an empty payload")

    # --- VAL-004 locked defaults. VAL-004's validation list demands "Wrong
    # default tick cap fails" and "Wrong worker default fails"; the proof
    # measured both slipping through (4 of the 6 seeded defects were caught).
    # Same guard, same standing ruling as the other MOD-020 checks.
    from .config import (BASIC_ATTACK_MULT, BUFF_PCT, BUFF_DURATION,
                         DOT_MULT, DOT_DURATION)

    locked = [
        ("DoT tick multiplier", DOT_MULT, spec.LOCKED_DOT_MULT),
        ("DoT duration", DOT_DURATION, spec.LOCKED_DOT_DURATION),
        ("default max_ticks", DEFAULT_MAX_TICKS, spec.LOCKED_MAX_TICKS),
        ("default workers", DEFAULT_WORKERS, spec.LOCKED_WORKER_DEFAULT),
        ("basic attack multiplier", BASIC_ATTACK_MULT, spec.LOCKED_BASIC_MULT),
        ("generic stat magnitude", BUFF_PCT, spec.GENERIC_STAT_PCT),
        ("generic stat duration", BUFF_DURATION, spec.GENERIC_STAT_DURATION),
    ]
    # fast_packet_runner declares its own tick cap and imports FROM this module,
    # so importing it here would be a cycle. Check it through sys.modules when
    # it is loaded — which it always is by the time a fast run validates, and
    # the two caps drifting apart is precisely the defect worth catching.
    fast_runner = sys.modules.get(f"{__package__}.fast_packet_runner")
    if fast_runner is not None:
        locked.append(("fast runner default max_ticks",
                       fast_runner.DEFAULT_MAX_TICKS, spec.LOCKED_MAX_TICKS))

    for label, actual, expected in locked:
        if abs(actual - expected) > 1e-9:
            raise ValueError(
                f"module registry: {label} drifted from its locked VAL-004 "
                f"value: expected {expected}, got {actual}"
            )


def structural_combat_config() -> dict:
    """Rule-defining pool/formation structure, shared by every runner's
    combat_hash (config_provenance.combat_config consumes it)."""
    return {
        "active_modules": ACTIVE_MODULES,
        "inactive_defined_modules": [],
        "pure_duplicate_control_modules": PURE_DUPLICATE_CONTROL_MODULES,
        "formation_slots": FORMATION_SLOTS,
        "role_slot_priorities": ROLE_SLOT_PRIORITIES,
        "role_assignment_order": ROLE_ASSIGNMENT_ORDER,
    }


def config_snapshot(max_ticks: int = DEFAULT_MAX_TICKS) -> dict:
    combat = combat_config(max_ticks, structural_combat_config())
    return {
        "source_version_label": SOURCE_VERSION_LABEL,
        "code_version_label": CODE_VERSION_LABEL,
        "tick_cap": max_ticks,
        "team_a_default": "defender",
        "team_b_default": "attacker",
        "attacker_side": ATTACKER_SIDE,
        "defender_side": DEFENDER_SIDE,
        "power_level_tiebreaker_active": False,
        "power_level_note": "Power Level formula is deferred; current engine uses accumulator, Speed, then Team A priority.",
        "combat": combat,
        "combat_hash": combat_hash_of(combat),
        "row_hash_semantics": "battle rows and run summaries carry combat_hash (rule-defining values only; OUT-006 5a ruling 2026-07-16)",
        "provenance": provenance(),
    }


def snapshot_hash(snapshot: dict) -> str:
    # Full-snapshot hash minus volatile provenance (git/timestamp) so
    # identical settings hash identically across sessions and commits.
    return config_hash_of(snapshot)


def write_config_snapshot(output_dir: Path, max_ticks: int = DEFAULT_MAX_TICKS) -> str:
    """Write the receipt files; return the COMBAT hash for row stamping."""
    snapshot = config_snapshot(max_ticks=max_ticks)
    digest = snapshot_hash(snapshot)
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "config_snapshot.json").write_text(json.dumps(snapshot, indent=2))
    (output_dir / "config_snapshot_hash.txt").write_text(digest + "\n")
    (output_dir / "combat_hash.txt").write_text(snapshot["combat_hash"] + "\n")
    return snapshot["combat_hash"]


def git_diff_summary() -> str:
    try:
        status = subprocess.run(["git", "status", "--short"], cwd=Path(__file__).resolve().parents[2], text=True, encoding='utf-8', capture_output=True, check=False)
        diff = subprocess.run(
            ["git", "diff", "--", "codebase/README.md", "codebase/idle_hero_sim"],
            cwd=Path(__file__).resolve().parents[2],
            text=True,
            encoding='utf-8',
            capture_output=True,
            check=False,
        )
    except OSError as exc:
        return f"Git summary unavailable: {exc}\n"
    return "\n".join(
        [
            "Git status --short:",
            status.stdout.strip() or "(clean)",
            "",
            "Git diff -- codebase/README.md codebase/idle_hero_sim:",
            diff.stdout.strip() or "(no tracked diff)",
            "",
        ]
    )


def write_output_schema_catalog(output_dir: Path):
    rows = []
    for name in TEAM_FIELDS:
        rows.append({"file_type": "team_catalog", "field": name, "description": "Team catalog field"})
    for name in BATTLE_FIELDS:
        rows.append({"file_type": "battle_rows", "field": name, "description": "Aggregate battle summary field"})
    for name in UNIT_METRIC_FIELDS:
        rows.append({"file_type": "unit_metrics", "field": name, "description": "One row per unit per battle"})
    rows.extend(
        [
            {"file_type": "config_snapshot", "field": "source_version_label", "description": "Grouped source doc label"},
            {"file_type": "config_snapshot", "field": "code_version_label", "description": "Simulator reporting label"},
            {"file_type": "run_manifest", "field": "commands", "description": "Runner invocation and scope"},
        ]
    )
    write_csv(output_dir / "output_schema_catalog.csv", rows, ["file_type", "field", "description"])


def run_dry(output_dir: Path):
    output_dir.mkdir(parents=True, exist_ok=True)
    write_csv(
        output_dir / "dry_run_counts.csv",
        count_rows(),
        ["packet_name", "team_size", "legal_team_count", "expected_rows", "includes_mirrors", "normal_packet"],
    )
    for size in range(1, 6):
        write_csv(output_dir / f"dry_run_team_catalog_{size}v{size}.csv", team_catalog_rows(legal_teams(size)), TEAM_FIELDS)
    if PURE_DUPLICATE_CONTROL_MODULES:
        write_csv(output_dir / "dry_run_control_team.csv", team_catalog_rows([pure_duplicate_control_team()]), TEAM_FIELDS)
    write_formation_examples(output_dir)
    write_output_schema_catalog(output_dir)


MODULE_SUMMARY_FIELDS = [
    "module",
    "role",
    "hp_pct",
    "atk_pct",
    "def_pct",
    "speed_pct",
    "active",
]


def module_summary_rows() -> list[dict]:
    active = set(ACTIVE_MODULES)
    rows = []
    for module, (role, hp_pct, atk_pct, def_pct, speed_pct) in MODULE_PCTS.items():
        rows.append(
            {
                "module": module,
                "role": role,
                "hp_pct": hp_pct,
                "atk_pct": atk_pct,
                "def_pct": def_pct,
                "speed_pct": speed_pct,
                "active": int(module in active),
            }
        )
    return rows


def formation_example_teams() -> list[TeamSpec]:
    from .config import VALIDATION_FIXTURES
    if not VALIDATION_FIXTURES:
        by_role = {role: [n for n in ACTIVE_MODULES if make_template(n).role == role] for role in ROLE_ASSIGNMENT_ORDER}
        t,d,s = (by_role[role] for role in ('Tank','DPS','Support'))
        return [TeamSpec('example_normal_1T_2D_2S',tuple(t[:1]+d[:2]+s[:2]),5),
                TeamSpec('example_no_tank',tuple(d[:3]+s[:2]),5),
                TeamSpec('example_all_dps',tuple(d),5),
                TeamSpec('example_all_support',tuple(s),5)]
    return [
        pure_duplicate_control_team(),
        TeamSpec(
            "example_normal_1T_2D_2S",
            ("Basic Tank", "Basic DPS", "Single-Target Burst DPS", "Basic Support", "High-ATK Healer"),
            5,
        ),
        TeamSpec(
            "example_no_tank",
            ("Basic DPS", "Single-Target Burst DPS", "Speed DPS", "Basic Support", "High-ATK Healer"),
            5,
        ),
        TeamSpec(
            "example_all_dps",
            ("Basic DPS", "Single-Target Burst DPS", "Speed DPS", "Basic DPS", "Single-Target Burst DPS"),
            5,
        ),
        TeamSpec(
            "example_all_support",
            ("Basic Support", "High-ATK Healer", "Shield/HoT Support", "Basic Support", "High-ATK Healer"),
            5,
        ),
    ]


FORMATION_EXAMPLE_FIELDS = [
    "example_id",
    "module_index",
    "module",
    "role",
    "row",
    "lane",
    "slot",
]


def formation_example_rows() -> list[dict]:
    rows = []
    for team in formation_example_teams():
        for idx, (module, role, (row, lane)) in enumerate(zip(team.modules, team.roles, team.formation_slots), start=1):
            rows.append(
                {
                    "example_id": team.team_id,
                    "module_index": idx,
                    "module": module,
                    "role": role,
                    "row": row,
                    "lane": lane,
                    "slot": f"{row}:{lane}",
                }
            )
    return rows


def write_formation_examples(output_dir: Path):
    write_csv(output_dir / "formation_examples.csv", formation_example_rows(), FORMATION_EXAMPLE_FIELDS)
    write_csv(output_dir / "module_summary.csv", module_summary_rows(), MODULE_SUMMARY_FIELDS)


def smoke_pairs() -> list[tuple[str, TeamSpec, TeamSpec]]:
    one = legal_teams(1)
    two = legal_teams(2)
    five = legal_teams(5)
    from .config import VALIDATION_FIXTURES
    if not VALIDATION_FIXTURES:
        return [('smoke_1v1',one[0],one[0]),('smoke_1v1',one[1],one[0]),
                ('smoke_2v2',two[0],two[1]),('smoke_2v2',two[1],two[0]),
                ('smoke_5v5',five[0],five[-1]),('smoke_5v5',five[-1],five[0])]
    control = pure_duplicate_control_team()
    return [
        ("smoke_1v1", one[0], one[0]),
        ("smoke_1v1", one[1], one[0]),
        ("smoke_2v2", two[0], two[1]),
        ("smoke_2v2", two[1], two[0]),
        ("smoke_5v5_control", control, five[0]),
        ("smoke_5v5_control", five[0], control),
    ]


def run_smoke(output_dir: Path, max_rows: int = 20):
    output_dir.mkdir(parents=True, exist_ok=True)
    validate_module_registry()  # MOD-020 (ruled 16a)
    config_hash = write_config_snapshot(output_dir)
    rows = []
    unit_rows = []
    flagged = []
    for idx, (packet, defender, attacker) in enumerate(smoke_pairs()[:max_rows], start=1):
        row, battle_unit_rows = run_battle(packet, idx, defender, attacker, config_hash)
        rows.append(row)
        unit_rows.extend(battle_unit_rows)
        if row["tick_cap_reached"]:
            flagged.append(row)
    write_csv(output_dir / "smoke_test_battles.csv", rows, BATTLE_FIELDS)
    write_csv(output_dir / "smoke_unit_metrics.csv", unit_rows, UNIT_METRIC_FIELDS)
    from .roster_execution import write_smoke_seeds
    write_smoke_seeds(output_dir,rows,DEFAULT_MAX_TICKS)
    with (output_dir / "smoke_flagged_replays.jsonl").open("w") as handle:
        for row in flagged[:max_rows]:
            handle.write(json.dumps(row) + "\n")
    (output_dir / "smoke_test_summary.md").write_text(
        "\n".join(
            [
                "# Smoke Test Summary",
                "",
                f"Rows run: {len(rows)}",
                f"Maximum allowed by task: {max_rows}",
                "Scope: runner wiring only; not balance evidence.",
                f"Tick-cap rows: {sum(int(row['tick_cap_reached']) for row in rows)}",
                f"Attacker clears: {sum(1 for row in rows if row['raw_outcome'] == 'team_a_eliminated')}",
                f"Defender holds: {sum(1 for row in rows if row['raw_outcome'] != 'team_a_eliminated')}",
            ]
        )
        + "\n"
    )


def packet_teams(packet: str) -> list[TeamSpec]:
    if packet == "control_vs_field":
        require_fixture_mode("generic duplicate control")
    if packet == "control_vs_field":
        return legal_teams(5)
    if packet.endswith("v" + packet[0]) and packet[0].isdigit():
        return legal_teams(int(packet[0]))
    raise ValueError(f"Unknown packet: {packet}")


def packet_pairs(packet: str, shard_start: int | None = None, shard_end: int | None = None) -> Iterable[tuple[int, TeamSpec, TeamSpec]]:
    teams = packet_teams(packet)
    start = 0 if shard_start is None else shard_start
    end = len(teams) if shard_end is None else shard_end
    if start < 0 or end < start or end > len(teams):
        raise ValueError(f"Invalid shard range {start}:{end} for {len(teams)} defender teams")

    if packet == "control_vs_field":
        control = pure_duplicate_control_team()
        battle_index = start * 2 + 1
        for field in teams[start:end]:
            yield battle_index, control, field
            battle_index += 1
            yield battle_index, field, control
            battle_index += 1
        return

    battle_index = start * len(teams) + 1
    for defender in teams[start:end]:
        for attacker in teams:
            yield battle_index, defender, attacker
            battle_index += 1


def existing_battle_indexes(path: Path) -> set[int]:
    if not path.exists():
        return set()
    with path.open(newline="") as handle:
        return {int(row["battle_index"]) for row in csv.DictReader(handle) if row.get("battle_index")}


def append_rows(path: Path, rows: Iterable[dict], fields: list[str], resume: bool):
    if fields is BATTLE_FIELDS:
        # typed battle-row rendering (Cody ruling 2026-07-20; see write_csv)
        from .binary_unit_metrics import coerce_battle_row_types
        rows = [coerce_battle_row_types(dict(row)) for row in rows]
    path.parent.mkdir(parents=True, exist_ok=True)
    write_header = not path.exists() or not resume
    mode = "a" if resume else "w"
    with path.open(mode, newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        if write_header:
            writer.writeheader()
        for row in rows:
            writer.writerow(row)


def append_battle_rows(path: Path, rows: Iterable[dict], resume: bool):
    append_rows(path, rows, BATTLE_FIELDS, resume)


def append_row_batch(path: Path, rows: list[dict], fields: list[str], append: bool):
    if not rows:
        return
    if fields is BATTLE_FIELDS:
        # typed battle-row rendering (Cody ruling 2026-07-20; see write_csv)
        from .binary_unit_metrics import coerce_battle_row_types
        rows = [coerce_battle_row_types(dict(row)) for row in rows]
    path.parent.mkdir(parents=True, exist_ok=True)
    write_header = not append or not path.exists()
    mode = "a" if append else "w"
    with path.open(mode, newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        if write_header:
            writer.writeheader()
        writer.writerows(rows)


def battle_tasks(
    packet: str,
    config_hash: str,
    skipped: set[int],
    shard_start: int | None = None,
    shard_end: int | None = None,
    max_rows: int | None = None,
    emit_unit_metrics: bool = False,
    max_ticks: int = DEFAULT_MAX_TICKS,
) -> Iterable[BattleTask]:
    yielded = 0
    for battle_index, defender, attacker in packet_pairs(packet, shard_start, shard_end):
        if battle_index in skipped:
            continue
        yield BattleTask(packet, battle_index, defender, attacker, config_hash, emit_unit_metrics, max_ticks)
        yielded += 1
        if max_rows is not None and yielded >= max_rows:
            break


def run_battle_tasks(tasks: Iterable[BattleTask], workers: int, chunksize: int) -> Iterable[tuple[dict, list[dict]]]:
    if workers <= 1:
        for task in tasks:
            yield run_battle_task(task)
        return

    with mp.Pool(processes=workers) as pool:
        yield from pool.imap(run_battle_task, tasks, chunksize=chunksize)


def run_packet(
    output_dir: Path,
    packet: str,
    shard_start: int | None = None,
    shard_end: int | None = None,
    resume: bool = False,
    max_rows: int | None = None,
    emit_unit_metrics: bool = False,
    workers: int = DEFAULT_WORKERS,
    batch_size: int = 1000,
    progress_every: int = 1000,
    max_ticks: int = DEFAULT_MAX_TICKS,
    allow_large_run: bool = False,
    max_flagged_replays: int = DEFAULT_MAX_FLAGGED_REPLAYS,
):
    if workers < 1:
        raise ValueError("workers must be >= 1")
    if batch_size < 1:
        raise ValueError("batch_size must be >= 1")
    if progress_every < 0:
        raise ValueError("progress_every must be >= 0")
    validate_module_registry()  # MOD-020 (ruled 16a)
    guard_large_run(len(packet_teams(packet)) ** 2, allow_large_run)  # PKT-022 (ruled F1)
    candidate_snapshot = config_snapshot(max_ticks=max_ticks)
    candidate_hash = snapshot_hash(candidate_snapshot)
    if resume:
        # PKT-017 (ruled F2, 2026-07-16): resume must verify the stored
        # config hash and must never overwrite the stored snapshot.
        stored_hash_path = output_dir / "config_snapshot_hash.txt"
        stored_hash = stored_hash_path.read_text().strip() if stored_hash_path.exists() else None
        if stored_hash is not None and stored_hash != candidate_hash:
            raise ValueError("resume refused (PKT-017): existing config hash does not match requested config")
        combat_hash_path = output_dir / "combat_hash.txt"
        if stored_hash is not None and combat_hash_path.exists():
            config_hash = combat_hash_path.read_text().strip()
        else:
            config_hash = write_config_snapshot(output_dir, max_ticks=max_ticks)
    else:
        config_hash = write_config_snapshot(output_dir, max_ticks=max_ticks)
    write_csv(output_dir / f"packet_{packet}_team_catalog.csv", team_catalog_rows(packet_teams(packet)), TEAM_FIELDS)
    write_csv(output_dir / f"packet_{packet}_module_summary.csv", module_summary_rows(), MODULE_SUMMARY_FIELDS)
    output_path = output_dir / f"packet_{packet}_battles.csv"
    skipped = existing_battle_indexes(output_path) if resume else set()
    # F7f: planned row count for the integrity check, derived from the SAME
    # pair generator the task stream uses (no drift).
    planned_rows = sum(1 for battle_index, _, _ in packet_pairs(packet, shard_start, shard_end) if battle_index not in skipped)
    if max_rows is not None:
        planned_rows = min(planned_rows, max_rows)
    task_iter = battle_tasks(
        packet,
        config_hash,
        skipped,
        shard_start=shard_start,
        shard_end=shard_end,
        max_rows=max_rows,
        emit_unit_metrics=emit_unit_metrics,
        max_ticks=max_ticks,
    )
    started = time.perf_counter()
    rows_written = 0
    unit_metric_rows_written = 0
    tick_cap_rows = 0
    battle_batch: list[dict] = []
    unit_batch: list[dict] = []
    battle_append = resume
    unit_append = resume
    chunksize = max(1, min(batch_size, 100))
    unit_path = output_dir / f"packet_{packet}_unit_metrics.csv"
    replay_path = output_dir / f"packet_{packet}_flagged_replays.jsonl"

    with FlaggedReplayWriter(replay_path, cap=max_flagged_replays, resume=resume) as replay_writer:
        for row, battle_unit_rows in run_battle_tasks(task_iter, workers=workers, chunksize=chunksize):
            battle_batch.append(row)
            rows_written += 1
            if emit_unit_metrics:
                unit_batch.extend(battle_unit_rows)
                unit_metric_rows_written += len(battle_unit_rows)
            if row["tick_cap_reached"]:
                replay_writer.write(row, reason="tick_cap")
                tick_cap_rows += 1

            if len(battle_batch) >= batch_size:
                append_row_batch(output_path, battle_batch, BATTLE_FIELDS, append=battle_append)
                battle_append = True
                battle_batch.clear()
                if emit_unit_metrics:
                    append_row_batch(unit_path, unit_batch, UNIT_METRIC_FIELDS, append=unit_append)
                    unit_append = True
                    unit_batch.clear()

            if progress_every and rows_written % progress_every == 0:
                elapsed = max(time.perf_counter() - started, 1e-9)
                rate = rows_written / elapsed
                print(
                    f"[packet_runner] {packet}: {rows_written} rows in {elapsed:.1f}s ({rate:.1f} rows/s)",
                    file=sys.stderr,
                    flush=True,
                )

        append_row_batch(output_path, battle_batch, BATTLE_FIELDS, append=battle_append)
        if emit_unit_metrics:
            append_row_batch(unit_path, unit_batch, UNIT_METRIC_FIELDS, append=unit_append)

    elapsed_seconds = time.perf_counter() - started
    summary = {
        "packet": packet,
        "rows_written": rows_written,
        "rows_skipped_by_resume": len(skipped),
        "unit_metrics_emitted": emit_unit_metrics,
        "unit_metric_rows_written": unit_metric_rows_written,
        "tick_cap_rows": tick_cap_rows,
        "workers": workers,
        "batch_size": batch_size,
        "progress_every": progress_every,
        "elapsed_seconds": round(elapsed_seconds, 6),
        "rows_per_second": round(rows_written / elapsed_seconds, 6) if elapsed_seconds > 0 else None,
        **replay_writer.summary(),
    }
    # F7f shared wrapper: integrity + GREEN/YELLOW/RED status; A4 capped runs
    # are labeled NOT BALANCE EVIDENCE; A5 schema catalog from the writers'
    # own field lists.
    write_run_reports(
        output_dir,
        packet,
        mode="reference runner (Mode 3 battle rows)",
        expected_rows=planned_rows,
        rows_written=rows_written,
        combat_hash=config_hash,
        config_hash=candidate_hash,
        capped=max_rows is not None,
        tick_cap_rows=tick_cap_rows,
        extra=replay_writer.summary(),
    )
    catalog_tables = {
        f"packet_{packet}_battles.csv": BATTLE_FIELDS,
        f"packet_{packet}_team_catalog.csv": TEAM_FIELDS,
        f"packet_{packet}_module_summary.csv": MODULE_SUMMARY_FIELDS,
        f"packet_{packet}_flagged_replays.jsonl": ["flag_reason"] + BATTLE_FIELDS,
    }
    if emit_unit_metrics:
        catalog_tables[f"packet_{packet}_unit_metrics.csv"] = UNIT_METRIC_FIELDS
    write_schema_catalog(output_dir, catalog_tables, mode="reference runner (Mode 3 battle rows)")
    from .roster_execution import write_row_seeds
    write_row_seeds(output_dir,packet,max_ticks)
    return summary


def write_manifest(
    output_dir: Path,
    mode: str,
    packet: str | None = None,
    shard_start: int | None = None,
    shard_end: int | None = None,
    resume: bool = False,
    max_rows: int | None = None,
    emit_unit_metrics: bool = False,
    workers: int = DEFAULT_WORKERS,
    batch_size: int = 1000,
    progress_every: int = 1000,
):
    packet_mode = mode == "run-packet"
    packet_lines = []
    if packet_mode:
        packet_lines = [
            "Packet execution mode: Yes",
            f"Packet name: {packet}",
            f"Shard range: {shard_start if shard_start is not None else ''}:{shard_end if shard_end is not None else ''}",
            f"Resume enabled: {resume}",
            f"Max rows: {max_rows if max_rows is not None else ''}",
            f"Unit metrics emitted: {emit_unit_metrics}",
            f"Workers: {workers}",
            f"Batch size: {batch_size}",
            f"Progress every rows: {progress_every}",
        ]
    else:
        packet_lines = [
            "Packet execution mode: No",
            "Full packet suite run: No",
            f"Unit metrics emitted: {mode == 'smoke'}",
        ]
    (output_dir / "run_manifest.md").write_text(
        "\n".join(
            [
                "# Packet Runner Validation Manifest",
                "",
                f"Generated UTC: {datetime.now(timezone.utc).isoformat()}",
                f"Mode: {mode}",
                f"Source version label: {SOURCE_VERSION_LABEL}",
                f"Code version label: {CODE_VERSION_LABEL}",
                "Team A default: Defender",
                "Team B default: Attacker",
                *packet_lines,
                "old_results_optional inspected: No",
                "Power Level tiebreaking: Not active; formula deferred.",
                "Shard/resume support: packet run mode supports defender-team index ranges and resume by battle_index.",
                "Parallel execution: run-packet mode uses ordered independent battle tasks when --workers is greater than 1.",
            ]
        )
        + "\n"
    )


def write_runner_reports(output_dir: Path, mode: str, packet_summary: dict | None = None):
    # A1/F7f (ruled 2026-07-16): on run-packet the SHARED wrapper
    # (run_reports.write_run_reports) writes the real integrity summary and
    # technical_run_status.md from objective checks; the static templates
    # below would clobber them, so they only serve dry-run/smoke now.
    if mode == "run-packet":
        return
    (output_dir / "screening_output_notes.md").write_text(
        "\n".join(
            [
                "# Screening Output Notes",
                "",
                "- Default broad packet output is screening-oriented: battle rows, config snapshot/hash, run summary, team summary, module summary, and tick-cap flagged JSONL.",
                "- Unit metrics remain opt-in with --emit-unit-metrics to avoid large default outputs.",
                "- Dry-run output includes row counts, team catalogs, formation examples, module summary, and schema catalog.",
                "- This output uses the current BALANCE-001 configuration: 11 active modules, ATK weight 18, Fast Taunt Tank damage 70%/70%/90%, and the unchanged active DoT DPS kit; target rules and effect durations remain registry-locked.",
            ]
        )
        + "\n"
    )
    (output_dir / "packet_integrity_summary.md").write_text(
        "\n".join(
            [
                "# Packet Integrity Summary",
                "",
                f"- Active module count: {len(ACTIVE_MODULES)}",
                f"- Active modules: {', '.join(ACTIVE_MODULES)}",
                "- Inactive preserved definitions: none; all eleven defined modules are active.",
                "- Smoke rows are wiring checks only and are not balance evidence.",
                "- Unit metrics are exported from existing Metrics counters; no new combat behavior was added.",
                "- run-packet unit metrics are opt-in with --emit-unit-metrics to avoid unexpectedly large CSVs on full packets.",
                "- Power Level tiebreaking is not active because the formula is deferred in source docs.",
                "- Role-aware formation assignment is a packet-runner policy because the source docs require fixed occupied positions but do not define this exact role priority ordering.",
                "- Full packet execution, rollups, changed-matchups-only comparisons, and dominance/oppression follow-ups require separate approval.",
                "- JSONL output is intentionally limited to flagged/sample replay summaries, not one file per battle.",
            ]
        )
        + "\n"
    )
    if mode == "run-packet":
        recommendation_lines = [
            "# Technical Run Status",
            "",
            "Packet execution summary:",
            f"- Packet: {packet_summary.get('packet') if packet_summary else ''}",
            f"- Rows written: {packet_summary.get('rows_written') if packet_summary else ''}",
            f"- Rows skipped by resume: {packet_summary.get('rows_skipped_by_resume') if packet_summary else ''}",
            f"- Unit metrics emitted: {packet_summary.get('unit_metrics_emitted') if packet_summary else ''}",
            f"- Workers: {packet_summary.get('workers') if packet_summary else ''}",
            f"- Elapsed seconds: {packet_summary.get('elapsed_seconds') if packet_summary else ''}",
            f"- Rows per second: {packet_summary.get('rows_per_second') if packet_summary else ''}",
            "",
            "Technical status is limited to runner execution and integrity signals. This file is not a balance or design recommendation.",
        ]
    else:
        recommendation_lines = [
            "# Technical Run Status",
            "",
            "Dry-run/smoke status only. This file is not a balance or design recommendation.",
            "",
            "Validation must pass separately before any packet output is treated as current.",
        ]
    (output_dir / "technical_run_status.md").write_text(
        "\n".join(recommendation_lines)
        + "\n"
    )


def main(argv: list[str] | None = None):
    parser = argparse.ArgumentParser(description="Idle Hero Step 4 packet runner/reporting layer")
    parser.add_argument("--mode", choices=["dry-run", "smoke", "run-packet"], required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--max-smoke-rows", type=int, default=20)
    parser.add_argument("--packet", choices=["1v1", "2v2", "3v3", "4v4", "5v5", "control_vs_field"])
    parser.add_argument("--shard-start", type=int)
    parser.add_argument("--shard-end", type=int)
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--max-rows", type=int)
    parser.add_argument("--emit-unit-metrics", action="store_true")
    parser.add_argument("--workers", type=int, default=DEFAULT_WORKERS, help="Ordered worker processes for independent packet battles")
    parser.add_argument("--batch-size", type=int, default=1000, help="Rows to buffer before writing CSV/JSONL batches")
    parser.add_argument("--max-ticks", type=int, default=DEFAULT_MAX_TICKS, help="Tick cap (LOOP-002: default 500; 1000 is the diagnostic/parity override)")
    parser.add_argument("--allow-large-run", action="store_true", help="Explicitly permit runs above the PKT-022 large-run row threshold")
    parser.add_argument("--progress-every", type=int, default=1000, help="Print progress every N written rows; 0 disables progress")
    parser.add_argument("--max-flagged-replays", type=int, default=DEFAULT_MAX_FLAGGED_REPLAYS, help="Cap on flagged replay rows written (F9); 0 = unlimited")
    args = parser.parse_args(argv)

    args.output_dir.mkdir(parents=True, exist_ok=True)
    write_config_snapshot(args.output_dir)
    summary = None
    if args.mode == "dry-run":
        run_dry(args.output_dir)
    elif args.mode == "smoke":
        run_smoke(args.output_dir, max_rows=args.max_smoke_rows)
    elif args.mode == "run-packet":
        if not args.packet:
            raise SystemExit("--packet is required for run-packet mode")
        summary = run_packet(
            args.output_dir,
            args.packet,
            shard_start=args.shard_start,
            shard_end=args.shard_end,
            resume=args.resume,
            max_rows=args.max_rows,
            emit_unit_metrics=args.emit_unit_metrics,
            workers=args.workers,
            batch_size=args.batch_size,
            progress_every=args.progress_every,
            max_ticks=args.max_ticks,
            allow_large_run=args.allow_large_run,
            max_flagged_replays=args.max_flagged_replays,
        )
        (args.output_dir / f"packet_{args.packet}_run_summary.json").write_text(json.dumps(summary, indent=2))
    write_manifest(
        args.output_dir,
        args.mode,
        packet=args.packet,
        shard_start=args.shard_start,
        shard_end=args.shard_end,
        resume=args.resume,
        max_rows=args.max_rows,
        emit_unit_metrics=args.emit_unit_metrics,
        workers=args.workers,
        batch_size=args.batch_size,
        progress_every=args.progress_every,
    )
    write_runner_reports(args.output_dir, args.mode, packet_summary=summary)
    (args.output_dir / "code_diff_summary.md").write_text("# Code Diff Summary\n\n" + git_diff_summary(),encoding='utf-8')


if __name__ == "__main__":
    main()
