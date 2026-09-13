"""Hand-derived conformance suite for the config snapshot / hash contract.

Rules under test (expected values hand-derived from checklist text, never from
engine or runner output — AGENTS.md Conformance Rule 6):

* OUT-006 — snapshot must include skill definitions, combat formula constants,
  and "Config hash must change when meaningful combat/output-defining settings
  change."
* OUT-022 — git commit / dirty flag provenance recorded.
* PKT-004 (snapshot clause) — pairing/orientation policy recorded.
* PKT-023 — packet config hash completeness.
* Cody ruling 2026-07-16 (decision 5a): two hashes — combat_hash (rule-defining
  values only; stamped on battle rows) and the full-snapshot config_hash
  (execution settings included; volatile provenance excluded from BOTH).

test_02 replays the EXACT mutations that were proven hash-invisible in
outputs/sol_bug_claims_verification_v001 (claim 4): hot_total_mult 1.5 -> 99.0,
ATK-buff removal, shield-duration cut. Each must now move both hashes.
"""

from __future__ import annotations

import sys
import unittest

from . import config
from .config_provenance import SKILL_FIELD_NAMES
from .packet_runner import DEFAULT_MAX_TICKS as LEGACY_DEFAULT_MAX_TICKS
from .packet_runner import config_snapshot as legacy_config_snapshot
from .packet_runner import snapshot_hash as legacy_snapshot_hash
from .fast_packet_runner import config_snapshot as fast_config_snapshot
from .fast_numba_runner import config_snapshot as numba_config_snapshot
from .fast_numba_runner import snapshot_hash as numba_snapshot_hash
from .fast_opcode_runner import config_snapshot as opcode_config_snapshot


ALL_SNAPSHOT_BUILDERS = {
    "legacy": lambda: legacy_config_snapshot(max_ticks=1000),
    "fast": lambda: fast_config_snapshot(max_ticks=1000),
    "numba": lambda: numba_config_snapshot(max_ticks=1000),
    "opcode": lambda: opcode_config_snapshot(max_ticks=1000),
}


