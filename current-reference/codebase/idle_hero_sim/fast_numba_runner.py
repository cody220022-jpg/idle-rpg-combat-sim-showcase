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
from functools import lru_cache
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
from .config_provenance import combat_config, combat_hash_of, config_hash_of, provenance
from .fast_numba_core import (
    combine_team_arrays,
    combined_team_workspace,
    numba_battle_values_and_unit_rows_from_arrays,
    numba_battle_values_and_unit_columns_from_arrays,
    fill_combined_team_workspace,
    numba_battle_values_from_arrays,
    numba_team_arrays,
    simulate_numba_aggregate_batch,
    simulate_numba_battle,
    stacked_team_pools,
)
from .fast_packet_runner import DEFAULT_MAX_TICKS, PARITY_MAX_TICKS
from .subset_packet_index import EitherSideIndex, SubsetSpec, resolve_subset_mask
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
    guard_large_run,
    module_summary_rows,
    packet_pairs,
    packet_teams,
    structural_combat_config,
    team_catalog_rows,
    validate_module_registry,
    write_csv,
)
from .team_aggregate import (
    TeamAggregator,
    absorb_numba_cent_partials,
    absorb_numba_partials,
    write_team_aggregate_csv,
)
from .team_aggregate_flags import (
    FLAG_FIELDS,
    FOLLOWUP_FIELDS,
    flag_team_aggregate,
    write_flags_csv,
    write_followups_csv,
)
from .run_reports import DEFAULT_MAX_FLAGGED_REPLAYS, FlaggedReplayWriter, write_run_reports, write_schema_catalog

NUMBA_SIM_VERSION = "fast_numba_core_v001"
DEFAULT_WORKERS = 1
# F7e (ruled 2026-07-16): Mode-4 unit metrics default to the binary format;
# CSV stays available via --unit-metric-format csv.
DEFAULT_UNIT_METRIC_FORMAT = "binary"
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
    unit_metric_format: str = DEFAULT_UNIT_METRIC_FORMAT,
    shard_worker_output: bool = False,
    subset_fields: dict | None = None,
) -> dict:
    combat = combat_config(max_ticks, structural_combat_config())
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
        "battle_output_format": battle_output_format,
        "unit_metric_format": unit_metric_format,
        "shard_worker_output": shard_worker_output,
        "combat": combat,
        "combat_hash": combat_hash_of(combat),
        "row_hash_semantics": "battle rows and run summaries carry combat_hash (rule-defining values only; OUT-006 5a ruling 2026-07-16)",
        "provenance": provenance(),
    }
    if pseudo_module_count:
        from .fast_screening_runner import pseudo_benchmark_modules, pseudo_module_metadata

        snapshot["pseudo_module_count"] = pseudo_module_count
        snapshot["performance_only"] = True
        snapshot["balance_valid"] = False
        snapshot["pseudo_modules"] = [
            pseudo_module_metadata(module) for module in pseudo_benchmark_modules(pseudo_module_count)
        ]
    if subset_fields:
        # TARGETED subset run (PERF-004 wiring; Cody rulings 2026-08-03). Keys
        # are added ONLY when a subset is active so every non-subset snapshot
        # stays byte-identical to what it was before this feature existed.
        snapshot["subset_packet"] = subset_fields
    return snapshot


def snapshot_hash(snapshot: dict) -> str:
    # Full-snapshot hash minus volatile provenance (git/timestamp); includes
    # execution settings. Rows carry the combat_hash instead (5a ruling).
    return config_hash_of(snapshot)


def write_config_snapshot(
    output_dir: Path,
    max_ticks: int,
    workers: int,
    batch_size: int,
    pseudo_module_count: int = 0,
    emit_unit_metrics: bool = False,
    battle_output_format: str = "csv",
    unit_metric_format: str = DEFAULT_UNIT_METRIC_FORMAT,
    shard_worker_output: bool = False,
    subset_fields: dict | None = None,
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
        subset_fields=subset_fields,
    )
    digest = snapshot_hash(snapshot)
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "config_snapshot.json").write_text(json.dumps(snapshot, indent=2))
    (output_dir / "config_snapshot_hash.txt").write_text(digest + "\n")
    (output_dir / "combat_hash.txt").write_text(snapshot["combat_hash"] + "\n")
    return snapshot["combat_hash"]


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
        writer = csv.writer(handle)
        if write_header:
            writer.writerow(fields)
        writer.writerows([[row[field] for field in fields] for row in rows])


@lru_cache(maxsize=None)
def _declared_integer_columns(fields: tuple[str, ...]) -> tuple[int, ...]:
    """Column indexes whose field is a declared INTEGER (OUT-013 manifest types).

    Cached per field-tuple so the lookup happens once, not per batch.
    """
    from .binary_unit_metrics import BATTLE_INTEGER_FIELDS, UNIT_INTEGER_FIELDS

    declared = UNIT_INTEGER_FIELDS | BATTLE_INTEGER_FIELDS
    return tuple(i for i, name in enumerate(fields) if name in declared)


def append_value_batch(path: Path, rows: list[list], fields: list[str], append: bool):
    if not rows:
        return
    # OUT-013 (Cody ruling 2026-07-18): counts are integers, so they must not
    # render as '111.0'. The numba metrics live in a float64 array, which made
    # THIS writer the only one of three paths emitting floats for counts - the
    # legacy runner (Python Metrics dicts) and the binary export (which honours
    # the manifest's declared integer_fields) both already emitted '111'. That
    # divergence broke the byte-identity OUT-013 requires of the export/CSV
    # pair AND put the numba CSV out of step with the legacy CSV.
    #
    # This is the row-materialized CSV path, NOT the ndarray/shard pipeline, so
    # coercing here does not touch the hot path OUT-013's fast-core rule
    # protects (binary stays columnar ndarray from core through shard write).
    int_columns = _declared_integer_columns(tuple(fields))
    if int_columns:
        for row in rows:
            for index in int_columns:
                value = row[index]
                # isinstance, NOT `type(value) is float` (Cody ruling
                # 2026-07-20 extending OUT-0038 to battle rows): the battle
                # batches carry NUMPY float64 scalars, which subclass float
                # but are not `float` exactly — so the original check
                # silently skipped every battle-row count and this writer
                # kept emitting '44.0' where the other three runners write
                # '44'. Unit-metric rows (Python floats) were coerced fine,
                # which is why OUT-0038's own tests stayed green while the
                # battle CSVs stayed divergent.
                if isinstance(value, float):
                    row[index] = int(value)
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
    unit_metric_format: str = DEFAULT_UNIT_METRIC_FORMAT
    # Carried on the task so a worker can build the correct per-packet arrays on
    # demand (a single shared pool serves every team size). Trailing default keeps
    # all existing positional constructions valid.
    pseudo_module_count: int = 0


