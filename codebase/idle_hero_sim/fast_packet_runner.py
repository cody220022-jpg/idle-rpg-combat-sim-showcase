from __future__ import annotations

import argparse
import csv
import hashlib
import json
import multiprocessing as mp
import sys
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable

from .config import MODULE_PCTS, SKILLSETS, SPEC_VERSION, make_template
from .fast_engine import FastBattleEngine, fast_unit_spec
from .packet_runner import (
    ACTIVE_MODULES,
    ATTACKER_SIDE,
    BATTLE_FIELDS,
    DEFENDER_SIDE,
    EXPORTED_METRIC_FIELDS,
    FORMATION_SLOTS,
    MODULE_SUMMARY_FIELDS,
    PURE_DUPLICATE_CONTROL_MODULES,
    ROLE_ASSIGNMENT_ORDER,
    ROLE_SLOT_PRIORITIES,
    SIDE_METRIC_FIELDS,
    TEAM_FIELDS,
    UNIT_METRIC_FIELDS,
    TeamSpec,
    assign_formation_slots,
    count_rows,
    legal_teams,
    module_summary_rows,
    packet_pairs,
    packet_teams,
    pure_duplicate_control_team,
    team_catalog_rows,
    write_csv,
)

FAST_SIM_VERSION = "fast_simulator_v001"
DEFAULT_MAX_TICKS = 500
PARITY_MAX_TICKS = 1000
DEFAULT_WORKERS = 8
SOURCE_VERSION_LABEL = "fast_simulator_rule_checklist_v005.md"
CODE_VERSION_LABEL = f"{SPEC_VERSION} / {FAST_SIM_VERSION}"


def make_fast_units(team_a: TeamSpec, team_b: TeamSpec):
    specs = []
    for side, team in (("A", team_a), ("B", team_b)):
        for idx, (module, (row, lane)) in enumerate(zip(team.modules, team.formation_slots)):
            uid = f"{side}{idx + 1}_{module.replace('/', '_').replace(' ', '_')}"
            specs.append(fast_unit_spec(uid, make_template(module), side, row=row, lane=lane))
    return specs


def interpret_result(engine: FastBattleEngine) -> dict[str, str | int | float]:
    alive_a = [idx for idx, alive in enumerate(engine.alive) if alive and engine.teams[idx] == "A"]
    alive_b = [idx for idx, alive in enumerate(engine.alive) if alive and engine.teams[idx] == "B"]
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

    return {
        "raw_outcome": raw_outcome,
        "raw_winner_side": raw_winner_side,
        "tick_cap_reached": int(raw_outcome == "tick_cap_unresolved"),
        "team_a_alive": len(alive_a),
        "team_b_alive": len(alive_b),
        "team_a_hp_remaining": round(sum(engine.hp[idx] for idx in alive_a), 6),
        "team_b_hp_remaining": round(sum(engine.hp[idx] for idx in alive_b), 6),
    }


def metric_value(engine: FastBattleEngine, unit_id: str, field: str) -> int | float:
    metrics = engine.metrics
    if field.startswith("skill_casts_"):
        skill_key = field.removeprefix("skill_casts_")
        return metrics.skill_casts.get(unit_id, {}).get(skill_key, 0)
    if field == "target_events":
        return sum(metrics.target_counts.get(unit_id, {}).values())
    if field == "unique_targets":
        return len(metrics.target_counts.get(unit_id, {}))
    return getattr(metrics, field).get(unit_id, 0)


def side_metric_totals(engine: FastBattleEngine, side: str) -> dict[str, int | float]:
    unit_ids = engine.side_unit_ids[side]
    metrics = engine.metrics
    rows = {}
    for field in EXPORTED_METRIC_FIELDS:
        if field.startswith("skill_casts_"):
            skill_key = field.removeprefix("skill_casts_")
            rows[field] = sum(metrics.skill_casts[unit_id][skill_key] for unit_id in unit_ids)
        elif field == "target_events":
            rows[field] = sum(sum(metrics.target_counts.get(unit_id, {}).values()) for unit_id in unit_ids)
        elif field == "unique_targets":
            rows[field] = sum(len(metrics.target_counts.get(unit_id, {})) for unit_id in unit_ids)
        else:
            metric = getattr(metrics, field)
            rows[field] = sum(metric[unit_id] for unit_id in unit_ids)
    rows["death_count"] = sum(1 for death in engine.metrics.deaths if engine.teams[engine.id_to_idx[death["unit"]]] == side)
    return rows


