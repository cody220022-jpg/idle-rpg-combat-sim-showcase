from __future__ import annotations

from collections import Counter
from math import comb
import unittest

import numpy as np

from .config import MODULE_PCTS, make_template
from .fast_numba_core import numba_team_arrays
from .fast_screening_runner import (
    PSEUDO_DUPLICATE_SPECS,
    PSEUDO_MODULE_COUNT_MAX,
    PSEUDO_MODULE_COUNT_MIN,
    PseudoBenchmarkModule,
    exact_pseudo_packet_metadata,
    pseudo_benchmark_modules,
    pseudo_benchmark_teams,
    pseudo_module_registry,
    validate_pseudo_module_registry,
)
from .packet_runner import ACTIVE_MODULES, legal_teams


EXPECTED_DUPLICATES = (
    ("pseudo_duplicate_01_basic_dps", "Basic DPS"),
    ("pseudo_duplicate_02_basic_tank", "Basic Tank"),
    ("pseudo_duplicate_03_basic_support", "Basic Support"),
    ("pseudo_duplicate_04_single_target_burst_dps", "Single-Target Burst DPS"),
    ("pseudo_duplicate_05_def_shield_taunt_tank", "DEF Shield Taunt Tank"),
    ("pseudo_duplicate_06_high_atk_healer", "High-ATK Healer"),
    ("pseudo_duplicate_07_speed_dps", "Speed DPS"),
    ("pseudo_duplicate_08_hp_shield_tank", "HP Shield Tank"),
    ("pseudo_duplicate_09_shield_hot_support", "Shield/HoT Support"),
    ("pseudo_duplicate_10_basic_dps", "Basic DPS"),
)

EXPECTED_ROWS = {
    9: (81, 1296, 7056, 15876, 15876, 40185),
    10: (100, 2025, 14400, 44100, 63504, 124129),
    11: (121, 3025, 27225, 108900, 213444, 352715),
    12: (144, 4356, 48400, 245025, 627264, 925189),
    13: (169, 6084, 81796, 511225, 1656369, 2255643),
    14: (196, 8281, 132496, 1002001, 4008004, 5150978),
    15: (225, 11025, 207025, 1863225, 9018009, 11099509),
    16: (256, 14400, 313600, 3312400, 19079424, 22720080),
    17: (289, 18496, 462400, 5664400, 38291344, 44436929),
    18: (324, 23409, 665856, 9363600, 73410624, 83463813),
    19: (361, 29241, 938961, 15023376, 135210384, 151202323),
}


class ExactPseudoContractValidationTests(unittest.TestCase):
    def test_01_approved_registry_sequence_and_metadata(self):
        registry = pseudo_module_registry()
        self.assertEqual(PSEUDO_MODULE_COUNT_MIN, 9)
        self.assertEqual(PSEUDO_MODULE_COUNT_MAX, 19)
        self.assertEqual([module.label for module in registry[:9]], ACTIVE_MODULES)
        self.assertEqual(tuple((module.label, module.base_module) for module in registry[9:]), EXPECTED_DUPLICATES)
        self.assertEqual(PSEUDO_DUPLICATE_SPECS, EXPECTED_DUPLICATES)
        for module in registry:
            self.assertEqual(module.role, MODULE_PCTS[module.base_module][0])
            self.assertTrue(module.performance_only)

    def test_02_counts_outside_approved_range_fail(self):
        for count in (0, 1, 8, 20, 100):
            with self.subTest(count=count), self.assertRaisesRegex(ValueError, "must be 9 through 19"):
                pseudo_benchmark_modules(count)

    def test_03_registry_guards_reject_invalid_definitions(self):
        registry = list(pseudo_module_registry())
        invalid_cases = []

        duplicate_id = list(registry)
        duplicate_id[-1] = PseudoBenchmarkModule(
            registry[-2].label, registry[-1].base_module, registry[-1].role, True, 10
        )
        invalid_cases.append((duplicate_id, "duplicate pseudo IDs"))

        unknown_base = list(registry)
        unknown_base[-1] = PseudoBenchmarkModule(
            "pseudo_duplicate_10_unknown", "Unknown Module", "DPS", True, 10
        )
        invalid_cases.append((unknown_base, "unknown copied base module"))

        fourth_copy = list(registry)
        fourth_copy[-2] = PseudoBenchmarkModule(
            "pseudo_duplicate_09_basic_dps_fourth", "Basic DPS", "DPS", True, 9
        )
        invalid_cases.append((fourth_copy, "more than three times"))

        unclear_mapping = list(registry)
        unclear_mapping[-1] = PseudoBenchmarkModule(
            "pseudo_duplicate_10_basic_dps", "Basic DPS", "DPS", True, None
        )
        invalid_cases.append((unclear_mapping, "lacks clear original mapping"))

        for invalid, message in invalid_cases:
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                validate_pseudo_module_registry(tuple(invalid))

    def test_04_sequence_prefixes_and_copy_limits(self):
        for count in range(9, 20):
            modules = pseudo_benchmark_modules(count)
            self.assertEqual(len(modules), count)
            self.assertEqual(modules, list(pseudo_module_registry()[:count]))
            self.assertEqual(len({module.label for module in modules}), count)
            expected_max_copies = 2 if count <= 18 else 3
            self.assertLessEqual(
                max(Counter(module.base_module for module in modules).values()),
                expected_max_copies,
            )

    def test_05_exact_all_size_row_counts(self):
        for count, expected in EXPECTED_ROWS.items():
            metadata = exact_pseudo_packet_metadata(count, (1, 2, 3, 4, 5))
            per_size = tuple(row["ordered_rows"] for row in metadata["per_team_size_row_counts"])
            formula = tuple(comb(count, size) ** 2 for size in range(1, 6))
            self.assertEqual(per_size, expected[:5])
            self.assertEqual(per_size, formula)
            self.assertEqual(metadata["expected_exact_rows"], expected[5])
            self.assertEqual(metadata["actual_or_planned_rows"], expected[5])
            self.assertTrue(metadata["exact_packet"])
            self.assertFalse(metadata["range_limited"])
            self.assertTrue(metadata["performance_only"])
            self.assertFalse(metadata["balance_valid"])

    def test_06_nine_module_catalog_matches_normal_catalog(self):
        for team_size in range(1, 6):
            normal = legal_teams(team_size)
            pseudo = pseudo_benchmark_teams(9, team_size)
            self.assertEqual([team.modules for team in pseudo], [team.modules for team in normal])
            self.assertEqual([team.roles for team in pseudo], [team.roles for team in normal])
            self.assertEqual([team.formation_slots for team in pseudo], [team.formation_slots for team in normal])

    def test_07_duplicate_templates_and_compiled_arrays_match_originals(self):
        for duplicate in pseudo_module_registry()[9:]:
            original_template = make_template(duplicate.base_module)
            self.assertEqual(duplicate.role, original_template.role)
            duplicate_team = next(
                team
                for team in pseudo_benchmark_teams(19, 1)
                if team.pseudo_modules == (duplicate.label,)
            )
            original_team = next(
                team
                for team in pseudo_benchmark_teams(9, 1)
                if team.modules == (duplicate.base_module,)
            )
            self.assertEqual(duplicate_team.modules, original_team.modules)
            self.assertEqual(duplicate_team.roles, original_team.roles)
            self.assertEqual(duplicate_team.formation_slots, original_team.formation_slots)
            for duplicate_array, original_array in zip(
                numba_team_arrays(duplicate_team), numba_team_arrays(original_team)
            ):
                np.testing.assert_array_equal(duplicate_array, original_array)


if __name__ == "__main__":
    unittest.main(verbosity=2)
