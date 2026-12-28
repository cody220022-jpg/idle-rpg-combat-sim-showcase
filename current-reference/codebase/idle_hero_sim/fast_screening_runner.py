from __future__ import annotations

import argparse
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
import csv
import json
from math import comb
import sys
import time
from pathlib import Path
from array import array
from dataclasses import dataclass
from functools import cached_property
from itertools import combinations

from .config import MODULE_PCTS, SCREENING_THRESHOLDS
from .fast_numba_core import (
    combined_team_workspace,
    fill_combined_team_workspace,
    numba_team_arrays,
    simulate_numba_screening_range,
    simulate_numba_screening_summary,
    stacked_screening_pools,
)
from .fast_numba_runner import (
    DEFAULT_WORKERS,
    NUMBA_SIM_VERSION,
    config_snapshot,
    packet_team_arrays,
    snapshot_hash,
    warm_numba,
)
from .fast_packet_runner import DEFAULT_MAX_TICKS
from .packet_runner import ACTIVE_MODULES, TEAM_FIELDS, guard_large_run, team_catalog_rows, validate_module_registry, write_csv
from .run_reports import write_run_reports, write_schema_catalog

SCREENING_SIM_VERSION = f"{NUMBA_SIM_VERSION}_screening_v001"
COMPACT_BATTLE_FIELDS = [
    "packet_name",
    "battle_index",
    "defender_team_id",
    "attacker_team_id",
    "raw_outcome",
    "raw_winner_side",
    "arena_outcome",
    "arena_winner_side",
    "tick_count",
    "tick_cap_reached",
    "defender_alive",
    "attacker_alive",
    "defender_hp_remaining",
    "attacker_hp_remaining",
    "defender_hp_remaining_pct",
    "attacker_hp_remaining_pct",
    "screening_flag_code",
]
TEAM_SUMMARY_FIELDS = [
    "packet_name",
    "team_id",
    "modules",
    "battles",
    "wins",
    "losses",
    "tick_cap_count",
    "win_rate",
    "average_ticks",
    # F7a (ruled 2026-07-16): restore the over-cut attack/defense split and
    # role_shell — appended so existing column positions are unchanged.
    "attack_wins",
    "attack_rows",
    "attack_win_rate",
    "defense_wins",
    "defense_rows",
    "defense_win_rate",
    "role_shell",
]
MODULE_SUMMARY_FIELDS = [
    "packet_name",
    "module_id",
    "team_count",
    "battle_rows_with_module",
    "wins_with_module",
    "win_rate_when_present",
    "tick_cap_rate_when_present",
    "average_ticks_when_present",
]
PROBLEM_FLAG_FIELDS = [
    "packet_name",
    "flag_type",
    "severity",
    "team_id",
    "evidence_metric",
    "evidence_value",
    "threshold",
    "recommended_followup",
]
TARGETED_FOLLOWUP_FIELDS = [
    "packet_name",
    "problem_team_id",
    "problem_team_modules",
    "problem_team_role_shell",
    "reason",
    "severity",
    "target_team_id",
    "target_team_modules",
    "target_team_role_shell",
    "target_reason",
    "battle_index",
    "recommended_packet",
    "recommended_diagnostic_mode",
]
# MATCHUP_OUTLIER_FIELDS DELETED 2026-07-16 (remediation item 12b, ruling
# item-11/F4 scope): the matchup_outliers.csv writer was removed long ago and
# the constant fed nothing. The outlier ACCUMULATION machinery
# (matchup_outlier_row / trim_outliers / add_outlier / outlier_followup_rows)
# stays - it feeds targeted-followup rows, which ARE written.
PERF_FIELDS = [
    "stage",
    "seconds",
    "rows",
    "rows_per_second",
    "notes",
]

# F6 (OUT-024, ruled 2026-07-16): threshold VALUES live in config.py
# (SCREENING_THRESHOLDS) and are recorded in every screening config snapshot;
# these module names remain the single in-runner read points.
DOMINANCE_WIN_RATE = SCREENING_THRESHOLDS["dominance_win_rate"]
UNDERPERFORM_WIN_RATE = SCREENING_THRESHOLDS["underperform_win_rate"]
STALL_TICK_CAP_RATE = SCREENING_THRESHOLDS["stall_tick_cap_rate"]
NO_COUNTER_RATE = SCREENING_THRESHOLDS["no_counter_rate"]
LOW_COUNTER_RATE = SCREENING_THRESHOLDS["low_counter_rate"]
OUTLIER_HP_MARGIN = SCREENING_THRESHOLDS["outlier_hp_margin"]
LONG_BATTLE_TICK_FACTOR = SCREENING_THRESHOLDS["long_battle_tick_factor"]
OUTLIER_OUTPUT_LIMIT = SCREENING_THRESHOLDS["outlier_output_limit"]
OUTLIER_TRIM_LIMIT = OUTLIER_OUTPUT_LIMIT * 2
PSEUDO_BENCHMARK_WARNING = "PERFORMANCE-ONLY. NOT BALANCE-VALID. USES DUPLICATED / RE-LABELED EXISTING MODULES."


@dataclass(frozen=True)
class PseudoBenchmarkModule:
    label: str
    base_module: str
    role: str
    is_duplicate: bool
    duplicate_sequence_index: int | None
    performance_only: bool = True


@dataclass(frozen=True)
class PseudoBenchmarkTeam:
    team_id: str
    modules: tuple[str, ...]
    pseudo_modules: tuple[str, ...]
    team_size: int
    is_control: bool = False

    @cached_property
    def roles(self) -> tuple[str, ...]:
        return tuple(MODULE_PCTS[module][0] for module in self.modules)

    @cached_property
    def role_shell(self) -> str:
        counts = {"Tank": 0, "DPS": 0, "Support": 0}
        for role in self.roles:
            counts[role] += 1
        return f"T{counts['Tank']}-D{counts['DPS']}-S{counts['Support']}"

    @cached_property
    def modules_label(self) -> str:
        return "|".join(self.pseudo_modules)

    @cached_property
    def roles_label(self) -> str:
        return "|".join(self.roles)

    @cached_property
    def formation_slots(self) -> tuple[tuple[str, str], ...]:
        from .packet_runner import assign_formation_slots

        return assign_formation_slots(self)

    @cached_property
    def formation_slots_label(self) -> str:
        return "|".join(f"{row}:{lane}" for row, lane in self.formation_slots)

    @cached_property
    def summary_modules(self) -> tuple[str, ...]:
        return self.pseudo_modules


PSEUDO_MODULE_COUNT_MIN = len(ACTIVE_MODULES)
PSEUDO_MODULE_COUNT_MAX = 19
PSEUDO_DUPLICATE_SPECS = (
    ("pseudo_duplicate_01_basic_dps", "Basic DPS"),
    ("pseudo_duplicate_02_basic_tank", "Basic Tank"),
    ("pseudo_duplicate_03_basic_support", "Basic Support"),
    ("pseudo_duplicate_04_single_target_burst_dps", "Single-Target Burst DPS"),
    ("pseudo_duplicate_05_def_shield_taunt_tank", "DEF Shield Taunt Tank"),
    ("pseudo_duplicate_06_high_atk_healer", "High-ATK Healer"),
    ("pseudo_duplicate_07_speed_dps", "Speed DPS"),
    ("pseudo_duplicate_08_hp_shield_tank", "HP Shield Tank"),
    ("pseudo_duplicate_09_shield_hot_support", "Shield/HoT Support"),
    ("pseudo_duplicate_10_basic_dps", "Basic DPS"),
)


def pseudo_module_registry() -> tuple[PseudoBenchmarkModule, ...]:
    originals = tuple(
        PseudoBenchmarkModule(
            label=base_module,
            base_module=base_module,
            role=MODULE_PCTS[base_module][0],
            is_duplicate=False,
            duplicate_sequence_index=None,
        )
        for base_module in ACTIVE_MODULES
    )
    duplicate_count = PSEUDO_MODULE_COUNT_MAX - len(originals)
    duplicates = tuple(
        PseudoBenchmarkModule(
            label=label,
            base_module=base_module,
            role=MODULE_PCTS[base_module][0],
            is_duplicate=True,
            duplicate_sequence_index=index,
        )
        for index, (label, base_module) in enumerate(
            PSEUDO_DUPLICATE_SPECS[:duplicate_count], start=1
        )
    )
    registry = originals + duplicates
    validate_pseudo_module_registry(registry)
    return registry


def validate_pseudo_module_registry(registry: tuple[PseudoBenchmarkModule, ...]) -> None:
    if len(registry) != PSEUDO_MODULE_COUNT_MAX:
        raise ValueError(f"pseudo module registry must contain exactly {PSEUDO_MODULE_COUNT_MAX} entries")
    if [module.base_module for module in registry[:PSEUDO_MODULE_COUNT_MIN]] != ACTIVE_MODULES:
        raise ValueError("pseudo module registry base entries must match ACTIVE_MODULES in order")
    labels = [module.label for module in registry]
    if len(set(labels)) != len(labels):
        raise ValueError("pseudo module registry contains duplicate pseudo IDs")
    base_counts: dict[str, int] = {}
    for module in registry:
        if module.base_module not in MODULE_PCTS:
            raise ValueError(f"unknown copied base module: {module.base_module}")
        if module.role != MODULE_PCTS[module.base_module][0]:
            raise ValueError(f"pseudo module role mismatch for {module.label}")
        if module.is_duplicate:
            if module.duplicate_sequence_index is None or module.label == module.base_module:
                raise ValueError(f"duplicate pseudo module lacks clear original mapping: {module.label}")
        elif module.duplicate_sequence_index is not None or module.label != module.base_module:
            raise ValueError(f"original pseudo registry entry is malformed: {module.label}")
        base_counts[module.base_module] = base_counts.get(module.base_module, 0) + 1
    duplicate_indexes = [module.duplicate_sequence_index for module in registry if module.is_duplicate]
    if duplicate_indexes != list(range(1, len(duplicate_indexes) + 1)):
        raise ValueError("duplicate pseudo module sequence indexes must be unique and contiguous")
    if any(count > 2 for count in base_counts.values()):
        raise ValueError("pseudo module registry contains a base module more than two times total")