@dataclass(frozen=True)
class NumbaIndexRangeTask:
    """Compact contiguous slice of the canonical row-major battle grid.

    Track A5 / PERF-004 range-based task generation: instead of materializing
    one :class:`NumbaIndexTask` per battle in the parent (which does not scale
    to billion-battle packets), the parent ships only ``[start, end)`` grid
    positions and the worker derives each battle as
    ``defender_idx, attacker_idx = divmod(grid_index, team_count)`` with
    ``battle_index = grid_index + 1`` - exactly the tuple
    :func:`numba_index_tasks` would have yielded at that position (defender
    outer loop, attacker inner loop, battle_index starting at 1), proven in
    fast_numba_validation test_09. PKT-019 is unaffected: team-aggregate mode
    emits no per-battle rows, and battle_index assignment is unchanged.
    """

    packet_name: str
    start_index: int  # 0-based row-major grid position, inclusive
    end_index: int  # exclusive
    config_hash: str
    max_ticks: int
    pseudo_module_count: int = 0


@dataclass(frozen=True)
class NumbaSubsetRangeTask:
    """Compact contiguous slice of the EITHER-SIDE SUBSET battle space.

    Subset twin of :class:`NumbaIndexRangeTask` (PERF-004 capability-gap
    wiring; Cody rulings 2026-08-03: both target forms, either-side only).
    ``start_index``/``end_index`` are positions in the COMPACT filtered space
    (see :class:`~idle_hero_sim.subset_packet_index.EitherSideIndex`), not the
    full grid. The worker rebuilds the index deterministically from
    ``(packet_name, pseudo_module_count, subset_modules, subset_team_ids)``
    and derives each battle's (defender, attacker) by the proven compact walk;
    ``battle_index`` stays ``full_grid_index + 1`` so the locked full-grid
    derivation contract is preserved unchanged (PKT-019 unaffected:
    team-aggregate mode emits no per-battle rows).
    """

    packet_name: str
    start_index: int  # 0-based COMPACT either-side position, inclusive
    end_index: int  # exclusive
    config_hash: str
    max_ticks: int
    pseudo_module_count: int = 0
    subset_modules: tuple[str, ...] = ()
    subset_team_ids: tuple[str, ...] = ()


@dataclass(frozen=True)
class NumbaShardTask:
    shard_index: int
    tasks: list[NumbaIndexTask]
    shard_dir: Path
    emit_unit_metrics: bool = False
    battle_output_format: str = "csv"
    unit_metric_format: str = DEFAULT_UNIT_METRIC_FORMAT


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


def run_numba_range_task_aggregate(
    task: NumbaIndexRangeTask,
) -> tuple[TeamAggregator, int, int]:
    """Range twin of :func:`run_numba_index_task_batch_aggregate`.

    Folds every battle in the task's ``[start_index, end_index)`` grid slice
    into a private worker-side :class:`TeamAggregator` and returns only that
    partial plus battle / tick-cap counts. Battle derivation is the documented
    divmod contract on :class:`NumbaIndexRangeTask`; the per-battle computation
    is the same ``numba_battle_values_from_arrays`` call the batch path makes
    (team-aggregate tasks never emit unit metrics), on the same workspace, in
    the same within-slice order - so a range worker's partial is identical to
    the equivalent batch worker's partial, and the parent merge inherits the
    test_10/test_11 serial==sharded byte-identity proof unchanged."""
    teams, arrays, workspace = _ensure_worker_state(
        task.packet_name, task.pseudo_module_count
    )
    team_count = len(teams)
    aggregator = TeamAggregator()
    update_values = aggregator.update_values
    battles = 0
    tcap = 0
    for grid_index in range(task.start_index, task.end_index):
        defender_idx, attacker_idx = divmod(grid_index, team_count)
        fill_combined_team_workspace(
            workspace, arrays[defender_idx], arrays[attacker_idx]
        )
        values = numba_battle_values_from_arrays(
            task.packet_name,
            grid_index + 1,
            teams[defender_idx],
            teams[attacker_idx],
            task.config_hash,
            task.max_ticks,
            workspace,
        )
        update_values(values)
        battles += 1
        if values[13]:  # BATTLE_FIELDS[13] == tick_cap_reached
            tcap += 1
    return aggregator, battles, tcap


# Per-(packet, pseudo, subset) either-side index, built lazily in whichever
# process needs it. Deterministic function of its key (canonical team order +
# normalized SubsetSpec), so WHERE it is built has zero effect on output —
# the same OUT-013/OUT-018 argument as _WORKER_STATE_CACHE. Single-entry cache
# to match per-worker memory behaviour of the other caches.
_SUBSET_INDEX_CACHE: dict = {}


def _ensure_subset_index(
    packet: str,
    pseudo_module_count: int,
    subset_modules: tuple[str, ...],
    subset_team_ids: tuple[str, ...],
) -> EitherSideIndex:
    key = (packet, pseudo_module_count, subset_modules, subset_team_ids)
    index = _SUBSET_INDEX_CACHE.get(key)
    if index is None:
        teams, _arrays, _workspace = _ensure_worker_state(packet, pseudo_module_count)
        spec = SubsetSpec.build(subset_modules, subset_team_ids)
        mask, _mods, _ids = resolve_subset_mask(teams, spec)
        index = EitherSideIndex(mask)
        _SUBSET_INDEX_CACHE.clear()
        _SUBSET_INDEX_CACHE[key] = index
    return index


def numba_subset_index_tasks(
    packet: str,
    index: EitherSideIndex,
    config_hash: str,
    max_ticks: int,
    pseudo_module_count: int = 0,
) -> Iterable[NumbaIndexTask]:
    """Per-battle subset stream for the UNCHANGED serial fold.

    Yields exactly the :class:`NumbaIndexTask` tuples the full-grid generator
    would have yielded at the kept grid positions, in kept order —
    ``battle_index = full_grid_index + 1`` — so the serial fold (the
    byte-identity authority) consumes subset packets through the same code it
    has always run.
    """
    for defender_idx, attacker_idx, full_grid_index in index.iter_pairs(0, index.total_rows):
        yield NumbaIndexTask(
            packet,
            full_grid_index + 1,
            defender_idx,
            attacker_idx,
            config_hash,
            max_ticks,
            pseudo_module_count=pseudo_module_count,
        )


