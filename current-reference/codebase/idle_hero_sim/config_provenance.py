"""Shared config-snapshot / hash provenance layer.

Remediation item 1 (Cody rulings 2026-07-16: decision 5a, plus F3 provenance,
F8 pairing policy). Implements OUT-006 / OUT-022 / PKT-023 (and the PKT-004
snapshot clause): the run receipt must contain EVERY rule-defining value and
its hash must change when meaningful combat settings change.

Two hashes (5a ruling):

- ``combat_hash``: rule-defining values ONLY (all Skill fields, module stat
  profiles, combat constants, formation structure, pairing policy, tick cap).
  Changes if and only if combat rules change. This is the value stamped on
  battle rows / run summaries and the correct guard for any "same rules?"
  comparison. Worker count, batch size, and output formats can never move it.

- ``config_hash``: the full snapshot minus volatile provenance (git state,
  timestamp). Includes execution settings. Written to
  ``config_snapshot_hash.txt`` (same file name as before; the historical
  worker-dependence caveat now applies only to this file, never to rows).

Volatile provenance (git commit, dirty flag, UTC timestamp) is RECORDED in
the snapshot but excluded from both hashes so identical settings always
produce identical hashes across sessions and commits (OUT-022 records it;
OUT-006 hashes only settings).

This module must import nothing from the runner modules (they import it).
"""
from __future__ import annotations

import hashlib
import json
import subprocess
from dataclasses import fields as _dataclass_fields
from datetime import datetime, timezone

from .models import Skill
from . import config as _config

# Every Skill field, derived from the dataclass itself so a future field can
# never be silently omitted from the snapshot again (OUT-006 violation root).
SKILL_FIELD_NAMES: tuple[str, ...] = tuple(f.name for f in _dataclass_fields(Skill))

# PKT-004 snapshot clause (Cody F8 ok, 2026-07-16): the pairing/orientation
# policy that defines which battle rows exist must be recorded in the receipt.
PAIRING_POLICY = {
    "policy": "all_vs_all_ordered_pairs",
    "mirrors": "included",
    "team_a": "defender",
    "team_b": "attacker",
    "arena_tick_cap_interpretation": "attacker failure to eliminate defender before tick cap is defender win",
}

# Keys excluded from BOTH hashes (recorded, not hashed).
VOLATILE_SNAPSHOT_KEYS: tuple[str, ...] = ("provenance",)


def full_skillsets() -> dict:
    """Serialize every field of every skill of every module (24/24, not 12/24)."""
    return {
        module: [
            {name: getattr(skill, name) for name in SKILL_FIELD_NAMES}
            for skill in skills
        ]
        for module, skills in _config.SKILLSETS.items()
    }


def combat_constants() -> dict:
    """Global rule-defining constants (OUT-006 required; previously absent)."""
    from .rosters import active_budget
    return {
        "spec_version": _config.SPEC_VERSION,
        "timing_rules": dict(_config.TIMING_RULES),
        "core_budget": active_budget(),
        "stat_weights": _config.STAT_WEIGHTS,
        "buff_pct": _config.BUFF_PCT,
        "buff_duration": _config.BUFF_DURATION,
        "dot_duration": _config.DOT_DURATION,
        "dot_mult": _config.DOT_MULT,
        "normal_shield_duration": _config.NORMAL_SHIELD_DURATION,
        "cooldown_default": _config.COOLDOWN,
        "basic_attack_mult": _config.BASIC_ATTACK_MULT,
    }


def combat_config(max_ticks: int, structural: dict | None = None) -> dict:
    """The complete rule-defining configuration.

    ``structural`` carries formation/pool structure the runners own
    (active modules, formation slots, role slot priorities, assignment
    order, control modules) - rule-defining, so it belongs in this section
    and in ``combat_hash``.
    """
    cfg = {
        "combat_constants": combat_constants(),
        "module_ids": _config.MODULE_IDS,
        "module_pcts": _config.MODULE_PCTS,
        "skillsets": full_skillsets(),
        "pairing": PAIRING_POLICY,
        "max_ticks": max_ticks,
    }
    if structural:
        cfg.update(structural)
    return cfg


def _hash_payload(obj) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True).encode("utf-8")).hexdigest()


def combat_hash_of(combat_cfg: dict) -> str:
    return _hash_payload(combat_cfg)


def config_hash_of(snapshot: dict) -> str:
    """Full-snapshot hash minus volatile provenance keys."""
    hashable = {k: v for k, v in snapshot.items() if k not in VOLATILE_SNAPSHOT_KEYS}
    return _hash_payload(hashable)


def git_provenance() -> dict:
    """OUT-022: git commit + dirty flag, 'unavailable' when git cannot answer."""
    try:
        commit = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            capture_output=True, text=True, timeout=10, check=True,
        ).stdout.strip()
        dirty = subprocess.run(
            ["git", "status", "--porcelain"],
            capture_output=True, text=True, timeout=10, check=True,
        ).stdout.strip()
        return {"git_commit": commit, "git_dirty": bool(dirty)}
    except Exception:
        return {"git_commit": "unavailable", "git_dirty": "unavailable"}


def provenance() -> dict:
    info = git_provenance()
    info["generated_at_utc"] = datetime.now(timezone.utc).isoformat()
    return info
