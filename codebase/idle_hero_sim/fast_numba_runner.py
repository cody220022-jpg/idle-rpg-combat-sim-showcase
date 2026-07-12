from __future__ import annotations

import argparse
import csv
import hashlib
import json
import multiprocessing as mp
import shutil
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable

import numpy as np

from .binary_unit_metrics import (
    BinaryTableWriter,
    BinaryUnitMetricWriter,
    UNIT_METRIC_ARRAY_FIELDS,
    UNIT_METRIC_STRING_FIELDS_ORDERED,
    battle_binary_dir,
    battle_binary_manifest_path,
    unit_metric_binary_dir,
    unit_metric_binary_manifest_path,
    write_binary_table_manifest,
    write_binary_table_shard,
    write_binary_unit_metric_manifest,
    write_binary_unit_metric_shard,
)
from .config import MODULE_PCTS, SKILLSETS, SPEC_VERSION
from .fast_numba_core import (
    combine_team_arrays,
    combined_team_workspace,
    numba_battle_values_and_unit_rows_from_arrays,
    numba_battle_values_and_unit_columns_from_arrays,
    fill_combined_team_workspace,
    numba_battle_values_from_arrays,
    numba_team_arrays,
    simulate_numba_battle,
)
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
    UNIT_METRIC_FIELDS,
    count_rows,
    module_summary_rows,
    packet_pairs,
    packet_teams,
    team_catalog_rows,
    write_csv,
)
from .team_aggregate import TeamAggregator, write_team_aggregate_csv
from .team_aggregate_flags import (
    flag_team_aggregate,
    write_flags_csv,
    write_followups_csv,
)

NUMBA_SIM_VERSION = "fast_numba_core_v001"
DEFAULT_WORKERS = 1
DIAGNOSTIC_TEAM_SIZES = (1, 2, 3, 4, 5)
SOURCE_VERSION_LABEL = "fast_simulator_rule_checklist_v005.md"
CODE_VERSION_LABEL = f"{SPEC_VERSION} / {NUMBA_SIM_VERSION}"


def config_snapshot(
    max_ticks: int = DEFAULT_MAX_TICKS,
    workers: int = DEFAULT_WORKERS,
    batch_size: int = 1000,
    pseudo_module_count: int = 0,
    emit_unit_metrics: bool = False,
    battle_output_format: str = "csv",
    unit_metric_format: str = "csv",
    shard_worker_output: bool = False,
) -> dict:
    snapshot = {
        "simulator_core": NUMBA_SIM_VERSION,
        "source_version_label": SOURCE_VERSION_LABEL,
        "code_version_label": CODE_VERSION_LABEL,
        "default_max_ticks": DEFAULT_MAX_TICKS,
        "max_ticks": max_ticks,
        "parity_max_ticks": PARITY_MAX_TICKS,
        "default_workers": DEFAULT_WORKERS,
        "workers": workers,
        "batch_size": batch_size,
        "unit_metrics_enabled": emit_unit_metrics,
        "shard_worker_output": shard_worker_output,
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
    if pseudo_module_count:
        from .fast_screening_runner import pseudo_benchmark_modules, pseudo_module_metadata

        snapshot["pseudo_module_count"] = pseudo_module_count
        snapshot["performance_only"] = True
        snapshot["balance_valid"] = False
        snapshot["pseudo_modules"] = [
            pseudo_module_metadata(module) for module in pseudo_benchmark_modules(pseudo_module_count)
        ]
    return snapshot


def snapshot_hash(snapshot: dict) -> str:
    return hashlib.sha256(json.dumps(snapshot, sort_keys=True).encode("utf-8")).hexdigest()


def write_config_snapshot(
    output_dir: Path,
    max_ticks: int,
    workers: int,
    batch_size: int,
    pseudo_module_count: int = 0,
    emit_unit_metrics: bool = False,
    battle_output_format: str = "csv",
    unit_metric_format: str = "csv",
    shard_worker_output: bool = False,
) -> str:
    snapshot = config_snapshot(
        max_ticks=max_ticks,
        workers=workers,
        batch_size=batch_size,
        pseudo_module_count=pseudo_module_count,
        emit_unit_metrics=emit_unit_metrics,
        battle_output_format=battle_output_format,
        unit_metric_format=unit_metric_format,
        shard_worker_output=shard_worker_output,
    )
    digest = snapshot_hash(snapshot)
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "config_snapshot.json").write_text(json.dumps(snapshot, indent=2))
    (output_dir / "config_snapshot_hash.txt").write_text(digest + "\n")
    return digest


def append_row_batch(path: Path, rows: list[dict], fields: list[str], append: bool):
    if not rows:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    write_header = not append or not path.exists()
    mode = "a" if append else "w"
    with path.open(mode, newline="") as handle:
        writer = csv.writer(handle)
        if write_header:
            writer.writerow(fields)
        writer.writerows([[row[field] for field in fields] for row in rows])


def append_value_batch(path: Path, rows: list[list], fields: list[str], append: bool):
    if not rows:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    write_header = not append or not path.exists()
    mode = "a" if append else "w"
    with path.open(mode, newline="") as handle:
        writer = csv.writer(handle)
        if write_header:
            writer.writerow(fields)
        writer.writerows(rows)


def diagnostic_packet_teams(packet: str, pseudo_module_count: int = 0):
    if pseudo_module_count:
        from .fast_screening_runner import pseudo_benchmark_teams

        return pseudo_benchmark_teams(pseudo_module_count, int(packet[0]))
    return packet_teams(packet)


def packet_team_arrays(packet: str, pseudo_module_count: int = 0):
    teams = diagnostic_packet_teams(packet, pseudo_module_count=pseudo_module_count)
    return teams, [numba_team_arrays(team) for team in teams]


def warm_numba(packet: str = "1v1", max_ticks: int = PARITY_MAX_TICKS) -> float:
    teams, arrays = packet_team_arrays(packet)
    combined = combine_team_arrays(arrays[0], arrays[0])
    started = time.perf_counter()
    simulate_numba_battle(*combined[:2], max_ticks, *combined[3:])
    numba_battle_values_from_arrays(packet, 1, teams[0], teams[0], "warmup", max_ticks, combined)
    return time.perf_counter() - started


@dataclass(frozen=True)
class NumbaIndexTask:
    packet_name: str
    battle_index: int
    defender_idx: int
    attacker_idx: int
    config_hash: str
    max_ticks: int
    emit_unit_metrics: bool = False
    unit_metric_format: str = "csv"
    # Carried on the task so a worker can build the correct per-packet arrays on
    # demand (a single shared pool serves every team size). Trailing default keeps
    # all existing positional constructions valid.
    pseudo_module_count: int = 0


@dataclass(frozen=True)
class NumbaShardTask:
    shard_index: int
    tasks: list[NumbaIndexTask]
    shard_dir: Path
    emit_unit_metrics: bool = False
    battle_output_format: str = "csv"
    unit_metric_format: str = "csv"


# Per-(packet, pseudo_module_count) worker state, built lazily and cached so ONE
# multiprocessing pool can serve every team size in an --all-team-sizes run instead
# of spawning (and numba-rewarming) a fresh pool per size. Keyed by
# (packet, pseudo_module_count); each shard resolves the state for its own packet.
# The cache holds only the most-recently-built key, so per-worker memory matches the
# old per-packet pool. Arrays are a deterministic function of the key, so which
# process builds them and when has ZERO effect on computed output (OUT-013/OUT-018).
_WORKER_STATE_CACHE: dict[tuple[str, int], tuple] = {}
_WORKER_SETUP_SECONDS = 0.0
_WORKER_SETUP_REPORTED = False


def _ensure_worker_state(packet: str, pseudo_module_count: int):
    key = (packet, pseudo_module_count)
    state = _WORKER_STATE_CACHE.get(key)
    if state is None:
        teams, arrays = packet_team_arrays(packet, pseudo_module_count=pseudo_module_count)
        workspace = combined_team_workspace(len(teams[0].modules))
        state = (teams, arrays, workspace)
        _WORKER_STATE_CACHE.clear()
        _WORKER_STATE_CACHE[key] = state
    return state


def init_numba_worker(packet: str, pseudo_module_count: int):
    # Eager pre-build for per-packet pools (run_packet's own pool and the ordered
    # path). The shared pool created by run_all_team_sizes_packet passes no
    # initializer and builds each packet lazily on its first shard.
    global _WORKER_SETUP_SECONDS, _WORKER_SETUP_REPORTED
    started = time.perf_counter()
    _ensure_worker_state(packet, pseudo_module_count)
    _WORKER_SETUP_SECONDS = time.perf_counter() - started
    _WORKER_SETUP_REPORTED = False


