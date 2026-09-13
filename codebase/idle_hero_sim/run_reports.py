"""Shared run-report machinery for every runner mode.

F7f (ruled 2026-07-16): ONE wrapper writes the run integrity summary and the
technical run status (GREEN/YELLOW/RED) for all modes, closing OUT-005/007/
008/022 everywhere instead of per-runner drift.

F9 (ruled 2026-07-16): flagged-replay files gain a flag_reason field and a
default cap of 100 rows (0 = unlimited, --max-flagged-replays overrides);
every run records "kept N of M".

A4 (ruled 2026-07-16): row-capped runs are stamped NOT BALANCE EVIDENCE.

A5 (ruled 2026-07-16): the output schema catalog is auto-generated from the
field-list constants the writers actually use, so it cannot drift from the
real outputs.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

DEFAULT_MAX_FLAGGED_REPLAYS = 100

STATUS_GREEN = "GREEN"
STATUS_YELLOW = "YELLOW"
STATUS_RED = "RED"


class FlaggedReplayWriter:
    """Capped JSONL writer for tick-cap (and future) flagged battle replays.

    Every flagged row is COUNTED; only the first ``cap`` rows are WRITTEN
    (cap 0 = unlimited). Each written record carries ``flag_reason`` first.
    On resume the existing file's line count seeds ``kept`` so the cap holds
    across restarts.
    """

    def __init__(self, path: Path, cap: int = DEFAULT_MAX_FLAGGED_REPLAYS, resume: bool = False):
        if cap < 0:
            raise ValueError("max_flagged_replays must be >= 0 (0 = unlimited)")
        self.path = path
        self.cap = cap
        self.kept = 0
        self.total = 0
        if resume and path.exists():
            with path.open() as handle:
                self.kept = sum(1 for _ in handle)
            self.total = self.kept
        self._handle = path.open("a" if resume else "w")

    def write(self, row: dict, reason: str = "tick_cap"):
        self.total += 1
        if self.cap and self.kept >= self.cap:
            return
        self._handle.write(json.dumps({"flag_reason": reason, **row}) + "\n")
        self.kept += 1

    def close(self):
        self._handle.close()

    def __enter__(self) -> "FlaggedReplayWriter":
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close()

    def summary(self) -> dict:
        return {
            "flagged_replays_total": self.total,
            "flagged_replays_kept": self.kept,
            "flagged_replay_cap": self.cap,
            "flagged_replays_note": f"kept {self.kept} of {self.total} flagged battles (cap {self.cap or 'unlimited'})",
        }


NOT_BALANCE_EVIDENCE = "NOT BALANCE EVIDENCE"


def balance_evidence_label(capped: bool = False, performance_only: bool = False) -> str:
    reasons = []
    if capped:
        reasons.append("row-capped run")
    if performance_only:
        reasons.append("performance-only run (pseudo modules)")
    if reasons:
        return f"{NOT_BALANCE_EVIDENCE} ({'; '.join(reasons)})"
    return "balance evidence eligible"


def write_run_reports(
    output_dir: Path,
    packet: str,
    mode: str,
    expected_rows: int,
    rows_written: int,
    combat_hash: str = "",
    config_hash: str = "",
    capped: bool = False,
    performance_only: bool = False,
    tick_cap_rows: int | None = None,
    warnings: list[str] | None = None,
    extra: dict | None = None,
) -> dict:
    """Write packet_<p>_integrity_summary.json + technical_run_status.md.

    Status ladder (objective checks only):
      RED    = rows_written != expected_rows on an uncapped run (incomplete),
               or any caller-supplied warning marked fatal by prefix "RED:".
      YELLOW = complete but not balance evidence (row cap / pseudo modules),
               or non-fatal warnings present.
      GREEN  = complete, no warnings, balance evidence eligible.
    """
    warnings = list(warnings or [])
    complete = rows_written == expected_rows
    if not complete and not capped:
        status = STATUS_RED
        status_reason = f"incomplete: {rows_written} of {expected_rows} expected rows"
    elif [w for w in warnings if w.startswith("RED:")]:
        status = STATUS_RED
        status_reason = "; ".join(w for w in warnings if w.startswith("RED:"))
    elif capped or performance_only or warnings:
        status = STATUS_YELLOW
        status_reason = balance_evidence_label(capped, performance_only) if (capped or performance_only) else "; ".join(warnings)
    else:
        status = STATUS_GREEN
        status_reason = "complete; all integrity checks passed"

    integrity = {
        "packet": packet,
        "mode": mode,
        "expected_rows": expected_rows,
        "rows_written": rows_written,
        "complete": complete,
        "row_capped": capped,
        "performance_only": performance_only,
        "balance_evidence": balance_evidence_label(capped, performance_only),
        "tick_cap_rows": tick_cap_rows,
        "combat_hash": combat_hash,
        "config_hash": config_hash,
        "warnings": warnings,
        "status": status,
        "status_reason": status_reason,
        "generated_utc": datetime.now(timezone.utc).isoformat(),
    }
    if extra:
        integrity.update(extra)
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / f"packet_{packet}_integrity_summary.json").write_text(json.dumps(integrity, indent=2) + "\n")
    status_lines = [
        f"# Technical Run Status: {status}",
        "",
        f"- Packet: `{packet}`",
        f"- Mode: {mode}",
        f"- Rows: {rows_written} written / {expected_rows} expected"
        + (" (row-capped run)" if capped else ""),
        f"- Balance evidence: {integrity['balance_evidence']}",
        f"- Combat hash: `{combat_hash}`" if combat_hash else "- Combat hash: (not stamped)",
        f"- Status reason: {status_reason}",
        f"- Generated (UTC): {integrity['generated_utc']}",
    ]
    if tick_cap_rows is not None:
        status_lines.insert(5, f"- Tick-cap rows: {tick_cap_rows}")
    if warnings:
        status_lines.append("")
        status_lines.append("## Warnings")
        status_lines.extend(f"- {w}" for w in warnings)
    (output_dir / "technical_run_status.md").write_text("\n".join(status_lines) + "\n")
    return integrity


# ---------------------------------------------------------------------------
# A5 schema catalog
# ---------------------------------------------------------------------------

# One-line meanings for every base column. Metric columns resolve through
# METRIC_DESCRIPTIONS (also used for team_a_/team_b_/defender_/attacker_
# prefixed side totals). Columns without an entry get an empty meaning rather
# than a guessed one.
COLUMN_DESCRIPTIONS: dict[str, str] = {
    # battle-row base
    "packet_name": "Packet this row belongs to.",
    "battle_index": "1-based battle number within the packet run order.",
    "team_a_id": "Team id fighting on side A (defender side).",
    "team_b_id": "Team id fighting on side B (attacker side).",
    "defender_team_id": "Team id of the defending side (side A).",
    "attacker_team_id": "Team id of the attacking side (side B).",
    "defender_side": "Which side letter defends (always A).",
    "attacker_side": "Which side letter attacks (always B).",
    "team_a_modules": "Pipe-joined module list for side A.",
    "team_b_modules": "Pipe-joined module list for side B.",
    "defender_modules": "Pipe-joined module list for the defending team.",
    "attacker_modules": "Pipe-joined module list for the attacking team.",
    "team_a_role_shell": "Role-shape label (e.g. Tank|DPS) for side A.",
    "team_b_role_shell": "Role-shape label for side B.",
    "tick_count": "Ticks the battle ran before ending or hitting the cap.",
    "raw_outcome": "Engine outcome: team_a_eliminated / team_b_eliminated / mutual_elimination / tick_cap_unresolved.",
    "raw_winner_side": "A or B when a side won outright; blank on mutual elimination or tick cap.",
    "arena_outcome": "Arena framing of the outcome: attacker_clear or defender_hold.",
    "arena_winner_side": "Side credited under arena rules (defender holds ties).",
    "tick_cap_reached": "1 if the battle hit the tick cap unresolved, else 0.",
    "team_a_alive": "Units still alive on side A at battle end.",
    "team_b_alive": "Units still alive on side B at battle end.",
    "team_a_hp_remaining": "Sum of surviving side-A units' HP at battle end.",
    "team_b_hp_remaining": "Sum of surviving side-B units' HP at battle end.",
    "winner_team_id": "Team id of the outright winner; blank when no side won (F7d).",
    "team_a_hp_remaining_pct": "Side A surviving HP as a fraction of side A total starting HP (F7d).",
    "team_b_hp_remaining_pct": "Side B surviving HP as a fraction of side B total starting HP (F7d).",
    "config_hash": "Combat hash (rule-defining values only) stamped on every row (OUT-006 5a).",
    # unit-metric base
    "unit_id": "Stable unit id: side + slot + module name.",
    "side": "Side letter the unit fought on (A defends, B attacks).",
    "team_id": "Team id the unit belongs to (F7e).",
    "team_role": "defender or attacker.",
    "module": "Module (kit) the unit runs.",
    "role": "Module role: Tank, DPS, or Support (F7e).",
    "row": "Formation row: front, middle, or back.",
    "lane": "Formation lane: top, middle, or bottom.",
    "alive_end": "1 if the unit survived the battle, else 0.",
    "death_tick": "Tick the unit died; -1 if it survived (F7e).",
    "hp_end": "Unit HP at battle end.",
    "max_hp": "Unit maximum HP.",
    # replay extras
    "flag_reason": "Why this battle was flagged into the replay file (currently tick_cap) (F9).",
    # team summary (screening)
    "modules": "Pipe-joined module list for the team.",
    "battles": "Total battles this team fought (attack + defense rows).",
    "wins": "Total outright wins across both roles.",
    "losses": "Battles minus wins.",
    "tick_cap_count": "This team's battles that hit the tick cap.",
    "win_rate": "wins / battles as a percentage.",
    "average_ticks": "Mean tick_count across this team's battles.",
    "attack_wins": "Wins while attacking (side B) (F7a restore).",
    "attack_rows": "Battles fought while attacking (F7a restore).",
    "attack_win_rate": "attack_wins / attack_rows as a percentage (F7a restore).",
    "defense_wins": "Wins while defending (side A) (F7a restore).",
    "defense_rows": "Battles fought while defending (F7a restore).",
    "defense_win_rate": "defense_wins / defense_rows as a percentage (F7a restore).",
    "role_shell": "Role-shape label for the team (F7a restore).",
    # module summary (screening)
    "module_id": "Module the summary row describes.",
    "team_count": "Teams in the packet containing this module.",
    "battle_rows_with_module": "Battle rows involving a team that contains this module.",
    "wins_with_module": "Wins by teams containing this module.",
    "win_rate_when_present": "Win percentage for teams containing this module.",
    "tick_cap_rate_when_present": "Tick-cap percentage for teams containing this module.",
    "average_ticks_when_present": "Mean battle length for teams containing this module.",
    # compact screening battle rows
    "defender_alive": "Defender units alive at battle end.",
    "attacker_alive": "Attacker units alive at battle end.",
    "defender_hp_remaining": "Sum of surviving defender HP.",
    "attacker_hp_remaining": "Sum of surviving attacker HP.",
    "defender_hp_remaining_pct": "Defender surviving HP over defender total starting HP.",
    "attacker_hp_remaining_pct": "Attacker surviving HP over attacker total starting HP.",
    "screening_flag_code": "Compact screening flag code (0 = clean; see screening docs).",
    "death_count": "Units on this side that died during the battle.",
}

METRIC_DESCRIPTIONS: dict[str, str] = {
    "actions": "Turns taken (actor selected and alive).",
    "basics": "Basic attacks performed (chosen or forced).",
    "forced_basics": "Basic attacks forced by taunt.",
    "lost_actions_cc": "Turns lost to crowd control.",
    "cooldown_freezes": "Turns where cooldowns did not tick down (CC or taunt).",
    "skill_casts_s1": "Casts of skill slot 1.",
    "skill_casts_s2": "Casts of skill slot 2.",
    "skill_casts_ult": "Casts of the ultimate slot.",
    "damage_dealt": "Total damage dealt (HP damage + shield damage).",
    "hp_damage_dealt": "Damage that landed on HP.",
    "shield_damage_dealt": "Damage absorbed by enemy shields (attacker credit).",
    "damage_taken": "HP damage received.",
    "healing_done": "Effective healing applied (excludes overheal).",
    "overhealing": "Healing wasted above max HP.",
    "hot_healing": "Healing delivered by heal-over-time ticks.",
    "shield_created": "Shield points created (caster credit).",
    "damage_absorbed_by_shield": "Damage soaked by this unit's shields on any ally (caster credit; D6).",
    "shield_expired": "Shield points lost to expiry (caster credit).",
    "shield_overwritten": "Shield points lost to overwrite (old shield's caster credit).",
    "shield_remaining_end": "Shield points still standing at battle end (caster credit).",
    "damage_prevented_by_def": "Damage prevented by this unit's own DEF mitigation (defender credit; D6).",
    "damage_prevented_total": "Derived at export: own shields' absorption + own DEF prevention (D6).",
    "dot_applications": "Damage-over-time effects applied.",
    "dot_ticks": "Damage-over-time ticks that fired.",
    "dot_damage": "Damage dealt by damage-over-time ticks.",
    "buff_applications": "Buffs applied to allies.",
    "debuff_applications": "Debuffs applied to enemies.",
    "taunt_applications": "Taunts applied to enemies.",
    "taunt_forced_basics_caused": "Forced basics this unit's taunts caused (taunter credit).",
    "cc_applications": "Crowd-control effects applied.",
    "targets_selected": "Targets chosen by resolved target rules (TGT-017).",
    "default_target_uses": "Actions that used the default target rule (TGT-017).",
    "conditional_target_uses": "Actions that used a conditional target rule (TGT-017).",
    "aoe_target_count": "Units hit by AoE damage expansions (TGT-017).",
    "invalid_target_attempts": "Actions whose target rule found no valid target (TGT-017).",
    "forced_target_uses": "Actions whose target came from the FORCED rule - a taunt-forced basic (TGT-017).",
    "target_events": "Total attack/skill target events caused by this unit.",
    "unique_targets": "Distinct units this unit targeted.",
}

_SIDE_PREFIXES = ("team_a_", "team_b_", "defender_", "attacker_")
_SIDE_LABELS = {"team_a_": "side A", "team_b_": "side B", "defender_": "defender", "attacker_": "attacker"}


def describe_column(column: str) -> str:
    if column in COLUMN_DESCRIPTIONS:
        return COLUMN_DESCRIPTIONS[column]
    if column in METRIC_DESCRIPTIONS:
        return METRIC_DESCRIPTIONS[column]
    for prefix in _SIDE_PREFIXES:
        if column.startswith(prefix):
            base = column.removeprefix(prefix)
            meaning = METRIC_DESCRIPTIONS.get(base) or COLUMN_DESCRIPTIONS.get(base)
            if meaning:
                return f"{_SIDE_LABELS[prefix]} total: {meaning}"
    return ""


def write_schema_catalog(output_dir: Path, tables: dict[str, list[str]], mode: str = "") -> Path:
    """Auto-generate output_schema_catalog.md from the field-list constants.

    ``tables`` maps output file name -> the exact field list the writer used,
    so the catalog cannot drift from the real outputs (A5).
    """
    lines = [
        "# Output Schema Catalog",
        "",
        "Auto-generated from the writers' field-list constants at run time (A5, 2026-07-16).",
    ]
    if mode:
        lines.append(f"Mode: {mode}")
    lines.append(f"Generated (UTC): {datetime.now(timezone.utc).isoformat()}")
    for file_name, fields in tables.items():
        lines.extend(["", f"## {file_name}", "", "| # | column | meaning |", "| - | ------ | ------- |"])
        for index, field in enumerate(fields):
            lines.append(f"| {index} | {field} | {describe_column(field)} |")
    output_dir.mkdir(parents=True, exist_ok=True)
    path = output_dir / "output_schema_catalog.md"
    path.write_text("\n".join(lines) + "\n")
    return path
