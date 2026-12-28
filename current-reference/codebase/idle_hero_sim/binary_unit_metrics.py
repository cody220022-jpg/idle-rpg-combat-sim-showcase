from __future__ import annotations

import argparse
import csv
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable

import numpy as np

from .packet_runner import ACTIVE_MODULES, BATTLE_FIELDS, EXPORTED_METRIC_FIELDS, SIDE_METRIC_FIELDS, UNIT_METRIC_FIELDS

BINARY_TABLE_VERSION = "binary_metrics_v002"
BINARY_UNIT_METRIC_VERSION = BINARY_TABLE_VERSION

UNIT_STRING_FIELDS = {
    "packet_name",
    "unit_id",
    "side",
    "team_id",
    "team_role",
    "module",
    "role",
    "row",
    "lane",
}

# Array-end-to-end partition (OUT-013/OUT-018): numeric unit columns flow as
# numpy arrays with zero per-cell Python boxing; only identity/string columns stay
# Python lists. Order matches UNIT_METRIC_FIELDS so the dict round-trips losslessly.
UNIT_METRIC_STRING_FIELDS_ORDERED = tuple(f for f in UNIT_METRIC_FIELDS if f in UNIT_STRING_FIELDS)
UNIT_METRIC_ARRAY_FIELDS = tuple(f for f in UNIT_METRIC_FIELDS if f not in UNIT_STRING_FIELDS)

BATTLE_STRING_FIELDS = {
    "packet_name",
    "team_a_id",
    "team_b_id",
    "defender_team_id",
    "attacker_team_id",
    "defender_side",
    "attacker_side",
    "team_a_modules",
    "team_b_modules",
    "defender_modules",
    "attacker_modules",
    "team_a_role_shell",
    "team_b_role_shell",
    "raw_outcome",
    "raw_winner_side",
    "winner_team_id",
    "arena_outcome",
    "arena_winner_side",
    "config_hash",
}

UNIT_INTEGER_FIELDS = {
    "battle_index",
    "alive_end",
    "death_tick",
    "actions",
    "basics",
    "forced_basics",
    "lost_actions_cc",
    "cooldown_freezes",
    "skill_casts_s1",
    "skill_casts_s2",
    "skill_casts_ult",
    "dot_applications",
    "dot_ticks",
    "buff_applications",
    "debuff_applications",
    "taunt_applications",
    "taunt_forced_basics_caused",
    "cc_applications",
    "target_events",
    "unique_targets",
    # TGT-017 counters (Cody ruling 2026-07-18, findings Part 19). These are
    # counts and were never declared, so the numba writer rendered them as
    # '111.0' while the legacy runner rendered '111' - the two engines' CSVs
    # disagreed. target_events/unique_targets were already here; the five
    # direct counters and forced_target_uses (added earlier the same day with
    # the TGT-017 fix) were the gap.
    "targets_selected",
    "default_target_uses",
    "conditional_target_uses",
    "aoe_target_count",
    "invalid_target_attempts",
    "forced_target_uses",
}

BATTLE_INTEGER_FIELDS = {
    "battle_index",
    "tick_count",
    "tick_cap_reached",
    "team_a_alive",
    "team_b_alive",
}

for _prefix in ("team_a", "defender", "team_b", "attacker"):
    for _field in SIDE_METRIC_FIELDS:
        if _field == "death_count" or _field in UNIT_INTEGER_FIELDS:
            BATTLE_INTEGER_FIELDS.add(f"{_prefix}_{_field}")


def coerce_battle_row_types(row: dict) -> dict:
    """Render every battle-row cell by its DECLARED type (Cody ruling
    2026-07-20, extending the OUT-0038 counts-are-integers ruling to battle
    rows): declared integers render as int, declared floats as float, so all
    four runners' battle CSVs agree byte-for-byte.

    The defect this closes on the Python runners: metric accumulators
    initialise as int 0, so a float column whose value never moved rendered
    '0' while the numba runner (float64 arrays) rendered '0.0' — legacy was
    inconsistent with itself, not principled. Row-materialized battle paths
    only; never called on a hot path.
    """
    for field, value in row.items():
        if field in BATTLE_STRING_FIELDS:
            continue
        if field in BATTLE_INTEGER_FIELDS:
            if isinstance(value, float):
                row[field] = int(value)
        elif type(value) is int:  # bool is not int here, and floats stay put
            row[field] = float(value)
    return row