def run_numba_subset_range_task_aggregate(
    task: NumbaSubsetRangeTask,
) -> tuple[TeamAggregator, int, int]:
    """Per-battle reference twin for the subset space (kept as the conformance
    referee the batched path is proven against, mirroring how
    :func:`run_numba_range_task_aggregate` referees the full-grid batch)."""
    teams, arrays, workspace = _ensure_worker_state(
        task.packet_name, task.pseudo_module_count
    )
    index = _ensure_subset_index(
        task.packet_name, task.pseudo_module_count,
        task.subset_modules, task.subset_team_ids,
    )
    aggregator = TeamAggregator()
    update_values = aggregator.update_values
    battles = 0
    tcap = 0
    for defender_idx, attacker_idx, full_grid_index in index.iter_pairs(
        task.start_index, task.end_index
    ):
        fill_combined_team_workspace(
            workspace, arrays[defender_idx], arrays[attacker_idx]
        )
        values = numba_battle_values_from_arrays(
            task.packet_name,
            full_grid_index + 1,
            teams[defender_idx],
            teams[attacker_idx],
            task.config_hash,
            task.max_ticks,
            workspace,
        )
        update_values(values)
        battles += 1
        if values[13]:  # BATTLE_FIELDS[13] == tick_cap_reached
            tcap += 1
    return aggregator, battles, tcap


def run_numba_subset_range_task_aggregate_batched(task: NumbaSubsetRangeTask):
    """Batched subset worker: identical to
    :func:`run_numba_range_task_aggregate_batched` except the (defender,
    attacker) stream comes from the compact either-side walk instead of the
    linear-grid divmod. The kernel, folds, partial bundle, and merge contract
    are untouched."""
    state = _ensure_aggregate_fold_state(task.packet_name, task.pseudo_module_count)
    index = _ensure_subset_index(
        task.packet_name, task.pseudo_module_count,
        task.subset_modules, task.subset_team_ids,
    )
    state.reset_partials()
    aggregator = TeamAggregator()
    battles = 0
    tcap = 0
    fill = 0
    for defender_idx, attacker_idx, _full in index.iter_pairs(
        task.start_index, task.end_index
    ):
        state.buf_def[fill] = defender_idx
        state.buf_atk[fill] = attacker_idx
        fill += 1
        if fill == _AGG_BATCH_SIZE:
            tcap += state.run_batch(aggregator, task.packet_name, fill, task.max_ticks)
            battles += fill
            fill = 0
    if fill:
        tcap += state.run_batch(aggregator, task.packet_name, fill, task.max_ticks)
        battles += fill
    return aggregator, state.partial_bundle_copy(), battles, tcap


def numba_subset_range_tasks(
    packet: str,
    config_hash: str,
    max_ticks: int,
    total_rows: int,
    chunk: int,
    pseudo_module_count: int,
    subset_modules: tuple[str, ...],
    subset_team_ids: tuple[str, ...],
) -> Iterable[NumbaSubsetRangeTask]:
    """Contiguous compact-space range tasks covering ``[0, total_rows)`` —
    the subset twin of :func:`numba_index_range_tasks` (same chunking rule,
    same deterministic partition shape)."""
    if chunk < 1:
        raise ValueError("chunk must be >= 1")
    start = 0
    while start < total_rows:
        end = min(start + chunk, total_rows)
        yield NumbaSubsetRangeTask(
            packet, start, end, config_hash, max_ticks,
            pseudo_module_count, subset_modules, subset_team_ids,
        )
        start = end


def numba_index_range_tasks(
    packet: str,
    config_hash: str,
    max_ticks: int,
    total_rows: int,
    chunk: int,
    pseudo_module_count: int = 0,
) -> Iterable[NumbaIndexRangeTask]:
    """Yield contiguous range tasks covering grid positions ``[0, total_rows)``.

    ``chunk`` equals the old batching chunksize, so the worker slice partition
    is IDENTICAL to what ``batched_numba_index_tasks`` produced - only the
    parent-side representation changed (O(total/chunk) small descriptors
    instead of one task object per battle)."""
    if chunk < 1:
        raise ValueError("chunk must be >= 1")
    start = 0
    while start < total_rows:
        end = min(start + chunk, total_rows)
        yield NumbaIndexRangeTask(
            packet, start, end, config_hash, max_ticks, pseudo_module_count
        )
        start = end