def _compute_index_task(task: NumbaIndexTask, teams, arrays, workspace) -> list:
    fill_combined_team_workspace(
        workspace,
        arrays[task.defender_idx],
        arrays[task.attacker_idx],
    )
    if task.emit_unit_metrics:
        if task.unit_metric_format == "binary":
            return numba_battle_values_and_unit_columns_from_arrays(
                task.packet_name,
                task.battle_index,
                teams[task.defender_idx],
                teams[task.attacker_idx],
                task.config_hash,
                task.max_ticks,
                workspace,
            )
        return numba_battle_values_and_unit_rows_from_arrays(
            task.packet_name,
            task.battle_index,
            teams[task.defender_idx],
            teams[task.attacker_idx],
            task.config_hash,
            task.max_ticks,
            workspace,
        )
    return numba_battle_values_from_arrays(
        task.packet_name,
        task.battle_index,
        teams[task.defender_idx],
        teams[task.attacker_idx],
        task.config_hash,
        task.max_ticks,
        workspace,
    )


def run_numba_index_task(task: NumbaIndexTask) -> list:
    teams, arrays, workspace = _ensure_worker_state(task.packet_name, task.pseudo_module_count)
    return _compute_index_task(task, teams, arrays, workspace)


def run_timed_numba_index_task(task: NumbaIndexTask) -> tuple[list, float, float]:
    global _WORKER_SETUP_REPORTED
    started = time.perf_counter()
    values = run_numba_index_task(task)
    execution_seconds = time.perf_counter() - started
    setup_seconds = 0.0
    if not _WORKER_SETUP_REPORTED:
        setup_seconds = _WORKER_SETUP_SECONDS
        _WORKER_SETUP_REPORTED = True
    return values, execution_seconds, setup_seconds


def run_numba_index_task_batch(tasks: list[NumbaIndexTask]) -> list[list]:
    return [run_numba_index_task(task) for task in tasks]


def run_timed_numba_index_task_batch(tasks: list[NumbaIndexTask]) -> tuple[list[list], float, float]:
    global _WORKER_SETUP_REPORTED
    started = time.perf_counter()
    values = [run_numba_index_task(task) for task in tasks]
    execution_seconds = time.perf_counter() - started
    setup_seconds = 0.0
    if not _WORKER_SETUP_REPORTED:
        setup_seconds = _WORKER_SETUP_SECONDS
        _WORKER_SETUP_REPORTED = True
    return values, execution_seconds, setup_seconds


def run_numba_index_task_batch_aggregate(
    tasks: list[NumbaIndexTask],
) -> tuple[TeamAggregator, int, int]:
    """Worker-side in-process team-aggregate fold.

    Computes every battle in ``tasks`` and folds it into a *private*
    :class:`TeamAggregator` living in this worker, returning only that partial
    aggregate (bounded by the number of distinct teams, NOT by the battle count)
    plus the battle and tick-cap counts. The per-battle value tuples are folded
    and discarded inside the worker; they never cross the process boundary.

    This is the hinge that makes team-aggregate scale across workers: the old
    path shipped every battle's 83-field tuple back to the parent and folded them
    single-threaded there (IPC firehose + one serial fold), so adding workers
    parallelized combat but funneled everything through one parent. Here each
    worker folds its own slice; the parent only merges the small partials
    (``TeamAggregator.merge``), which is a commutative-monoid combine proven
    byte-identical to a single serial fold (fast_aggregate_validation
    test_10/test_11). Combat is untouched -- only what a worker does with a
    battle *after* simulation changed."""
    aggregator = TeamAggregator()
    if not tasks:
        return aggregator, 0, 0
    teams, arrays, workspace = _ensure_worker_state(
        tasks[0].packet_name, tasks[0].pseudo_module_count
    )
    battles = 0
    tcap = 0
    update_values = aggregator.update_values
    for task in tasks:
        values = _compute_index_task(task, teams, arrays, workspace)
        update_values(values)
        battles += 1
        if values[13]:  # BATTLE_FIELDS[13] == tick_cap_reached
            tcap += 1
    return aggregator, battles, tcap


def _consolidate_unit_columns(
    string_columns: dict[str, list],
    array_columns: dict[str, list],
) -> dict[str, list | np.ndarray]:
    """Merge the per-battle accumulators into one column dict for the binary writer.

    Identity columns stay Python lists; each numeric column is the concatenation of
    its per-battle array chunks (a single numpy array - no per-cell boxing). The
    result has every UNIT_METRIC_FIELD key, accepted as-is by encode_binary_columns.
    """
    merged: dict[str, list | np.ndarray] = dict(string_columns)
    for field in UNIT_METRIC_ARRAY_FIELDS:
        chunks = array_columns[field]
        if len(chunks) == 1:
            merged[field] = chunks[0]
        elif chunks:
            merged[field] = np.concatenate(chunks)
        else:
            merged[field] = np.empty(0, dtype=np.float64)
    return merged


def run_numba_shard_task(shard: NumbaShardTask) -> dict:
    started = time.perf_counter()
    # Resolve this shard's packet state once; every task in a shard shares the same
    # (packet, pseudo_module_count). This builds the arrays only on the first shard
    # for the packet in this worker (otherwise a cache hit, ~0s) - the hinge that
    # lets one shared pool serve all team sizes without re-spawning per size.
    teams = arrays = workspace = None
    shard_setup_seconds = 0.0
    if shard.tasks:
        resolve_started = time.perf_counter()
        teams, arrays, workspace = _ensure_worker_state(
            shard.tasks[0].packet_name, shard.tasks[0].pseudo_module_count
        )
        shard_setup_seconds = time.perf_counter() - resolve_started
    battle_suffix = "npz" if shard.battle_output_format == "binary" else "csv"
    battle_path = shard.shard_dir / f"battles_{shard.shard_index:06d}.{battle_suffix}"
    unit_suffix = "npz" if shard.unit_metric_format == "binary" else "csv"
    unit_path = shard.shard_dir / f"unit_metrics_{shard.shard_index:06d}.{unit_suffix}"
    replay_path = shard.shard_dir / f"flagged_replays_{shard.shard_index:06d}.jsonl"
    rows_written = 0
    unit_rows_written = 0
    tick_cap_rows = 0
    battle_rows_for_binary: list[list] = []
    unit_rows_for_binary: list[list] = []
    unit_string_columns = {field: [] for field in UNIT_METRIC_STRING_FIELDS_ORDERED}
    unit_array_columns: dict[str, list] = {field: [] for field in UNIT_METRIC_ARRAY_FIELDS}
    battle_handle = battle_path.open("w", newline="") if shard.battle_output_format == "csv" else None
    with replay_path.open("w") as replay_handle:
        battle_writer = csv.writer(battle_handle) if battle_handle is not None else None
        unit_writer = None
        unit_handle = None
        if shard.emit_unit_metrics and shard.unit_metric_format == "csv":
            unit_handle = unit_path.open("w", newline="")
            unit_writer = csv.writer(unit_handle)
        try:
            for task in shard.tasks:
                result = _compute_index_task(task, teams, arrays, workspace)
                if shard.emit_unit_metrics:
                    values, unit_payload = result
                    if shard.unit_metric_format == "binary":
                        for field in UNIT_METRIC_STRING_FIELDS_ORDERED:
                            unit_string_columns[field].extend(unit_payload[field])
                        for field in UNIT_METRIC_ARRAY_FIELDS:
                            unit_array_columns[field].append(unit_payload[field])
                        unit_rows_written += len(unit_payload[UNIT_METRIC_FIELDS[0]])
                    else:
                        unit_rows = unit_payload
                        unit_writer.writerows(unit_rows)
                        unit_rows_written += len(unit_rows)
                else:
                    values = result
                if shard.battle_output_format == "binary":
                    battle_rows_for_binary.append(values)
                else:
                    battle_writer.writerow(values)
                rows_written += 1
                if values[13]:  # BATTLE_FIELDS[13] == tick_cap_reached
                    tick_cap_rows += 1
                    replay_handle.write(json.dumps(dict(zip(BATTLE_FIELDS, values))) + "\n")
        finally:
            if battle_handle is not None:
                battle_handle.close()
            if unit_handle is not None:
                unit_handle.close()
    battle_shard_metadata = None
    if shard.battle_output_format == "binary":
        battle_shard_metadata = write_binary_table_shard(
            battle_path,
            battle_rows_for_binary,
            BATTLE_FIELDS,
            "battles",
            shard_index=shard.shard_index,
            compression="none",
        )
    unit_shard_metadata = None
    if shard.emit_unit_metrics and shard.unit_metric_format == "binary":
        from .binary_unit_metrics import write_binary_table_column_shard

        unit_shard_metadata = write_binary_table_column_shard(
            unit_path,
            _consolidate_unit_columns(unit_string_columns, unit_array_columns),
            UNIT_METRIC_FIELDS,
            "unit_metrics",
            shard_index=shard.shard_index,
            compression="none",
        )
    return {
        "shard_index": shard.shard_index,
        "battle_path": str(battle_path),
        "battle_shard_metadata": battle_shard_metadata,
        "unit_path": str(unit_path) if shard.emit_unit_metrics else "",
        "unit_shard_metadata": unit_shard_metadata,
        "replay_path": str(replay_path),
        "rows_written": rows_written,
        "unit_rows_written": unit_rows_written,
        "tick_cap_rows": tick_cap_rows,
        "execution_seconds": time.perf_counter() - started,
        "setup_seconds": shard_setup_seconds if rows_written else 0.0,
    }