class ConfigProvenanceValidation(unittest.TestCase):
    def test_01_snapshot_serializes_every_skill_field(self):
        """OUT-006: 24/24 Skill fields in every runner's snapshot (was 12/24)."""
        expected_fields = set(SKILL_FIELD_NAMES)
        self.assertEqual(len(expected_fields), 24)  # hand count from models.Skill
        for name, build in ALL_SNAPSHOT_BUILDERS.items():
            snapshot = build()
            skillsets = snapshot["combat"]["skillsets"]
            self.assertEqual(set(skillsets.keys()), set(config.SKILLSETS.keys()), name)
            for module, skills in config.SKILLSETS.items():
                self.assertEqual(len(skillsets[module]), len(skills), (name, module))
                for serialized, skill in zip(skillsets[module], skills):
                    self.assertEqual(set(serialized.keys()), expected_fields, (name, module))
                    for field in expected_fields:
                        self.assertEqual(serialized[field], getattr(skill, field), (name, module, field))

    def test_02_kit_mutations_change_both_hashes(self):
        """OUT-006: the previously hash-invisible mutations must move the hash."""
        mutations = [
            # (module, skill index, attribute, mutated value) — from claim 4.
            ("Shield/HoT Support", 1, "hot_total_mult", 99.0),
            ("Basic Support", 0, "atk_buff", False),
            ("HP Shield Tank", 1, "shield_duration", 1),
        ]
        for module, idx, attr, mutated in mutations:
            baseline = numba_config_snapshot(max_ticks=1000)
            skill = config.SKILLSETS[module][idx]
            original = getattr(skill, attr)
            self.assertNotEqual(original, mutated, (module, attr))
            setattr(skill, attr, mutated)
            try:
                changed = numba_config_snapshot(max_ticks=1000)
            finally:
                setattr(skill, attr, original)
            self.assertNotEqual(
                baseline["combat_hash"], changed["combat_hash"], (module, attr)
            )
            self.assertNotEqual(
                numba_snapshot_hash(baseline), numba_snapshot_hash(changed), (module, attr)
            )
            restored = numba_config_snapshot(max_ticks=1000)
            self.assertEqual(baseline["combat_hash"], restored["combat_hash"], (module, attr))

    def test_03_execution_settings_never_move_combat_hash(self):
        """5a ruling: workers/batch/output-format cannot change combat_hash;
        they DO change the full-snapshot config_hash (they are settings)."""
        base = numba_config_snapshot(max_ticks=500, workers=1, batch_size=1000)
        more_workers = numba_config_snapshot(max_ticks=500, workers=8, batch_size=1000)
        bigger_batch = numba_config_snapshot(max_ticks=500, workers=1, batch_size=5000)
        binary_out = numba_config_snapshot(
            max_ticks=500, workers=1, batch_size=1000,
            emit_unit_metrics=True, unit_metric_format="binary",
        )
        for variant in (more_workers, bigger_batch, binary_out):
            self.assertEqual(base["combat_hash"], variant["combat_hash"])
        self.assertNotEqual(numba_snapshot_hash(base), numba_snapshot_hash(more_workers))

    def test_04_provenance_recorded_but_never_hashed(self):
        """OUT-022: git commit/dirty + UTC timestamp recorded; volatile
        provenance excluded from the config_hash so identical settings hash
        identically across sessions/commits."""
        snapshot = numba_config_snapshot(max_ticks=500)
        prov = snapshot["provenance"]
        for key in ("git_commit", "git_dirty", "generated_at_utc"):
            self.assertIn(key, prov)
        twin = dict(snapshot)
        twin["provenance"] = {
            "git_commit": "0" * 40,
            "git_dirty": True,
            "generated_at_utc": "1999-01-01T00:00:00+00:00",
        }
        self.assertEqual(numba_snapshot_hash(snapshot), numba_snapshot_hash(twin))

    def test_05_pairing_policy_recorded(self):
        """PKT-004 snapshot clause (Cody F8 ok): pairing policy in the receipt."""
        for name, build in ALL_SNAPSHOT_BUILDERS.items():
            pairing = build()["combat"]["pairing"]
            self.assertEqual(pairing["policy"], "all_vs_all_ordered_pairs", name)
            self.assertEqual(pairing["mirrors"], "included", name)
            self.assertEqual(pairing["team_a"], "defender", name)
            self.assertEqual(pairing["team_b"], "attacker", name)

    def test_06_tick_cap_is_rule_defining(self):
        """LOOP-002/OUT-006: the tick cap changes battle outcomes, so it must
        move combat_hash."""
        cap_500 = numba_config_snapshot(max_ticks=500)
        cap_1000 = numba_config_snapshot(max_ticks=1000)
        self.assertNotEqual(cap_500["combat_hash"], cap_1000["combat_hash"])

    def test_07_cross_runner_combat_sections_identical(self):
        """All runners must describe the SAME combat rules: identical combat
        sections and combat_hash at the same tick cap (aligned at the 1000
        diagnostic/parity override)."""
        self.assertEqual(LEGACY_DEFAULT_MAX_TICKS, 500)  # LOOP-002 F5 ruling
        snapshots = {name: build() for name, build in ALL_SNAPSHOT_BUILDERS.items()}
        reference = snapshots["legacy"]
        for name, snapshot in snapshots.items():
            self.assertEqual(reference["combat"], snapshot["combat"], name)
            self.assertEqual(reference["combat_hash"], snapshot["combat_hash"], name)

    def test_09_module_registry_validates_and_catches_corruption(self):
        """MOD-020 (ruled 16a, 2026-07-16): the registry validator passes on
        the current registry and rejects a corrupted one (duplicate ID)."""
        from .packet_runner import validate_module_registry
        validate_module_registry()
        original = config.MODULE_IDS["Basic DPS"]
        config.MODULE_IDS["Basic DPS"] = config.MODULE_IDS["Basic Tank"]
        try:
            with self.assertRaises(ValueError):
                validate_module_registry()
        finally:
            config.MODULE_IDS["Basic DPS"] = original

    def test_08_combat_constants_complete(self):
        """OUT-006 required constants, hand-listed from checklist + config."""
        constants = numba_config_snapshot(max_ticks=500)["combat"]["combat_constants"]
        expected = {
            "spec_version": config.SPEC_VERSION,
            "core_budget": 2623.401,
            "stat_weights": {"HP": 1.0, "ATK": 18.0, "DEF": 30.0, "Speed": 15.0},
            "buff_pct": 0.15,
            "buff_duration": 5,
            "dot_duration": 3,
            "dot_mult": 0.20,
            "normal_shield_duration": 5,
            "cooldown_default": 5,
            "basic_attack_mult": 0.80,
        }
        self.assertEqual(constants, expected)
        self.assertEqual(legacy_snapshot_hash(legacy_config_snapshot()),
                         legacy_snapshot_hash(legacy_config_snapshot()))


if __name__ == "__main__":
    unittest.main(argv=[sys.argv[0], "-v"])
