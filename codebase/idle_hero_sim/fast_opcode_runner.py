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

from .config import MODULE_PCTS, SKILLSETS, SPEC_VERSION
from .fast_opcode_core import OpcodeTeam, compile_teams, opcode_battle_row
from .fast_packet_runner import DEFAULT_MAX_TICKS, PARITY_MAX_TICKS
from .packet_runner import (
    ACTIVE_MODULES,
    ATTACKER_SIDE,
    BATTLE_FIELDS,
    DEFENDER_SIDE,
    FORMATION_SLOTS,
    MODULE_SUMMARY_FIELDS,
    PURE_DUPLICATE_CONTROL_MODULES,
    ROLE_ASSIGNMENT_ORDER,
    ROLE_SLOT_PRIORITIES,
    TEAM_FIELDS,
    count_rows,
    legal_teams,
    module_summary_rows,
    packet_pairs,
    packet_teams,
    team_catalog_rows,
    write_csv,
)

OPCODE_SIM_VERSION = "fast_opcode_core_v001"
DEFAULT_WORKERS = 8
SOURCE_VERSION_LABEL = "fast_simulator_rule_checklist_v005.md"
CODE_VERSION_LABEL = f"{SPEC_VERSION} / {OPCODE_SIM_VERSION}"


def config_snapshot(max_ticks: int = DEFAULT_MAX_TICKS, workers: int = DEFAULT_WORKERS, batch_size: int = 1000) -> dict:
    return {
        "simulator_core": OPCODE_SIM_VERSION,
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


def write_config_snapshot(output_dir: Path, max_ticks: int, workers: int, batch_size: int) -> str:
    snapshot = config_snapshot(max_ticks=max_ticks, workers=workers, batch_size=batch_size)
    digest = snapshot_hash(snapshot)
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "config_snapshot.json").write_text(json.dumps(snapshot, indent=2))
    (output_dir / "config_snapshot_hash.txt").write_text(digest + "\n")
    return digest


@dataclass(frozen=True)
class OpcodeTask:
    packet_name: str
    battle_index: int
    defender: OpcodeTeam
    attacker: OpcodeTeam
    config_hash: str
    max_ticks: int


@dataclass(frozen=True)
class OpcodeIndexTask:
    packet_name: str
    battle_index: int
    defender_idx: int
    attacker_idx: int
    config_hash: str
    max_ticks: int


_WORKER_TEAMS: list[OpcodeTeam] | None = None


def init_worker_teams(packet: str):
    global _WORKER_TEAMS
    _WORKER_TEAMS = compiled_packet_teams(packet)


def run_task(task: OpcodeTask) -> dict:
    return opcode_battle_row(task.packet_name, task.battle_index, task.defender, task.attacker, task.config_hash, task.max_ticks)


def run_index_task(task: OpcodeIndexTask) -> dict:
    if _WORKER_TEAMS is None:
        raise RuntimeError("opcode worker teams not initialized")
    return opcode_battle_row(
        task.packet_name,
        task.battle_index,
        _WORKER_TEAMS[task.defender_idx],
        _WORKER_TEAMS[task.attacker_idx],
        task.config_hash,
        task.max_ticks,
    )


def compiled_packet_teams(packet: str) -> list[OpcodeTeam]:
    return compile_teams(packet_teams(packet))


def battle_tasks(packet: str, config_hash: str, max_ticks: int, max_rows: int | None = None) -> Iterable[OpcodeTask]:
    teams = compiled_packet_teams(packet)
    yielded = 0
    for battle_index, defender, attacker in packet_pairs(packet):
        defender_idx = int(defender.team_id.split("_T", 1)[1]) - 1
        attacker_idx = int(attacker.team_id.split("_T", 1)[1]) - 1
        yield OpcodeTask(packet, battle_index, teams[defender_idx], teams[attacker_idx], config_hash, max_ticks)
        yielded += 1
        if max_rows is not None and yielded >= max_rows:
            break