# Recording-layer precision (Cody ruling 2026-07-21, MODE2_COMPILED_FOLD_
# DESIGN.md par.7 rider, bundled with the compiled fold): fractional side
# metrics and team HP are RECORDED to hundredths. Combat internals keep full
# float64 precision - rounding happens only when a battle's numbers are
# written down (row builders / values layers), and the aggregates fold the
# SAME rounded values so files always reconcile. Integer counts unaffected
# (round(44.0, 2) == 44.0). One authority set so engines cannot drift.
RECORDED_FLOAT_DECIMALS = 2
FLOAT_SIDE_METRIC_FIELDS = frozenset(
    m for m in SIDE_METRIC_FIELDS if f"team_a_{m}" not in BATTLE_INTEGER_FIELDS
)


def rint_hundredths(value):
    """THE recorded-hundredths algorithm (OUT-004 unified-rounding tweak,
    Cody ruling 2026-07-23): round-half-even on value*100 via IEEE rint,
    identical doubles operation at EVERY site - Python recording sites,
    the export formatter, and the compiled kernel (numba np.rint) - so no
    two engines or paths can ever split on an exact tie again (the 4v4
    numpy-vs-CPython tie divergence, institutionalized)."""
    return float(np.rint(float(value) * 100.0)) / 100.0


def round_recorded_metric(value, field):
    """Round a recorded side-metric value to the ruled precision.

    float(value) FIRST: numpy float64 scalars implement __round__ with
    numpy's scaling algorithm, which differs from CPython's correctly-rounded
    round() on tie-adjacent values - the numba engine fed np.float64 here and
    diverged from the other three engines on exactly one 4v4 value (caught by
    the four-engine identity comparator at regeneration). Coercing to Python
    float makes every engine round with the identical algorithm."""
    if field in FLOAT_SIDE_METRIC_FIELDS and isinstance(value, float):
        return rint_hundredths(value)
    return value


def table_fields(table_name: str) -> list[str]:
    if table_name == "unit_metrics":
        return UNIT_METRIC_FIELDS
    if table_name == "battles":
        return BATTLE_FIELDS
    raise ValueError(f"Unknown binary table name: {table_name}")


def table_string_fields(table_name: str) -> set[str]:
    if table_name == "unit_metrics":
        return UNIT_STRING_FIELDS
    if table_name == "battles":
        return BATTLE_STRING_FIELDS
    raise ValueError(f"Unknown binary table name: {table_name}")


def table_integer_fields(table_name: str) -> set[str]:
    if table_name == "unit_metrics":
        return UNIT_INTEGER_FIELDS
    if table_name == "battles":
        return BATTLE_INTEGER_FIELDS
    raise ValueError(f"Unknown binary table name: {table_name}")


def unit_metric_binary_dir(output_dir: Path, packet: str) -> Path:
    return output_dir / f"packet_{packet}_unit_metrics_binary"


def unit_metric_binary_manifest_path(output_dir: Path, packet: str) -> Path:
    return unit_metric_binary_dir(output_dir, packet) / "manifest.json"


def battle_binary_dir(output_dir: Path, packet: str) -> Path:
    return output_dir / f"packet_{packet}_battles_binary"


def battle_binary_manifest_path(output_dir: Path, packet: str) -> Path:
    return battle_binary_dir(output_dir, packet) / "manifest.json"


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def field_storage_type(field: str, table_name: str = "unit_metrics") -> str:
    if field in table_string_fields(table_name):
        return "dictionary_string"
    if field in table_integer_fields(table_name):
        return "int64"
    return "float64"


def _row_value(row: list | tuple | dict, field: str, index: int):
    if isinstance(row, dict):
        return row[field]
    return row[index]


def encode_binary_rows(rows: list[list] | list[dict], fields: list[str], table_name: str) -> tuple[dict[str, np.ndarray], dict[str, list[str]]]:
    arrays: dict[str, np.ndarray] = {}
    dictionaries: dict[str, list[str]] = {}
    for index, field in enumerate(fields):
        storage_type = field_storage_type(field, table_name)
        if storage_type == "dictionary_string":
            values: list[str] = []
            lookup: dict[str, int] = {}
            codes = np.empty(len(rows), dtype=np.int32)
            for row_index, row in enumerate(rows):
                value = str(_row_value(row, field, index))
                code = lookup.get(value)
                if code is None:
                    code = len(values)
                    lookup[value] = code
                    values.append(value)
                codes[row_index] = code
            arrays[field] = codes
            dictionaries[field] = values
        elif storage_type == "int64":
            arrays[field] = np.asarray([int(_row_value(row, field, index)) for row in rows], dtype=np.int64)
        else:
            arrays[field] = np.asarray([float(_row_value(row, field, index)) for row in rows], dtype=np.float64)
    return arrays, dictionaries