def run_numba_index_ranges_aggregate(
    packet: str,
    config_hash: str,
    max_ticks: int,
    workers: int,
    chunksize: int,
    max_rows: int | None = None,
    pseudo_module_count: int = 0,
    progress_every: int = 0,
    started: float | None = None,
    progress_label: str = "",
    subset_spec: SubsetSpec | None = None,
) -> tuple[TeamAggregator, int, int]:
    """Range-based driver for the team-aggregate fold (Track A5 / PERF-004).

    ``subset_spec`` (PERF-004 capability-gap wiring, Cody rulings 2026-08-03):
    when active, the battle space is the compact EITHER-SIDE subset instead of
    the full grid — serial consumes the per-battle subset stream through the
    unchanged serial fold; parallel ships compact subset ranges to the subset
    batched worker. ``max_rows`` capping is not defined for subset packets and
    is rejected.

    ``workers<=1``: delegates to :func:`run_numba_index_tasks_aggregate` over
    the unchanged per-battle generator - the serial fold (the byte-identity
    authority) is not touched by this feature.

    ``workers>1``: replaces per-battle task materialization with compact
    contiguous :class:`NumbaIndexRangeTask` descriptors. Parent-side memory and
    pickling become O(total_rows / chunksize) instead of O(total_rows); the
    slice partition, per-battle computation, worker-side fold, and parent merge
    are all unchanged, so the output inherits the existing serial==sharded
    byte-identity proof (fast_aggregate_validation test_10/test_11; range
    enumeration + fold equivalence proven in fast_numba_validation test_09)."""
    if started is None:
        started = time.perf_counter()
    subset_active = subset_spec is not None and subset_spec.active
    if subset_active and max_rows is not None:
        raise ValueError("--max-rows is not supported with a targeted subset run")
    if workers <= 1:
        if subset_active:
            index = _ensure_subset_index(
                packet, pseudo_module_count,
                subset_spec.modules, subset_spec.team_ids,
            )
            tasks = numba_subset_index_tasks(
                packet, index, config_hash, max_ticks,
                pseudo_module_count=pseudo_module_count,
            )
        else:
            tasks = numba_index_tasks(
                packet,
                config_hash,
                max_ticks=max_ticks,
                max_rows=max_rows,
                pseudo_module_count=pseudo_module_count,
                emit_unit_metrics=False,
                unit_metric_format="csv",
            )
        return run_numba_index_tasks_aggregate(
            packet,
            tasks,
            workers=workers,
            chunksize=chunksize,
            pseudo_module_count=pseudo_module_count,
            progress_every=progress_every,
            started=started,
            progress_label=progress_label,
        )

    teams = diagnostic_packet_teams(packet, pseudo_module_count=pseudo_module_count)
    if subset_active:
        index = _ensure_subset_index(
            packet, pseudo_module_count,
            subset_spec.modules, subset_spec.team_ids,
        )
        total_rows = index.total_rows
    else:
        total_rows = len(teams) * len(teams)
        if max_rows is not None:
            total_rows = min(total_rows, max_rows)

    aggregator = TeamAggregator()
    battles_processed = 0
    tick_cap_rows = 0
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

    if subset_active:
        range_tasks = numba_subset_range_tasks(
            packet, config_hash, max_ticks, total_rows, chunksize,
            pseudo_module_count, subset_spec.modules, subset_spec.team_ids,
        )
        worker_fn = run_numba_subset_range_task_aggregate_batched
    else:
        range_tasks = numba_index_range_tasks(
            packet,
            config_hash,
            max_ticks,
            total_rows,
            chunksize,
            pseudo_module_count=pseudo_module_count,
        )
        worker_fn = run_numba_range_task_aggregate_batched
    merged_bundle = None
    with mp.Pool(
        processes=workers,
        initializer=init_numba_worker,
        initargs=(packet, pseudo_module_count),
    ) as pool:
        for partial, bundle, batch_battles, batch_tcap in pool.imap_unordered(
            worker_fn, range_tasks, chunksize=1
        ):
            aggregator.merge(partial)
            if merged_bundle is None:
                merged_bundle = bundle
            else:
                _merge_partial_bundles(merged_bundle, bundle)
            battles_processed += batch_battles
            tick_cap_rows += batch_tcap
            _maybe_report()
    if merged_bundle is not None:
        int_names, float_names, _ic, _fc, _sc, _uc = _aggregate_column_split()
        absorb_numba_partials(
            aggregator, packet, teams, int_names,
            merged_bundle[0], merged_bundle[1], merged_bundle[2],
            merged_bundle[3], merged_bundle[4], merged_bundle[5], merged_bundle[6],
        )
        absorb_numba_cent_partials(
            aggregator, packet, teams, float_names,
            merged_bundle[7], merged_bundle[8], merged_bundle[9],
            merged_bundle[10], merged_bundle[11], merged_bundle[12],
            merged_bundle[1],
        )
    return aggregator, battles_processed, tick_cap_rows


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
    # Typed rendering in WORKER SHARDS too (Cody ruling 2026-07-20): the shard
    # CSVs previously bypassed append_value_batch's declared-integer coercion,
    # so a sharded run's merged CSV rendered '111.0' where serial renders
    # '111' - worker count must never change output bytes. Battle values are
    # coerced on a COPY because the original list also feeds the replay JSONL,
    # which must keep matching the serial replay path byte-for-byte.
    battle_int_cols = _declared_integer_columns(tuple(BATTLE_FIELDS))
    unit_int_cols = _declared_integer_columns(tuple(UNIT_METRIC_FIELDS))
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
                        for unit_row in unit_rows:
                            for index in unit_int_cols:
                                value = unit_row[index]
                                if isinstance(value, float):
                                    unit_row[index] = int(value)
                        unit_writer.writerows(unit_rows)
                        unit_rows_written += len(unit_rows)
                else:
                    values = result
                if shard.battle_output_format == "binary":
                    battle_rows_for_binary.append(values)
                else:
                    out_values = list(values)
                    for index in battle_int_cols:
                        value = out_values[index]
                        if isinstance(value, float):
                            out_values[index] = int(value)
                    battle_writer.writerow(out_values)
                rows_written += 1
                if values[13]:  # BATTLE_FIELDS[13] == tick_cap_reached
                    tick_cap_rows += 1
                    replay_handle.write(json.dumps({"flag_reason": "tick_cap", **dict(zip(BATTLE_FIELDS, values))}) + "\n")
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
    unit_metric_format: str = DEFAULT_UNIT_METRIC_FORMAT,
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
    unit_metric_format: str = DEFAULT_UNIT_METRIC_FORMAT,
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


def concatenate_jsonl_shards(output_path: Path, shard_paths: list[Path], cap: int = 0) -> tuple[float, int, int]:
    """Merge shard JSONL files; enforce the global F9 replay cap here (workers
    cannot know the global budget). Returns (seconds, kept, total)."""
    started = time.perf_counter()
    output_path.parent.mkdir(parents=True, exist_ok=True)
    kept = 0
    total = 0
    with output_path.open("w") as out_handle:
        for shard_path in shard_paths:
            with shard_path.open() as in_handle:
                for line in in_handle:
                    total += 1
                    if cap and kept >= cap:
                        continue
                    out_handle.write(line)
                    kept += 1
    return time.perf_counter() - started, kept, total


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


# --- Mode-2 compiled-fold machinery (MODE2_COMPILED_FOLD_DESIGN.md) ---------
# Column split derived from the SAME declared-type authority the typed
# rendering uses, so int-vs-float can never drift between the writers and the
# fold: a side metric is integer iff its team_a_ battle column is declared
# integer.
def _aggregate_column_split():
    from .binary_unit_metrics import BATTLE_INTEGER_FIELDS
    from .packet_runner import SIDE_METRIC_FIELDS

    int_names = tuple(m for m in SIDE_METRIC_FIELDS if f"team_a_{m}" in BATTLE_INTEGER_FIELDS)
    float_names = tuple(m for m in SIDE_METRIC_FIELDS if f"team_a_{m}" not in BATTLE_INTEGER_FIELDS)
    int_cols = np.array([SIDE_METRIC_FIELDS.index(m) for m in int_names], dtype=np.int64)
    float_cols = np.array([SIDE_METRIC_FIELDS.index(m) for m in float_names], dtype=np.int64)
    shield_col = SIDE_METRIC_FIELDS.index("shield_remaining_end")
    unique_col = SIDE_METRIC_FIELDS.index("unique_targets")
    return int_names, float_names, int_cols, float_cols, shield_col, unique_col


_AGG_BATCH_SIZE = 1024