def numba_index_tasks(
    packet: str,
    config_hash: str,
    max_ticks: int,
    max_rows: int | None = None,
    pseudo_module_count: int = 0,
    emit_unit_metrics: bool = False,
    unit_metric_format: str = "csv",
) -> Iterable[NumbaIndexTask]:
    teams = diagnostic_packet_teams(packet, pseudo_module_count=pseudo_module_count)
    yielded = 0
    battle_index = 1
    for defender_idx in range(len(teams)):
        for attacker_idx in range(len(teams)):
            yield NumbaIndexTask(packet, battle_index, defender_idx, attacker_idx, config_hash, max_ticks, emit_unit_metrics, unit_metric_format, pseudo_module_count)
            yielded += 1
            battle_index += 1
            if max_rows is not None and yielded >= max_rows:
                return


def batched_numba_index_tasks(tasks: Iterable[NumbaIndexTask], batch_size: int) -> Iterable[list[NumbaIndexTask]]:
    if batch_size < 1:
        raise ValueError("batch_size must be >= 1")
    batch: list[NumbaIndexTask] = []
    for task in tasks:
        batch.append(task)
        if len(batch) >= batch_size:
            yield batch
            batch = []
    if batch:
        yield batch


def sharded_numba_index_tasks(
    tasks: Iterable[NumbaIndexTask],
    shard_size: int,
    shard_dir: Path,
    emit_unit_metrics: bool,
    battle_output_format: str = "csv",
    unit_metric_format: str = "csv",
) -> Iterable[NumbaShardTask]:
    for shard_index, task_batch in enumerate(batched_numba_index_tasks(tasks, shard_size)):
        yield NumbaShardTask(shard_index, task_batch, shard_dir, emit_unit_metrics, battle_output_format, unit_metric_format)


def concatenate_csv_shards(output_path: Path, shard_paths: list[Path], fields: list[str]) -> float:
    started = time.perf_counter()
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("w", newline="") as out_handle:
        writer = csv.writer(out_handle)
        writer.writerow(fields)
        for shard_path in shard_paths:
            with shard_path.open(newline="") as in_handle:
                for row in csv.reader(in_handle):
                    writer.writerow(row)
    return time.perf_counter() - started


def concatenate_jsonl_shards(output_path: Path, shard_paths: list[Path]) -> float:
    started = time.perf_counter()
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("w") as out_handle:
        for shard_path in shard_paths:
            with shard_path.open() as in_handle:
                shutil.copyfileobj(in_handle, out_handle)
    return time.perf_counter() - started


def run_numba_index_tasks(
    packet: str,
    tasks: Iterable[NumbaIndexTask],
    workers: int,
    chunksize: int,
    pseudo_module_count: int = 0,
    collect_timing: bool = False,
) -> Iterable[list | tuple[list, float, float]]:
    if workers <= 1:
        setup_started = time.perf_counter()
        teams, arrays = packet_team_arrays(packet, pseudo_module_count=pseudo_module_count)
        workspace = combined_team_workspace(len(teams[0].modules))
        setup_seconds = time.perf_counter() - setup_started
        setup_reported = False
        for task in tasks:
            execution_started = time.perf_counter()
            fill_combined_team_workspace(workspace, arrays[task.defender_idx], arrays[task.attacker_idx])
            if task.emit_unit_metrics:
                if task.unit_metric_format == "binary":
                    values = numba_battle_values_and_unit_columns_from_arrays(
                        task.packet_name,
                        task.battle_index,
                        teams[task.defender_idx],
                        teams[task.attacker_idx],
                        task.config_hash,
                        task.max_ticks,
                        workspace,
                    )
                else:
                    values = numba_battle_values_and_unit_rows_from_arrays(
                        task.packet_name,
                        task.battle_index,
                        teams[task.defender_idx],
                        teams[task.attacker_idx],
                        task.config_hash,
                        task.max_ticks,
                        workspace,
                    )
            else:
                values = numba_battle_values_from_arrays(
                    task.packet_name,
                    task.battle_index,
                    teams[task.defender_idx],
                    teams[task.attacker_idx],
                    task.config_hash,
                    task.max_ticks,
                    workspace,
                )
            if collect_timing:
                yield values, time.perf_counter() - execution_started, setup_seconds if not setup_reported else 0.0
                setup_reported = True
            else:
                yield values
        return
    with mp.Pool(processes=workers, initializer=init_numba_worker, initargs=(packet, pseudo_module_count)) as pool:
        task_batches = batched_numba_index_tasks(tasks, chunksize)
        if collect_timing:
            for values_batch, execution_seconds, setup_seconds in pool.imap(
                run_timed_numba_index_task_batch,
                task_batches,
                chunksize=1,
            ):
                if not values_batch:
                    continue
                yield values_batch[0], execution_seconds, setup_seconds
                for values in values_batch[1:]:
                    yield values, 0.0, 0.0
        else:
            for values_batch in pool.imap(run_numba_index_task_batch, task_batches, chunksize=1):
                yield from values_batch


def run_numba_index_tasks_aggregate(
    packet: str,
    tasks: Iterable[NumbaIndexTask],
    workers: int,
    chunksize: int,
    pseudo_module_count: int = 0,
    progress_every: int = 0,
    started: float | None = None,
    progress_label: str = "",
) -> tuple[TeamAggregator, int, int]:
    """Run every task and fold its battle into a team aggregate, returning the
    merged :class:`TeamAggregator` plus the battle and tick-cap counts.

    Serial (``workers<=1``): battles are folded into one aggregator in this
    process, exactly the order :func:`numba_index_tasks` yields them.

    Parallel (``workers>1``): each worker folds its OWN task batch into a private
    aggregator (bounded by distinct teams, not battles) via
    :func:`run_numba_index_task_batch_aggregate` and returns that partial; the
    parent MERGES the partials as they complete. Only the small per-team partials
    cross the process boundary -- the per-battle value tuples never leave the
    worker, removing the parent-side IPC + serial-fold bottleneck that pinned the
    old path near ~5k battles/s regardless of worker count.

    The merge is a commutative-monoid combine and ``finalize()`` runs ONCE on the
    merged state, so the result is identical to the serial fold regardless of
    worker count, task partition, OR completion order (``imap_unordered`` is
    therefore safe). This serial==sharded byte-identity is proven directly in
    fast_aggregate_validation.test_10 / test_11."""
    aggregator = TeamAggregator()
    battles_processed = 0
    tick_cap_rows = 0
    if started is None:
        started = time.perf_counter()
    last_reported = 0

    def _maybe_report() -> None:
        nonlocal last_reported
        if progress_every and battles_processed - last_reported >= progress_every:
            last_reported = battles_processed
            elapsed = max(time.perf_counter() - started, 1e-9)
            label = progress_label or f"{packet} team-aggregate"
            print(
                f"[fast_numba_runner] {label}: {battles_processed} battles "
                f"in {elapsed:.1f}s ({battles_processed / elapsed:.1f} battles/s)"
            )

    if workers <= 1:
        teams, arrays = packet_team_arrays(packet, pseudo_module_count=pseudo_module_count)
        workspace = combined_team_workspace(len(teams[0].modules))
        update_values = aggregator.update_values
        for task in tasks:
            fill_combined_team_workspace(workspace, arrays[task.defender_idx], arrays[task.attacker_idx])
            values = numba_battle_values_from_arrays(
                task.packet_name,
                task.battle_index,
                teams[task.defender_idx],
                teams[task.attacker_idx],
                task.config_hash,
                task.max_ticks,
                workspace,
            )
            update_values(values)
            battles_processed += 1
            if values[13]:  # BATTLE_FIELDS[13] == tick_cap_reached
                tick_cap_rows += 1
            _maybe_report()
        return aggregator, battles_processed, tick_cap_rows

    with mp.Pool(processes=workers, initializer=init_numba_worker, initargs=(packet, pseudo_module_count)) as pool:
        task_batches = batched_numba_index_tasks(tasks, chunksize)
        for partial, batch_battles, batch_tcap in pool.imap_unordered(
            run_numba_index_task_batch_aggregate, task_batches, chunksize=1
        ):
            aggregator.merge(partial)
            battles_processed += batch_battles
            tick_cap_rows += batch_tcap
            _maybe_report()
    return aggregator, battles_processed, tick_cap_rows