def side_metric_columns(engine: FastBattleEngine) -> dict[str, int | float]:
    columns: dict[str, int | float] = {}
    totals_by_side: dict[str, dict[str, int | float]] = {}
    for prefix, side in (("team_a", "A"), ("team_b", "B")):
        if side not in totals_by_side:
            totals_by_side[side] = side_metric_totals(engine, side)
        for field in SIDE_METRIC_FIELDS:
            columns[f"{prefix}_{field}"] = totals_by_side[side][field]
    return columns


def unit_metric_rows(packet_name: str, battle_index: int, engine: FastBattleEngine) -> list[dict]:
    rows = []
    for idx, unit_id in enumerate(engine.ids):
        row = {
            "packet_name": packet_name,
            "battle_index": battle_index,
            "unit_id": unit_id,
            "side": engine.teams[idx],
            "team_role": "defender" if engine.teams[idx] == DEFENDER_SIDE else "attacker",
            "module": engine.modules[idx],
            "row": engine.positions[idx].row,
            "lane": engine.positions[idx].lane,
            "alive_end": int(engine.alive[idx]),
            "hp_end": round(engine.hp[idx], 6),
            "max_hp": round(engine.max_hp[idx], 6),
        }
        for field in EXPORTED_METRIC_FIELDS:
            value = metric_value(engine, unit_id, field)
            row[field] = round(value, 6) if isinstance(value, float) else value
        rows.append(row)
    return rows


def config_snapshot(max_ticks: int = DEFAULT_MAX_TICKS, workers: int = DEFAULT_WORKERS, batch_size: int = 1000) -> dict:
    return {
        "simulator_core": FAST_SIM_VERSION,
        "source_version_label": SOURCE_VERSION_LABEL,
        "code_version_label": CODE_VERSION_LABEL,
        "default_max_ticks": DEFAULT_MAX_TICKS,
        "max_ticks": max_ticks,
        "parity_max_ticks": PARITY_MAX_TICKS,
        "default_workers": DEFAULT_WORKERS,
        "workers": workers,
        "batch_size": batch_size,
        "team_a_default": "defender",
        "team_b_default": "attacker",
        "attacker_side": ATTACKER_SIDE,
        "defender_side": DEFENDER_SIDE,
        "arena_tick_cap_interpretation": "attacker failure to eliminate defender before tick cap is defender win",
        "active_modules": ACTIVE_MODULES,
        "inactive_defined_modules": ["Fast Taunt Tank", "DoT DPS"],
        "pure_duplicate_control_modules": PURE_DUPLICATE_CONTROL_MODULES,
        "formation_slots": FORMATION_SLOTS,
        "role_slot_priorities": ROLE_SLOT_PRIORITIES,
        "role_assignment_order": ROLE_ASSIGNMENT_ORDER,
        "module_pcts": MODULE_PCTS,
        "skillsets": {
            module: [
                {
                    "key": skill.key,
                    "name": skill.name,
                    "cooldown": skill.cooldown,
                    "damage_mult": skill.damage_mult,
                    "damage_type": skill.damage_type,
                    "target_rule": skill.target_rule,
                    "heal_mult": skill.heal_mult,
                    "shield_kind": skill.shield_kind,
                    "shield_mult": skill.shield_mult,
                    "applies_dot": skill.applies_dot,
                    "applies_taunt": skill.applies_taunt,
                    "applies_cc": skill.applies_cc,
                }
                for skill in skills
            ]
            for module, skills in SKILLSETS.items()
        },
    }


def snapshot_hash(snapshot: dict) -> str:
    return hashlib.sha256(json.dumps(snapshot, sort_keys=True).encode("utf-8")).hexdigest()


def write_config_snapshot(output_dir: Path, max_ticks: int = DEFAULT_MAX_TICKS, workers: int = DEFAULT_WORKERS, batch_size: int = 1000) -> str:
    snapshot = config_snapshot(max_ticks=max_ticks, workers=workers, batch_size=batch_size)
    digest = snapshot_hash(snapshot)
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "config_snapshot.json").write_text(json.dumps(snapshot, indent=2))
    (output_dir / "config_snapshot_hash.txt").write_text(digest + "\n")
    return digest


