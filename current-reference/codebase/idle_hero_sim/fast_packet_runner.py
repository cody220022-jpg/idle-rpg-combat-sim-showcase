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
from .config_provenance import combat_config, combat_hash_of, config_hash_of, provenance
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
    guard_large_run,
    structural_combat_config,
    team_catalog_rows,
    validate_module_registry,
    write_csv,
)
from .run_reports import DEFAULT_MAX_FLAGGED_REPLAYS, FlaggedReplayWriter, write_run_reports, write_schema_catalog

FAST_SIM_VERSION = "fast_simulator_v001"
DEFAULT_MAX_TICKS = 500
PARITY_MAX_TICKS = 1000
# L6 (ruled 2026-07-16): workers default 1 everywhere for now; future default
# becomes packet-size- and ladder-driven once benching completes.
DEFAULT_WORKERS = 1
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

    max_hp_a = sum(engine.max_hp[idx] for idx in range(len(engine.ids)) if engine.teams[idx] == "A")
    max_hp_b = sum(engine.max_hp[idx] for idx in range(len(engine.ids)) if engine.teams[idx] == "B")
    hp_a = sum(engine.hp[idx] for idx in alive_a)
    hp_b = sum(engine.hp[idx] for idx in alive_b)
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


def metric_value(engine: FastBattleEngine, unit_id: str, field: str) -> int | float:
    metrics = engine.metrics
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
        elif field == "damage_prevented_total":
            rows[field] = sum(
                metrics.damage_absorbed_by_shield.get(unit_id, 0) + metrics.damage_prevented_by_def.get(unit_id, 0)
                for unit_id in unit_ids
            )
        else:
            metric = getattr(metrics, field)
            rows[field] = sum(metric[unit_id] for unit_id in unit_ids)
    rows["death_count"] = sum(1 for death in engine.metrics.deaths if engine.teams[engine.id_to_idx[death["unit"]]] == side)
    return rows


def _rint2(value):
    from .binary_unit_metrics import rint_hundredths
    return rint_hundredths(value)


def side_metric_columns(engine: FastBattleEngine) -> dict[str, int | float]:
    columns: dict[str, int | float] = {}
    totals_by_side: dict[str, dict[str, int | float]] = {}
    for prefix, side in (("team_a", "A"), ("team_b", "B")):
        if side not in totals_by_side:
            totals_by_side[side] = side_metric_totals(engine, side)
        from .binary_unit_metrics import round_recorded_metric
        for field in SIDE_METRIC_FIELDS:
            columns[f"{prefix}_{field}"] = round_recorded_metric(totals_by_side[side][field], field)
    return columns


def unit_metric_rows(packet_name: str, battle_index: int, engine: FastBattleEngine, defender_team_id: str = "", attacker_team_id: str = "") -> list[dict]:
    death_ticks = {death["unit"]: death["tick"] for death in engine.metrics.deaths}
    rows = []
    for idx, unit_id in enumerate(engine.ids):
        row = {
            "packet_name": packet_name,
            "battle_index": battle_index,
            "unit_id": unit_id,
            "side": engine.teams[idx],
            "team_id": defender_team_id if engine.teams[idx] == DEFENDER_SIDE else attacker_team_id,
            "team_role": "defender" if engine.teams[idx] == DEFENDER_SIDE else "attacker",
            "module": engine.modules[idx],
            "role": engine.roles[idx],
            "row": engine.positions[idx].row,
            "lane": engine.positions[idx].lane,
            "alive_end": int(engine.alive[idx]),
            "death_tick": -1 if engine.alive[idx] else death_ticks.get(unit_id, -1),
            "hp_end": _rint2(engine.hp[idx]),
            "max_hp": _rint2(engine.max_hp[idx]),
        }
        for field in EXPORTED_METRIC_FIELDS:
            value = metric_value(engine, unit_id, field)
            row[field] = _rint2(value) if isinstance(value, float) else value
        rows.append(row)
    return rows


