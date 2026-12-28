"""Reproduce the portfolio example and prove one included test detects a fault."""
from __future__ import annotations

import argparse
import csv
import io
import unittest
from pathlib import Path
from unittest.mock import patch

from idle_hero_sim.engine import BattleEngine
from idle_hero_sim.validation import ValidationTests


def read_csv(path: Path) -> list[list[str]]:
    with path.open(encoding="utf-8-sig", newline="") as handle:
        return list(csv.reader(handle))


def compare_example(actual: Path) -> None:
    fixture = Path(__file__).resolve().parent / "fixtures" / "packet_1v1_ticks500.csv"
    expected = read_csv(fixture)
    actual_rows = read_csv(actual)
    if len(expected) != 122 or any(len(row) != 100 for row in expected):
        raise AssertionError("The retained example fixture must be 121 data rows by 100 fields.")
    if len(actual_rows) != len(expected):
        raise AssertionError(f"Row count: expected {len(expected)}, got {len(actual_rows)}.")
    for row_index, (wanted, observed) in enumerate(zip(expected, actual_rows)):
        if len(wanted) != len(observed):
            raise AssertionError(f"Field count mismatch in CSV row {row_index + 1}.")
        for column_index, (a, b) in enumerate(zip(wanted, observed)):
            if a != b:
                field = expected[0][column_index]
                raise AssertionError(f"CSV row {row_index + 1}, field {field}: {a!r} != {b!r}")
    print("PASS: 121 battle rows x 100 fields exactly match the retained fixture.")


def check_deliberate_fault() -> None:
    def one_case() -> unittest.TestResult:
        suite = unittest.TestSuite([ValidationTests("test_01_damage_formula")])
        return unittest.TextTestRunner(stream=io.StringIO()).run(suite)

    if not one_case().wasSuccessful():
        raise AssertionError("Unmodified damage-formula test did not pass.")
    # Mutate the function only in this process. The production file is unchanged.
    # Returning zero should violate the hand-derived nonzero effective attack.
    with patch.object(BattleEngine, "effective_atk", lambda *args: 0.0):
        mutated = one_case()
    if mutated.testsRun != 1 or len(mutated.failures) != 1 or mutated.errors:
        raise AssertionError("The deliberate rule defect was not detected by the expected assertion.")
    if not one_case().wasSuccessful():
        raise AssertionError("Unmodified damage-formula test did not pass after restoring the function.")
    print("PASS: the damage-formula check caught the deliberate rule defect and passed after restoration.")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("battle_csv", type=Path, help="Generated 1v1 packet_1v1_battles.csv")
    args = parser.parse_args()
    compare_example(args.battle_csv)
    check_deliberate_fault()


if __name__ == "__main__":
    main()