def run_packet(
    output_dir: Path,
    packet: str,
    max_ticks: int = DEFAULT_MAX_TICKS,
    max_rows: int | None = None,
    workers: int = DEFAULT_WORKERS,
    batch_size: int = 1000,
    progress_every: int = 1000,
    warmup: bool = True,
    pseudo_module_count: int = 0,
    collect_timing: bool = False,
    emit_unit_metrics: bool = False,
    battle_output_format: str = "csv",
    unit_metric_format: str = "csv",
    shard_worker_output: bool = False,
    pool=None,
) -> dict:
    if workers < 1:
        raise ValueError("workers must be >= 1")
    if batch_size < 1:
        raise ValueError("batch_size must be >= 1")
    if unit_metric_format not in {"csv", "binary"}:
        raise ValueError("unit_metric_format must be 'csv' or 'binary'")
    if battle_output_format not in {"csv", "binary"}:
        raise ValueError("battle_output_format must be 'csv' or 'binary'")
    if unit_metric_format == "binary" and not emit_unit_metrics:
        raise ValueError("unit_metric_format='binary' requires emit_unit_metrics=True")
    parent_setup_started = time.perf_counter()
    config_hash = write_config_snapshot(
        output_dir,
        max_ticks=max_ticks,
        workers=workers,
        batch_size=batch_size,
        pseudo_module_count=pseudo_module_count,
        emit_unit_metrics=emit_unit_metrics,
        battle_output_format=battle_output_format,
        unit_metric_format=unit_metric_format,
        shard_worker_output=shard_worker_output,
    )
    teams = diagnostic_packet_teams(packet, pseudo_module_count=pseudo_module_count)
    write_csv(output_dir / f"packet_{packet}_team_summary.csv", team_catalog_rows(teams), TEAM_FIELDS)
    write_csv(output_dir / f"packet_{packet}_module_summary.csv", module_summary_rows(), MODULE_SUMMARY_FIELDS)
    parent_setup_seconds = time.perf_counter() - parent_setup_started

    compile_seconds = warm_numba(packet, max_ticks=max_ticks) if warmup else 0.0
    output_path = output_dir / f"packet_{packet}_battles.csv"
    binary_battle_dir = battle_binary_dir(output_dir, packet)
    binary_battle_writer = BinaryTableWriter(binary_battle_dir, packet, "battles", BATTLE_FIELDS) if battle_output_format == "binary" else None
    unit_path = output_dir / f"packet_{packet}_unit_metrics.csv"
    binary_unit_dir = unit_metric_binary_dir(output_dir, packet)
    binary_writer = BinaryUnitMetricWriter(binary_unit_dir, packet) if emit_unit_metrics and unit_metric_format == "binary" else None
    replay_path = output_dir / f"packet_{packet}_flagged_replays.jsonl"
    rows_written = 0
    unit_metric_rows_written = 0
    tick_cap_rows = 0
    batch: list[list] = []
    unit_batch: list[list] = []
    unit_string_batch = {field: [] for field in UNIT_METRIC_STRING_FIELDS_ORDERED}
    unit_array_batch: dict[str, list] = {field: [] for field in UNIT_METRIC_ARRAY_FIELDS}
    flagged: list[dict] = []
    append = False
    unit_append = False
    chunksize = max(1, min(batch_size, 500))
    result_wait_seconds = 0.0
    parent_row_processing_seconds = 0.0
    battle_csv_write_seconds = 0.0
    replay_jsonl_write_seconds = 0.0
    worker_execution_sum = 0.0
    worker_setup_values: list[float] = []
    started = time.perf_counter()
    tasks = numba_index_tasks(
        packet,
        config_hash,
        max_ticks=max_ticks,
        max_rows=max_rows,
        pseudo_module_count=pseudo_module_count,
        emit_unit_metrics=emit_unit_metrics,
        unit_metric_format=unit_metric_format,
    )
    if shard_worker_output and workers > 1:
        shard_dir = output_dir / "_worker_shards"
        if shard_dir.exists():
            shutil.rmtree(shard_dir)
        shard_dir.mkdir(parents=True)
        shard_size = max(1, batch_size)
        shard_metadata: list[dict] = []
        # Reuse an injected shared pool (run_all_team_sizes_packet) when present;
        # otherwise own a per-packet pool exactly as before. An injected pool is
        # closed by its owner, never here.
        owns_pool = pool is None
        active_pool = pool if pool is not None else mp.Pool(
            processes=workers, initializer=init_numba_worker, initargs=(packet, pseudo_module_count)
        )
        try:
            for metadata in active_pool.imap(
                run_numba_shard_task,
                sharded_numba_index_tasks(tasks, shard_size, shard_dir, emit_unit_metrics, battle_output_format, unit_metric_format),
                chunksize=1,
            ):
                shard_metadata.append(metadata)
                rows_written += metadata["rows_written"]
                unit_metric_rows_written += metadata["unit_rows_written"]
                tick_cap_rows += metadata["tick_cap_rows"]
                worker_execution_sum += metadata["execution_seconds"]
                if metadata["setup_seconds"]:
                    worker_setup_values.append(metadata["setup_seconds"])
                if progress_every and rows_written % progress_every == 0:
                    elapsed_so_far = max(time.perf_counter() - started, 1e-9)
                    print(f"[fast_numba_runner] {packet}: {rows_written} rows in {elapsed_so_far:.1f}s ({rows_written / elapsed_so_far:.1f} rows/s)")
        finally:
            if owns_pool:
                active_pool.close()
                active_pool.join()
        shard_metadata.sort(key=lambda item: item["shard_index"])
        merge_started = time.perf_counter()
        if battle_output_format == "binary":
            binary_battle_dir.mkdir(parents=True, exist_ok=True)
            battle_shards: list[dict] = []
            for item in shard_metadata:
                source = Path(item["battle_path"])
                destination = binary_battle_dir / source.name
                shutil.move(str(source), destination)
                shard_info = dict(item["battle_shard_metadata"])
                shard_info["path"] = destination.name
                battle_shards.append(shard_info)
            write_binary_table_manifest(
                battle_binary_manifest_path(output_dir, packet),
                packet,
                "battles",
                battle_shards,
                BATTLE_FIELDS,
                compression="none",
                source="fast_numba_runner sharded multiprocessing",
            )
        else:
            battle_csv_write_seconds += concatenate_csv_shards(
                output_path,
                [Path(item["battle_path"]) for item in shard_metadata],
                BATTLE_FIELDS,
            )
        if emit_unit_metrics:
            if unit_metric_format == "binary":
                binary_unit_dir.mkdir(parents=True, exist_ok=True)
                unit_shards: list[dict] = []
                for item in shard_metadata:
                    source = Path(item["unit_path"])
                    destination = binary_unit_dir / source.name
                    shutil.move(str(source), destination)
                    shard_info = dict(item["unit_shard_metadata"])
                    shard_info["path"] = destination.name
                    unit_shards.append(shard_info)
                write_binary_unit_metric_manifest(
                    unit_metric_binary_manifest_path(output_dir, packet),
                    packet,
                    unit_shards,
                    fields=UNIT_METRIC_FIELDS,
                    compression="none",
                    source="fast_numba_runner sharded multiprocessing",
                )
            else:
                battle_csv_write_seconds += concatenate_csv_shards(
                    unit_path,
                    [Path(item["unit_path"]) for item in shard_metadata],
                    UNIT_METRIC_FIELDS,
                )
        replay_jsonl_write_seconds += concatenate_jsonl_shards(
            replay_path,
            [Path(item["replay_path"]) for item in shard_metadata],
        )
        result_wait_seconds = merge_started - started
        shutil.rmtree(shard_dir)
        elapsed = time.perf_counter() - started
        summary = {
            "simulator_core": NUMBA_SIM_VERSION,
            "packet": packet,
            "max_ticks": max_ticks,
            "rows_written": rows_written,
            "tick_cap_rows": tick_cap_rows,
            "unit_metrics_emitted": emit_unit_metrics,
            "battle_output_format": battle_output_format,
            "battle_output_path": str(battle_binary_manifest_path(output_dir, packet)) if battle_output_format == "binary" else str(output_path),
            "unit_metric_format": unit_metric_format if emit_unit_metrics else "",
            "unit_metric_output_path": str(unit_metric_binary_manifest_path(output_dir, packet)) if emit_unit_metrics and unit_metric_format == "binary" else (str(unit_path) if emit_unit_metrics else ""),
            "unit_metric_rows_written": unit_metric_rows_written,
            "pseudo_module_count": pseudo_module_count,
            "performance_only": bool(pseudo_module_count),
            "balance_valid": not bool(pseudo_module_count),
            "workers": workers,
            "batch_size": batch_size,
            "chunksize": chunksize,
            "shard_worker_output": True,
            "compile_warmup_seconds": round(compile_seconds, 6),
            "elapsed_seconds_warm": round(elapsed, 6),
            "rows_per_second_warm": round(rows_written / elapsed, 6) if elapsed > 0 else None,
            "csv_output_included": True,
            "classification_included": False,
            "detailed_timing_collected": collect_timing,
        }
        if collect_timing:
            worker_setup_max = max(worker_setup_values, default=0.0)
            timing = {
                "parent_setup_before_warmup": round(parent_setup_seconds, 6),
                "parent_numba_warmup": round(compile_seconds, 6),
                "ordered_result_wait_including_pool_startup_ipc_and_worker_execution": round(result_wait_seconds, 6),
                "worker_setup_sum": round(sum(worker_setup_values), 6),
                "worker_setup_max": round(worker_setup_max, 6),
                "worker_setup_count_observed": len(worker_setup_values),
                "worker_battle_execution_sum": round(worker_execution_sum, 6),
                "worker_battle_execution_parallel_floor_estimate": round(worker_execution_sum / workers, 6),
                "ordered_ipc_pool_overhead_estimate": 0.0,
                "parent_row_processing": 0.0,
                "battle_csv_write": round(battle_csv_write_seconds, 6),
                "flagged_replay_jsonl_write": round(replay_jsonl_write_seconds, 6),
                "total_warm_elapsed": round(elapsed, 6),
            }
            summary["timing_seconds"] = timing
            (output_dir / f"packet_{packet}_timing_summary.json").write_text(json.dumps(timing, indent=2) + "\n")
        (output_dir / f"packet_{packet}_run_summary.json").write_text(json.dumps(summary, indent=2))
        return summary
    with replay_path.open("w") as replay_handle:
        results = iter(run_numba_index_tasks(
            packet,
            tasks,
            workers=workers,
            chunksize=chunksize,
            pseudo_module_count=pseudo_module_count,
            collect_timing=collect_timing,
        ))
        while True:
            wait_started = time.perf_counter()
            try:
                result = next(results)
            except StopIteration:
                result_wait_seconds += time.perf_counter() - wait_started
                break
            result_wait_seconds += time.perf_counter() - wait_started
            processing_started = time.perf_counter()
            if collect_timing:
                values, worker_execution_seconds, worker_setup_seconds = result
                worker_execution_sum += worker_execution_seconds
                if worker_setup_seconds:
                    worker_setup_values.append(worker_setup_seconds)
            else:
                values = result
            if emit_unit_metrics:
                values, unit_payload = values
                if unit_metric_format == "binary":
                    for field in UNIT_METRIC_STRING_FIELDS_ORDERED:
                        unit_string_batch[field].extend(unit_payload[field])
                    for field in UNIT_METRIC_ARRAY_FIELDS:
                        unit_array_batch[field].append(unit_payload[field])
                    unit_metric_rows_written += len(unit_payload[UNIT_METRIC_FIELDS[0]])
                else:
                    unit_rows = unit_payload
                    unit_batch.extend(unit_rows)
                    unit_metric_rows_written += len(unit_rows)
            batch.append(values)
            rows_written += 1
            if values[13]:  # BATTLE_FIELDS[13] == tick_cap_reached
                flagged.append(dict(zip(BATTLE_FIELDS, values)))
                tick_cap_rows += 1
            parent_row_processing_seconds += time.perf_counter() - processing_started
            if len(batch) >= batch_size:
                write_started = time.perf_counter()
                if binary_battle_writer is not None:
                    binary_battle_writer.write_rows(batch)
                else:
                    append_value_batch(output_path, batch, BATTLE_FIELDS, append)
                battle_csv_write_seconds += time.perf_counter() - write_started
                append = True
                batch.clear()
                if emit_unit_metrics:
                    unit_write_started = time.perf_counter()
                    if binary_writer is not None:
                        binary_writer.write_columns(_consolidate_unit_columns(unit_string_batch, unit_array_batch))
                    else:
                        append_value_batch(unit_path, unit_batch, UNIT_METRIC_FIELDS, unit_append)
                        unit_append = True
                    battle_csv_write_seconds += time.perf_counter() - unit_write_started
                    unit_batch.clear()
                    unit_string_batch = {field: [] for field in UNIT_METRIC_STRING_FIELDS_ORDERED}
                    unit_array_batch = {field: [] for field in UNIT_METRIC_ARRAY_FIELDS}
                replay_started = time.perf_counter()
                for flagged_row in flagged:
                    replay_handle.write(json.dumps(flagged_row) + "\n")
                replay_jsonl_write_seconds += time.perf_counter() - replay_started
                flagged.clear()
            if progress_every and rows_written % progress_every == 0:
                elapsed = max(time.perf_counter() - started, 1e-9)
                print(f"[fast_numba_runner] {packet}: {rows_written} rows in {elapsed:.1f}s ({rows_written / elapsed:.1f} rows/s)")
        write_started = time.perf_counter()
        if binary_battle_writer is not None:
            binary_battle_writer.write_rows(batch)
            binary_battle_writer.write_manifest(source="fast_numba_runner ordered parent writer")
        else:
            append_value_batch(output_path, batch, BATTLE_FIELDS, append)
        battle_csv_write_seconds += time.perf_counter() - write_started
        if emit_unit_metrics:
            unit_write_started = time.perf_counter()
            if binary_writer is not None:
                binary_writer.write_columns(_consolidate_unit_columns(unit_string_batch, unit_array_batch))
                binary_writer.write_manifest(source="fast_numba_runner ordered parent writer")
            else:
                append_value_batch(unit_path, unit_batch, UNIT_METRIC_FIELDS, unit_append)
            battle_csv_write_seconds += time.perf_counter() - unit_write_started
        replay_started = time.perf_counter()
        for flagged_row in flagged:
            replay_handle.write(json.dumps(flagged_row) + "\n")
        replay_jsonl_write_seconds += time.perf_counter() - replay_started
    elapsed = time.perf_counter() - started
    summary = {
        "simulator_core": NUMBA_SIM_VERSION,
        "packet": packet,
        "max_ticks": max_ticks,
        "rows_written": rows_written,
        "tick_cap_rows": tick_cap_rows,
        "unit_metrics_emitted": emit_unit_metrics,
        "battle_output_format": battle_output_format,
        "battle_output_path": str(battle_binary_manifest_path(output_dir, packet)) if battle_output_format == "binary" else str(output_path),
        "unit_metric_format": unit_metric_format if emit_unit_metrics else "",
        "unit_metric_output_path": str(unit_metric_binary_manifest_path(output_dir, packet)) if emit_unit_metrics and unit_metric_format == "binary" else (str(unit_path) if emit_unit_metrics else ""),
        "unit_metric_rows_written": unit_metric_rows_written,
        "pseudo_module_count": pseudo_module_count,
        "performance_only": bool(pseudo_module_count),
        "balance_valid": not bool(pseudo_module_count),
        "workers": workers,
        "batch_size": batch_size,
        "chunksize": chunksize,
        "compile_warmup_seconds": round(compile_seconds, 6),
        "elapsed_seconds_warm": round(elapsed, 6),
        "rows_per_second_warm": round(rows_written / elapsed, 6) if elapsed > 0 else None,
        "csv_output_included": True,
        "shard_worker_output": False,
        "classification_included": False,
        "detailed_timing_collected": collect_timing,
    }
    if collect_timing:
        worker_setup_max = max(worker_setup_values, default=0.0)
        timing = {
            "parent_setup_before_warmup": round(parent_setup_seconds, 6),
            "parent_numba_warmup": round(compile_seconds, 6),
            "ordered_result_wait_including_pool_startup_ipc_and_worker_execution": round(result_wait_seconds, 6),
            "worker_setup_sum": round(sum(worker_setup_values), 6),
            "worker_setup_max": round(worker_setup_max, 6),
            "worker_setup_count_observed": len(worker_setup_values),
            "worker_battle_execution_sum": round(worker_execution_sum, 6),
            "worker_battle_execution_parallel_floor_estimate": round(worker_execution_sum / workers, 6),
            "ordered_ipc_pool_overhead_estimate": round(
                max(0.0, result_wait_seconds - worker_execution_sum / workers - worker_setup_max),
                6,
            ),
            "parent_row_processing": round(parent_row_processing_seconds, 6),
            "battle_csv_write": round(battle_csv_write_seconds, 6),
            "flagged_replay_jsonl_write": round(replay_jsonl_write_seconds, 6),
            "total_warm_elapsed": round(elapsed, 6),
        }
        summary["timing_seconds"] = timing
        (output_dir / f"packet_{packet}_timing_summary.json").write_text(json.dumps(timing, indent=2) + "\n")
    (output_dir / f"packet_{packet}_run_summary.json").write_text(json.dumps(summary, indent=2))
    return summary


