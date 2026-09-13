"""Proof prototype for an exact either-side module-subset packet index.

This file is deliberately not wired into a runner.  It tests one architectural
claim from checklist PERF-004 / CURRENT_STATE Track A:

    Battles where either side contains a target module can be generated in the
    exact order obtained by filtering the canonical full Cartesian grid, while
    workers receive only compact contiguous index ranges instead of one Python
    task object per battle.

The prototype uses no combat code and changes no simulator behavior.
"""

from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass
from itertools import combinations
import json
from math import comb
from typing import Iterable, Iterator, Sequence


@dataclass(frozen=True)
class PairPosition:
    """One filtered battle and its position in both index spaces."""

    compact_index: int
    defender_index: int
    attacker_index: int
    full_grid_index: int


class CanonicalEitherSideIndex:
    """Rank/unrank the canonical ordered grid filtered by either-side membership.

    ``special_mask[i]`` is true when team ``i`` contains at least one target
    module.  The unfiltered grid is row-major ``defender * N + attacker``.

    A special defender contributes a row of length ``N``.  A non-special
    defender contributes a row of length ``S`` containing only the canonically
    ordered special attackers.  Prefix sums over those row lengths provide a
    compact, gap-free battle index without enumerating any battles.
    """

    __slots__ = (
        "special_mask",
        "special_indices",
        "row_offsets",
        "team_count",
    )

    def __init__(self, special_mask: Sequence[bool]):
        self.special_mask = tuple(bool(value) for value in special_mask)
        self.team_count = len(self.special_mask)
        self.special_indices = tuple(
            index for index, is_special in enumerate(self.special_mask) if is_special
        )

        special_count = len(self.special_indices)
        offsets = [0]
        for is_special in self.special_mask:
            offsets.append(
                offsets[-1] + (self.team_count if is_special else special_count)
            )
        self.row_offsets = tuple(offsets)

    @property
    def special_count(self) -> int:
        return len(self.special_indices)

    @property
    def total_rows(self) -> int:
        return self.row_offsets[-1]

    @property
    def closed_form_total(self) -> int:
        n = self.team_count
        s = self.special_count
        return 2 * s * n - s * s

    def _validate_range(self, start: int, end: int) -> None:
        if start < 0 or end < start or end > self.total_rows:
            raise ValueError(
                f"invalid compact range [{start}, {end}) for {self.total_rows} rows"
            )

    def pair_at(self, compact_index: int) -> PairPosition:
        """Return one pair in O(log N), preserving full-grid filter order."""

        if compact_index < 0 or compact_index >= self.total_rows:
            raise IndexError(compact_index)

        defender = bisect_right(self.row_offsets, compact_index) - 1
        within_row = compact_index - self.row_offsets[defender]
        if self.special_mask[defender]:
            attacker = within_row
        else:
            attacker = self.special_indices[within_row]
        return PairPosition(
            compact_index=compact_index,
            defender_index=defender,
            attacker_index=attacker,
            full_grid_index=defender * self.team_count + attacker,
        )

    def iter_range(self, start: int, end: int) -> Iterator[PairPosition]:
        """Stream a compact range with one initial search and O(1) work per row."""

        self._validate_range(start, end)
        if start == end:
            return

        defender = bisect_right(self.row_offsets, start) - 1
        compact_index = start
        while compact_index < end:
            row_start = self.row_offsets[defender]
            row_end = self.row_offsets[defender + 1]
            within_row = compact_index - row_start
            take = min(end - compact_index, row_end - compact_index)

            if self.special_mask[defender]:
                attackers: Iterable[int] = range(within_row, within_row + take)
            else:
                attackers = self.special_indices[within_row : within_row + take]

            for attacker in attackers:
                yield PairPosition(
                    compact_index=compact_index,
                    defender_index=defender,
                    attacker_index=attacker,
                    full_grid_index=defender * self.team_count + attacker,
                )
                compact_index += 1
            defender += 1


def split_ranges(total_rows: int, parts: int) -> tuple[tuple[int, int], ...]:
    """Mirror the screening runner's deterministic contiguous range split."""

    if parts < 1:
        raise ValueError("parts must be >= 1")
    base, remainder = divmod(total_rows, parts)
    ranges = []
    start = 0
    for part in range(parts):
        end = start + base + (1 if part < remainder else 0)
        ranges.append((start, end))
        start = end
    return tuple(ranges)


def naive_filtered_pairs(special_mask: Sequence[bool]) -> list[tuple[int, int]]:
    """Definition oracle: materialize the full grid, then filter it."""

    team_count = len(special_mask)
    return [
        (defender, attacker)
        for defender in range(team_count)
        for attacker in range(team_count)
        if special_mask[defender] or special_mask[attacker]
    ]