def encode_binary_columns(columns: dict[str, list], fields: list[str], table_name: str) -> tuple[dict[str, np.ndarray], dict[str, list[str]]]:
    arrays: dict[str, np.ndarray] = {}
    dictionaries: dict[str, list[str]] = {}
    for field in fields:
        values_in = columns[field]
        storage_type = field_storage_type(field, table_name)
        if storage_type == "dictionary_string":
            values: list[str] = []
            lookup: dict[str, int] = {}
            codes = np.empty(len(values_in), dtype=np.int32)
            for row_index, raw_value in enumerate(values_in):
                value = str(raw_value)
                code = lookup.get(value)
                if code is None:
                    code = len(values)
                    lookup[value] = code
                    values.append(value)
                codes[row_index] = code
            arrays[field] = codes
            dictionaries[field] = values
        elif storage_type == "int64":
            arrays[field] = np.asarray(values_in, dtype=np.int64)
        else:
            arrays[field] = np.asarray(values_in, dtype=np.float64)
    return arrays, dictionaries


def write_binary_table_shard(
    path: Path,
    rows: list[list] | list[dict],
    fields: list[str],
    table_name: str,
    shard_index: int = 0,
    compression: str = "none",
) -> dict:
    path.parent.mkdir(parents=True, exist_ok=True)
    arrays, dictionaries = encode_binary_rows(rows, fields, table_name)
    metadata = {
        "version": BINARY_TABLE_VERSION,
        "table_name": table_name,
        "shard_index": shard_index,
        "fields": fields,
        "storage": {field: field_storage_type(field, table_name) for field in fields},
        "dictionaries": dictionaries,
        "row_count": len(rows),
        "battle_index_min": int(arrays["battle_index"].min()) if rows else None,
        "battle_index_max": int(arrays["battle_index"].max()) if rows else None,
        "modules_present": sorted(dictionaries.get("module", [])),
        "team_ids_present": sorted(
            {
                team_id
                for key in ("team_a_id", "team_b_id", "defender_team_id", "attacker_team_id")
                for team_id in dictionaries.get(key, [])
            }
        ),
        "generated_utc": datetime.now(timezone.utc).isoformat(),
    }
    payload = {field: arrays[field] for field in fields}
    payload["__metadata_json"] = np.asarray(json.dumps(metadata, sort_keys=True))
    if compression == "zip":
        np.savez_compressed(path, **payload)
    elif compression == "none":
        np.savez(path, **payload)
    else:
        raise ValueError("compression must be 'none' or 'zip'")
    return {
        "shard_index": shard_index,
        "path": path.name,
        "row_count": len(rows),
        "battle_index_min": metadata["battle_index_min"],
        "battle_index_max": metadata["battle_index_max"],
        "modules_present": metadata["modules_present"],
        "team_ids_present": metadata["team_ids_present"],
        "sha256": sha256_file(path),
    }


def write_binary_table_column_shard(
    path: Path,
    columns: dict[str, list],
    fields: list[str],
    table_name: str,
    shard_index: int = 0,
    compression: str = "none",
) -> dict:
    path.parent.mkdir(parents=True, exist_ok=True)
    arrays, dictionaries = encode_binary_columns(columns, fields, table_name)
    row_count = len(columns[fields[0]]) if fields else 0
    metadata = {
        "version": BINARY_TABLE_VERSION,
        "table_name": table_name,
        "shard_index": shard_index,
        "fields": fields,
        "storage": {field: field_storage_type(field, table_name) for field in fields},
        "dictionaries": dictionaries,
        "row_count": row_count,
        "battle_index_min": int(arrays["battle_index"].min()) if row_count else None,
        "battle_index_max": int(arrays["battle_index"].max()) if row_count else None,
        "modules_present": sorted(dictionaries.get("module", [])),
        "team_ids_present": sorted(
            {
                team_id
                for key in ("team_a_id", "team_b_id", "defender_team_id", "attacker_team_id")
                for team_id in dictionaries.get(key, [])
            }
        ),
        "generated_utc": datetime.now(timezone.utc).isoformat(),
    }
    payload = {field: arrays[field] for field in fields}
    payload["__metadata_json"] = np.asarray(json.dumps(metadata, sort_keys=True))
    if compression == "zip":
        np.savez_compressed(path, **payload)
    elif compression == "none":
        np.savez(path, **payload)
    else:
        raise ValueError("compression must be 'none' or 'zip'")
    return {
        "shard_index": shard_index,
        "path": path.name,
        "row_count": row_count,
        "battle_index_min": metadata["battle_index_min"],
        "battle_index_max": metadata["battle_index_max"],
        "modules_present": metadata["modules_present"],
        "team_ids_present": metadata["team_ids_present"],
        "sha256": sha256_file(path),
    }