def run_packet_team_aggregate(
    output_dir: Path,
    packet: str,
    max_ticks: int = DEFAULT_MAX_TICKS,
    max_rows: int | None = None,
    workers: int = DEFAULT_WORKERS,
    batch_size: int = 1000,
    progress_every: int = 1000,
    warmup: bool = True,
    pseudo_module_count: int = 0,
    emit_aggregate_flags: bool = False,
) -> dict:
    """Streaming diagnostic team-aggregate run (layer 2 integration).

    Runs every diagnostic battle for ``packet`` exactly as :func:`run_packet`
    would, but folds each compact battle row into a memory-bounded
    :class:`~idle_hero_sim.team_aggregate.TeamAggregator` the instant it is
    produced and then discards that row. The only battle artifact written is
    ``packet_<packet>_team_aggregate.csv``; there is no
    ``packet_<packet>_battles.csv``, no unit metrics, no binary tables, and no
    flagged-replay file. Combat is not touched: battles come from the same
    ``numba_index_tasks`` / ``run_numba_index_tasks`` path used by
    :func:`run_packet`. Aggregation happens in the parent over the ordered battle
    stream and the accumulator is order-independent, so the output is identical
    for ``workers=1`` and ``workers>1`` (serial / multiworker determinism). Memory
    is bounded by the number of distinct teams, never by the number of battles.

    When ``emit_aggregate_flags`` is set (CLI ``--emit-aggregate-flags``, opt-in,
    off by default), the finalized aggregate rows are additionally passed through
    the pure :func:`~idle_hero_sim.team_aggregate_flags.flag_team_aggregate`
    layer, writing ``packet_<packet>_team_aggregate_flags.csv`` and
    ``packet_<packet>_team_diagnostic_followups.csv``. These are diagnostic
    EVIDENCE markers (Layer 3), not balance verdicts or fix recommendations, and
    are kept fully separate from screening. The 210-column team aggregate CSV is
    written first and is byte-identical whether or not flags are emitted; the
    flag layer only READS the finalized rows.
    """
    if workers < 1:
        raise ValueError("workers must be >= 1")
    if batch_size < 1:
        raise ValueError("batch_size must be >= 1")
    config_hash = write_config_snapshot(
        output_dir,
        max_ticks=max_ticks,
        workers=workers,
        batch_size=batch_size,
        pseudo_module_count=pseudo_module_count,
        emit_unit_metrics=False,
    )
    teams = diagnostic_packet_teams(packet, pseudo_module_count=pseudo_module_count)
    write_csv(output_dir / f"packet_{packet}_team_summary.csv", team_catalog_rows(teams), TEAM_FIELDS)
    write_csv(output_dir / f"packet_{packet}_module_summary.csv", module_summary_rows(), MODULE_SUMMARY_FIELDS)

    compile_seconds = warm_numba(packet, max_ticks=max_ticks) if warmup else 0.0
    aggregate_path = output_dir / f"packet_{packet}_team_aggregate.csv"
    chunksize = max(1, min(batch_size, 500))
    started = time.perf_counter()
    tasks = numba_index_tasks(
        packet,
        config_hash,
        max_ticks=max_ticks,
        max_rows=max_rows,
        pseudo_module_count=pseudo_module_count,
        emit_unit_metrics=False,
        unit_metric_format="csv",
    )
    # In-worker sharded fold + parent merge. Each worker folds its own slice of
    # battles into a private TeamAggregator and returns only the small per-team
    # partial (bounded by distinct teams, not battles); the parent merges the
    # partials. The merge is a commutative-monoid combine and finalize() runs once
    # on the merged state, so the 210-column output is identical for workers=1 and
    # workers>1 (serial==sharded byte-identity proven in fast_aggregate_validation
    # test_10/test_11). The per-battle value tuples are folded and discarded inside
    # each worker and never cross the process boundary -- that is what lets the
    # mode scale past the old single-parent-fold ceiling. Combat is untouched.
    aggregator, battles_processed, tick_cap_rows = run_numba_index_tasks_aggregate(
        packet,
        tasks,
        workers=workers,
        chunksize=chunksize,
        pseudo_module_count=pseudo_module_count,
        progress_every=progress_every,
        started=started,
    )
    aggregate_rows = aggregator.finalize()
    # The 210-column aggregate CSV is written FIRST and is never touched by the
    # flag layer, so it is byte-identical with or without --emit-aggregate-flags.
    write_team_aggregate_csv(aggregate_path, aggregate_rows)
    flags_path = output_dir / f"packet_{packet}_team_aggregate_flags.csv"
    followups_path = output_dir / f"packet_{packet}_team_diagnostic_followups.csv"
    flag_rows_written = 0
    followup_rows_written = 0
    if emit_aggregate_flags:
        # Pure Layer-3 diagnostic evidence markers over the finalized aggregate
        # rows. flag_team_aggregate is a deterministic function of those rows
        # (and the rows are identical for workers=1 and workers>1), so the flag
        # / followup output is itself serial/multiworker deterministic.
        flag_rows, followup_rows = flag_team_aggregate(aggregate_rows)
        write_flags_csv(flags_path, flag_rows)
        write_followups_csv(followups_path, followup_rows)
        flag_rows_written = len(flag_rows)
        followup_rows_written = len(followup_rows)
    elapsed = time.perf_counter() - started
    summary = {
        "simulator_core": NUMBA_SIM_VERSION,
        "packet": packet,
        "mode": "team-aggregate",
        "max_ticks": max_ticks,
        "battles_processed": battles_processed,
        "tick_cap_rows": tick_cap_rows,
        "team_rows_written": len(aggregate_rows),
        "team_aggregate_output_path": str(aggregate_path),
        "aggregate_flags_emitted": bool(emit_aggregate_flags),
        "team_aggregate_flags_output_path": str(flags_path) if emit_aggregate_flags else "",
        "team_diagnostic_followups_output_path": str(followups_path) if emit_aggregate_flags else "",
        "flag_rows_written": flag_rows_written,
        "followup_rows_written": followup_rows_written,
        "battle_rows_emitted": False,
        "unit_metrics_emitted": False,
        "pseudo_module_count": pseudo_module_count,
        "performance_only": bool(pseudo_module_count),
        "balance_valid": not bool(pseudo_module_count),
        "workers": workers,
        "batch_size": batch_size,
        "chunksize": chunksize,
        "compile_warmup_seconds": round(compile_seconds, 6),
        "elapsed_seconds_warm": round(elapsed, 6),
        "battles_per_second_warm": round(battles_processed / elapsed, 6) if elapsed > 0 else None,
        "csv_output_included": False,
        "classification_included": False,
    }
    (output_dir / f"packet_{packet}_run_summary.json").write_text(json.dumps(summary, indent=2))
    return summary