def exhaustive_small_universe_proof(max_teams: int = 8) -> dict[str, int]:
    """Search every membership mask through ``max_teams`` for a counterexample."""

    cases = 0
    positions = 0
    partitions = 0
    for team_count in range(max_teams + 1):
        for bits in range(1 << team_count):
            mask = tuple(bool(bits & (1 << index)) for index in range(team_count))
            index = CanonicalEitherSideIndex(mask)
            expected_pairs = naive_filtered_pairs(mask)
            expected_positions = [
                PairPosition(position, defender, attacker, defender * team_count + attacker)
                for position, (defender, attacker) in enumerate(expected_pairs)
            ]

            assert index.total_rows == index.closed_form_total
            assert list(index.iter_range(0, index.total_rows)) == expected_positions
            assert [index.pair_at(i) for i in range(index.total_rows)] == expected_positions

            # Range boundaries are where a future multiprocessing implementation
            # is most likely to skip or duplicate rows.  Reassemble several
            # deterministic partitions and demand byte-order-equivalent positions.
            for part_count in range(1, min(team_count + 3, 7)):
                rebuilt = []
                for start, end in split_ranges(index.total_rows, part_count):
                    rebuilt.extend(index.iter_range(start, end))
                assert rebuilt == expected_positions
                partitions += 1

            full_indices = [position.full_grid_index for position in expected_positions]
            assert full_indices == sorted(full_indices)
            assert len(full_indices) == len(set(full_indices))
            cases += 1
            positions += len(expected_positions)

    return {
        "membership_masks_checked": cases,
        "pair_positions_checked": positions,
        "range_partitions_checked": partitions,
    }


def projection_25_module_proof() -> dict:
    """Construct real lexicographic team masks and verify the Part 10 counts."""

    module_count = 25
    target_modules = frozenset((0, 1))
    rows = []
    full_total = 0
    one_sided_total = 0
    either_side_total = 0

    for team_size in range(1, 6):
        teams = tuple(combinations(range(module_count), team_size))
        mask = tuple(not target_modules.isdisjoint(team) for team in teams)
        index = CanonicalEitherSideIndex(mask)

        team_count = comb(module_count, team_size)
        special_count = team_count - comb(module_count - len(target_modules), team_size)
        one_sided = special_count * team_count
        either_side = 2 * special_count * team_count - special_count * special_count

        assert len(teams) == team_count
        assert index.special_count == special_count
        assert index.total_rows == either_side
        if index.total_rows:
            assert index.pair_at(0) == next(index.iter_range(0, 1))
            assert index.pair_at(index.total_rows - 1) == next(
                index.iter_range(index.total_rows - 1, index.total_rows)
            )

        full_rows = team_count * team_count
        rows.append(
            {
                "team_size": team_size,
                "teams": team_count,
                "teams_containing_A_or_B": special_count,
                "full_rows": full_rows,
                "either_side_rows": either_side,
            }
        )
        full_total += full_rows
        one_sided_total += one_sided
        either_side_total += either_side

    assert full_total == 2_988_200_025
    assert one_sided_total == 1_084_263_130
    assert either_side_total == 1_774_332_820

    avoided = full_total - either_side_total
    five_v_five_rows = rows[-1]["either_side_rows"]
    five_v_five_teams = rows[-1]["teams"]
    five_v_five_special = rows[-1]["teams_containing_A_or_B"]
    metadata_entries = (
        five_v_five_teams  # membership mask
        + five_v_five_teams
        + 1  # row offsets
        + five_v_five_special  # canonical special-team indexes
    )

    return {
        "team_sizes": rows,
        "full_all_size_rows": full_total,
        "one_sided_all_size_rows": one_sided_total,
        "either_side_all_size_rows": either_side_total,
        "rows_avoided_vs_full": avoided,
        "percent_rows_avoided": round(100.0 * avoided / full_total, 6),
        "five_v_five_share_of_subset_percent": round(
            100.0 * five_v_five_rows / either_side_total, 6
        ),
        "five_v_five_index_metadata_entries": metadata_entries,
    }


def main() -> None:
    result = {
        "prototype_status": "PASS",
        "claim": (
            "compact ranges reproduce the naive full-grid either-side filter "
            "in exact canonical order without per-battle task materialization"
        ),
        "exhaustive_proof": exhaustive_small_universe_proof(),
        "projection_25_modules": projection_25_module_proof(),
        "complexity": {
            "index_build": "O(N) metadata",
            "random_pair_lookup": "O(log N)",
            "contiguous_worker_range": "one O(log N) seek, then O(1) per battle",
            "parent_task_objects": "O(worker ranges), not O(battles)",
        },
    }
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