def index_battle_tasks(packet: str, config_hash: str, max_ticks: int, max_rows: int | None = None) -> Iterable[OpcodeIndexTask]:
    teams = packet_teams(packet)
    yielded = 0
    battle_index = 1
    for defender_idx in range(len(teams)):
        for attacker_idx in range(len(teams)):
            yield OpcodeIndexTask(packet, battle_index, defender_idx, attacker_idx, config_hash, max_ticks)
            yielded += 1
            battle_index += 1
            if max_rows is not None and yielded >= max_rows:
                return


def run_tasks(tasks: Iterable[OpcodeTask], workers: int, chunksize: int) -> Iterable[dict]:
    if workers <= 1:
        for task in tasks:
            yield run_task(task)
        return
    with mp.Pool(processes=workers) as pool:
        yield from pool.imap(run_task, tasks, chunksize=chunksize)


def run_index_tasks(packet: str, tasks: Iterable[OpcodeIndexTask], workers: int, chunksize: int) -> Iterable[dict]:
    if workers <= 1:
        teams = compiled_packet_teams(packet)
        for task in tasks:
            yield opcode_battle_row(task.packet_name, task.battle_index, teams[task.defender_idx], teams[task.attacker_idx], task.config_hash, task.max_ticks)
        return
    with mp.Pool(processes=workers, initializer=init_worker_teams, initargs=(packet,)) as pool:
        yield from pool.imap(run_index_task, tasks, chunksize=chunksize)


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


def run_packet(
    output_dir: Path,
    packet: str,
    max_ticks: int = DEFAULT_MAX_TICKS,
    max_rows: int | None = None,
    workers: int = DEFAULT_WORKERS,
    batch_size: int = 1000,
    progress_every: int = 1000,
) -> dict:
    if workers < 1:
        raise ValueError("workers must be >= 1")
    if batch_size < 1:
        raise ValueError("batch_size must be >= 1")
    config_hash = write_config_snapshot(output_dir, max_ticks=max_ticks, workers=workers, batch_size=batch_size)
    write_csv(output_dir / f"packet_{packet}_team_summary.csv", team_catalog_rows(packet_teams(packet)), TEAM_FIELDS)
    write_csv(output_dir / f"packet_{packet}_module_summary.csv", module_summary_rows(), MODULE_SUMMARY_FIELDS)

    output_path = output_dir / f"packet_{packet}_battles.csv"
    replay_path = output_dir / f"packet_{packet}_flagged_replays.jsonl"
    rows_written = 0
    tick_cap_rows = 0
    batch = []
    flagged = []
    append = False
    chunksize = max(1, min(batch_size, 500))
    started = time.perf_counter()
    tasks = index_battle_tasks(packet, config_hash, max_ticks=max_ticks, max_rows=max_rows)
    with replay_path.open("w") as replay_handle:
        for row in run_index_tasks(packet, tasks, workers=workers, chunksize=chunksize):
            batch.append(row)
            rows_written += 1
            if row["tick_cap_reached"]:
                flagged.append(row)
                tick_cap_rows += 1
            if len(batch) >= batch_size:
                append_row_batch(output_path, batch, BATTLE_FIELDS, append)
                append = True
                batch.clear()
                for flagged_row in flagged:
                    replay_handle.write(json.dumps(flagged_row) + "\n")
                flagged.clear()
            if progress_every and rows_written % progress_every == 0:
                elapsed = max(time.perf_counter() - started, 1e-9)
                print(f"[fast_opcode_runner] {packet}: {rows_written} rows in {elapsed:.1f}s ({rows_written / elapsed:.1f} rows/s)", file=sys.stderr, flush=True)
        append_row_batch(output_path, batch, BATTLE_FIELDS, append)
        for flagged_row in flagged:
            replay_handle.write(json.dumps(flagged_row) + "\n")

    elapsed = time.perf_counter() - started
    summary = {
        "simulator_core": OPCODE_SIM_VERSION,
        "packet": packet,
        "max_ticks": max_ticks,
        "rows_written": rows_written,
        "tick_cap_rows": tick_cap_rows,
        "workers": workers,
        "batch_size": batch_size,
        "progress_every": progress_every,
        "elapsed_seconds": round(elapsed, 6),
        "rows_per_second": round(rows_written / elapsed, 6) if elapsed > 0 else None,
    }
    (output_dir / f"packet_{packet}_run_summary.json").write_text(json.dumps(summary, indent=2))
    (output_dir / "technical_run_status.md").write_text(
        "\n".join([
            "# Fast Opcode Technical Run Status",
            "",
            f"Simulator core: {OPCODE_SIM_VERSION}",
            f"Packet: {packet}",
            f"Rows written: {rows_written}",
            f"Tick-cap rows: {tick_cap_rows}",
            "Purpose: technical opcode-core validation/performance output only; not balance analysis.",
        ]) + "\n"
    )
    return summary