class _AggregateFoldState:
    """Per-run (or per-worker) compiled-fold state: stacked pools, the column
    split, the kernel's partial arrays, and reusable batch buffers."""

    def __init__(self, teams, arrays):
        self.teams = teams
        self.team_size = len(teams[0].modules)
        (self.pool_hp, self.pool_atk, self.pool_def,
         self.pool_spd, self.pool_row, self.pool_lane, self.pool_mod,
         self.pool_skills) = stacked_team_pools(arrays, self.team_size)
        (self.int_names, self.float_names, self.int_cols, self.float_cols,
         self.shield_col, self.unique_col) = _aggregate_column_split()
        n_teams = len(teams)
        n_int = self.int_cols.shape[0]
        n_float = self.float_cols.shape[0]
        self.int_partials = np.zeros((n_teams, 2, n_int), dtype=np.int64)
        self.outcome_partials = np.zeros((n_teams, 3, 8), dtype=np.int64)
        self.ticks_min = np.full((n_teams, 3), np.iinfo(np.int64).max, dtype=np.int64)
        self.ticks_max = np.full((n_teams, 3), -1, dtype=np.int64)
        self.shield_min = np.full((n_teams, 2), np.inf, dtype=np.float64)
        self.shield_max = np.full((n_teams, 2), -np.inf, dtype=np.float64)
        self.unique_max = np.full((n_teams, 2), -np.inf, dtype=np.float64)
        self.buf_def = np.zeros(_AGG_BATCH_SIZE, dtype=np.int64)
        self.buf_atk = np.zeros(_AGG_BATCH_SIZE, dtype=np.int64)
        # Phase-2 cents fold (Cody 'go' 2026-07-23): fractional metrics + HP
        # fold in-kernel as int64 cents; the per-battle float hand-back is gone.
        self.float_cents = np.zeros((n_teams, 2, n_float), dtype=np.int64)
        self.float_exp2 = np.zeros((n_teams, 2, n_float), dtype=np.int64)
        self.hp_cents = np.zeros((n_teams, 3), dtype=np.int64)
        self.hp_exp2 = np.zeros((n_teams, 3), dtype=np.int64)
        self.hp_min = np.full((n_teams, 3), np.inf, dtype=np.float64)
        self.hp_max = np.full((n_teams, 3), -np.inf, dtype=np.float64)
        self.meta_out = np.zeros((_AGG_BATCH_SIZE, 3), dtype=np.int64)

    def run_batch(self, aggregator, packet_name, batch_n, max_ticks) -> int:
        """Kernel + Python float fold for the buffered battles; returns the
        batch's tick-cap count."""
        simulate_numba_aggregate_batch(
            batch_n, self.team_size, max_ticks, self.buf_def, self.buf_atk,
            self.pool_hp, self.pool_atk, self.pool_def, self.pool_spd,
            self.pool_row, self.pool_lane, self.pool_mod, self.pool_skills,
            self.int_cols, self.float_cols,
            self.int_partials, self.outcome_partials,
            self.ticks_min, self.ticks_max,
            self.shield_min, self.shield_max, self.unique_max,
            self.shield_col, self.unique_col,
            self.float_cents, self.float_exp2,
            self.hp_cents, self.hp_exp2, self.hp_min, self.hp_max,
            self.meta_out,
        )
        tcap = 0
        meta = self.meta_out
        for i in range(batch_n):
            if meta[i, 1] > 0 and meta[i, 2] > 0:
                tcap += 1
        return tcap

    def reset_partials(self) -> None:
        self.int_partials[:] = 0
        self.outcome_partials[:] = 0
        self.ticks_min[:] = np.iinfo(np.int64).max
        self.ticks_max[:] = -1
        self.shield_min[:] = np.inf
        self.shield_max[:] = -np.inf
        self.unique_max[:] = -np.inf
        self.float_cents[:] = 0
        self.float_exp2[:] = 0
        self.hp_cents[:] = 0
        self.hp_exp2[:] = 0
        self.hp_min[:] = np.inf
        self.hp_max[:] = -np.inf

    def partial_bundle(self):
        return (self.int_partials, self.outcome_partials, self.ticks_min,
                self.ticks_max, self.shield_min, self.shield_max, self.unique_max,
                self.float_cents, self.float_exp2, self.hp_cents, self.hp_exp2,
                self.hp_min, self.hp_max)

    def partial_bundle_copy(self):
        return tuple(np.copy(a) for a in self.partial_bundle())

    def absorb_into(self, aggregator, packet_name):
        absorb_numba_partials(
            aggregator, packet_name, self.teams, self.int_names,
            self.int_partials, self.outcome_partials, self.ticks_min,
            self.ticks_max, self.shield_min, self.shield_max, self.unique_max,
        )
        absorb_numba_cent_partials(
            aggregator, packet_name, self.teams, self.float_names,
            self.float_cents, self.float_exp2, self.hp_cents, self.hp_exp2,
            self.hp_min, self.hp_max, self.outcome_partials,
        )


def _merge_partial_bundles(dst, src) -> None:
    np.add(dst[0], src[0], out=dst[0])      # int_partials
    np.add(dst[1], src[1], out=dst[1])      # outcome_partials
    np.minimum(dst[2], src[2], out=dst[2])  # ticks_min
    np.maximum(dst[3], src[3], out=dst[3])  # ticks_max
    np.minimum(dst[4], src[4], out=dst[4])  # shield_min
    np.maximum(dst[5], src[5], out=dst[5])  # shield_max
    np.maximum(dst[6], src[6], out=dst[6])  # unique_max
    np.add(dst[7], src[7], out=dst[7])      # float_cents
    np.maximum(dst[8], src[8], out=dst[8])  # float_exp2 (OR of 0/1 flags)
    np.add(dst[9], src[9], out=dst[9])      # hp_cents
    np.maximum(dst[10], src[10], out=dst[10])  # hp_exp2
    np.minimum(dst[11], src[11], out=dst[11])  # hp_min
    np.maximum(dst[12], src[12], out=dst[12])  # hp_max


_AGG_FOLD_STATE_CACHE: dict = {}


def _ensure_aggregate_fold_state(packet: str, pseudo_module_count: int) -> "_AggregateFoldState":
    key = (packet, pseudo_module_count)
    state = _AGG_FOLD_STATE_CACHE.get(key)
    if state is None:
        teams, arrays, _workspace = _ensure_worker_state(packet, pseudo_module_count)
        state = _AggregateFoldState(teams, arrays)
        _AGG_FOLD_STATE_CACHE.clear()
        _AGG_FOLD_STATE_CACHE[key] = state
    return state