def write_binary_table_manifest(
    manifest_path: Path,
    packet: str,
    table_name: str,
    shards: list[dict],
    fields: list[str],
    compression: str = "none",
    source: str = "",
) -> dict:
    modules = sorted({module for shard in shards for module in shard.get("modules_present", [])})
    team_ids = sorted({team_id for shard in shards for team_id in shard.get("team_ids_present", [])})
    manifest = {
        "version": BINARY_TABLE_VERSION,
        "table_name": table_name,
        "authority_note": f"Full-fidelity binary encoding of {table_name}; no declared fields are omitted.",
        "packet": packet,
        "fields": fields,
        "field_count": len(fields),
        "storage": {field: field_storage_type(field, table_name) for field in fields},
        "string_fields": [field for field in fields if field in table_string_fields(table_name)],
        "integer_fields": [field for field in fields if field in table_integer_fields(table_name)],
        "float_fields": [field for field in fields if field not in table_string_fields(table_name) and field not in table_integer_fields(table_name)],
        "active_modules_at_generation": list(ACTIVE_MODULES),
        "modules_present": modules,
        "team_ids_present": team_ids,
        "row_count": sum(int(shard["row_count"]) for shard in shards),
        "shard_count": len(shards),
        "compression": compression,
        "source": source,
        "shards": shards,
        "generated_utc": datetime.now(timezone.utc).isoformat(),
        "query_examples": {
            "all_fields_for_module_or_team": f'python -m codebase.idle_hero_sim.binary_unit_metrics export --input <manifest.json> --module "{modules[0] if modules else ACTIVE_MODULES[0]}" --output selected_hero.csv',
            "specific_fields": "python -m codebase.idle_hero_sim.binary_unit_metrics export --input <manifest.json> --columns battle_index,unit_id,module,shield_created,shield_remaining_end,healing_done --output selected_metrics.csv",
            "battle_range": "python -m codebase.idle_hero_sim.binary_unit_metrics export --input <manifest.json> --battle-start 1 --battle-end 100 --output battles_1_100.csv",
            "any_exact_filter": "python -m codebase.idle_hero_sim.binary_unit_metrics export --input <manifest.json> --where field=value --output filtered.csv",
        },
    }
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n")
    return manifest


def write_binary_unit_metric_shard(
    path: Path,
    rows: list[list] | list[dict],
    fields: list[str] | None = None,
    shard_index: int = 0,
    compression: str = "none",
) -> dict:
    return write_binary_table_shard(
        path,
        rows,
        fields or UNIT_METRIC_FIELDS,
        "unit_metrics",
        shard_index=shard_index,
        compression=compression,
    )


def write_binary_unit_metric_manifest(
    manifest_path: Path,
    packet: str,
    shards: list[dict],
    fields: list[str] | None = None,
    compression: str = "none",
    source: str = "",
) -> dict:
    return write_binary_table_manifest(
        manifest_path,
        packet,
        "unit_metrics",
        shards,
        fields or UNIT_METRIC_FIELDS,
        compression=compression,
        source=source,
    )