def pseudo_module_metadata(module: PseudoBenchmarkModule) -> dict:
    return {
        "pseudo_id": module.label,
        "base_module": module.base_module,
        "role": module.role,
        "is_duplicate": module.is_duplicate,
        "duplicate_sequence_index": module.duplicate_sequence_index,
        "performance_only": module.performance_only,
    }


def pseudo_benchmark_modules(pseudo_module_count: int) -> list[PseudoBenchmarkModule]:
    if pseudo_module_count < PSEUDO_MODULE_COUNT_MIN or pseudo_module_count > PSEUDO_MODULE_COUNT_MAX:
        raise ValueError(
            f"pseudo_module_count must be {PSEUDO_MODULE_COUNT_MIN} through {PSEUDO_MODULE_COUNT_MAX}"
        )
    modules = list(pseudo_module_registry()[:pseudo_module_count])
    max_copies = 2
    base_counts = Counter(module.base_module for module in modules)
    if any(count > max_copies for count in base_counts.values()):
        raise ValueError(
            f"pseudo packet {pseudo_module_count} contains a base module more than {max_copies} times"
        )
    return modules


def pseudo_benchmark_teams(pseudo_module_count: int, team_size: int) -> list[PseudoBenchmarkTeam]:
    if team_size < 1 or team_size > 5:
        raise ValueError("team_size must be 1 through 5")
    pseudo_modules = pseudo_benchmark_modules(pseudo_module_count)
    if team_size > len(pseudo_modules):
        raise ValueError("team_size cannot exceed pseudo_module_count")
    teams = []
    for idx, selected in enumerate(combinations(pseudo_modules, team_size), start=1):
        teams.append(
            PseudoBenchmarkTeam(
                f"pseudo{pseudo_module_count}_{team_size}v{team_size}_T{idx:04d}",
                tuple(module.base_module for module in selected),
                tuple(module.label for module in selected),
                team_size,
            )
        )
    return teams


def pseudo_packet_name(pseudo_module_count: int, team_size: int) -> str:
    return f"pseudo{pseudo_module_count}_{team_size}v{team_size}"


def exact_pseudo_packet_name(pseudo_module_count: int, team_sizes: tuple[int, ...]) -> str:
    label = "_".join(f"{team_size}v{team_size}" for team_size in team_sizes)
    return f"pseudo{pseudo_module_count}_{label}"


def pseudo_benchmark_team_arrays(pseudo_module_count: int, team_size: int):
    teams = pseudo_benchmark_teams(pseudo_module_count, team_size)
    return teams, [numba_team_arrays(team) for team in teams]


def screening_team_arrays(packet: str, pseudo_module_count: int = 0, team_size: int = 5):
    if pseudo_module_count:
        return pseudo_benchmark_team_arrays(pseudo_module_count, team_size)
    return packet_team_arrays(packet)


def screening_team_catalog_path(output_dir: Path, packet: str) -> Path:
    return output_dir / f"packet_{packet}_team_catalog.csv"


def screening_config_snapshot(max_ticks: int, batch_size: int, compact_rows: bool) -> dict:
    snapshot = config_snapshot(max_ticks=max_ticks, workers=DEFAULT_WORKERS, batch_size=batch_size)
    snapshot["simulator_core"] = SCREENING_SIM_VERSION
    snapshot["output_mode"] = "screening"
    snapshot["compact_battle_results"] = compact_rows
    snapshot["full_diagnostic_rows_included"] = False
    snapshot["flagged_replay_jsonl_included"] = False
    # F6 (OUT-024): every screening threshold is part of the receipt (and thus
    # the config hash), so threshold changes can never masquerade as same-run.
    snapshot["screening_thresholds"] = dict(SCREENING_THRESHOLDS)
    return snapshot


def write_config_snapshot(output_dir: Path, max_ticks: int, batch_size: int, compact_rows: bool) -> str:
    """Write the receipt files; return the COMBAT hash for row stamping."""
    snapshot = screening_config_snapshot(max_ticks=max_ticks, batch_size=batch_size, compact_rows=compact_rows)
    digest = snapshot_hash(snapshot)
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "config_snapshot.json").write_text(json.dumps(snapshot, indent=2) + "\n")
    (output_dir / "config_snapshot_hash.txt").write_text(digest + "\n")
    (output_dir / "combat_hash.txt").write_text(snapshot["combat_hash"] + "\n")
    return snapshot["combat_hash"]


def append_value_batch(path: Path, rows: list[list], fields: list[str], append: bool) -> float:
    if not rows:
        return 0.0
    path.parent.mkdir(parents=True, exist_ok=True)
    started = time.perf_counter()
    write_header = not append or not path.exists()
    mode = "a" if append else "w"
    with path.open(mode, newline="") as handle:
        writer = csv.writer(handle)
        if write_header:
            writer.writerow(fields)
        writer.writerows(rows)
    return time.perf_counter() - started


def write_dict_csv(path: Path, rows: list[dict], fields: list[str]) -> float:
    started = time.perf_counter()
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
    return time.perf_counter() - started


def safe_rate(count: int, seconds: float) -> float:
    return round(count / seconds, 6) if seconds > 0 else 0.0


def pct(value: float, total: float) -> float:
    return round(value / total, 6) if total else 0.0


def avg(total: float, count: int) -> float:
    return round(total / count, 6) if count else 0.0


def outcome_from_alive(alive_a: int, alive_b: int) -> tuple[str, str, str, str, int]:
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
    arena_winner_side = "B" if raw_outcome == "team_a_eliminated" else "A"
    arena_outcome = "attacker_clear" if arena_winner_side == "B" else "defender_hold"
    return raw_outcome, raw_winner_side, arena_outcome, arena_winner_side, int(raw_outcome == "tick_cap_unresolved")


def compact_flag(tick_cap: int, tick: int, defender_hp_pct: float, attacker_hp_pct: float, max_ticks: int) -> str:
    flags = []
    if tick_cap:
        flags.append("TICK_CAP")
    if tick >= int(max_ticks * LONG_BATTLE_TICK_FACTOR):
        flags.append("LONG_BATTLE")
    if abs(defender_hp_pct - attacker_hp_pct) >= OUTLIER_HP_MARGIN:
        flags.append("EXTREME_HP_MARGIN")
    return "|".join(flags)


def better_example(current: int, candidate: int) -> int:
    if candidate == 0:
        return current
    if current == 0:
        return candidate
    return min(current, candidate)


def bit_count(value: int) -> int:
    return bin(value).count("1")


def sorted_bit_id_sample(bits: int, team_ids: list[str], limit: int = 5) -> str:
    values = []
    idx = 0
    remaining = bits
    while remaining and len(values) < limit:
        if remaining & 1:
            values.append(team_ids[idx])
        remaining >>= 1
        idx += 1
    return "|".join(values)


def first_bit_indexes(bits: int, limit: int = 3) -> list[int]:
    values = []
    idx = 0
    remaining = bits
    while remaining and len(values) < limit:
        if remaining & 1:
            values.append(idx)
        remaining >>= 1
        idx += 1
    return values


def outlier_sort_key(item: dict) -> tuple[float, int]:
    return (-float(item["severity"]), int(item["battle_index"]))


def trim_outliers(outliers: list[dict], limit: int = OUTLIER_OUTPUT_LIMIT) -> list[dict]:
    outliers.sort(key=outlier_sort_key)
    if len(outliers) > limit:
        del outliers[limit:]
    return outliers