def config_snapshot(max_ticks: int = DEFAULT_MAX_TICKS, workers: int = DEFAULT_WORKERS, batch_size: int = 1000) -> dict:
    combat = combat_config(max_ticks, structural_combat_config())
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
        "combat": combat,
        "combat_hash": combat_hash_of(combat),
        "row_hash_semantics": "battle rows and run summaries carry combat_hash (rule-defining values only; OUT-006 5a ruling 2026-07-16)",
        "provenance": provenance(),
    }


def snapshot_hash(snapshot: dict) -> str:
    # Full-snapshot hash minus volatile provenance (git/timestamp); includes
    # execution settings. Resume guards compare this value.
    return config_hash_of(snapshot)


def write_config_snapshot(output_dir: Path, max_ticks: int = DEFAULT_MAX_TICKS, workers: int = DEFAULT_WORKERS, batch_size: int = 1000) -> str:
    """Write the receipt files; return the COMBAT hash for row stamping."""
    snapshot = config_snapshot(max_ticks=max_ticks, workers=workers, batch_size=batch_size)
    digest = snapshot_hash(snapshot)
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "config_snapshot.json").write_text(json.dumps(snapshot, indent=2))
    (output_dir / "config_snapshot_hash.txt").write_text(digest + "\n")
    (output_dir / "combat_hash.txt").write_text(snapshot["combat_hash"] + "\n")
    return snapshot["combat_hash"]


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
    crit=None,
) -> tuple[dict, list[dict]]:
    from .roster_execution import context
    crit = context(packet_name,battle_index,max_ticks,crit,modules=defender.modules + attacker.modules)
    engine = FastBattleEngine(make_fast_units(defender, attacker), include_self_as_ally=True, crit=crit)
    engine.run(max_ticks=max_ticks)
    result = interpret_result(engine)
    winner_side = result["raw_winner_side"]
    row = {
        "winner_team_id": defender.team_id if winner_side == "A" else attacker.team_id if winner_side == "B" else "",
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
    rows = unit_metric_rows(packet_name, battle_index, engine, defender.team_id, attacker.team_id) if emit_unit_metrics else []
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
    if fields is BATTLE_FIELDS:
        # typed battle-row rendering (Cody ruling 2026-07-20; see
        # packet_runner.write_csv for the full provenance)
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
    allow_large_run: bool = False,
    max_flagged_replays: int = DEFAULT_MAX_FLAGGED_REPLAYS,
) -> dict:
    if workers < 1:
        raise ValueError("workers must be >= 1")
    if batch_size < 1:
        raise ValueError("batch_size must be >= 1")
    guard_large_run(len(packet_teams(packet)) ** 2, allow_large_run)  # PKT-022 (ruled F1)
    candidate_hash = snapshot_hash(config_snapshot(max_ticks=max_ticks, workers=workers, batch_size=batch_size))
    if resume:
        old_hash = existing_config_hash(output_dir)
        if old_hash is not None and old_hash != candidate_hash:
            raise ValueError("resume refused: existing config hash does not match requested fast simulator config")
    validate_module_registry()  # MOD-020 (ruled 16a)
    config_hash = write_config_snapshot(output_dir, max_ticks=max_ticks, workers=workers, batch_size=batch_size)
    write_csv(output_dir / f"packet_{packet}_team_catalog.csv", team_catalog_rows(packet_teams(packet)), TEAM_FIELDS)
    write_csv(output_dir / f"packet_{packet}_module_summary.csv", module_summary_rows(), MODULE_SUMMARY_FIELDS)

    output_path = output_dir / f"packet_{packet}_battles.csv"
    unit_path = output_dir / f"packet_{packet}_unit_metrics.csv"
    replay_path = output_dir / f"packet_{packet}_flagged_replays.jsonl"
    skipped = existing_battle_indexes(output_path) if resume else set()
    # F7f: planned row count from the SAME pair generator the task stream uses.
    planned_rows = sum(1 for battle_index, _, _ in packet_pairs(packet) if battle_index not in skipped)
    if max_rows is not None:
        planned_rows = min(planned_rows, max_rows)
    started = time.perf_counter()
    rows_written = 0
    unit_rows_written = 0
    tick_cap_rows = 0
    battle_batch: list[dict] = []
    unit_batch: list[dict] = []
    chunksize = max(1, min(batch_size, 100))
    battle_append = resume
    unit_append = resume

    tasks = battle_tasks(packet, config_hash, skipped, max_ticks=max_ticks, max_rows=max_rows, emit_unit_metrics=emit_unit_metrics)
    with FlaggedReplayWriter(replay_path, cap=max_flagged_replays, resume=resume) as replay_writer:
        for row, unit_rows in run_battle_tasks(tasks, workers=workers, chunksize=chunksize):
            battle_batch.append(row)
            rows_written += 1
            if emit_unit_metrics:
                unit_batch.extend(unit_rows)
                unit_rows_written += len(unit_rows)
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
                print(f"[fast_packet_runner] {packet}: {rows_written} rows in {elapsed:.1f}s ({rows_written / elapsed:.1f} rows/s)", file=sys.stderr, flush=True)

        append_row_batch(output_path, battle_batch, BATTLE_FIELDS, append=battle_append)
        if emit_unit_metrics:
            append_row_batch(unit_path, unit_batch, UNIT_METRIC_FIELDS, append=unit_append)

    elapsed = time.perf_counter() - started
    summary = {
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
        **replay_writer.summary(),
    }
    # F7f shared wrapper + A4 capped-run label + A5 schema catalog.
    write_run_reports(
        output_dir,
        packet,
        mode="fast runner (Mode 3 battle rows)",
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
    write_schema_catalog(output_dir, catalog_tables, mode="fast runner (Mode 3 battle rows)")
    from .roster_execution import write_row_seeds
    write_row_seeds(output_dir,packet,max_ticks)
    return summary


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
    from .config import VALIDATION_FIXTURES
    if VALIDATION_FIXTURES:
        write_csv(output_dir / "dry_run_control_team.csv", team_catalog_rows([pure_duplicate_control_team()]), TEAM_FIELDS)
    write_csv(output_dir / "module_summary.csv", module_summary_rows(), MODULE_SUMMARY_FIELDS)


def run_smoke(output_dir: Path, max_ticks: int = DEFAULT_MAX_TICKS, max_rows: int = 20):
    output_dir.mkdir(parents=True, exist_ok=True)
    validate_module_registry()  # MOD-020 (ruled 16a)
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
    from .roster_execution import write_smoke_seeds
    write_smoke_seeds(output_dir,rows,max_ticks)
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
    parser.add_argument("--allow-large-run", action="store_true", help="Explicitly permit runs above the PKT-022 large-run row threshold")
    parser.add_argument("--max-flagged-replays", type=int, default=DEFAULT_MAX_FLAGGED_REPLAYS, help="Cap on flagged replay rows written (F9); 0 = unlimited")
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
            allow_large_run=args.allow_large_run,
            max_flagged_replays=args.max_flagged_replays,
        )
        (args.output_dir / f"packet_{args.packet}_run_summary.json").write_text(json.dumps(summary, indent=2))
    write_manifest(args.output_dir, args.mode, args.packet, args.max_ticks, args.workers, args.batch_size)
    if args.mode != "run-packet":
        # run-packet gets its status from the F7f shared wrapper inside
        # run_packet; only the non-packet modes keep the generic stub.
        (args.output_dir / "technical_run_status.md").write_text(
            f"# Technical Run Status\n\nSimulator core: {FAST_SIM_VERSION}\nStatus: technical output only; not balance evidence.\n"
        )


if __name__ == "__main__":
    main()