def expected_rows_by_team_size(pseudo_module_count: int = 0) -> dict[int, int]:
    expected: dict[int, int] = {}
    for size in DIAGNOSTIC_TEAM_SIZES:
        team_count = len(diagnostic_packet_teams(f"{size}v{size}", pseudo_module_count=pseudo_module_count))
        expected[size] = team_count * team_count
    return expected


def run_all_team_sizes_packet(
    output_dir: Path,
    max_ticks: int = DEFAULT_MAX_TICKS,
    workers: int = DEFAULT_WORKERS,
    batch_size: int = 1000,
    progress_every: int = 1000,
    pseudo_module_count: int = 0,
    collect_timing: bool = False,
    emit_unit_metrics: bool = False,
    battle_output_format: str = "csv",
    unit_metric_format: str = "csv",
    shard_worker_output: bool = False,
) -> dict:
    output_dir.mkdir(parents=True, exist_ok=True)
    expected_rows = expected_rows_by_team_size(pseudo_module_count)
    per_size_summaries: list[dict] = []
    total_rows = 0
    total_elapsed = 0.0
    total_tick_caps = 0
    total_unit_rows = 0
    timing_totals: dict[str, float] = {}
    # One shared worker pool across every team size (sharded path only): each per-size
    # run_packet reuses it instead of spawning + numba-rewarming a fresh pool. Workers
    # build each packet's arrays lazily on first shard, so the pool needs no packet-
    # specific initializer. Output is byte-identical to the per-size-pool path.
    use_shared_pool = bool(shard_worker_output and workers > 1)
    shared_pool = mp.Pool(processes=workers) if use_shared_pool else None
    try:
        for size in DIAGNOSTIC_TEAM_SIZES:
            packet = f"{size}v{size}"
            packet_dir = output_dir / packet
            packet_dir.mkdir(parents=True, exist_ok=True)
            summary = run_packet(
                packet_dir,
                packet,
                max_ticks=max_ticks,
                workers=workers,
                batch_size=batch_size,
                progress_every=progress_every,
                pseudo_module_count=pseudo_module_count,
                collect_timing=collect_timing,
                emit_unit_metrics=emit_unit_metrics,
                battle_output_format=battle_output_format,
                unit_metric_format=unit_metric_format,
                shard_worker_output=shard_worker_output,
                pool=shared_pool,
            )
            rows_written = int(summary["rows_written"])
            expected = expected_rows.get(size)
            if expected is not None and rows_written != expected:
                raise RuntimeError(f"{packet} rows_written {rows_written} != expected exact rows {expected}")
            elapsed = float(summary["elapsed_seconds_warm"])
            total_rows += rows_written
            total_elapsed += elapsed
            total_tick_caps += int(summary["tick_cap_rows"])
            total_unit_rows += int(summary["unit_metric_rows_written"])
            if collect_timing and "timing_seconds" in summary:
                for key, value in summary["timing_seconds"].items():
                    timing_totals[key] = round(timing_totals.get(key, 0.0) + float(value), 6)
            per_size_summaries.append(
                {
                    "team_size": size,
                    "packet_name": packet,
                    "expected_exact_rows": expected,
                    "rows_written": rows_written,
                    "tick_cap_rows": int(summary["tick_cap_rows"]),
                    "unit_metric_rows_written": int(summary["unit_metric_rows_written"]),
                    "battle_output_format": summary.get("battle_output_format", ""),
                    "battle_output_path": summary.get("battle_output_path", ""),
                    "unit_metric_format": summary.get("unit_metric_format", ""),
                    "unit_metric_output_path": summary.get("unit_metric_output_path", ""),
                    "elapsed_seconds_warm": round(elapsed, 6),
                    "rows_per_second_warm": summary["rows_per_second_warm"],
                    "source_output_path": str(packet_dir),
                    "status": "PASS",
                }
            )
    finally:
        if shared_pool is not None:
            shared_pool.close()
            shared_pool.join()
    expected_total = sum(expected_rows.values()) if expected_rows else None
    if expected_total is not None and total_rows != expected_total:
        raise RuntimeError(f"combined rows_written {total_rows} != expected exact rows {expected_total}")
    combined = {
        "simulator_core": NUMBA_SIM_VERSION,
        "packet": "_".join(f"{size}v{size}" for size in DIAGNOSTIC_TEAM_SIZES),
        "all_team_sizes": True,
        "team_sizes_included": list(DIAGNOSTIC_TEAM_SIZES),
        "max_ticks": max_ticks,
        "pseudo_module_count": pseudo_module_count,
        "performance_only": bool(pseudo_module_count),
        "balance_valid": not bool(pseudo_module_count),
        "workers": workers,
        "batch_size": batch_size,
        "shard_worker_output": bool(shard_worker_output and workers > 1),
        "unit_metrics_emitted": emit_unit_metrics,
        "battle_output_format": battle_output_format,
        "unit_metric_format": unit_metric_format if emit_unit_metrics else "",
        "rows_written": total_rows,
        "expected_exact_rows": expected_total,
        "tick_cap_rows": total_tick_caps,
        "unit_metric_rows_written": total_unit_rows,
        "elapsed_seconds_warm": round(total_elapsed, 6),
        "rows_per_second_warm": round(total_rows / total_elapsed, 6) if total_elapsed > 0 else None,
        "per_team_size_summaries": per_size_summaries,
        "detailed_timing_collected": collect_timing,
    }
    if collect_timing:
        combined["timing_seconds_summed"] = timing_totals
        (output_dir / "combined_timing_summary.json").write_text(json.dumps(timing_totals, indent=2) + "\n")
    (output_dir / "combined_run_summary.json").write_text(json.dumps(combined, indent=2) + "\n")
    return combined