class CompactScreeningSummary:
    def __init__(self, packet: str, teams: list, max_ticks: int):
        self.packet = packet
        self.teams = teams
        self.max_ticks = max_ticks
        self.team_ids = [team.team_id for team in teams]
        self.team_index = {team_id: idx for idx, team_id in enumerate(self.team_ids)}
        count = len(teams)
        self.total_battles = array("q", [0]) * count
        self.attack_battles = array("q", [0]) * count
        self.defense_battles = array("q", [0]) * count
        self.attack_wins = array("q", [0]) * count
        self.defense_wins = array("q", [0]) * count
        self.tick_cap_count = array("q", [0]) * count
        self.tick_sum = array("d", [0.0]) * count
        self.max_tick_count = array("q", [0]) * count
        self.hp_sum = array("d", [0.0]) * count
        self.win_hp_sum = array("d", [0.0]) * count
        self.win_count = array("q", [0]) * count
        self.loss_opp_hp_sum = array("d", [0.0]) * count
        self.loss_count = array("q", [0]) * count
        self.countering_bits = [0] * count
        self.beaten_bits = [0] * count
        self.lost_to_bits = [0] * count
        self.counter_rows = [array("q", [0]) * count for _ in range(count)]
        self.failed_counter_rows = [array("q", [0]) * count for _ in range(count)]
        self.tick_cap_matchups = [array("q", [0]) * count for _ in range(count)]
        self.rows_processed = 0
        self.tick_cap_rows = 0
        self.attacker_clears = 0
        self.defender_holds = 0
        self.global_tick_sum = 0.0
        self.outliers: list[dict] = []

    def add_outlier(self, compact_row: list, reason: str, severity: float):
        self.outliers.append(matchup_outlier_row(compact_row, reason, severity))
        if len(self.outliers) > OUTLIER_TRIM_LIMIT:
            trim_outliers(self.outliers)

    def update_team(
        self,
        team_idx: int,
        opponent_idx: int,
        role: str,
        won: bool,
        tick_cap: int,
        tick: int,
        hp: float,
        opponent_hp: float,
        battle_index: int,
    ):
        bit = 1 << opponent_idx
        self.total_battles[team_idx] += 1
        if role == "attack":
            self.attack_battles[team_idx] += 1
        else:
            self.defense_battles[team_idx] += 1
        if won:
            if role == "attack":
                self.attack_wins[team_idx] += 1
            else:
                self.defense_wins[team_idx] += 1
            self.win_hp_sum[team_idx] += hp
            self.win_count[team_idx] += 1
            self.beaten_bits[team_idx] |= bit
            self.failed_counter_rows[team_idx][opponent_idx] = better_example(self.failed_counter_rows[team_idx][opponent_idx], battle_index)
        else:
            self.loss_opp_hp_sum[team_idx] += opponent_hp
            self.loss_count[team_idx] += 1
            self.countering_bits[team_idx] |= bit
            self.lost_to_bits[team_idx] |= bit
            self.counter_rows[team_idx][opponent_idx] = better_example(self.counter_rows[team_idx][opponent_idx], battle_index)
        if tick_cap:
            self.tick_cap_matchups[team_idx][opponent_idx] = better_example(self.tick_cap_matchups[team_idx][opponent_idx], battle_index)
        self.tick_cap_count[team_idx] += tick_cap
        self.tick_sum[team_idx] += tick
        if tick > self.max_tick_count[team_idx]:
            self.max_tick_count[team_idx] = tick
        self.hp_sum[team_idx] += hp

    def add_battle(
        self,
        battle_index: int,
        defender_idx: int,
        attacker_idx: int,
        tick: int,
        tick_cap: int,
        hp_a: float,
        hp_b: float,
        hp_a_pct: float,
        hp_b_pct: float,
        defender_won: bool,
        attacker_won: bool,
        compact_row: list,
    ):
        self.update_team(defender_idx, attacker_idx, "defense", defender_won, tick_cap, tick, hp_a, hp_b, battle_index)
        self.update_team(attacker_idx, defender_idx, "attack", attacker_won, tick_cap, tick, hp_b, hp_a, battle_index)
        self.tick_cap_rows += tick_cap
        self.attacker_clears += int(attacker_won)
        self.defender_holds += int(defender_won)
        self.global_tick_sum += tick
        self.rows_processed += 1
        if tick_cap:
            self.add_outlier(compact_row, "tick_cap", 100.0)
        elif tick >= int(self.max_ticks * LONG_BATTLE_TICK_FACTOR):
            self.add_outlier(compact_row, "long_battle", tick / self.max_ticks * 80.0)
        elif abs(hp_a_pct - hp_b_pct) >= OUTLIER_HP_MARGIN:
            self.add_outlier(compact_row, "extreme_hp_margin", abs(hp_a_pct - hp_b_pct) * 60.0)

    def merge(self, other: "CompactScreeningSummary"):
        count = len(self.teams)
        for idx in range(count):
            self.total_battles[idx] += other.total_battles[idx]
            self.attack_battles[idx] += other.attack_battles[idx]
            self.defense_battles[idx] += other.defense_battles[idx]
            self.attack_wins[idx] += other.attack_wins[idx]
            self.defense_wins[idx] += other.defense_wins[idx]
            self.tick_cap_count[idx] += other.tick_cap_count[idx]
            self.tick_sum[idx] += other.tick_sum[idx]
            self.max_tick_count[idx] = max(self.max_tick_count[idx], other.max_tick_count[idx])
            self.hp_sum[idx] += other.hp_sum[idx]
            self.win_hp_sum[idx] += other.win_hp_sum[idx]
            self.win_count[idx] += other.win_count[idx]
            self.loss_opp_hp_sum[idx] += other.loss_opp_hp_sum[idx]
            self.loss_count[idx] += other.loss_count[idx]
            self.countering_bits[idx] |= other.countering_bits[idx]
            self.beaten_bits[idx] |= other.beaten_bits[idx]
            self.lost_to_bits[idx] |= other.lost_to_bits[idx]
            for opponent_idx in range(count):
                self.counter_rows[idx][opponent_idx] = better_example(self.counter_rows[idx][opponent_idx], other.counter_rows[idx][opponent_idx])
                self.failed_counter_rows[idx][opponent_idx] = better_example(self.failed_counter_rows[idx][opponent_idx], other.failed_counter_rows[idx][opponent_idx])
                self.tick_cap_matchups[idx][opponent_idx] = better_example(self.tick_cap_matchups[idx][opponent_idx], other.tick_cap_matchups[idx][opponent_idx])
        self.rows_processed += other.rows_processed
        self.tick_cap_rows += other.tick_cap_rows
        self.attacker_clears += other.attacker_clears
        self.defender_holds += other.defender_holds
        self.global_tick_sum += other.global_tick_sum
        self.outliers.extend(other.outliers)
        trim_outliers(self.outliers)

    def team_summary_rows(self) -> list[dict]:
        rows = []
        for idx, team in enumerate(self.teams):
            team_id = team.team_id
            total_wins = self.attack_wins[idx] + self.defense_wins[idx]
            total_losses = self.total_battles[idx] - total_wins
            rows.append(
                {
                    "packet_name": self.packet,
                    "team_id": team_id,
                    "modules": team.modules_label,
                    "battles": self.total_battles[idx],
                    "wins": total_wins,
                    "losses": total_losses,
                    "tick_cap_count": self.tick_cap_count[idx],
                    "win_rate": pct(total_wins, self.total_battles[idx]),
                    "average_ticks": avg(self.tick_sum[idx], self.total_battles[idx]),
                    "attack_wins": self.attack_wins[idx],
                    "attack_rows": self.attack_battles[idx],
                    "attack_win_rate": pct(self.attack_wins[idx], self.attack_battles[idx]),
                    "defense_wins": self.defense_wins[idx],
                    "defense_rows": self.defense_battles[idx],
                    "defense_win_rate": pct(self.defense_wins[idx], self.defense_battles[idx]),
                    "role_shell": team.role_shell,
                }
            )
        return rows

    def targeted_followup_rows(self, team_rows: list[dict], team_by_id: dict[str, object], outliers: list[dict]) -> list[dict]:
        rows = []
        flagged = [row for row in team_rows if row["recommended_followup"] != "none"]
        for row in sorted(flagged, key=lambda item: (-float(item["severity_score"]), item["team_id"])):
            team_id = row["team_id"]
            idx = self.team_index[team_id]
            targets: list[tuple[str, str, str]] = []
            for target_idx in first_bit_indexes(self.countering_bits[idx], 3):
                targets.append((self.team_ids[target_idx], "strongest_counter", str(self.counter_rows[idx][target_idx] or "")))
            for target_idx in first_bit_indexes(self.beaten_bits[idx], 3):
                targets.append((self.team_ids[target_idx], "failed_counter_or_near_miss", str(self.failed_counter_rows[idx][target_idx] or "")))
            tick_bits = 0
            for target_idx, battle_index in enumerate(self.tick_cap_matchups[idx]):
                if battle_index:
                    tick_bits |= 1 << target_idx
            for target_idx in first_bit_indexes(tick_bits, 3):
                targets.append((self.team_ids[target_idx], "tick_cap_stall_matchup", str(self.tick_cap_matchups[idx][target_idx] or "")))
            if not targets:
                targets.append(("", "team_level_review", ""))
            for target_id, target_reason, battle_index in targets[:6]:
                target = team_by_id.get(target_id)
                rows.append(
                    {
                        "packet_name": self.packet,
                        "problem_team_id": team_id,
                        "problem_team_modules": row["modules"],
                        "problem_team_role_shell": row["role_shell"],
                        "reason": row["recommended_followup"],
                        "severity": row["severity_score"],
                        "target_team_id": target_id,
                        "target_team_modules": target.modules_label if target else "",
                        "target_team_role_shell": target.role_shell if target else "",
                        "target_reason": target_reason,
                        "battle_index": battle_index,
                        "recommended_packet": self.packet,
                        "recommended_diagnostic_mode": "full-output targeted rerun",
                    }
                )
        rows.extend(outlier_followup_rows(self.packet, team_by_id, outliers))
        unique = {}
        for row in rows:
            key = (row["problem_team_id"], row["target_team_id"], row["battle_index"], row["target_reason"])
            unique.setdefault(key, row)
        return sorted(unique.values(), key=lambda item: (-float(item["severity"]), item["problem_team_id"], item["target_team_id"], str(item["battle_index"])))

    def relationship_entry_count(self) -> int:
        return (
            sum(bit_count(bits) for bits in self.countering_bits)
            + sum(bit_count(bits) for bits in self.beaten_bits)
            + sum(bit_count(bits) for bits in self.lost_to_bits)
            + sum(1 for matrix in (self.counter_rows, self.failed_counter_rows, self.tick_cap_matchups) for row in matrix for value in row if value)
        )


def blank_team_stats(team) -> dict:
    return {
        "team": team,
        "battles": 0,
        "wins": 0,
        "attack_battles": 0,
        "attack_wins": 0,
        "defense_battles": 0,
        "defense_wins": 0,
        "tick_cap_count": 0,
        "tick_sum": 0.0,
    }


def update_team_stats(
    stats: dict,
    role: str,
    team_id: str,
    opponent_id: str,
    won: bool,
    tick_cap: int,
    tick: int,
    hp: float,
    opponent_hp: float,
    battle_index: int,
):
    row = stats[team_id]
    row["battles"] += 1
    if role == "attack":
        row["attack_battles"] += 1
        if won:
            row["attack_wins"] += 1
    else:
        row["defense_battles"] += 1
        if won:
            row["defense_wins"] += 1
    if won:
        row["wins"] += 1
    row["tick_cap_count"] += tick_cap
    row["tick_sum"] += tick


def blank_range_payload(start_row: int, end_row: int, team_count: int) -> dict:
    return {
        "start_row": start_row,
        "end_row": end_row,
        "rows_processed": 0,
        "attacker_clears": 0,
        "defender_holds": 0,
        "tick_cap_rows": 0,
        "tick_sum": 0.0,
        "team_battles": array("q", [0]) * team_count,
        "team_wins": array("q", [0]) * team_count,
        "team_attack_battles": array("q", [0]) * team_count,
        "team_attack_wins": array("q", [0]) * team_count,
        "team_defense_battles": array("q", [0]) * team_count,
        "team_defense_wins": array("q", [0]) * team_count,
        "team_tick_cap_count": array("q", [0]) * team_count,
        "team_tick_sum": array("d", [0.0]) * team_count,
        "worker_setup_seconds": 0.0,
        "range_execution_seconds": 0.0,
    }


def update_range_team(payload: dict, team_idx: int, role: str, won: bool, tick_cap: int, tick: int):
    payload["team_battles"][team_idx] += 1
    if role == "attack":
        payload["team_attack_battles"][team_idx] += 1
        if won:
            payload["team_attack_wins"][team_idx] += 1
    else:
        payload["team_defense_battles"][team_idx] += 1
        if won:
            payload["team_defense_wins"][team_idx] += 1
    if won:
        payload["team_wins"][team_idx] += 1
    payload["team_tick_cap_count"][team_idx] += tick_cap
    payload["team_tick_sum"][team_idx] += tick