class BinaryUnitMetricWriter:
    def __init__(self, directory: Path, packet: str, compression: str = "none", shard_row_limit: int = 100_000):
        self.directory = directory
        self.packet = packet
        self.compression = compression
        self.shard_row_limit = shard_row_limit
        self.shards: list[dict] = []
        self._pending_rows: list[list] = []
        # Identity columns accumulate as Python lists; numeric columns accumulate as
        # lists of numpy array chunks (concatenated once per flush — no per-cell boxing).
        self._pending_columns: dict[str, list] = {field: [] for field in UNIT_METRIC_STRING_FIELDS_ORDERED}
        self._pending_arrays: dict[str, list[np.ndarray]] = {field: [] for field in UNIT_METRIC_ARRAY_FIELDS}
        self._pending_count = 0
        self._next_shard_index = 0
        self.directory.mkdir(parents=True, exist_ok=True)

    @property
    def manifest_path(self) -> Path:
        return self.directory / "manifest.json"

    def write_rows(self, rows: list[list] | list[dict]):
        if not rows:
            return
        self._pending_rows.extend(rows)
        while len(self._pending_rows) >= self.shard_row_limit:
            self._flush_rows(self._pending_rows[: self.shard_row_limit])
            del self._pending_rows[: self.shard_row_limit]

    def write_columns(self, columns: dict[str, list]):
        if not columns:
            return
        row_count = len(columns[UNIT_METRIC_FIELDS[0]])
        if not row_count:
            return
        for field in UNIT_METRIC_STRING_FIELDS_ORDERED:
            self._pending_columns[field].extend(columns[field])
        for field in UNIT_METRIC_ARRAY_FIELDS:
            self._pending_arrays[field].append(np.ascontiguousarray(columns[field]))
        self._pending_count += row_count
        while self._pending_count >= self.shard_row_limit:
            self._flush_limit_slice(self.shard_row_limit)

    def _merged_pending_columns(self) -> dict[str, list | np.ndarray]:
        merged: dict[str, list | np.ndarray] = {}
        for field in UNIT_METRIC_STRING_FIELDS_ORDERED:
            merged[field] = self._pending_columns[field]
        for field in UNIT_METRIC_ARRAY_FIELDS:
            chunks = self._pending_arrays[field]
            if len(chunks) == 1:
                merged[field] = chunks[0]
            elif chunks:
                merged[field] = np.concatenate(chunks)
            else:
                merged[field] = np.empty(0, dtype=np.float64)
        return merged

    def _reset_pending_columns(self):
        self._pending_columns = {field: [] for field in UNIT_METRIC_STRING_FIELDS_ORDERED}
        self._pending_arrays = {field: [] for field in UNIT_METRIC_ARRAY_FIELDS}
        self._pending_count = 0

    def _flush_limit_slice(self, limit: int):
        merged = self._merged_pending_columns()
        shard = {field: merged[field][:limit] for field in UNIT_METRIC_FIELDS}
        self._flush_columns(shard)
        self._pending_columns = {
            field: list(merged[field][limit:]) for field in UNIT_METRIC_STRING_FIELDS_ORDERED
        }
        self._pending_arrays = {field: [merged[field][limit:]] for field in UNIT_METRIC_ARRAY_FIELDS}
        self._pending_count -= limit

    def _flush_rows(self, rows: list[list] | list[dict]):
        path = self.directory / f"unit_metrics_{self._next_shard_index:06d}.npz"
        metadata = write_binary_unit_metric_shard(
            path,
            rows,
            fields=UNIT_METRIC_FIELDS,
            shard_index=self._next_shard_index,
            compression=self.compression,
        )
        self.shards.append(metadata)
        self._next_shard_index += 1

    def _flush_columns(self, columns: dict[str, list]):
        path = self.directory / f"unit_metrics_{self._next_shard_index:06d}.npz"
        metadata = write_binary_table_column_shard(
            path,
            columns,
            UNIT_METRIC_FIELDS,
            "unit_metrics",
            shard_index=self._next_shard_index,
            compression=self.compression,
        )
        self.shards.append(metadata)
        self._next_shard_index += 1

    def write_manifest(self, source: str = "") -> dict:
        if self._pending_rows:
            self._flush_rows(self._pending_rows)
            self._pending_rows = []
        if self._pending_count:
            self._flush_columns(self._merged_pending_columns())
            self._reset_pending_columns()
        return write_binary_unit_metric_manifest(
            self.manifest_path,
            self.packet,
            self.shards,
            fields=UNIT_METRIC_FIELDS,
            compression=self.compression,
            source=source,
        )


class BinaryTableWriter:
    def __init__(
        self,
        directory: Path,
        packet: str,
        table_name: str,
        fields: list[str],
        compression: str = "none",
        shard_row_limit: int = 100_000,
    ):
        self.directory = directory
        self.packet = packet
        self.table_name = table_name
        self.fields = fields
        self.compression = compression
        self.shard_row_limit = shard_row_limit
        self.shards: list[dict] = []
        self._pending_rows: list[list] = []
        self._next_shard_index = 0
        self.directory.mkdir(parents=True, exist_ok=True)

    @property
    def manifest_path(self) -> Path:
        return self.directory / "manifest.json"

    def write_rows(self, rows: list[list] | list[dict]):
        if not rows:
            return
        self._pending_rows.extend(rows)
        while len(self._pending_rows) >= self.shard_row_limit:
            self._flush_rows(self._pending_rows[: self.shard_row_limit])
            del self._pending_rows[: self.shard_row_limit]

    def _flush_rows(self, rows: list[list] | list[dict]):
        filename = f"{self.table_name}_{self._next_shard_index:06d}.npz"
        path = self.directory / filename
        metadata = write_binary_table_shard(
            path,
            rows,
            self.fields,
            self.table_name,
            shard_index=self._next_shard_index,
            compression=self.compression,
        )
        self.shards.append(metadata)
        self._next_shard_index += 1

    def write_manifest(self, source: str = "") -> dict:
        if self._pending_rows:
            self._flush_rows(self._pending_rows)
            self._pending_rows = []
        return write_binary_table_manifest(
            self.manifest_path,
            self.packet,
            self.table_name,
            self.shards,
            self.fields,
            compression=self.compression,
            source=source,
        )