def run_numba_range_task_aggregate_batched(task: NumbaIndexRangeTask):
    """Batched twin of :func:`run_numba_range_task_aggregate` (which is kept
    unchanged as the per-battle reference used by fast_numba_validation
    test_09). Same divmod battle derivation, same within-slice order; the fold
    itself runs through the compiled batch kernel + the exact-Decimal float
    fold. Returns (float-part aggregator, kernel partial bundle, battles,
    tick-cap count)."""
    state = _ensure_aggregate_fold_state(task.packet_name, task.pseudo_module_count)
    state.reset_partials()
    team_count = len(state.teams)
    aggregator = TeamAggregator()
    battles = 0
    tcap = 0
    fill = 0
    for index in range(task.start_index, task.end_index):
        state.buf_def[fill] = index // team_count
        state.buf_atk[fill] = index % team_count
        fill += 1
        if fill == _AGG_BATCH_SIZE:
            tcap += state.run_batch(aggregator, task.packet_name, fill, task.max_ticks)
            battles += fill
            fill = 0
    if fill:
        tcap += state.run_batch(aggregator, task.packet_name, fill, task.max_ticks)
        battles += fill
    return aggregator, state.partial_bundle_copy(), battles, tcap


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
        # Compiled-fold serial path (MODE2_COMPILED_FOLD_DESIGN.md): battles
        # are buffered and folded through the batch kernel; the exact-Decimal
        # float fold runs per battle in the same order the per-battle path
        # used. A max_ticks change mid-stream (task-carried) flushes the
        # buffer so every kernel call is uniform.
        teams, arrays = packet_team_arrays(packet, pseudo_module_count=pseudo_module_count)
        state = _AggregateFoldState(teams, arrays)
        fill = 0
        batch_max_ticks = None
        for task in tasks:
            if batch_max_ticks is None:
                batch_max_ticks = task.max_ticks
            elif task.max_ticks != batch_max_ticks and fill:
                tick_cap_rows += state.run_batch(aggregator, packet, fill, batch_max_ticks)
                battles_processed += fill
                fill = 0
                batch_max_ticks = task.max_ticks
                _maybe_report()
            state.buf_def[fill] = task.defender_idx
            state.buf_atk[fill] = task.attacker_idx
            fill += 1
            if fill == _AGG_BATCH_SIZE:
                tick_cap_rows += state.run_batch(aggregator, packet, fill, batch_max_ticks)
                battles_processed += fill
                fill = 0
                _maybe_report()
        if fill:
            tick_cap_rows += state.run_batch(aggregator, packet, fill, batch_max_ticks)
            battles_processed += fill
            _maybe_report()
        state.absorb_into(aggregator, packet)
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
    unit_metric_format: str = DEFAULT_UNIT_METRIC_FORMAT,
    shard_worker_output: bool = False,
    pool=None,
    allow_large_run: bool = False,
    max_flagged_replays: int = DEFAULT_MAX_FLAGGED_REPLAYS,
) -> dict:
    if workers < 1:
        raise ValueError("workers must be >= 1")
    if batch_size < 1:
        raise ValueError("batch_size must be >= 1")
    if unit_metric_format not in {"csv", "binary"}:
        raise ValueError("unit_metric_format must be 'csv' or 'binary'")
    if battle_output_format not in {"csv", "binary"}:
        raise ValueError("battle_output_format must be 'csv' or 'binary'")
    # unit_metric_format is ignored when emit_unit_metrics is False (F7e made
    # binary the default, so the old binary-requires-emit guard would reject
    # every plain battle-row run).
    parent_setup_started = time.perf_counter()
    validate_module_registry()  # MOD-020 (ruled 16a)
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
    guard_large_run(len(teams) * len(teams), allow_large_run)  # PKT-022 (ruled F1)
    total_grid_rows = len(teams) * len(teams)
    planned_rows = min(total_grid_rows, max_rows) if max_rows is not None else total_grid_rows
    write_csv(output_dir / f"packet_{packet}_team_catalog.csv", team_catalog_rows(teams), TEAM_FIELDS)
    write_csv(output_dir / f"packet_{packet}_module_summary.csv", module_summary_rows(), MODULE_SUMMARY_FIELDS)
    parent_setup_seconds = time.perf_counter() - parent_setup_started

    compile_seconds = warm_numba(packet, max_ticks=max_ticks) if warmup else 0.0
    output_path = output_dir / f"packet_{packet}_battles.csv"

    def _write_reports(summary_dict: dict, replay_info: dict):
        # F7f shared wrapper + A4 capped-run label + A5 schema catalog.
        mode_label = "numba diagnostic runner (Mode 3 battle rows" + ("; Mode 4 unit metrics)" if emit_unit_metrics else ")")
        write_run_reports(
            output_dir,
            packet,
            mode=mode_label,
            expected_rows=planned_rows,
            rows_written=summary_dict["rows_written"],
            combat_hash=config_hash,
            capped=max_rows is not None,
            performance_only=bool(pseudo_module_count),
            tick_cap_rows=summary_dict["tick_cap_rows"],
            extra=replay_info,
        )
        battle_name = f"packet_{packet}_battles_binary/manifest.json" if battle_output_format == "binary" else f"packet_{packet}_battles.csv"
        catalog_tables = {
            battle_name: BATTLE_FIELDS,
            f"packet_{packet}_team_catalog.csv": TEAM_FIELDS,
            f"packet_{packet}_module_summary.csv": MODULE_SUMMARY_FIELDS,
            f"packet_{packet}_flagged_replays.jsonl": ["flag_reason"] + BATTLE_FIELDS,
        }
        if emit_unit_metrics:
            unit_name = f"packet_{packet}_unit_metrics_binary/manifest.json" if unit_metric_format == "binary" else f"packet_{packet}_unit_metrics.csv"
            catalog_tables[unit_name] = UNIT_METRIC_FIELDS
        write_schema_catalog(output_dir, catalog_tables, mode=mode_label)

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
        merge_seconds, replays_kept, replays_total = concatenate_jsonl_shards(
            replay_path,
            [Path(item["replay_path"]) for item in shard_metadata],
            cap=max_flagged_replays,
        )
        replay_jsonl_write_seconds += merge_seconds
        replay_summary = {
            "flagged_replays_total": replays_total,
            "flagged_replays_kept": replays_kept,
            "flagged_replay_cap": max_flagged_replays,
            "flagged_replays_note": f"kept {replays_kept} of {replays_total} flagged battles (cap {max_flagged_replays or 'unlimited'})",
        }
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
            **replay_summary,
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
        _write_reports(summary, replay_summary)
        return summary
    with FlaggedReplayWriter(replay_path, cap=max_flagged_replays) as replay_writer:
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
                replay_started = time.perf_counter()
                replay_writer.write(dict(zip(BATTLE_FIELDS, values)), reason="tick_cap")
                replay_jsonl_write_seconds += time.perf_counter() - replay_started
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
        **replay_writer.summary(),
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
    _write_reports(summary, replay_writer.summary())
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
    allow_large_run: bool = False,
    subset_modules: tuple[str, ...] = (),
    subset_team_ids: tuple[str, ...] = (),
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
    validate_module_registry()  # MOD-020 (ruled 16a)
    # TARGETED subset resolution (PERF-004 wiring; Cody rulings 2026-08-03:
    # both target forms, either-side scope only, flags restricted to targeted
    # teams). Teams are fetched before the snapshot only because the mask
    # needs them; team construction is a pure deterministic function, so the
    # snapshot content for non-subset runs is unchanged.
    teams = diagnostic_packet_teams(packet, pseudo_module_count=pseudo_module_count)
    subset_spec = SubsetSpec.build(subset_modules, subset_team_ids)
    subset_active = subset_spec.active
    subset_index = None
    subset_fields = None
    matched_modules: set[str] = set()
    matched_team_ids: set[str] = set()
    if subset_active:
        if max_rows is not None:
            raise ValueError("--max-rows is not supported with a targeted subset run")
        mask, matched_modules, matched_team_ids = resolve_subset_mask(teams, subset_spec)
        subset_index = EitherSideIndex(mask)
        subset_fields = {
            "scope": "either_side",
            "subset_modules": list(subset_spec.modules),
            "subset_team_ids": list(subset_spec.team_ids),
            "targeted_team_count": subset_index.special_count,
            "expected_either_side_rows": subset_index.total_rows,
            "flags_scope": "targeted_teams_only",
        }
    config_hash = write_config_snapshot(
        output_dir,
        max_ticks=max_ticks,
        workers=workers,
        batch_size=batch_size,
        pseudo_module_count=pseudo_module_count,
        emit_unit_metrics=False,
        subset_fields=subset_fields,
    )
    expected_battles = (
        subset_index.total_rows if subset_active else len(teams) * len(teams)
    )
    guard_large_run(expected_battles, allow_large_run)  # PKT-022 (ruled F1)
    write_csv(output_dir / f"packet_{packet}_team_catalog.csv", team_catalog_rows(teams), TEAM_FIELDS)
    write_csv(output_dir / f"packet_{packet}_module_summary.csv", module_summary_rows(), MODULE_SUMMARY_FIELDS)

    compile_seconds = warm_numba(packet, max_ticks=max_ticks) if warmup else 0.0
    aggregate_path = output_dir / f"packet_{packet}_team_aggregate.csv"
    chunksize = max(1, min(batch_size, 500))
    started = time.perf_counter()
    # In-worker sharded fold + parent merge. Each worker folds its own slice of
    # battles into a private TeamAggregator and returns only the small per-team
    # partial (bounded by distinct teams, not battles); the parent merges the
    # partials. The merge is a commutative-monoid combine and finalize() runs once
    # on the merged state, so the 210-column output is identical for workers=1 and
    # workers>1 (serial==sharded byte-identity proven in fast_aggregate_validation
    # test_10/test_11). The per-battle value tuples are folded and discarded inside
    # each worker and never cross the process boundary -- that is what lets the
    # mode scale past the old single-parent-fold ceiling. Combat is untouched.
    # Task generation is RANGE-BASED (Track A5 / PERF-004): workers receive
    # compact contiguous grid ranges, never one task object per battle, so the
    # parent side scales to billion-battle packets; the serial path is the
    # unchanged per-battle fold.
    aggregator, battles_processed, tick_cap_rows = run_numba_index_ranges_aggregate(
        packet,
        config_hash,
        max_ticks=max_ticks,
        workers=workers,
        chunksize=chunksize,
        max_rows=max_rows,
        pseudo_module_count=pseudo_module_count,
        progress_every=progress_every,
        started=started,
        subset_spec=subset_spec if subset_active else None,
    )
    if subset_active and battles_processed != subset_index.total_rows:
        raise RuntimeError(
            f"{packet} subset battles_processed {battles_processed} != "
            f"expected either-side rows {subset_index.total_rows}"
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
        #
        # TARGETED runs (Cody ruling 2026-08-03, option b): flags are computed
        # over ONLY the targeted teams' rows. Their rows are exact (identical
        # to the full-grid fold — the either-side guarantee), while opponent
        # rows cover only battles vs the targets (a skewed sample), so
        # opponents are excluded from flagging entirely. The flag layer's own
        # small-population fallback (MIN_ROWS_FOR_ROBUST) then disables
        # packet-relative outlier logic automatically when few teams are
        # targeted, leaving the absolute rails — no flag-layer change needed.
        rows_for_flags = aggregate_rows
        if subset_active:
            targeted_ids = {teams[i].team_id for i in subset_index.special_indices}
            rows_for_flags = [r for r in aggregate_rows if r["team_id"] in targeted_ids]
        flag_rows, followup_rows = flag_team_aggregate(rows_for_flags)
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
    if subset_active:
        # Conditional keys only — non-subset run summaries stay byte-identical.
        summary["subset_active"] = True
        summary["targeted_run"] = True
        summary["subset_scope"] = "either_side"
        summary["subset_modules"] = list(subset_spec.modules)
        summary["subset_team_ids"] = list(subset_spec.team_ids)
        summary["subset_matched_modules"] = sorted(matched_modules)
        summary["subset_matched_team_ids"] = sorted(matched_team_ids)
        summary["subset_targeted_team_count"] = subset_index.special_count
        summary["subset_expected_either_side_rows"] = subset_index.total_rows
        summary["flags_scope"] = "targeted_teams_only"
    (output_dir / f"packet_{packet}_run_summary.json").write_text(json.dumps(summary, indent=2))
    # F7f shared wrapper + A4 capped-run label + A5 schema catalog (Mode 2).
    total_grid_rows = len(teams) * len(teams)
    planned_rows = min(total_grid_rows, max_rows) if max_rows is not None else total_grid_rows
    if subset_active:
        planned_rows = subset_index.total_rows
    write_run_reports(
        output_dir,
        packet,
        mode=(
            "numba team-aggregate runner (Mode 2, TARGETED either-side subset; "
            "opponent rows are partial-context, flags targeted-teams-only)"
            if subset_active
            else "numba team-aggregate runner (Mode 2)"
        ),
        expected_rows=planned_rows,
        rows_written=battles_processed,
        combat_hash=config_hash,
        capped=max_rows is not None,
        performance_only=bool(pseudo_module_count),
        tick_cap_rows=tick_cap_rows,
    )
    catalog_tables = {
        f"packet_{packet}_team_aggregate.csv": list(aggregate_rows[0].keys()) if aggregate_rows else [],
        f"packet_{packet}_team_catalog.csv": TEAM_FIELDS,
        f"packet_{packet}_module_summary.csv": MODULE_SUMMARY_FIELDS,
    }
    if emit_aggregate_flags:
        catalog_tables[f"packet_{packet}_team_aggregate_flags.csv"] = FLAG_FIELDS
        catalog_tables[f"packet_{packet}_team_diagnostic_followups.csv"] = FOLLOWUP_FIELDS
    write_schema_catalog(output_dir, catalog_tables, mode="numba team-aggregate runner (Mode 2)")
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
    unit_metric_format: str = DEFAULT_UNIT_METRIC_FORMAT,
    shard_worker_output: bool = False,
    allow_large_run: bool = False,
    max_flagged_replays: int = DEFAULT_MAX_FLAGGED_REPLAYS,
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
                allow_large_run=allow_large_run,
                max_flagged_replays=max_flagged_replays,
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
    allow_large_run: bool = False,
    subset_modules: tuple[str, ...] = (),
    subset_team_ids: tuple[str, ...] = (),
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
    subset_spec = SubsetSpec.build(subset_modules, subset_team_ids)
    subset_active = subset_spec.active
    expected_rows = {} if subset_active else expected_rows_by_team_size(pseudo_module_count)
    per_size_summaries: list[dict] = []
    total_battles = 0
    total_elapsed = 0.0
    total_tick_caps = 0
    total_team_rows = 0
    total_flag_rows = 0
    total_followup_rows = 0
    union_matched_modules: set[str] = set()
    union_matched_team_ids: set[str] = set()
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
            allow_large_run=allow_large_run,
            subset_modules=subset_spec.modules,
            subset_team_ids=subset_spec.team_ids,
        )
        battles = int(summary["battles_processed"])
        if subset_active:
            # Per-size exact-count enforcement moved to the closed-form
            # either-side expectation (run_packet_team_aggregate already
            # raised on any mismatch; re-assert here so THIS driver's
            # shortfall protection is as impossible to bypass as the
            # full-grid one).
            expected = int(summary["subset_expected_either_side_rows"])
            union_matched_modules.update(summary["subset_matched_modules"])
            union_matched_team_ids.update(summary["subset_matched_team_ids"])
        else:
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
    if subset_active:
        # Request-coverage validation: every requested target must have
        # matched in at least one size (a 5v5 team id legitimately matches
        # only the 5v5 packet; matching NOTHING anywhere is a bad request and
        # must fail loudly, never run 0 battles silently).
        missing_modules = set(subset_spec.modules) - union_matched_modules
        missing_ids = set(subset_spec.team_ids) - union_matched_team_ids
        if missing_modules or missing_ids:
            raise RuntimeError(
                "subset request matched nothing for: "
                + ", ".join(sorted(missing_modules | missing_ids))
            )
        if total_battles == 0:
            raise RuntimeError("subset request produced zero battles across all sizes")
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
    if subset_active:
        combined["subset_active"] = True
        combined["targeted_run"] = True
        combined["subset_scope"] = "either_side"
        combined["subset_modules"] = list(subset_spec.modules)
        combined["subset_team_ids"] = list(subset_spec.team_ids)
        combined["subset_matched_modules"] = sorted(union_matched_modules)
        combined["subset_matched_team_ids"] = sorted(union_matched_team_ids)
        combined["flags_scope"] = "targeted_teams_only"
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
    unit_metric_format: str = DEFAULT_UNIT_METRIC_FORMAT,
    shard_worker_output: bool = False,
    emit_team_aggregate: bool = False,
    emit_aggregate_flags: bool = False,
    subset_modules: tuple[str, ...] = (),
    subset_team_ids: tuple[str, ...] = (),
):
    # Conditional subset lines only — non-subset manifests stay byte-identical.
    subset_lines = []
    if subset_modules or subset_team_ids:
        subset_lines = [
            "Targeted subset run: True (either-side scope; PERF-004 wiring, rulings 2026-08-03)",
            f"Subset modules: {', '.join(subset_modules) if subset_modules else '(none)'}",
            f"Subset team ids: {', '.join(subset_team_ids) if subset_team_ids else '(none)'}",
            "Targeted teams' aggregate rows equal the full-grid fold exactly; opponent rows are partial-context (battles vs targets only). Flags are targeted-teams-only.",
        ]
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
        ] + subset_lines) + "\n"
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
    parser.add_argument("--allow-large-run", action="store_true", help="Explicitly permit runs above the PKT-022 large-run row threshold")
    parser.add_argument("--benchmark-pseudo-modules", type=int, default=0)
    parser.add_argument("--collect-timing", action="store_true")
    parser.add_argument("--emit-unit-metrics", action="store_true")
    parser.add_argument("--battle-output-format", choices=["csv", "binary"], default="csv")
    parser.add_argument("--unit-metric-format", choices=["csv", "binary"], default=DEFAULT_UNIT_METRIC_FORMAT)
    parser.add_argument("--shard-worker-output", action="store_true")
    parser.add_argument("--max-flagged-replays", type=int, default=DEFAULT_MAX_FLAGGED_REPLAYS, help="Cap on flagged replay rows written (F9); 0 = unlimited")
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
    parser.add_argument(
        "--subset-modules",
        default="",
        help="TARGETED either-side subset by module name(s), comma-separated: run only battles where either side contains a named module (PERF-004 subset wiring). Requires --emit-team-aggregate.",
    )
    parser.add_argument(
        "--subset-teams",
        default="",
        help="TARGETED either-side subset by canonical team id(s), comma-separated (e.g. 5v5_T0087): run only battles where either side is a named team. Combinable with --subset-modules (union). Requires --emit-team-aggregate.",
    )
    parser.add_argument(
        "--subset-teams-file",
        type=Path,
        help="File of team ids, one per line ('#' comments and blank lines ignored) — the hand-off format for Mode-1 screening output. Merged with --subset-teams.",
    )
    args = parser.parse_args(argv)
    args.output_dir.mkdir(parents=True, exist_ok=True)
    summary = None
    manifest_packet = args.packet
    subset_modules = tuple(
        name.strip() for name in args.subset_modules.split(",") if name.strip()
    )
    subset_team_ids = [
        team_id.strip() for team_id in args.subset_teams.split(",") if team_id.strip()
    ]
    if args.subset_teams_file is not None:
        for line in args.subset_teams_file.read_text().splitlines():
            line = line.split("#", 1)[0].strip()
            if line:
                subset_team_ids.append(line)
    subset_team_ids = tuple(subset_team_ids)
    subset_requested = bool(subset_modules or subset_team_ids)
    if subset_requested and not args.emit_team_aggregate:
        raise SystemExit(
            "--subset-modules/--subset-teams are only supported with --emit-team-aggregate (Mode 2)"
        )
    if subset_requested and args.max_rows is not None:
        raise SystemExit("--max-rows is not supported with a targeted subset run")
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
                    allow_large_run=args.allow_large_run,
                    pseudo_module_count=args.benchmark_pseudo_modules,
                    emit_aggregate_flags=args.emit_aggregate_flags,
                    subset_modules=subset_modules,
                    subset_team_ids=subset_team_ids,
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
                    allow_large_run=args.allow_large_run,
                    pseudo_module_count=args.benchmark_pseudo_modules,
                    emit_aggregate_flags=args.emit_aggregate_flags,
                    subset_modules=subset_modules,
                    subset_team_ids=subset_team_ids,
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
                allow_large_run=args.allow_large_run,
                pseudo_module_count=args.benchmark_pseudo_modules,
                collect_timing=args.collect_timing,
                emit_unit_metrics=args.emit_unit_metrics,
                battle_output_format=args.battle_output_format,
                unit_metric_format=args.unit_metric_format,
                shard_worker_output=args.shard_worker_output,
                max_flagged_replays=args.max_flagged_replays,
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
                allow_large_run=args.allow_large_run,
                pseudo_module_count=args.benchmark_pseudo_modules,
                collect_timing=args.collect_timing,
                emit_unit_metrics=args.emit_unit_metrics,
                battle_output_format=args.battle_output_format,
                unit_metric_format=args.unit_metric_format,
                shard_worker_output=args.shard_worker_output,
                max_flagged_replays=args.max_flagged_replays,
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
        subset_modules=subset_modules,
        subset_team_ids=subset_team_ids,
    )
    if summary is not None:
        print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