def simulate_screening_row_range(
    teams: list,
    arrays: list,
    max_ticks: int,
    start_row: int,
    end_row: int,
) -> dict:
    team_count = len(teams)
    total_rows = team_count * team_count
    if start_row < 0 or end_row < start_row or end_row > total_rows:
        raise ValueError(f"invalid screening row range [{start_row}, {end_row}) for {total_rows} rows")

    team_size = len(teams[0].modules)
    for team in teams:
        if len(team.modules) != team_size:
            raise ValueError("screening range kernel requires a uniform team size across the team list")

    payload = blank_range_payload(start_row, end_row, team_count)
    pools = stacked_screening_pools(arrays, team_size)
    range_started = time.perf_counter()
    (
        rows_processed, attacker_clears, defender_holds, tick_cap_rows, tick_sum_total,
        team_battles, team_wins, team_attack_battles, team_attack_wins,
        team_defense_battles, team_defense_wins, team_tick_cap_count, team_tick_sum,
    ) = simulate_numba_screening_range(team_count, team_size, max_ticks, start_row, end_row, *pools)
    payload["range_execution_seconds"] = time.perf_counter() - range_started
    payload["rows_processed"] = int(rows_processed)
    payload["attacker_clears"] = int(attacker_clears)
    payload["defender_holds"] = int(defender_holds)
    payload["tick_cap_rows"] = int(tick_cap_rows)
    # tick sums are integer totals well under 2**53, so the float conversion is
    # exact and matches the per-battle incremental float fold bit-for-bit.
    payload["tick_sum"] = float(tick_sum_total)
    for idx in range(team_count):
        payload["team_battles"][idx] = int(team_battles[idx])
        payload["team_wins"][idx] = int(team_wins[idx])
        payload["team_attack_battles"][idx] = int(team_attack_battles[idx])
        payload["team_attack_wins"][idx] = int(team_attack_wins[idx])
        payload["team_defense_battles"][idx] = int(team_defense_battles[idx])
        payload["team_defense_wins"][idx] = int(team_defense_wins[idx])
        payload["team_tick_cap_count"][idx] = int(team_tick_cap_count[idx])
        payload["team_tick_sum"][idx] = float(team_tick_sum[idx])
    return payload


def simulate_screening_worker_range(args: tuple[str, int, int, int, int, int]) -> dict:
    packet, max_ticks, start_row, end_row, pseudo_module_count, team_size = args
    setup_started = time.perf_counter()
    teams, arrays = screening_team_arrays(packet, pseudo_module_count=pseudo_module_count, team_size=team_size)
    setup_seconds = time.perf_counter() - setup_started
    payload = simulate_screening_row_range(teams, arrays, max_ticks, start_row, end_row)
    payload["worker_setup_seconds"] = setup_seconds
    return payload


def split_row_ranges(total_rows: int, workers: int) -> list[tuple[int, int]]:
    if workers < 1:
        raise ValueError("workers must be >= 1")
    if total_rows < 0:
        raise ValueError("total_rows must be >= 0")
    base_size = total_rows // workers
    remainder = total_rows % workers
    ranges = []
    start_row = 0
    for worker_idx in range(workers):
        size = base_size + (1 if worker_idx < remainder else 0)
        end_row = start_row + size
        ranges.append((start_row, end_row))
        start_row = end_row
    return ranges


def reduce_screening_range_payloads(payloads: list[dict], team_count: int, total_rows: int) -> dict:
    combined = blank_range_payload(0, total_rows, team_count)
    expected_start = 0
    for payload in sorted(payloads, key=lambda item: int(item["start_row"])):
        start_row = int(payload["start_row"])
        end_row = int(payload["end_row"])
        if start_row != expected_start:
            raise ValueError(f"non-contiguous screening range: expected start {expected_start}, got {start_row}")
        if end_row < start_row or end_row > total_rows:
            raise ValueError(f"invalid screening range [{start_row}, {end_row}) for {total_rows} rows")
        expected_start = end_row
        combined["rows_processed"] += int(payload["rows_processed"])
        combined["attacker_clears"] += int(payload["attacker_clears"])
        combined["defender_holds"] += int(payload["defender_holds"])
        combined["tick_cap_rows"] += int(payload["tick_cap_rows"])
        combined["tick_sum"] += float(payload["tick_sum"])
        for idx in range(team_count):
            combined["team_battles"][idx] += int(payload["team_battles"][idx])
            combined["team_wins"][idx] += int(payload["team_wins"][idx])
            combined["team_attack_battles"][idx] += int(payload["team_attack_battles"][idx])
            combined["team_attack_wins"][idx] += int(payload["team_attack_wins"][idx])
            combined["team_defense_battles"][idx] += int(payload["team_defense_battles"][idx])
            combined["team_defense_wins"][idx] += int(payload["team_defense_wins"][idx])
            combined["team_tick_cap_count"][idx] += int(payload["team_tick_cap_count"][idx])
            combined["team_tick_sum"][idx] += float(payload["team_tick_sum"][idx])
    if expected_start != total_rows:
        raise ValueError(f"incomplete screening range coverage: ended at {expected_start}, expected {total_rows}")
    return combined


def worker_timing_summary(payloads: list[dict]) -> dict:
    if not payloads:
        return {
            "worker_setup_sum": 0.0,
            "worker_setup_max": 0.0,
            "worker_setup_min": 0.0,
            "worker_setup_mean": 0.0,
            "range_execution_sum": 0.0,
            "range_execution_max": 0.0,
            "range_execution_min": 0.0,
            "range_execution_mean": 0.0,
        }
    setup_values = [float(payload.get("worker_setup_seconds", 0.0)) for payload in payloads]
    range_values = [float(payload.get("range_execution_seconds", 0.0)) for payload in payloads]
    count = len(payloads)
    return {
        "worker_setup_sum": sum(setup_values),
        "worker_setup_max": max(setup_values),
        "worker_setup_min": min(setup_values),
        "worker_setup_mean": sum(setup_values) / count,
        "range_execution_sum": sum(range_values),
        "range_execution_max": max(range_values),
        "range_execution_min": min(range_values),
        "range_execution_mean": sum(range_values) / count,
    }


def team_summary_rows_from_range_payload(packet: str, teams: list, payload: dict) -> list[dict]:
    rows = []
    for idx, team in enumerate(teams):
        battles = int(payload["team_battles"][idx])
        wins = int(payload["team_wins"][idx])
        losses = battles - wins
        attack_rows = int(payload["team_attack_battles"][idx])
        attack_wins = int(payload["team_attack_wins"][idx])
        defense_rows = int(payload["team_defense_battles"][idx])
        defense_wins = int(payload["team_defense_wins"][idx])
        rows.append(
            {
                "packet_name": packet,
                "team_id": team.team_id,
                "modules": team.modules_label,
                "battles": battles,
                "wins": wins,
                "losses": losses,
                "tick_cap_count": int(payload["team_tick_cap_count"][idx]),
                "win_rate": pct(wins, battles),
                "average_ticks": avg(float(payload["team_tick_sum"][idx]), battles),
                "attack_wins": attack_wins,
                "attack_rows": attack_rows,
                "attack_win_rate": pct(attack_wins, attack_rows),
                "defense_wins": defense_wins,
                "defense_rows": defense_rows,
                "defense_win_rate": pct(defense_wins, defense_rows),
                "role_shell": team.role_shell,
            }
        )
    return rows


def sorted_id_sample(values: set[str], limit: int = 5) -> str:
    return "|".join(sorted(values)[:limit])


def recommended_followup(row: dict, no_counter: int, low_counter: int, dominance: int, stall: int, underperforming: int) -> str:
    if dominance and (no_counter or low_counter):
        return "targeted full-output rerun against strongest counters and failed counters"
    if stall:
        return "targeted sustain/stall full-output rerun for tick-cap matchups"
    if underperforming:
        return "targeted full-output rerun against teams beating this team"
    if dominance:
        return "targeted full-output rerun against closest counters"
    return "none"


def team_summary_rows(packet: str, stats: dict) -> list[dict]:
    rows = []
    for team_id in sorted(stats):
        row = stats[team_id]
        team = row["team"]
        losses = row["battles"] - row["wins"]
        rows.append(
            {
                "packet_name": packet,
                "team_id": team_id,
                "modules": team.modules_label,
                "battles": row["battles"],
                "wins": row["wins"],
                "losses": losses,
                "tick_cap_count": row["tick_cap_count"],
                "win_rate": pct(row["wins"], row["battles"]),
                "average_ticks": avg(row["tick_sum"], row["battles"]),
                "attack_wins": row["attack_wins"],
                "attack_rows": row["attack_battles"],
                "attack_win_rate": pct(row["attack_wins"], row["attack_battles"]),
                "defense_wins": row["defense_wins"],
                "defense_rows": row["defense_battles"],
                "defense_win_rate": pct(row["defense_wins"], row["defense_battles"]),
                "role_shell": team.role_shell,
            }
        )
    return rows


def team_summary_module_ids(team) -> tuple[str, ...]:
    return tuple(getattr(team, "summary_modules", team.modules))


def module_summary_rows(packet: str, teams: list, team_rows: list[dict], module_ids: list[str] | None = None) -> list[dict]:
    team_row_by_id = {row["team_id"]: row for row in team_rows}
    rows = []
    modules = module_ids if module_ids is not None else ACTIVE_MODULES
    for module in modules:
        containing = [team for team in teams if module in team_summary_module_ids(team)]
        battle_rows = sum(int(team_row_by_id[team.team_id]["battles"]) for team in containing)
        wins = sum(int(team_row_by_id[team.team_id]["wins"]) for team in containing)
        tick_caps = sum(int(team_row_by_id[team.team_id]["tick_cap_count"]) for team in containing)
        weighted_ticks = sum(float(team_row_by_id[team.team_id]["average_ticks"]) * int(team_row_by_id[team.team_id]["battles"]) for team in containing)
        rows.append(
            {
                "packet_name": packet,
                "module_id": module,
                "team_count": len(containing),
                "battle_rows_with_module": battle_rows,
                "wins_with_module": wins,
                "win_rate_when_present": pct(wins, battle_rows),
                "tick_cap_rate_when_present": pct(tick_caps, battle_rows),
                "average_ticks_when_present": avg(weighted_ticks, battle_rows),
            }
        )
    return rows


# problem_flag_rows() DELETED 2026-07-16 (Cody ruling F4, remediation item 11):
# it was dead code - never called by any runner, never written to any file
# (OUT-011 audit finding). The FLAGS AUTHORITY is the Mode-2 team-aggregate
# flags machinery (team_aggregate_flags.py); checklist OUT-011 carries the
# superseded note.