def load_manifest(input_path: Path) -> tuple[dict, Path]:
    if input_path.is_dir():
        manifest_path = input_path / "manifest.json"
    else:
        manifest_path = input_path
    manifest = json.loads(manifest_path.read_text())
    return manifest, manifest_path.parent


# Unit-metric numeric columns are stored RAW (no per-cell Python round in the hot
# path) and quantized to RECORDED HUNDREDTHS once here at export via the unified
# rint_hundredths algorithm (Cody rulings 2026-07-23: unit metrics to hundredths +
# one tie-safe rounding algorithm everywhere), byte-identical to the canonical
# row-path recording. Battle metric totals arrive already recorded and must NOT
# be re-rounded. OUT-013/OUT-018.
UNIT_RECORDED_FLOAT_FIELDS = frozenset({"hp_end", "max_hp", *EXPORTED_METRIC_FIELDS})


def _format_value(field: str, value) -> str:
    if isinstance(value, np.integer):
        return str(int(value))
    if isinstance(value, np.floating):
        if field in UNIT_RECORDED_FLOAT_FIELDS:
            return repr(rint_hundredths(value))
        return repr(float(value))
    if field in UNIT_STRING_FIELDS or field in BATTLE_STRING_FIELDS:
        return str(value)
    return str(value)


def _dictionary_mask_any(data, metadata: dict, field: str, allowed_values: set[str]):
    values = metadata["dictionaries"].get(field, [])
    codes = [index for index, value in enumerate(values) if value in allowed_values]
    if not codes:
        return np.zeros(len(data["battle_index"]), dtype=bool)
    return np.isin(data[field], np.asarray(codes, dtype=np.int32))


def _dictionary_mask_contains_module(data, metadata: dict, field: str, module_name: str):
    values = metadata["dictionaries"].get(field, [])
    codes = [
        index
        for index, value in enumerate(values)
        if module_name in value.split("|")
    ]
    if not codes:
        return np.zeros(len(data["battle_index"]), dtype=bool)
    return np.isin(data[field], np.asarray(codes, dtype=np.int32))


def _mask_for_filters(data, metadata: dict, filters: dict[str, str], battle_start: int | None, battle_end: int | None):
    filters = dict(filters)
    row_count = len(data["battle_index"])
    mask = np.ones(row_count, dtype=bool)
    if battle_start is not None:
        mask &= data["battle_index"] >= battle_start
    if battle_end is not None:
        mask &= data["battle_index"] <= battle_end
    team_id_any = filters.pop("__team_id_any", None)
    if team_id_any is not None:
        team_mask = np.zeros(row_count, dtype=bool)
        for field in ("team_a_id", "team_b_id", "defender_team_id", "attacker_team_id"):
            if field in metadata["fields"]:
                team_mask |= _dictionary_mask_any(data, metadata, field, {team_id_any})
        if "unit_id" in metadata["fields"]:
            team_mask |= _dictionary_mask_any(data, metadata, "unit_id", {team_id_any})
        mask &= team_mask
    module_any = filters.pop("__module_any", None)
    if module_any is not None:
        if "module" in metadata["fields"]:
            mask &= _dictionary_mask_any(data, metadata, "module", {module_any})
        else:
            module_mask = np.zeros(row_count, dtype=bool)
            for field in ("team_a_modules", "team_b_modules", "defender_modules", "attacker_modules"):
                if field in metadata["fields"]:
                    module_mask |= _dictionary_mask_contains_module(data, metadata, field, module_any)
            mask &= module_mask
    for field, raw_value in filters.items():
        if field not in metadata["fields"]:
            raise ValueError(f"Unknown binary table field in filter: {field}")
        storage = metadata["storage"][field]
        if storage == "dictionary_string":
            values = metadata["dictionaries"].get(field, [])
            try:
                code = values.index(raw_value)
            except ValueError:
                return np.zeros(row_count, dtype=bool)
            mask &= data[field] == code
        elif storage == "int64":
            mask &= data[field] == int(raw_value)
        else:
            mask &= np.isclose(data[field], float(raw_value), rtol=0.0, atol=1e-9)
    return mask