@dataclass(frozen=True)
class FastBattleTask:
    packet_name: str
    battle_index: int
    defender: TeamSpec
    attacker: TeamSpec
    config_hash: str
    max_ticks: int
    emit_unit_metrics: bool = False


def run_battle(
    packet_name: str,
    battle_index: int,
    defender: TeamSpec,
    attacker: TeamSpec,
    config_hash: str,
    max_ticks: int = DEFAULT_MAX_TICKS,
    emit_unit_metrics: bool = True,
) -> tuple[dict, list[dict]]:
    engine = FastBattleEngine(make_fast_units(defender, attacker), include_self_as_ally=True)
    engine.run(max_ticks=max_ticks)
    row = {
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
        **interpret_result(engine),
        **side_metric_columns(engine),
    }
    rows = unit_metric_rows(packet_name, battle_index, engine) if emit_unit_metrics else []
    return row, rows


def run_battle_task(task: FastBattleTask) -> tuple[dict, list[dict]]:
    return run_battle(
        task.packet_name,
        task.battle_index,
        task.defender,
        task.attacker,
        task.config_hash,
        max_ticks=task.max_ticks,
        emit_unit_metrics=task.emit_unit_metrics,
    )


def battle_row(packet_name: str, battle_index: int, defender: TeamSpec, attacker: TeamSpec, config_hash: str, max_ticks: int = DEFAULT_MAX_TICKS) -> dict:
    row, _ = run_battle(packet_name, battle_index, defender, attacker, config_hash, max_ticks=max_ticks)
    return row


def existing_battle_indexes(path: Path) -> set[int]:
    if not path.exists():
        return set()
    with path.open(newline="") as handle:
        return {int(row["battle_index"]) for row in csv.DictReader(handle) if row.get("battle_index")}


def existing_config_hash(output_dir: Path) -> str | None:
    path = output_dir / "config_snapshot_hash.txt"
    if not path.exists():
        return None
    return path.read_text().strip()


def append_row_batch(path: Path, rows: list[dict], fields: list[str], append: bool):
    if not rows:
        return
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
    max_ticks: int,
    max_rows: int | None = None,
    emit_unit_metrics: bool = False,
) -> Iterable[FastBattleTask]:
    yielded = 0
    for battle_index, defender, attacker in packet_pairs(packet):
        if battle_index in skipped:
            continue
        yield FastBattleTask(packet, battle_index, defender, attacker, config_hash, max_ticks, emit_unit_metrics)
        yielded += 1
        if max_rows is not None and yielded >= max_rows:
            break


def run_battle_tasks(tasks: Iterable[FastBattleTask], workers: int, chunksize: int) -> Iterable[tuple[dict, list[dict]]]:
    if workers <= 1:
        for task in tasks:
            yield run_battle_task(task)
        return
    with mp.Pool(processes=workers) as pool:
        yield from pool.imap(run_battle_task, tasks, chunksize=chunksize)