def targeted_followup_rows(packet: str, team_rows: list[dict], stats: dict, team_by_id: dict[str, object], outliers: list[dict]) -> list[dict]:
    rows = []
    flagged = [row for row in team_rows if row["recommended_followup"] != "none"]
    for row in sorted(flagged, key=lambda item: (-float(item["severity_score"]), item["team_id"])):
        team_id = row["team_id"]
        stat = stats[team_id]
        targets: list[tuple[str, str, str]] = []
        for target in sorted(stat["countering_teams"])[:3]:
            targets.append((target, "strongest_counter", str(stat["counter_rows"].get(target, ""))))
        for target in sorted(stat["beaten_teams"])[:3]:
            targets.append((target, "failed_counter_or_near_miss", str(stat["failed_counter_rows"].get(target, ""))))
        for target in sorted(stat["tick_cap_matchups"])[:3]:
            targets.append((target, "tick_cap_stall_matchup", str(stat["tick_cap_matchups"].get(target, ""))))
        if not targets:
            targets.append(("", "team_level_review", ""))
        for target_id, target_reason, battle_index in targets[:6]:
            target = team_by_id.get(target_id)
            rows.append(
                {
                    "packet_name": packet,
                    "problem_team_id": team_id,
                    "problem_team_modules": row["modules"],
                    "problem_team_role_shell": row["role_shell"],
                    "reason": row["recommended_followup"],
                    "severity": row["severity_score"],
                    "target_team_id": target_id,
                    "target_team_modules": target.modules_label if target else "",
                    "target_team_role_shell": target.role_shell if target else "",
                    "target_reason": target_reason,
                    "battle_index": battle_index,
                    "recommended_packet": packet,
                    "recommended_diagnostic_mode": "full-output targeted rerun",
                }
            )
    rows.extend(outlier_followup_rows(packet, team_by_id, outliers))
    unique = {}
    for row in rows:
        key = (row["problem_team_id"], row["target_team_id"], row["battle_index"], row["target_reason"])
        unique.setdefault(key, row)
    return sorted(unique.values(), key=lambda item: (-float(item["severity"]), item["problem_team_id"], item["target_team_id"], str(item["battle_index"])))


def outlier_followup_rows(packet: str, team_by_id: dict[str, object], outliers: list[dict]) -> list[dict]:
    rows = []
    for outlier in outliers[:50]:
        for problem_team_id, target_team_id in (
            (outlier["defender_team_id"], outlier["attacker_team_id"]),
            (outlier["attacker_team_id"], outlier["defender_team_id"]),
        ):
            problem = team_by_id.get(problem_team_id)
            target = team_by_id.get(target_team_id)
            if not problem or not target:
                continue
            rows.append(
                {
                    "packet_name": packet,
                    "problem_team_id": problem_team_id,
                    "problem_team_modules": problem.modules_label,
                    "problem_team_role_shell": problem.role_shell,
                    "reason": outlier["outlier_reason"],
                    "severity": outlier["severity"],
                    "target_team_id": target_team_id,
                    "target_team_modules": target.modules_label,
                    "target_team_role_shell": target.role_shell,
                    "target_reason": "matchup_outlier",
                    "battle_index": outlier["battle_index"],
                    "recommended_packet": packet,
                    "recommended_diagnostic_mode": "full-output targeted rerun",
                }
            )
    return rows


def matchup_outlier_row(row: list, reason: str, severity: float) -> dict:
    return {
        "packet_name": row[0],
        "battle_index": row[1],
        "defender_team_id": row[2],
        "attacker_team_id": row[3],
        "raw_outcome": row[4],
        "arena_outcome": row[6],
        "tick_count": row[8],
        "tick_cap_reached": row[9],
        "defender_hp_remaining": row[12],
        "attacker_hp_remaining": row[13],
        "outlier_reason": reason,
        "severity": round(severity, 6),
    }