def iter_binary_rows(
    input_path: Path,
    columns: list[str] | None = None,
    filters: dict[str, str] | None = None,
    battle_start: int | None = None,
    battle_end: int | None = None,
    limit: int | None = None,
) -> Iterable[dict[str, str]]:
    manifest, base_dir = load_manifest(input_path)
    fields = manifest["fields"]
    columns = columns or fields
    filters = filters or {}
    for column in columns:
        if column not in fields:
            raise ValueError(f"Unknown binary table column: {column}")
    yielded = 0
    for shard in manifest["shards"]:
        with np.load(base_dir / shard["path"], allow_pickle=False) as data:
            metadata = json.loads(str(data["__metadata_json"]))
            needed_fields = set(columns) | set(filters) | {"battle_index"}
            for special_field in ("team_a_id", "team_b_id", "defender_team_id", "attacker_team_id", "team_a_modules", "team_b_modules", "defender_modules", "attacker_modules", "module", "unit_id"):
                if special_field in metadata["fields"]:
                    needed_fields.add(special_field)
            arrays = {field: data[field] for field in needed_fields if field in metadata["fields"]}
            mask = _mask_for_filters(arrays, metadata, filters, battle_start, battle_end)
            indexes = np.flatnonzero(mask)
            for row_index in indexes:
                row: dict[str, str] = {}
                for field in columns:
                    if metadata["storage"][field] == "dictionary_string":
                        code = int(arrays[field][row_index])
                        row[field] = metadata["dictionaries"][field][code]
                    else:
                        row[field] = _format_value(field, arrays[field][row_index])
                yield row
                yielded += 1
                if limit is not None and yielded >= limit:
                    return


def iter_binary_unit_metric_rows(
    input_path: Path,
    columns: list[str] | None = None,
    filters: dict[str, str] | None = None,
    battle_start: int | None = None,
    battle_end: int | None = None,
    limit: int | None = None,
) -> Iterable[dict[str, str]]:
    yield from iter_binary_rows(
        input_path,
        columns=columns,
        filters=filters,
        battle_start=battle_start,
        battle_end=battle_end,
        limit=limit,
    )


def export_binary_table(
    input_path: Path,
    output_path: Path,
    columns: list[str] | None = None,
    filters: dict[str, str] | None = None,
    battle_start: int | None = None,
    battle_end: int | None = None,
    limit: int | None = None,
) -> int:
    manifest, _ = load_manifest(input_path)
    fields = manifest["fields"]
    columns = columns or fields
    output_path.parent.mkdir(parents=True, exist_ok=True)
    written = 0
    with output_path.open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns)
        writer.writeheader()
        for row in iter_binary_rows(
            input_path,
            columns=columns,
            filters=filters,
            battle_start=battle_start,
            battle_end=battle_end,
            limit=limit,
        ):
            writer.writerow(row)
            written += 1
    return written


def parse_columns(value: str | None) -> list[str] | None:
    if not value:
        return None
    columns = [item.strip() for item in value.split(",") if item.strip()]
    if not columns:
        return None
    return columns


def export_binary_unit_metrics(
    input_path: Path,
    output_path: Path,
    columns: list[str] | None = None,
    filters: dict[str, str] | None = None,
    battle_start: int | None = None,
    battle_end: int | None = None,
    limit: int | None = None,
) -> int:
    return export_binary_table(
        input_path,
        output_path,
        columns=columns,
        filters=filters,
        battle_start=battle_start,
        battle_end=battle_end,
        limit=limit,
    )


def parse_where(values: list[str] | None) -> dict[str, str]:
    filters: dict[str, str] = {}
    for item in values or []:
        if "=" not in item:
            raise SystemExit(f"--where must be FIELD=VALUE, got: {item}")
        field, value = item.split("=", 1)
        field = field.strip()
        if not field:
            raise SystemExit(f"--where has empty field: {item}")
        filters[field] = value
    return filters