def run_all_team_sizes_team_aggregate(
    output_dir: Path,
    max_ticks: int = DEFAULT_MAX_TICKS,
    workers: int = DEFAULT_WORKERS,
    batch_size: int = 1000,
    progress_every: int = 1000,
    pseudo_module_count: int = 0,
    emit_aggregate_flags: bool = False,
) -> dict:
    """Team-aggregate counterpart to :func:`run_all_team_sizes_packet`.

    Streams every diagnostic team size (1v1..5v5) through
    :func:`run_packet_team_aggregate`, writing one
    ``packet_<size>_team_aggregate.csv`` per size and no per-battle output. Each
    size still validates its exact battle count so a silent shortfall is
    impossible. Each per-size run owns its own worker pool when ``workers>1``,
    matching the non-sharded :func:`run_all_team_sizes_packet` path. When
    ``emit_aggregate_flags`` is set, each size also writes its
    ``packet_<size>_team_aggregate_flags.csv`` /
    ``packet_<size>_team_diagnostic_followups.csv`` evidence files (opt-in,
    off by default).
    """
    output_dir.mkdir(parents=True, exist_ok=True)
    expected_rows = expected_rows_by_team_size(pseudo_module_count)
    per_size_summaries: list[dict] = []
    total_battles = 0
    total_elapsed = 0.0
    total_tick_caps = 0
    total_team_rows = 0
    total_flag_rows = 0
    total_followup_rows = 0
    for size in DIAGNOSTIC_TEAM_SIZES:
        packet = f"{size}v{size}"
        packet_dir = output_dir / packet
        packet_dir.mkdir(parents=True, exist_ok=True)
        summary = run_packet_team_aggregate(
            packet_dir,
            packet,
            max_ticks=max_ticks,
            workers=workers,
            batch_size=batch_size,
            progress_every=progress_every,
            pseudo_module_count=pseudo_module_count,
            emit_aggregate_flags=emit_aggregate_flags,
        )
        battles = int(summary["battles_processed"])
        expected = expected_rows.get(size)
        if expected is not None and battles != expected:
            raise RuntimeError(f"{packet} battles_processed {battles} != expected exact battles {expected}")
        elapsed = float(summary["elapsed_seconds_warm"])
        total_battles += battles
        total_elapsed += elapsed
        total_tick_caps += int(summary["tick_cap_rows"])
        total_team_rows += int(summary["team_rows_written"])
        total_flag_rows += int(summary.get("flag_rows_written", 0))
        total_followup_rows += int(summary.get("followup_rows_written", 0))
        per_size_summaries.append(
            {
                "team_size": size,
                "packet_name": packet,
                "expected_exact_battles": expected,
                "battles_processed": battles,
                "tick_cap_rows": int(summary["tick_cap_rows"]),
                "team_rows_written": int(summary["team_rows_written"]),
                "team_aggregate_output_path": summary.get("team_aggregate_output_path", ""),
                "aggregate_flags_emitted": bool(emit_aggregate_flags),
                "flag_rows_written": int(summary.get("flag_rows_written", 0)),
                "followup_rows_written": int(summary.get("followup_rows_written", 0)),
                "team_aggregate_flags_output_path": summary.get("team_aggregate_flags_output_path", ""),
                "team_diagnostic_followups_output_path": summary.get("team_diagnostic_followups_output_path", ""),
                "elapsed_seconds_warm": round(elapsed, 6),
                "battles_per_second_warm": summary["battles_per_second_warm"],
                "source_output_path": str(packet_dir),
                "status": "PASS",
            }
        )
    expected_total = sum(expected_rows.values()) if expected_rows else None
    if expected_total is not None and total_battles != expected_total:
        raise RuntimeError(f"combined battles_processed {total_battles} != expected exact battles {expected_total}")
    combined = {
        "simulator_core": NUMBA_SIM_VERSION,
        "packet": "_".join(f"{size}v{size}" for size in DIAGNOSTIC_TEAM_SIZES),
        "mode": "team-aggregate",
        "all_team_sizes": True,
        "team_sizes_included": list(DIAGNOSTIC_TEAM_SIZES),
        "max_ticks": max_ticks,
        "pseudo_module_count": pseudo_module_count,
        "performance_only": bool(pseudo_module_count),
        "balance_valid": not bool(pseudo_module_count),
        "workers": workers,
        "batch_size": batch_size,
        "battle_rows_emitted": False,
        "unit_metrics_emitted": False,
        "aggregate_flags_emitted": bool(emit_aggregate_flags),
        "flag_rows_written": total_flag_rows,
        "followup_rows_written": total_followup_rows,
        "battles_processed": total_battles,
        "expected_exact_battles": expected_total,
        "tick_cap_rows": total_tick_caps,
        "team_rows_written": total_team_rows,
        "elapsed_seconds_warm": round(total_elapsed, 6),
        "battles_per_second_warm": round(total_battles / total_elapsed, 6) if total_elapsed > 0 else None,
        "per_team_size_summaries": per_size_summaries,
    }
    (output_dir / "combined_run_summary.json").write_text(json.dumps(combined, indent=2) + "\n")
    return combined