def run_screening(
    output_dir: Path,
    packet: str,
    max_ticks: int = DEFAULT_MAX_TICKS,
    batch_size: int = 1000,
    compact_rows: bool = False,
    warmup: bool = True,
    collect_timing: bool = False,
    aggregation_mode: str = "legacy",
    chunk_size: int = 0,
    execution_mode: str = "serial",
    workers: int = 1,
    max_benchmark_rows: int | None = None,
    pseudo_module_count: int = 0,
    team_size: int = 5,
    allow_large_run: bool = False,
    progress_every: int = 100_000,
) -> dict:
    if batch_size < 1:
        raise ValueError("batch_size must be >= 1")
    if progress_every < 0:
        raise ValueError("progress_every must be >= 0")
    if aggregation_mode not in {"legacy", "compact"}:
        raise ValueError("aggregation_mode must be 'legacy' or 'compact'")
    if chunk_size < 0:
        raise ValueError("chunk_size must be >= 0")
    if execution_mode not in {"serial", "multiprocessing"}:
        raise ValueError("execution_mode must be 'serial' or 'multiprocessing'")
    if workers < 1:
        raise ValueError("workers must be >= 1")
    if max_benchmark_rows is not None and max_benchmark_rows < 1:
        raise ValueError("max_benchmark_rows must be >= 1")
    if execution_mode == "multiprocessing":
        if workers not in {1, 2, 4, 8, 12, 16, 20, 24}:
            raise ValueError("screening multiprocessing supports workers=1,2,4,8,12,16,20,24 in this checkpoint")
        if compact_rows:
            raise ValueError("--include-compact-battle-results is not supported in multiprocessing mode in this checkpoint")
        if aggregation_mode != "legacy":
            raise ValueError("multiprocessing mode uses the lean legacy aggregation path in this checkpoint")
        if chunk_size != 0:
            raise ValueError("--aggregation-chunk-size is not supported in multiprocessing mode in this checkpoint")
    parent_setup_started = time.perf_counter()
    output_dir.mkdir(parents=True, exist_ok=True)
    validate_module_registry()  # MOD-020 (ruled 16a)
    config_hash = write_config_snapshot(output_dir, max_ticks=max_ticks, batch_size=batch_size, compact_rows=compact_rows)
    teams, arrays = screening_team_arrays(packet, pseudo_module_count=pseudo_module_count, team_size=team_size)
    team_max_hp = [float(sum(team_arrays[0])) for team_arrays in arrays]
    write_csv(screening_team_catalog_path(output_dir, packet), team_catalog_rows(teams), TEAM_FIELDS)
    full_ordered_row_count = len(teams) * len(teams)
    rows_to_run = min(full_ordered_row_count, max_benchmark_rows) if max_benchmark_rows is not None else full_ordered_row_count
    range_limited = rows_to_run != full_ordered_row_count
    pseudo_modules = pseudo_benchmark_modules(pseudo_module_count) if pseudo_module_count else []
    pseudo_metadata = {
        "performance_only": True,
        "balance_valid": False,
        "performance_only_warning": PSEUDO_BENCHMARK_WARNING if pseudo_module_count else "",
        "pseudo_module_count": pseudo_module_count,
        "team_size": team_size,
        "pseudo_team_count": len(teams) if pseudo_module_count else 0,
        "full_ordered_row_count": full_ordered_row_count,
        "rows_requested": max_benchmark_rows if max_benchmark_rows is not None else full_ordered_row_count,
        "range_limited": range_limited,
        "pseudo_modules": [pseudo_module_metadata(module) for module in pseudo_modules],
    }
    parent_setup_seconds = time.perf_counter() - parent_setup_started
    guard_large_run(rows_to_run, allow_large_run)  # PKT-022 (ruled F1)
    compile_seconds = warm_numba("1v1", max_ticks=max_ticks) if warmup and pseudo_module_count else warm_numba(packet, max_ticks=max_ticks) if warmup else 0.0
    if warmup:
        warm_workspace = combined_team_workspace(len(teams[0].modules))
        fill_combined_team_workspace(warm_workspace, arrays[0], arrays[0])
        started_compile = time.perf_counter()
        simulate_numba_screening_summary(*warm_workspace[:2], max_ticks, *warm_workspace[3:])
        compile_seconds += time.perf_counter() - started_compile
        warm_pools = stacked_screening_pools(arrays[:1], len(teams[0].modules))
        started_compile = time.perf_counter()
        simulate_numba_screening_range(1, len(teams[0].modules), max_ticks, 0, 1, *warm_pools)
        compile_seconds += time.perf_counter() - started_compile

    stats = {team.team_id: blank_team_stats(team) for team in teams} if aggregation_mode == "legacy" else None
    compact_summary = CompactScreeningSummary(packet, teams, max_ticks) if aggregation_mode == "compact" else None
    active_chunk = CompactScreeningSummary(packet, teams, max_ticks) if aggregation_mode == "compact" and chunk_size > 0 else compact_summary
    chunks_merged = 0
    compact_batch: list[list] = []
    compact_append = False
    compact_path = output_dir / "compact_battle_results.csv"
    outliers: list[dict] = []
    tick_cap_rows = 0
    attacker_clears = 0
    defender_holds = 0
    tick_sum = 0.0
    rows_processed = 0
    compact_write_seconds = 0.0
    simulation_seconds = 0.0
    aggregation_seconds = 0.0
    outlier_seconds = 0.0
    workspace = combined_team_workspace(len(teams[0].modules))
    started = time.perf_counter()
    reduced_payload = None
    worker_pool_seconds = 0.0
    worker_timing = worker_timing_summary([])
    parent_reduction_seconds = 0.0
    if execution_mode == "multiprocessing":
        total_rows = rows_to_run
        ranges = split_row_ranges(total_rows, workers)
        range_started = time.perf_counter()
        if workers == 1:
            range_payloads = [simulate_screening_row_range(teams, arrays, max_ticks, ranges[0][0], ranges[0][1])]
        else:
            worker_args = [(packet, max_ticks, start_row, end_row, pseudo_module_count, team_size) for start_row, end_row in ranges]
            with ProcessPoolExecutor(max_workers=workers) as executor:
                range_payloads = list(executor.map(simulate_screening_worker_range, worker_args))
        worker_pool_seconds = time.perf_counter() - range_started
        worker_timing = worker_timing_summary(range_payloads)
        if collect_timing:
            simulation_seconds += worker_pool_seconds
        reduce_started = time.perf_counter()
        reduced_payload = reduce_screening_range_payloads(range_payloads, len(teams), total_rows)
        parent_reduction_seconds = time.perf_counter() - reduce_started
        if collect_timing:
            aggregation_seconds += parent_reduction_seconds
        tick_cap_rows = int(reduced_payload["tick_cap_rows"])
        attacker_clears = int(reduced_payload["attacker_clears"])
        defender_holds = int(reduced_payload["defender_holds"])
        tick_sum = float(reduced_payload["tick_sum"])
        rows_processed = int(reduced_payload["rows_processed"])
    else:
        battle_index = 1
        stop = False
        for defender_idx, defender in enumerate(teams):
            for attacker_idx, attacker in enumerate(teams):
                if rows_processed >= rows_to_run:
                    stop = True
                    break
                sim_started = time.perf_counter() if collect_timing else 0.0
                fill_combined_team_workspace(workspace, arrays[defender_idx], arrays[attacker_idx])
                tick, alive_a_raw, alive_b_raw, hp_a_raw, hp_b_raw = simulate_numba_screening_summary(*workspace[:2], max_ticks, *workspace[3:])
                if collect_timing:
                    simulation_seconds += time.perf_counter() - sim_started

                agg_started = time.perf_counter() if collect_timing else 0.0
                alive_a = int(alive_a_raw)
                alive_b = int(alive_b_raw)
                raw_outcome, raw_winner_side, arena_outcome, arena_winner_side, tick_cap = outcome_from_alive(alive_a, alive_b)
                hp_a = round(float(hp_a_raw), 6)
                hp_b = round(float(hp_b_raw), 6)
                hp_a_pct = round(hp_a / team_max_hp[defender_idx], 6) if team_max_hp[defender_idx] else 0.0
                hp_b_pct = round(hp_b / team_max_hp[attacker_idx], 6) if team_max_hp[attacker_idx] else 0.0
                flag_code = compact_flag(tick_cap, int(tick), hp_a_pct, hp_b_pct, max_ticks)
                compact_row = [
                    packet,
                    battle_index,
                    defender.team_id,
                    attacker.team_id,
                    raw_outcome,
                    raw_winner_side,
                    arena_outcome,
                    arena_winner_side,
                    int(tick),
                    tick_cap,
                    alive_a,
                    alive_b,
                    hp_a,
                    hp_b,
                    hp_a_pct,
                    hp_b_pct,
                    flag_code,
                ]
                defender_won = arena_outcome == "defender_hold"
                attacker_won = arena_outcome == "attacker_clear"
                if aggregation_mode == "legacy":
                    update_team_stats(stats, "defense", defender.team_id, attacker.team_id, defender_won, tick_cap, int(tick), hp_a, hp_b, battle_index)
                    update_team_stats(stats, "attack", attacker.team_id, defender.team_id, attacker_won, tick_cap, int(tick), hp_b, hp_a, battle_index)
                    tick_cap_rows += tick_cap
                    attacker_clears += int(attacker_won)
                    defender_holds += int(defender_won)
                    tick_sum += int(tick)
                    rows_processed += 1
                else:
                    assert active_chunk is not None
                    active_chunk.add_battle(
                        battle_index,
                        defender_idx,
                        attacker_idx,
                        int(tick),
                        tick_cap,
                        hp_a,
                        hp_b,
                        hp_a_pct,
                        hp_b_pct,
                        defender_won,
                        attacker_won,
                        compact_row,
                    )
                    if chunk_size > 0 and active_chunk.rows_processed >= chunk_size:
                        assert compact_summary is not None
                        compact_summary.merge(active_chunk)
                        chunks_merged += 1
                        active_chunk = CompactScreeningSummary(packet, teams, max_ticks)
                if collect_timing:
                    aggregation_seconds += time.perf_counter() - agg_started

                if compact_rows:
                    compact_batch.append(compact_row)
                    if len(compact_batch) >= batch_size:
                        compact_write_seconds += append_value_batch(compact_path, compact_batch, COMPACT_BATTLE_FIELDS, compact_append)
                        compact_append = True
                        compact_batch.clear()
                # A7 (PKT-011, ruled 2026-07-16): serial screening progress.
                if progress_every and battle_index % progress_every == 0:
                    elapsed_so_far = max(time.perf_counter() - started, 1e-9)
                    print(f"[fast_screening_runner] {packet}: {battle_index} rows in {elapsed_so_far:.1f}s ({battle_index / elapsed_so_far:.1f} rows/s)", file=sys.stderr, flush=True)
                battle_index += 1
            if stop:
                break
    if execution_mode == "serial" and aggregation_mode == "compact" and chunk_size > 0 and active_chunk is not None and active_chunk.rows_processed:
        assert compact_summary is not None
        compact_summary.merge(active_chunk)
        chunks_merged += 1
    if execution_mode == "serial" and compact_rows:
        compact_write_seconds += append_value_batch(compact_path, compact_batch, COMPACT_BATTLE_FIELDS, compact_append)

    summary_started = time.perf_counter()
    if execution_mode == "multiprocessing":
        assert reduced_payload is not None
        team_rows = team_summary_rows_from_range_payload(packet, teams, reduced_payload)
        relationship_entries = 0
        outlier_retention_size = 0
    elif aggregation_mode == "legacy":
        assert stats is not None
        team_rows = team_summary_rows(packet, stats)
        relationship_entries = 0
        outlier_retention_size = 0
    else:
        assert compact_summary is not None
        team_rows = compact_summary.team_summary_rows()
        outliers = []
        tick_cap_rows = compact_summary.tick_cap_rows
        attacker_clears = compact_summary.attacker_clears
        defender_holds = compact_summary.defender_holds
        tick_sum = compact_summary.global_tick_sum
        rows_processed = compact_summary.rows_processed
        relationship_entries = 0
        outlier_retention_size = 0
    module_ids = [module.label for module in pseudo_modules] if pseudo_module_count else None
    module_rows = module_summary_rows(packet, teams, team_rows, module_ids=module_ids)
    summary_write_seconds = 0.0
    summary_write_seconds += write_dict_csv(output_dir / "team_summary.csv", team_rows, TEAM_SUMMARY_FIELDS)
    summary_write_seconds += write_dict_csv(output_dir / "module_summary.csv", module_rows, MODULE_SUMMARY_FIELDS)
    summary_seconds = time.perf_counter() - summary_started

    elapsed = time.perf_counter() - started
    worker_range_execution_sum = worker_timing["range_execution_sum"]
    worker_range_execution_max = worker_timing["range_execution_max"]
    worker_range_execution_min = worker_timing["range_execution_min"]
    worker_range_execution_mean = worker_timing["range_execution_mean"]
    worker_ipc_and_collection_estimate = max(0.0, worker_pool_seconds - worker_range_execution_max) if execution_mode == "multiprocessing" else 0.0
    run_summary = {
        "simulator_core": SCREENING_SIM_VERSION,
        "packet": packet,
        "max_ticks": max_ticks,
        "rows_processed": rows_processed,
        "rows_written": rows_processed if compact_rows else 0,
        "tick_cap_rows": tick_cap_rows,
        "attacker_clears": attacker_clears,
        "defender_holds": defender_holds,
        "avg_tick_count": avg(tick_sum, rows_processed),
        "batch_size": batch_size,
        "compile_warmup_seconds": round(compile_seconds, 6),
        "elapsed_seconds_warm": round(elapsed, 6),
        "rows_per_second_warm": safe_rate(rows_processed, elapsed),
        "battles_per_second_warm": safe_rate(rows_processed, elapsed),
        "compact_battle_results_included": compact_rows,
        "execution_mode": execution_mode,
        "workers": workers,
        "aggregation_mode": aggregation_mode,
        "aggregation_chunk_size": chunk_size,
        "aggregation_chunks_merged": chunks_merged,
        "relationship_entry_count": relationship_entries,
        "outlier_retention_size": outlier_retention_size,
        "full_diagnostic_rows_included": False,
        "flagged_replay_jsonl_included": False,
        "detailed_timing_collected": collect_timing,
        "timing_seconds": {
            "parent_setup_before_warmup": round(parent_setup_seconds, 6),
            "parent_numba_warmup": round(compile_seconds, 6),
            "worker_pool_create_and_map_total": round(worker_pool_seconds, 6),
            "worker_setup_sum": round(worker_timing["worker_setup_sum"], 6),
            "worker_setup_max": round(worker_timing["worker_setup_max"], 6),
            "worker_setup_min": round(worker_timing["worker_setup_min"], 6),
            "worker_setup_mean": round(worker_timing["worker_setup_mean"], 6),
            "worker_range_execution_sum": round(worker_range_execution_sum, 6),
            "worker_range_execution_max": round(worker_range_execution_max, 6),
            "worker_range_execution_min": round(worker_range_execution_min, 6),
            "worker_range_execution_mean": round(worker_range_execution_mean, 6),
            "worker_ipc_and_collection_estimate": round(worker_ipc_and_collection_estimate, 6),
            "parent_reduction": round(parent_reduction_seconds, 6),
            "simulation_loop_including_workspace_fill": round(simulation_seconds, 6),
            "aggregation_updates": round(aggregation_seconds, 6),
            "compact_csv_write": round(compact_write_seconds, 6),
            "outlier_detection": round(outlier_seconds, 6),
            "summary_generation_and_write": round(summary_seconds, 6),
            "summary_file_write": round(summary_write_seconds, 6),
            "total_warm_elapsed": round(elapsed, 6),
        },
        "config_hash": config_hash,
    }
    if pseudo_module_count:
        run_summary.update(pseudo_metadata)
    (output_dir / "run_summary.json").write_text(json.dumps(run_summary, indent=2) + "\n")
    if pseudo_module_count:
        packet_integrity_lines = [
            "# Packet Integrity Summary",
            "",
            f"Packet: {packet}",
            f"Rows processed: {rows_processed}",
            f"Team count: {len(teams)}",
            f"Full ordered rows: {full_ordered_row_count}",
            f"Rows requested: {pseudo_metadata['rows_requested']}",
            f"Range limited: {range_limited}",
            f"Row count matches requested bounded scope: {rows_processed == rows_to_run}",
            "Performance-only pseudo benchmark: True",
            "Balance valid: False",
            PSEUDO_BENCHMARK_WARNING,
            f"Compact battle results included: {compact_rows}",
            f"Aggregation mode: {aggregation_mode}",
            f"Aggregation chunk size: {chunk_size}",
            "Full diagnostic battle rows included: False",
            "Flagged replay JSONL included: False",
            "Default pseudo screening output is lean and excludes diagnostic matchup, counter, replay, and unit-metric outputs.",
        ]
    else:
        packet_integrity_lines = [
            "# Packet Integrity Summary",
            "",
            f"Packet: {packet}",
            f"Rows processed: {rows_processed}",
            f"Team count: {len(teams)}",
            f"Expected ordered rows: {len(teams) * len(teams)}",
            f"Row count matches expected: {rows_processed == len(teams) * len(teams)}",
            f"Compact battle results included: {compact_rows}",
            f"Aggregation mode: {aggregation_mode}",
            f"Aggregation chunk size: {chunk_size}",
            "Full diagnostic battle rows included: False",
            "Flagged replay JSONL included: False",
            "Default screening output is lean and excludes diagnostic matchup, counter, replay, and unit-metric outputs.",
        ]
    (output_dir / "packet_integrity_summary.md").write_text(
        "\n".join(packet_integrity_lines)
        + "\n"
    )
    # final_recommendation.md RETIRED 2026-07-16 (A1 ruling, item 12c): its
    # GREEN/RED line moved into the shared F7f technical_run_status.md written
    # below; a file named "recommendation" implied balance advice screening
    # must never give.
    perf_rows = [
        {"stage": "total_screening_run", "seconds": round(elapsed, 6), "rows": rows_processed, "rows_per_second": safe_rate(rows_processed, elapsed), "notes": "compile warmup excluded"},
        {"stage": "parent_setup_before_warmup", "seconds": round(parent_setup_seconds, 6), "rows": 0, "rows_per_second": 0.0, "notes": "config snapshot, teams, arrays, and catalog before Numba warmup"},
        {"stage": "parent_numba_warmup", "seconds": round(compile_seconds, 6), "rows": 0, "rows_per_second": 0.0, "notes": "parent process Numba warmup"},
        {"stage": "worker_pool_create_and_map_total", "seconds": round(worker_pool_seconds, 6), "rows": rows_processed if execution_mode == "multiprocessing" else 0, "rows_per_second": safe_rate(rows_processed, worker_pool_seconds) if execution_mode == "multiprocessing" else 0.0, "notes": "MP pool/map total; includes startup, worker execution, IPC, and collection"},
        {"stage": "worker_range_execution_sum", "seconds": round(worker_range_execution_sum, 6), "rows": rows_processed if execution_mode == "multiprocessing" else 0, "rows_per_second": safe_rate(rows_processed, worker_range_execution_sum) if execution_mode == "multiprocessing" else 0.0, "notes": "sum of compact worker-reported range execution seconds"},
        {"stage": "worker_range_execution_max", "seconds": round(worker_range_execution_max, 6), "rows": rows_processed if execution_mode == "multiprocessing" else 0, "rows_per_second": safe_rate(rows_processed, worker_range_execution_max) if execution_mode == "multiprocessing" else 0.0, "notes": "max worker-reported range execution seconds"},
        {"stage": "worker_ipc_and_collection_estimate", "seconds": round(worker_ipc_and_collection_estimate, 6), "rows": 0, "rows_per_second": 0.0, "notes": "estimated as pool/map total minus max worker execution; approximate"},
        {"stage": "parent_reduction", "seconds": round(parent_reduction_seconds, 6), "rows": rows_processed if execution_mode == "multiprocessing" else 0, "rows_per_second": safe_rate(rows_processed, parent_reduction_seconds) if execution_mode == "multiprocessing" else 0.0, "notes": "parent compact payload reduction"},
        {"stage": "simulation_loop_including_workspace_fill", "seconds": round(simulation_seconds, 6), "rows": rows_processed, "rows_per_second": safe_rate(rows_processed, simulation_seconds), "notes": "Numba summary call plus workspace fill"},
        {"stage": "aggregation_updates", "seconds": round(aggregation_seconds, 6), "rows": rows_processed, "rows_per_second": safe_rate(rows_processed, aggregation_seconds), "notes": f"{aggregation_mode} team/module screening stats update prep"},
        {"stage": "compact_csv_write", "seconds": round(compact_write_seconds, 6), "rows": rows_processed if compact_rows else 0, "rows_per_second": safe_rate(rows_processed, compact_write_seconds) if compact_rows else 0.0, "notes": "compact_battle_results.csv only"},
        {"stage": "outlier_detection", "seconds": round(outlier_seconds, 6), "rows": 0, "rows_per_second": 0.0, "notes": "disabled for lean default screening"},
        {"stage": "summary_generation_and_write", "seconds": round(summary_seconds, 6), "rows": len(team_rows) + len(module_rows), "rows_per_second": safe_rate(len(team_rows) + len(module_rows), summary_seconds), "notes": "lean team/module summaries"},
        {"stage": "summary_file_write", "seconds": round(summary_write_seconds, 6), "rows": len(team_rows) + len(module_rows), "rows_per_second": safe_rate(len(team_rows) + len(module_rows), summary_write_seconds), "notes": "team_summary.csv and module_summary.csv writes"},
        {"stage": "total_warm_elapsed", "seconds": round(elapsed, 6), "rows": rows_processed, "rows_per_second": safe_rate(rows_processed, elapsed), "notes": "same interval as elapsed_seconds_warm"},
    ]
    write_dict_csv(output_dir / "performance_summary.csv", perf_rows, PERF_FIELDS)
    # F7f shared wrapper (packet_<p>_integrity_summary.json + technical_run_status.md)
    # + A4 capped-run label + A5 schema catalog. The screening-specific lean
    # reports above stay; the wrapper gives every mode the SAME status contract.
    write_run_reports(
        output_dir,
        packet,
        mode="screening runner (Mode 1)",
        expected_rows=rows_to_run,
        rows_written=rows_processed,
        combat_hash=config_hash,
        capped=range_limited,
        performance_only=bool(pseudo_module_count),
        tick_cap_rows=tick_cap_rows,
    )
    catalog_tables = {
        "team_summary.csv": TEAM_SUMMARY_FIELDS,
        "module_summary.csv": MODULE_SUMMARY_FIELDS,
        "performance_summary.csv": PERF_FIELDS,
    }
    if compact_rows:
        catalog_tables["compact_battle_results.csv"] = COMPACT_BATTLE_FIELDS
    write_schema_catalog(output_dir, catalog_tables, mode="screening runner (Mode 1)")
    return run_summary


