from __future__ import annotations

import argparse
import csv
import math
from pathlib import Path


IDENTITY_FIELDS = [
    "packet_name",
    "battle_index",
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
]

FLOAT_TOLERANCE = 1e-6


def read_rows(path: Path) -> list[dict[str, str]]:
    with path.open(newline="") as handle:
        return list(csv.DictReader(handle))


def values_match(left: str, right: str) -> bool:
    if left == right:
        return True
    try:
        left_num = float(left)
        right_num = float(right)
    except ValueError:
        return False
    return math.isclose(left_num, right_num, rel_tol=0.0, abs_tol=FLOAT_TOLERANCE)


def compare_csv(golden_path: Path, candidate_path: Path, mismatch_limit: int) -> tuple[bool, list[str]]:
    messages: list[str] = []
    golden_rows = read_rows(golden_path)
    candidate_rows = read_rows(candidate_path)

    if len(golden_rows) != len(candidate_rows):
        messages.append(f"Row count mismatch: golden={len(golden_rows)} candidate={len(candidate_rows)}")
        return False, messages

    if not golden_rows and not candidate_rows:
        return True, messages

    golden_fields = list(golden_rows[0].keys())
    candidate_fields = list(candidate_rows[0].keys())
    if golden_fields != candidate_fields:
        messages.append("CSV field order/header mismatch")
        messages.append(f"Golden fields: {golden_fields}")
        messages.append(f"Candidate fields: {candidate_fields}")
        return False, messages

    mismatch_count = 0
    for row_index, (golden, candidate) in enumerate(zip(golden_rows, candidate_rows), start=1):
        identity = " | ".join(candidate.get(field, "") for field in IDENTITY_FIELDS if field in candidate)
        for field in golden_fields:
            if values_match(golden[field], candidate[field]):
                continue
            mismatch_count += 1
            if mismatch_count <= mismatch_limit:
                messages.append(
                    f"Row {row_index} field {field} mismatch: "
                    f"golden={golden[field]!r} candidate={candidate[field]!r} identity={identity}"
                )

    if mismatch_count:
        messages.append(f"Total mismatched field values: {mismatch_count}")
        return False, messages
    return True, messages


def main() -> int:
    parser = argparse.ArgumentParser(description="Compare optimized Idle Hero packet CSVs against golden master CSVs.")
    parser.add_argument("--golden", type=Path, required=True)
    parser.add_argument("--candidate", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--mismatch-limit", type=int, default=50)
    args = parser.parse_args()

    comparisons = [
        (
            "1v1 battle rows",
            args.golden / "packet_1v1" / "packet_1v1_battles.csv",
            args.candidate / "packet_1v1" / "packet_1v1_battles.csv",
        ),
        (
            "control_vs_field battle rows",
            args.golden / "packet_control_vs_field" / "packet_control_vs_field_battles.csv",
            args.candidate / "packet_control_vs_field" / "packet_control_vs_field_battles.csv",
        ),
    ]

    report_lines = [
        "# Equivalence Report",
        "",
        f"Golden: {args.golden}",
        f"Candidate: {args.candidate}",
        f"Float tolerance: absolute {FLOAT_TOLERANCE}",
        "",
    ]

    overall_pass = True
    for name, golden_path, candidate_path in comparisons:
        passed, messages = compare_csv(golden_path, candidate_path, args.mismatch_limit)
        overall_pass = overall_pass and passed
        report_lines.extend([f"## {name}", "", f"Result: {'PASS' if passed else 'FAIL'}"])
        if messages:
            report_lines.extend(["", *messages])
        else:
            report_lines.append("")
            report_lines.append("No mismatches.")
        report_lines.append("")

    report_lines.extend(["## Final Judgment", "", "PASS" if overall_pass else "FAIL", ""])
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text("\n".join(report_lines))
    print("PASS" if overall_pass else "FAIL")
    return 0 if overall_pass else 1


if __name__ == "__main__":
    raise SystemExit(main())