def write_command_reference(input_path: Path, output_path: Path) -> int:
    manifest, _ = load_manifest(input_path)
    table_name = manifest.get("table_name", "unit_metrics")
    context_columns = ["battle_index"]
    if table_name == "unit_metrics":
        context_columns.extend(["unit_id", "module"])
    elif table_name == "battles":
        context_columns.extend(["team_a_id", "team_b_id"])
    lines = [
        f"# Binary {table_name.replace('_', ' ').title()} Import Command Reference",
        "",
        f"Manifest: `{input_path}`",
        f"Version: `{manifest['version']}`",
        f"Table: `{table_name}`",
        f"Rows: `{manifest['row_count']}`",
        "",
        "Every command below exports from the full-fidelity binary manifest. Omit `--columns` to export every field.",
        "",
        "## All Fields",
        "",
        f"```powershell\npython -m codebase.idle_hero_sim.binary_unit_metrics export --input \"{input_path}\" --output {table_name}_all_fields.csv\n```",
        "",
        "## One Command Per Field",
        "",
    ]
    for field in manifest["fields"]:
        command_columns = list(context_columns)
        if field not in command_columns:
            command_columns.append(field)
        lines.extend([
            f"### {field}",
            "",
            f"```powershell\npython -m codebase.idle_hero_sim.binary_unit_metrics export --input \"{input_path}\" --columns {','.join(command_columns)} --output {table_name}_field_{field}.csv\n```",
            "",
        ])
    lines.extend(["## One Command Per Module", ""])
    module_names = sorted(set(manifest.get("modules_present") or ACTIVE_MODULES))
    for module in module_names:
        safe = module.lower().replace("/", "_").replace(" ", "_").replace("-", "_")
        lines.extend([
            f"### {module}",
            "",
            f"```powershell\npython -m codebase.idle_hero_sim.binary_unit_metrics export --input \"{input_path}\" --module \"{module}\" --output {table_name}_module_{safe}.csv\n```",
            "",
        ])
    team_ids = manifest.get("team_ids_present") or []
    if team_ids:
        lines.extend(["## One Command Per Team ID", ""])
        for team_id in team_ids:
            safe = team_id.lower().replace("/", "_").replace(" ", "_").replace("-", "_")
            lines.extend([
                f"### {team_id}",
                "",
                f"```powershell\npython -m codebase.idle_hero_sim.binary_unit_metrics export --input \"{input_path}\" --team-id \"{team_id}\" --output {table_name}_team_{safe}.csv\n```",
                "",
            ])
    lines.extend([
        "## Generic Exact Filter",
        "",
        "Use `--where FIELD=VALUE` for any field in the manifest. Repeat `--where` to combine filters.",
        "",
        f"```powershell\npython -m codebase.idle_hero_sim.binary_unit_metrics export --input \"{input_path}\" --where battle_index=1 --output {table_name}_battle_1.csv\n```",
        "",
        "## Battle Range",
        "",
        f"```powershell\npython -m codebase.idle_hero_sim.binary_unit_metrics export --input \"{input_path}\" --battle-start 1 --battle-end 100 --output {table_name}_battles_1_to_100.csv\n```",
        "",
    ])
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text("\n".join(lines), encoding="utf-8")
    return len(lines)


def main(argv: list[str] | None = None):
    parser = argparse.ArgumentParser(description="Inspect and export binary diagnostic unit metrics")
    subparsers = parser.add_subparsers(dest="command", required=True)

    inspect_parser = subparsers.add_parser("inspect")
    inspect_parser.add_argument("--input", type=Path, required=True)

    export_parser = subparsers.add_parser("export")
    export_parser.add_argument("--input", type=Path, required=True)
    export_parser.add_argument("--output", type=Path, required=True)
    export_parser.add_argument("--columns")
    export_parser.add_argument("--module", dest="module_name")
    export_parser.add_argument("--team-id")
    export_parser.add_argument("--unit-id")
    export_parser.add_argument("--side")
    export_parser.add_argument("--team-role")
    export_parser.add_argument("--battle-start", type=int)
    export_parser.add_argument("--battle-end", type=int)
    export_parser.add_argument("--where", action="append")
    export_parser.add_argument("--limit", type=int)

    reference_parser = subparsers.add_parser("command-reference")
    reference_parser.add_argument("--input", type=Path, required=True)
    reference_parser.add_argument("--output", type=Path, required=True)

    args = parser.parse_args(argv)
    if args.command == "inspect":
        manifest, _ = load_manifest(args.input)
        print(json.dumps({
            "version": manifest["version"],
            "packet": manifest["packet"],
            "row_count": manifest["row_count"],
            "shard_count": manifest["shard_count"],
            "field_count": manifest["field_count"],
            "fields": manifest["fields"],
            "modules_present": manifest["modules_present"],
            "storage": manifest["storage"],
        }, indent=2))
    elif args.command == "export":
        filters = parse_where(args.where)
        if args.module_name:
            filters["__module_any"] = args.module_name
        if args.team_id:
            filters["__team_id_any"] = args.team_id
        if args.unit_id:
            filters["unit_id"] = args.unit_id
        if args.side:
            filters["side"] = args.side
        if args.team_role:
            filters["team_role"] = args.team_role
        written = export_binary_table(
            args.input,
            args.output,
            columns=parse_columns(args.columns),
            filters=filters,
            battle_start=args.battle_start,
            battle_end=args.battle_end,
            limit=args.limit,
        )
        print(json.dumps({"rows_written": written, "output": str(args.output)}, indent=2))
    elif args.command == "command-reference":
        line_count = write_command_reference(args.input, args.output)
        print(json.dumps({"lines_written": line_count, "output": str(args.output)}, indent=2))


if __name__ == "__main__":
    main()