def run_dry(output_dir: Path, max_ticks: int = DEFAULT_MAX_TICKS, batch_size: int = 1000):
    output_dir.mkdir(parents=True, exist_ok=True)
    write_config_snapshot(output_dir, max_ticks=max_ticks, batch_size=batch_size, compact_rows=False)
    rows = []
    for packet in ("1v1", "2v2", "3v3", "4v4", "5v5"):
        teams, _ = packet_team_arrays(packet)
        rows.append({"packet_name": packet, "team_count": len(teams), "expected_rows": len(teams) * len(teams)})
    write_dict_csv(output_dir / "dry_run_counts.csv", rows, ["packet_name", "team_count", "expected_rows"])


def parse_team_sizes(value: str) -> tuple[int, ...]:
    team_sizes = tuple(int(part.strip()) for part in value.split(",") if part.strip())
    if not team_sizes:
        raise ValueError("team sizes cannot be empty")
    if any(team_size < 1 or team_size > 5 for team_size in team_sizes):
        raise ValueError("team sizes must be 1 through 5")
    if len(set(team_sizes)) != len(team_sizes):
        raise ValueError("team sizes must not contain duplicates")
    return team_sizes


def exact_pseudo_packet_metadata(pseudo_module_count: int, team_sizes: tuple[int, ...]) -> dict:
    if pseudo_module_count < PSEUDO_MODULE_COUNT_MIN or pseudo_module_count > PSEUDO_MODULE_COUNT_MAX:
        raise ValueError(
            f"pseudo_module_count must be {PSEUDO_MODULE_COUNT_MIN} through {PSEUDO_MODULE_COUNT_MAX}"
        )
    if max(team_sizes) > pseudo_module_count:
        raise ValueError("team_size cannot exceed pseudo_module_count")
    pseudo_modules = pseudo_benchmark_modules(pseudo_module_count)
    per_team_size = []
    total_rows = 0
    total_teams = 0
    for team_size in team_sizes:
        team_count = comb(pseudo_module_count, team_size)
        ordered_rows = team_count * team_count
        total_rows += ordered_rows
        total_teams += team_count
        per_team_size.append(
            {
                "team_size": team_size,
                "packet_name": pseudo_packet_name(pseudo_module_count, team_size),
                "team_count": team_count,
                "ordered_rows": ordered_rows,
            }
        )
    return {
        "packet": exact_pseudo_packet_name(pseudo_module_count, team_sizes),
        "pseudo_module_count": pseudo_module_count,
        "team_sizes_included": list(team_sizes),
        "exact_packet": True,
        "range_limited": False,
        "expected_exact_rows": total_rows,
        "actual_or_planned_rows": total_rows,
        "total_team_count_across_sizes": total_teams,
        "per_team_size_row_counts": per_team_size,
        "performance_only": True,
        "balance_valid": False,
        "performance_only_warning": PSEUDO_BENCHMARK_WARNING,
        "pseudo_modules": [pseudo_module_metadata(module) for module in pseudo_modules],
    }


def run_pseudo_metadata(output_dir: Path, pseudo_module_count: int, team_sizes: tuple[int, ...]) -> dict:
    output_dir.mkdir(parents=True, exist_ok=True)
    metadata = exact_pseudo_packet_metadata(pseudo_module_count, team_sizes)
    (output_dir / "exact_pseudo_packet_metadata.json").write_text(json.dumps(metadata, indent=2) + "\n")
    write_dict_csv(
        output_dir / "per_team_size_row_counts.csv",
        metadata["per_team_size_row_counts"],
        ["team_size", "packet_name", "team_count", "ordered_rows"],
    )
    lines = [
        "# Exact Pseudo Packet Metadata",
        "",
        f"Packet: {metadata['packet']}",
        f"Pseudo module count: {metadata['pseudo_module_count']}",
        f"Team sizes included: {','.join(str(size) for size in metadata['team_sizes_included'])}",
        f"Exact packet: {metadata['exact_packet']}",
        f"Range limited: {metadata['range_limited']}",
        f"Expected exact rows: {metadata['expected_exact_rows']}",
        f"Actual or planned rows: {metadata['actual_or_planned_rows']}",
        "Performance-only pseudo benchmark: True",
        "Balance valid: False",
        PSEUDO_BENCHMARK_WARNING,
        "",
        "| Team size | Team count | Ordered rows |",
        "|---:|---:|---:|",
    ]
    for row in metadata["per_team_size_row_counts"]:
        lines.append(f"| {row['team_size']} | {row['team_count']} | {row['ordered_rows']} |")
    (output_dir / "exact_pseudo_packet_metadata.md").write_text("\n".join(lines) + "\n")
    return metadata