def run_dry(output_dir: Path, max_ticks: int = DEFAULT_MAX_TICKS):
    output_dir.mkdir(parents=True, exist_ok=True)
    write_config_snapshot(output_dir, max_ticks=max_ticks, workers=DEFAULT_WORKERS, batch_size=1000)
    write_csv(output_dir / "dry_run_counts.csv", count_rows(), ["packet_name", "team_size", "legal_team_count", "expected_rows", "includes_mirrors", "normal_packet"])
    for size in range(1, 6):
        write_csv(output_dir / f"dry_run_team_catalog_{size}v{size}.csv", team_catalog_rows(legal_teams(size)), TEAM_FIELDS)


def write_manifest(output_dir: Path, mode: str, packet: str | None, max_ticks: int, workers: int, batch_size: int):
    (output_dir / "run_manifest.md").write_text(
        "\n".join([
            "# Fast Opcode Runner Manifest",
            "",
            f"Generated UTC: {datetime.now(timezone.utc).isoformat()}",
            f"Simulator core: {OPCODE_SIM_VERSION}",
            f"Mode: {mode}",
            f"Packet: {packet or ''}",
            f"Default max ticks: {DEFAULT_MAX_TICKS}",
            f"Run max ticks: {max_ticks}",
            f"Workers: {workers}",
            f"Batch size: {batch_size}",
            "Balance interpretation: none; technical output only.",
        ]) + "\n"
    )


def main(argv: list[str] | None = None):
    parser = argparse.ArgumentParser(description="Idle Hero Step 4 fast opcode simulator runner")
    parser.add_argument("--mode", choices=["dry-run", "run-packet"], required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--packet", choices=["1v1", "2v2", "3v3", "4v4", "5v5"])
    parser.add_argument("--max-ticks", type=int, default=DEFAULT_MAX_TICKS)
    parser.add_argument("--max-rows", type=int)
    parser.add_argument("--workers", type=int, default=DEFAULT_WORKERS)
    parser.add_argument("--batch-size", type=int, default=1000)
    parser.add_argument("--progress-every", type=int, default=1000)
    args = parser.parse_args(argv)

    args.output_dir.mkdir(parents=True, exist_ok=True)
    summary = None
    if args.mode == "dry-run":
        run_dry(args.output_dir, max_ticks=args.max_ticks)
    elif args.mode == "run-packet":
        if not args.packet:
            raise SystemExit("--packet is required for run-packet mode")
        summary = run_packet(
            args.output_dir,
            args.packet,
            max_ticks=args.max_ticks,
            max_rows=args.max_rows,
            workers=args.workers,
            batch_size=args.batch_size,
            progress_every=args.progress_every,
        )
    write_manifest(args.output_dir, args.mode, args.packet, args.max_ticks, args.workers, args.batch_size)
    if summary is not None:
        print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