def run_packet(
    output_dir: Path,
    packet: str,
    max_ticks: int = DEFAULT_MAX_TICKS,
    resume: bool = False,
    max_rows: int | None = None,
    emit_unit_metrics: bool = False,
    workers: int = DEFAULT_WORKERS,
    batch_size: int = 1000,
    progress_every: int = 1000,
) -> dict:
    if workers < 1:
        raise ValueError("workers must be >= 1")
    if batch_size < 1:
        raise ValueError("batch_size must be >= 1")
    candidate_hash = snapshot_hash(config_snapshot(max_ticks=max_ticks, workers=workers, batch_size=batch_size))
    if resume:
        old_hash = existing_config_hash(output_dir)
        if old_hash is not None and old_hash != candidate_hash:
            raise ValueError("resume refused: existing config hash does not match requested fast simulator config")
    config_hash = write_config_snapshot(output_dir, max_ticks=max_ticks, workers=workers, batch_size=batch_size)
    write_csv(output_dir / f"packet_{packet}_team_summary.csv", team_catalog_rows(packet_teams(packet)), TEAM_FIELDS)
    write_csv(output_dir / f"packet_{packet}_module_summary.csv", module_summary_rows(), MODULE_SUMMARY_FIELDS)

    output_path = output_dir / f"packet_{packet}_battles.csv"
    unit_path = output_dir / f"packet_{packet}_unit_metrics.csv"
    replay_path = output_dir / f"packet_{packet}_flagged_replays.jsonl"
    skipped = existing_battle_indexes(output_path) if resume else set()
    started = time.perf_counter()
    rows_written = 0
    unit_rows_written = 0
    tick_cap_rows = 0
    battle_batch: list[dict] = []
    unit_batch: list[dict] = []
    flagged_batch: list[dict] = []
    chunksize = max(1, min(batch_size, 100))
    battle_append = resume
    unit_append = resume
    replay_mode = "a" if resume else "w"

    tasks = battle_tasks(packet, config_hash, skipped, max_ticks=max_ticks, max_rows=max_rows, emit_unit_metrics=emit_unit_metrics)
    with replay_path.open(replay_mode) as replay_handle:
        for row, unit_rows in run_battle_tasks(tasks, workers=workers, chunksize=chunksize):
            battle_batch.append(row)
            rows_written += 1
            if emit_unit_metrics:
                unit_batch.extend(unit_rows)
                unit_rows_written += len(unit_rows)
            if row["tick_cap_reached"]:
                flagged_batch.append(row)
                tick_cap_rows += 1
            if len(battle_batch) >= batch_size:
                append_row_batch(output_path, battle_batch, BATTLE_FIELDS, append=battle_append)
                battle_append = True
                battle_batch.clear()
                if emit_unit_metrics:
                    append_row_batch(unit_path, unit_batch, UNIT_METRIC_FIELDS, append=unit_append)
                    unit_append = True
                    unit_batch.clear()
                for flagged_row in flagged_batch:
                    replay_handle.write(json.dumps(flagged_row) + "\n")
                flagged_batch.clear()
            if progress_every and rows_written % progress_every == 0:
                elapsed = max(time.perf_counter() - started, 1e-9)
                print(f"[fast_packet_runner] {packet}: {rows_written} rows in {elapsed:.1f}s ({rows_written / elapsed:.1f} rows/s)", file=sys.stderr, flush=True)

        append_row_batch(output_path, battle_batch, BATTLE_FIELDS, append=battle_append)
        if emit_unit_metrics:
            append_row_batch(unit_path, unit_batch, UNIT_METRIC_FIELDS, append=unit_append)
        for flagged_row in flagged_batch:
            replay_handle.write(json.dumps(flagged_row) + "\n")

    elapsed = time.perf_counter() - started
    return {
        "simulator_core": FAST_SIM_VERSION,
        "packet": packet,
        "max_ticks": max_ticks,
        "rows_written": rows_written,
        "rows_skipped_by_resume": len(skipped),
        "unit_metrics_emitted": emit_unit_metrics,
        "unit_metric_rows_written": unit_rows_written,
        "tick_cap_rows": tick_cap_rows,
        "workers": workers,
        "batch_size": batch_size,
        "progress_every": progress_every,
        "elapsed_seconds": round(elapsed, 6),
        "rows_per_second": round(rows_written / elapsed, 6) if elapsed > 0 else None,
    }


def run_dry(output_dir: Path, max_ticks: int = DEFAULT_MAX_TICKS):
    output_dir.mkdir(parents=True, exist_ok=True)
    write_config_snapshot(output_dir, max_ticks=max_ticks)
    write_csv(
        output_dir / "dry_run_counts.csv",
        count_rows(),
        ["packet_name", "team_size", "legal_team_count", "expected_rows", "includes_mirrors", "normal_packet"],
    )
    for size in range(1, 6):
        write_csv(output_dir / f"dry_run_team_catalog_{size}v{size}.csv", team_catalog_rows(legal_teams(size)), TEAM_FIELDS)
    write_csv(output_dir / "dry_run_control_team.csv", team_catalog_rows([pure_duplicate_control_team()]), TEAM_FIELDS)
    write_csv(output_dir / "module_summary.csv", module_summary_rows(), MODULE_SUMMARY_FIELDS)