def run_exact_pseudo_packet(
    output_dir: Path,
    pseudo_module_count: int,
    team_sizes: tuple[int, ...],
    max_ticks: int = DEFAULT_MAX_TICKS,
    batch_size: int = 1000,
    collect_timing: bool = False,
    execution_mode: str = "serial",
    workers: int = 1,
    allow_large_run: bool = False,
) -> dict:
    if execution_mode == "serial" and workers != 1:
        raise ValueError("exact pseudo serial execution requires workers=1")
    output_dir.mkdir(parents=True, exist_ok=True)
    metadata = run_pseudo_metadata(output_dir, pseudo_module_count, team_sizes)
    per_size_rows = []
    total_rows = 0
    total_elapsed = 0.0
    total_tick_sum = 0.0
    total_tick_caps = 0
    for row in metadata["per_team_size_row_counts"]:
        team_size = int(row["team_size"])
        expected_rows = int(row["ordered_rows"])
        packet = row["packet_name"]
        packet_dir = output_dir / packet
        summary = run_screening(
            packet_dir,
            packet,
            max_ticks=max_ticks,
            batch_size=batch_size,
            compact_rows=False,
            collect_timing=collect_timing,
            aggregation_mode="legacy",
            chunk_size=0,
            execution_mode=execution_mode,
            workers=workers,
            max_benchmark_rows=None,
            pseudo_module_count=pseudo_module_count,
            team_size=team_size,
            allow_large_run=allow_large_run,
        )
        actual_rows = int(summary["rows_processed"])
        if actual_rows != expected_rows:
            raise RuntimeError(f"{packet} rows_processed {actual_rows} != expected exact rows {expected_rows}")
        elapsed = float(summary["elapsed_seconds_warm"])
        tick_caps = int(summary["tick_cap_rows"])
        avg_ticks = float(summary["avg_tick_count"])
        total_rows += actual_rows
        total_elapsed += elapsed
        total_tick_sum += avg_ticks * actual_rows
        total_tick_caps += tick_caps
        per_size_rows.append(
            {
                "team_size": team_size,
                "packet_name": packet,
                "team_count": int(row["team_count"]),
                "expected_exact_rows": expected_rows,
                "actual_rows_processed": actual_rows,
                "elapsed_seconds_warm": round(elapsed, 6),
                "rows_per_second_warm": summary["rows_per_second_warm"],
                "avg_tick_count": avg_ticks,
                "tick_cap_rows": tick_caps,
                "tick_cap_rate": pct(tick_caps, actual_rows),
                "source_output_path": str(packet_dir),
                "status": "PASS",
            }
        )
    expected_total = int(metadata["expected_exact_rows"])
    if total_rows != expected_total:
        raise RuntimeError(f"combined rows_processed {total_rows} != expected exact rows {expected_total}")
    combined = {
        "packet": metadata["packet"],
        "pseudo_module_count": pseudo_module_count,
        "team_sizes_included": ",".join(str(size) for size in team_sizes),
        "exact_packet": True,
        "range_limited": False,
        "performance_only": True,
        "balance_valid": False,
        "expected_exact_rows": expected_total,
        "actual_rows_processed": total_rows,
        "execution_mode": execution_mode,
        "workers": workers,
        "elapsed_seconds_warm": round(total_elapsed, 6),
        "rows_per_second_warm": safe_rate(total_rows, total_elapsed),
        "percent_of_50k": round(safe_rate(total_rows, total_elapsed) / 50000.0, 6),
        "avg_tick_count": avg(total_tick_sum, total_rows),
        "tick_cap_rows": total_tick_caps,
        "tick_cap_rate": pct(total_tick_caps, total_rows),
        "per_team_size_summaries": per_size_rows,
        "performance_only_warning": PSEUDO_BENCHMARK_WARNING,
    }
    (output_dir / "combined_run_summary.json").write_text(json.dumps(combined, indent=2) + "\n")
    write_dict_csv(
        output_dir / "per_team_size_run_summaries.csv",
        per_size_rows,
        [
            "team_size",
            "packet_name",
            "team_count",
            "expected_exact_rows",
            "actual_rows_processed",
            "elapsed_seconds_warm",
            "rows_per_second_warm",
            "avg_tick_count",
            "tick_cap_rows",
            "tick_cap_rate",
            "source_output_path",
            "status",
        ],
    )
    combined_csv_row = dict(combined)
    combined_csv_row.pop("per_team_size_summaries")
    write_dict_csv(
        output_dir / "combined_run_summary.csv",
        [combined_csv_row],
        [
            "packet",
            "pseudo_module_count",
            "team_sizes_included",
            "exact_packet",
            "range_limited",
            "performance_only",
            "balance_valid",
            "expected_exact_rows",
            "actual_rows_processed",
            "execution_mode",
            "workers",
            "elapsed_seconds_warm",
            "rows_per_second_warm",
            "percent_of_50k",
            "avg_tick_count",
            "tick_cap_rows",
            "tick_cap_rate",
            "performance_only_warning",
        ],
    )
    return combined


def main(argv: list[str] | None = None):
    parser = argparse.ArgumentParser(description="Idle Hero Numba broad screening runner")
    parser.add_argument("--mode", choices=["dry-run", "run-packet", "run-pseudo-benchmark"], required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--packet", choices=["1v1", "2v2", "3v3", "4v4", "5v5"])
    parser.add_argument("--max-ticks", type=int, default=DEFAULT_MAX_TICKS)
    parser.add_argument("--batch-size", type=int, default=1000)
    parser.add_argument("--include-compact-battle-results", action="store_true", help="Opt in to compact per-battle rows for validation/debugging. Disabled by default for broad screening.")
    parser.add_argument("--collect-timing", action="store_true")
    parser.add_argument("--aggregation-mode", choices=["legacy", "compact"], default="legacy")
    parser.add_argument("--aggregation-chunk-size", type=int, default=0, help="Force deterministic chunk-local aggregation/merge when using compact aggregation. 0 disables forced chunking.")
    parser.add_argument("--execution-mode", choices=["serial", "multiprocessing"], default="serial")
    parser.add_argument("--workers", type=int, default=1)
    parser.add_argument("--benchmark-pseudo-modules", type=int, default=15)
    parser.add_argument("--team-size", type=int, default=5)
    parser.add_argument("--team-sizes", default="1,2,3,4,5", help="Comma-separated team sizes for metadata-only exact pseudo packets.")
    parser.add_argument("--all-team-sizes", action="store_true", help="Build metadata for an exact pseudo packet across team sizes 1v1 through 5v5.")
    parser.add_argument("--metadata-only", action="store_true", help="Write pseudo packet metadata without running screening battles.")
    parser.add_argument("--max-benchmark-rows", type=int)
    parser.add_argument("--allow-large-run", action="store_true", help="Explicitly permit runs above the PKT-022 large-run row threshold")
    parser.add_argument("--progress-every", type=int, default=100_000, help="Print serial-loop progress every N rows (A7); 0 disables progress")
    args = parser.parse_args(argv)
    if args.mode == "dry-run":
        run_dry(args.output_dir, max_ticks=args.max_ticks, batch_size=args.batch_size)
    elif args.mode == "run-packet":
        if not args.packet:
            raise SystemExit("--packet is required for run-packet mode")
        summary = run_screening(
            args.output_dir,
            args.packet,
            max_ticks=args.max_ticks,
            batch_size=args.batch_size,
            compact_rows=args.include_compact_battle_results,
            collect_timing=args.collect_timing,
            aggregation_mode=args.aggregation_mode,
            chunk_size=args.aggregation_chunk_size,
            execution_mode=args.execution_mode,
            workers=args.workers,
            allow_large_run=args.allow_large_run,
            progress_every=args.progress_every,
        )
        print(json.dumps(summary, indent=2))
    else:
        if args.include_compact_battle_results:
            raise SystemExit("--include-compact-battle-results is not supported for run-pseudo-benchmark")
        if args.metadata_only:
            team_sizes = parse_team_sizes(args.team_sizes if args.all_team_sizes else str(args.team_size))
            summary = run_pseudo_metadata(args.output_dir, args.benchmark_pseudo_modules, team_sizes)
            print(json.dumps(summary, indent=2))
            return
        if args.all_team_sizes:
            team_sizes = parse_team_sizes(args.team_sizes)
            if args.execution_mode == "serial" and args.workers != 1:
                raise SystemExit("--all-team-sizes exact pseudo serial execution requires --workers 1")
            summary = run_exact_pseudo_packet(
                args.output_dir,
                args.benchmark_pseudo_modules,
                team_sizes,
                max_ticks=args.max_ticks,
                batch_size=args.batch_size,
                collect_timing=args.collect_timing,
                execution_mode=args.execution_mode,
                workers=args.workers,
                allow_large_run=args.allow_large_run,
            )
            print(json.dumps(summary, indent=2))
            return
        if args.max_benchmark_rows is None:
            raise SystemExit("--max-benchmark-rows is required for bounded run-pseudo-benchmark validation")
        packet = pseudo_packet_name(args.benchmark_pseudo_modules, args.team_size)
        summary = run_screening(
            args.output_dir,
            packet,
            max_ticks=args.max_ticks,
            batch_size=args.batch_size,
            compact_rows=False,
            collect_timing=args.collect_timing,
            aggregation_mode="legacy",
            chunk_size=0,
            execution_mode=args.execution_mode,
            workers=args.workers,
            max_benchmark_rows=args.max_benchmark_rows,
            pseudo_module_count=args.benchmark_pseudo_modules,
            team_size=args.team_size,
            allow_large_run=args.allow_large_run,
            progress_every=args.progress_every,
        )
        print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
