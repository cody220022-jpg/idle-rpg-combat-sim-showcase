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
from .config_provenance import combat_config, combat_hash_of, config_hash_of, provenance
from .fast_opcode_core import OpcodeTeam, compile_teams, opcode_battle_row
from .fast_packet_runner import DEFAULT_MAX_TICKS, PARITY_MAX_TICKS
from .run_reports import DEFAULT_MAX_FLAGGED_REPLAYS, FlaggedReplayWriter, write_run_reports, write_schema_catalog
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
    guard_large_run,
    legal_teams,
    module_summary_rows,
    packet_pairs,
    packet_teams,
    structural_combat_config,
    team_catalog_rows,
    validate_module_registry,
    write_csv,
)

OPCODE_SIM_VERSION = "fast_opcode_core_v001"
# L6 (ruled 2026-07-16): workers default 1 everywhere for now; future default
# becomes packet-size- and ladder-driven once benching completes.
DEFAULT_WORKERS = 1
SOURCE_VERSION_LABEL = "fast_simulator_rule_checklist_v005.md"
CODE_VERSION_LABEL = f"{SPEC_VERSION} / {OPCODE_SIM_VERSION}"


def config_snapshot(max_ticks: int = DEFAULT_MAX_TICKS, workers: int = DEFAULT_WORKERS, batch_size: int = 1000) -> dict:
    combat = combat_config(max_ticks, structural_combat_config())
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
        "combat": combat,
        "combat_hash": combat_hash_of(combat),
        "row_hash_semantics": "battle rows and run summaries carry combat_hash (rule-defining values only; OUT-006 5a ruling 2026-07-16)",
        "provenance": provenance(),
    }


def snapshot_hash(snapshot: dict) -> str:
    # Full-snapshot hash minus volatile provenance (git/timestamp); includes
    # execution settings. Rows carry the combat_hash instead (5a ruling).
    return config_hash_of(snapshot)


def write_config_snapshot(output_dir: Path, max_ticks: int, workers: int, batch_size: int) -> str:
    """Write the receipt files; return the COMBAT hash for row stamping."""
    snapshot = config_snapshot(max_ticks=max_ticks, workers=workers, batch_size=batch_size)
    digest = snapshot_hash(snapshot)
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "config_snapshot.json").write_text(json.dumps(snapshot, indent=2))
    (output_dir / "config_snapshot_hash.txt").write_text(digest + "\n")
    (output_dir / "combat_hash.txt").write_text(snapshot["combat_hash"] + "\n")
    return snapshot["combat_hash"]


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


def run_packet(
    output_dir: Path,
    packet: str,
    max_ticks: int = DEFAULT_MAX_TICKS,
    max_rows: int | None = None,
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
    validate_module_registry()  # MOD-020 (ruled 16a)
    guard_large_run(len(packet_teams(packet)) ** 2, allow_large_run)  # PKT-022 (ruled F1)
    config_hash = write_config_snapshot(output_dir, max_ticks=max_ticks, workers=workers, batch_size=batch_size)
    write_csv(output_dir / f"packet_{packet}_team_catalog.csv", team_catalog_rows(packet_teams(packet)), TEAM_FIELDS)
    write_csv(output_dir / f"packet_{packet}_module_summary.csv", module_summary_rows(), MODULE_SUMMARY_FIELDS)

    output_path = output_dir / f"packet_{packet}_battles.csv"
    replay_path = output_dir / f"packet_{packet}_flagged_replays.jsonl"
    total_rows = len(packet_teams(packet)) ** 2
    planned_rows = min(total_rows, max_rows) if max_rows is not None else total_rows
    rows_written = 0
    tick_cap_rows = 0
    batch = []
    append = False
    chunksize = max(1, min(batch_size, 500))
    started = time.perf_counter()
    tasks = index_battle_tasks(packet, config_hash, max_ticks=max_ticks, max_rows=max_rows)
    with FlaggedReplayWriter(replay_path, cap=max_flagged_replays) as replay_writer:
        for row in run_index_tasks(packet, tasks, workers=workers, chunksize=chunksize):
            batch.append(row)
            rows_written += 1
            if row["tick_cap_reached"]:
                replay_writer.write(row, reason="tick_cap")
                tick_cap_rows += 1
            if len(batch) >= batch_size:
                append_row_batch(output_path, batch, BATTLE_FIELDS, append)
                append = True
                batch.clear()
            if progress_every and rows_written % progress_every == 0:
                elapsed = max(time.perf_counter() - started, 1e-9)
                print(f"[fast_opcode_runner] {packet}: {rows_written} rows in {elapsed:.1f}s ({rows_written / elapsed:.1f} rows/s)", file=sys.stderr, flush=True)
        append_row_batch(output_path, batch, BATTLE_FIELDS, append)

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
        **replay_writer.summary(),
    }
    (output_dir / f"packet_{packet}_run_summary.json").write_text(json.dumps(summary, indent=2))
    # F7f shared wrapper (writes technical_run_status.md + integrity summary);
    # A4 capped-run label; A5 schema catalog.
    write_run_reports(
        output_dir,
        packet,
        mode="opcode runner (Mode 3 battle rows)",
        expected_rows=planned_rows,
        rows_written=rows_written,
        combat_hash=config_hash,
        capped=max_rows is not None,
        tick_cap_rows=tick_cap_rows,
        extra=replay_writer.summary(),
    )
    write_schema_catalog(
        output_dir,
        {
            f"packet_{packet}_battles.csv": BATTLE_FIELDS,
            f"packet_{packet}_team_catalog.csv": TEAM_FIELDS,
            f"packet_{packet}_module_summary.csv": MODULE_SUMMARY_FIELDS,
            f"packet_{packet}_flagged_replays.jsonl": ["flag_reason"] + BATTLE_FIELDS,
        },
        mode="opcode runner (Mode 3 battle rows)",
    )
    from .roster_execution import write_row_seeds
    write_row_seeds(output_dir,packet,max_ticks)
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
    parser.add_argument("--allow-large-run", action="store_true", help="Explicitly permit runs above the PKT-022 large-run row threshold")
    parser.add_argument("--max-flagged-replays", type=int, default=DEFAULT_MAX_FLAGGED_REPLAYS, help="Cap on flagged replay rows written (F9); 0 = unlimited")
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
            allow_large_run=args.allow_large_run,
            max_flagged_replays=args.max_flagged_replays,
        )
    write_manifest(args.output_dir, args.mode, args.packet, args.max_ticks, args.workers, args.batch_size)
    if summary is not None:
        print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