def run_dry(output_dir: Path, max_ticks: int = DEFAULT_MAX_TICKS):
    output_dir.mkdir(parents=True, exist_ok=True)
    write_config_snapshot(output_dir, max_ticks=max_ticks, workers=DEFAULT_WORKERS, batch_size=1000)
    write_csv(output_dir / "dry_run_counts.csv", count_rows(), ["packet_name", "team_size", "legal_team_count", "expected_rows", "includes_mirrors", "normal_packet"])


def write_manifest(
    output_dir: Path,
    mode: str,
    packet: str | None,
    max_ticks: int,
    workers: int,
    batch_size: int,
    pseudo_module_count: int = 0,
    emit_unit_metrics: bool = False,
    battle_output_format: str = "csv",
    unit_metric_format: str = "csv",
    shard_worker_output: bool = False,
    emit_team_aggregate: bool = False,
    emit_aggregate_flags: bool = False,
):
    (output_dir / "run_manifest.md").write_text(
        "\n".join([
            "# Fast Numba Runner Manifest",
            "",
            f"Generated UTC: {datetime.now(timezone.utc).isoformat()}",
            f"Simulator core: {NUMBA_SIM_VERSION}",
            f"Mode: {mode}",
            f"Packet: {packet or ''}",
            f"Run max ticks: {max_ticks}",
            f"Workers: {workers}",
            f"Batch size: {batch_size}",
            f"Pseudo module count: {pseudo_module_count}",
            f"Performance only: {bool(pseudo_module_count)}",
            f"Team aggregate mode: {emit_team_aggregate}",
            f"Aggregate flags emitted: {bool(emit_aggregate_flags) if emit_team_aggregate else False}",
            f"Battle output format: {'' if emit_team_aggregate else battle_output_format}",
            f"Unit metrics emitted: {False if emit_team_aggregate else emit_unit_metrics}",
            f"Unit metric format: {unit_metric_format if (emit_unit_metrics and not emit_team_aggregate) else ''}",
            f"Shard worker output: {False if emit_team_aggregate else shard_worker_output}",
            "Aggregate flags are diagnostic evidence markers only; not balance verdicts, not fix recommendations, separate from screening.",
            "Balance interpretation: none; technical output only.",
        ]) + "\n"
    )


def main(argv: list[str] | None = None):
    parser = argparse.ArgumentParser(description="Idle Hero Step 4 Numba simulator runner")
    parser.add_argument("--mode", choices=["dry-run", "run-packet"], required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--packet", choices=["1v1", "2v2", "3v3", "4v4", "5v5"])
    parser.add_argument("--max-ticks", type=int, default=DEFAULT_MAX_TICKS)
    parser.add_argument("--max-rows", type=int)
    parser.add_argument("--workers", type=int, default=DEFAULT_WORKERS)
    parser.add_argument("--batch-size", type=int, default=1000)
    parser.add_argument("--progress-every", type=int, default=1000)
    parser.add_argument("--benchmark-pseudo-modules", type=int, default=0)
    parser.add_argument("--collect-timing", action="store_true")
    parser.add_argument("--emit-unit-metrics", action="store_true")
    parser.add_argument("--battle-output-format", choices=["csv", "binary"], default="csv")
    parser.add_argument("--unit-metric-format", choices=["csv", "binary"], default="csv")
    parser.add_argument("--shard-worker-output", action="store_true")
    parser.add_argument("--all-team-sizes", action="store_true", help="Run the full diagnostic packet (1v1 through 5v5) together in one process and report a combined result.")
    parser.add_argument(
        "--emit-team-aggregate",
        action="store_true",
        help="Diagnostic team-aggregate mode: stream battles into the team aggregate and write only packet_<size>_team_aggregate.csv (no per-battle rows, no unit metrics, no binary tables, no flagged replays).",
    )
    parser.add_argument(
        "--emit-aggregate-flags",
        action="store_true",
        help="Opt-in diagnostic Layer-3 flags: in addition to packet_<size>_team_aggregate.csv, also write packet_<size>_team_aggregate_flags.csv and packet_<size>_team_diagnostic_followups.csv from the finalized aggregate rows. Requires --emit-team-aggregate. These are evidence markers only (not balance verdicts or fix recommendations) and are separate from screening. The 210-column aggregate CSV is unchanged.",
    )
    args = parser.parse_args(argv)
    args.output_dir.mkdir(parents=True, exist_ok=True)
    summary = None
    manifest_packet = args.packet
    if args.mode == "dry-run":
        run_dry(args.output_dir, max_ticks=args.max_ticks)
    elif args.mode == "run-packet":
        if args.emit_aggregate_flags and not args.emit_team_aggregate:
            # Flags are a strict opt-in sub-mode of team-aggregate. Without
            # --emit-team-aggregate there are no finalized aggregate rows to flag,
            # so reject the combination explicitly instead of silently ignoring it.
            raise SystemExit("--emit-aggregate-flags requires --emit-team-aggregate")
        if args.emit_team_aggregate:
            # Aggregate mode writes only the team aggregate (plus the opt-in flag
            # files when --emit-aggregate-flags is set). Reject flags that imply
            # per-battle or unit output so the contract is explicit rather than
            # silently ignored.
            if args.emit_unit_metrics:
                raise SystemExit("--emit-unit-metrics is not supported with --emit-team-aggregate")
            if args.battle_output_format != "csv":
                raise SystemExit("--battle-output-format is not used with --emit-team-aggregate (no per-battle rows are written)")
            if args.shard_worker_output:
                raise SystemExit("--shard-worker-output is not used with --emit-team-aggregate (aggregate mode never uses the sharded path)")
            if args.all_team_sizes:
                if args.packet:
                    raise SystemExit("--packet must be omitted when --all-team-sizes is set")
                if args.max_rows is not None:
                    raise SystemExit("--max-rows is not supported with --all-team-sizes")
                manifest_packet = "_".join(f"{size}v{size}" for size in DIAGNOSTIC_TEAM_SIZES)
                summary = run_all_team_sizes_team_aggregate(
                    args.output_dir,
                    max_ticks=args.max_ticks,
                    workers=args.workers,
                    batch_size=args.batch_size,
                    progress_every=args.progress_every,
                    pseudo_module_count=args.benchmark_pseudo_modules,
                    emit_aggregate_flags=args.emit_aggregate_flags,
                )
            else:
                if not args.packet:
                    raise SystemExit("--packet is required for run-packet mode")
                summary = run_packet_team_aggregate(
                    args.output_dir,
                    args.packet,
                    max_ticks=args.max_ticks,
                    max_rows=args.max_rows,
                    workers=args.workers,
                    batch_size=args.batch_size,
                    progress_every=args.progress_every,
                    pseudo_module_count=args.benchmark_pseudo_modules,
                    emit_aggregate_flags=args.emit_aggregate_flags,
                )
        elif args.all_team_sizes:
            if args.packet:
                raise SystemExit("--packet must be omitted when --all-team-sizes is set")
            if args.max_rows is not None:
                raise SystemExit("--max-rows is not supported with --all-team-sizes")
            manifest_packet = "_".join(f"{size}v{size}" for size in DIAGNOSTIC_TEAM_SIZES)
            summary = run_all_team_sizes_packet(
                args.output_dir,
                max_ticks=args.max_ticks,
                workers=args.workers,
                batch_size=args.batch_size,
                progress_every=args.progress_every,
                pseudo_module_count=args.benchmark_pseudo_modules,
                collect_timing=args.collect_timing,
                emit_unit_metrics=args.emit_unit_metrics,
                battle_output_format=args.battle_output_format,
                unit_metric_format=args.unit_metric_format,
                shard_worker_output=args.shard_worker_output,
            )
        else:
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
                pseudo_module_count=args.benchmark_pseudo_modules,
                collect_timing=args.collect_timing,
                emit_unit_metrics=args.emit_unit_metrics,
                battle_output_format=args.battle_output_format,
                unit_metric_format=args.unit_metric_format,
                shard_worker_output=args.shard_worker_output,
            )
    write_manifest(
        args.output_dir,
        args.mode,
        manifest_packet,
        args.max_ticks,
        args.workers,
        args.batch_size,
        pseudo_module_count=args.benchmark_pseudo_modules,
        emit_unit_metrics=args.emit_unit_metrics,
        battle_output_format=args.battle_output_format,
        unit_metric_format=args.unit_metric_format,
        shard_worker_output=args.shard_worker_output,
        emit_team_aggregate=args.emit_team_aggregate,
        emit_aggregate_flags=args.emit_aggregate_flags,
    )
    if summary is not None:
        print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