def run_smoke(output_dir: Path, max_ticks: int = DEFAULT_MAX_TICKS, max_rows: int = 20):
    output_dir.mkdir(parents=True, exist_ok=True)
    config_hash = write_config_snapshot(output_dir, max_ticks=max_ticks)
    one = legal_teams(1)
    two = legal_teams(2)
    pairs = [
        ("fast_smoke_1v1", one[0], one[0]),
        ("fast_smoke_1v1", one[1], one[0]),
        ("fast_smoke_2v2", two[0], two[1]),
        ("fast_smoke_2v2", two[1], two[0]),
    ][:max_rows]
    rows = []
    unit_rows = []
    for idx, (packet, defender, attacker) in enumerate(pairs, start=1):
        row, battle_unit_rows = run_battle(packet, idx, defender, attacker, config_hash, max_ticks=max_ticks, emit_unit_metrics=True)
        rows.append(row)
        unit_rows.extend(battle_unit_rows)
    write_csv(output_dir / "fast_smoke_battles.csv", rows, BATTLE_FIELDS)
    write_csv(output_dir / "fast_smoke_unit_metrics.csv", unit_rows, UNIT_METRIC_FIELDS)
    (output_dir / "fast_smoke_summary.md").write_text(
        "\n".join(
            [
                "# Fast Smoke Summary",
                "",
                f"Simulator core: {FAST_SIM_VERSION}",
                f"Rows run: {len(rows)}",
                f"Max ticks: {max_ticks}",
                "Scope: runner wiring/parity smoke only; not balance evidence.",
                f"Tick-cap rows: {sum(int(row['tick_cap_reached']) for row in rows)}",
            ]
        )
        + "\n"
    )


def write_manifest(output_dir: Path, mode: str, packet: str | None, max_ticks: int, workers: int, batch_size: int):
    (output_dir / "run_manifest.md").write_text(
        "\n".join(
            [
                "# Fast Simulator Runner Manifest",
                "",
                f"Generated UTC: {datetime.now(timezone.utc).isoformat()}",
                f"Simulator core: {FAST_SIM_VERSION}",
                f"Mode: {mode}",
                f"Packet: {packet or ''}",
                f"Default max ticks: {DEFAULT_MAX_TICKS}",
                f"Run max ticks: {max_ticks}",
                f"Workers: {workers}",
                f"Batch size: {batch_size}",
                "Balance interpretation: none; technical output only.",
            ]
        )
        + "\n"
    )


def main(argv: list[str] | None = None):
    parser = argparse.ArgumentParser(description="Idle Hero Step 4 fast simulator runner")
    parser.add_argument("--mode", choices=["dry-run", "smoke", "run-packet"], required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--packet", choices=["1v1", "2v2", "3v3", "4v4", "5v5", "control_vs_field"])
    parser.add_argument("--max-ticks", type=int, default=DEFAULT_MAX_TICKS)
    parser.add_argument("--max-rows", type=int)
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--emit-unit-metrics", action="store_true")
    parser.add_argument("--workers", type=int, default=DEFAULT_WORKERS)
    parser.add_argument("--batch-size", type=int, default=1000)
    parser.add_argument("--progress-every", type=int, default=1000)
    args = parser.parse_args(argv)

    args.output_dir.mkdir(parents=True, exist_ok=True)
    summary = None
    if args.mode == "dry-run":
        run_dry(args.output_dir, max_ticks=args.max_ticks)
    elif args.mode == "smoke":
        run_smoke(args.output_dir, max_ticks=args.max_ticks, max_rows=args.max_rows or 20)
    elif args.mode == "run-packet":
        if not args.packet:
            raise SystemExit("--packet is required for run-packet mode")
        summary = run_packet(
            args.output_dir,
            args.packet,
            max_ticks=args.max_ticks,
            resume=args.resume,
            max_rows=args.max_rows,
            emit_unit_metrics=args.emit_unit_metrics,
            workers=args.workers,
            batch_size=args.batch_size,
            progress_every=args.progress_every,
        )
        (args.output_dir / f"packet_{args.packet}_run_summary.json").write_text(json.dumps(summary, indent=2))
    write_manifest(args.output_dir, args.mode, args.packet, args.max_ticks, args.workers, args.batch_size)
    (args.output_dir / "technical_run_status.md").write_text(
        f"# Technical Run Status\n\nSimulator core: {FAST_SIM_VERSION}\nStatus: technical output only; not balance evidence.\n"
    )


if __name__ == "__main__":
    main()
