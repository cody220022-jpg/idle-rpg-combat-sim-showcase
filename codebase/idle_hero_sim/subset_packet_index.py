"""Exact either-side subset packet index (PERF-004 capability-gap closer).

Production promotion of ``subset_packet_index_prototype.py`` (Sol/codex p25i,
committed 89eea9e; CC-verified PASS 2026-07-12). The prototype stays in the
repo untouched as an independent second transcription of the same math, and
fast_numba_validation asserts this module agrees with it over the prototype's
own exhaustive small-universe sweep (every membership mask through 8 teams).

Cody rulings 2026-08-03 (chat, "both / either side / b / go"):
  * Subset targets may be named BY MODULE and/or BY TEAM ID (both forms ship;
    a team is targeted when it contains any named module OR its team_id is
    named).
  * Scope is EITHER-SIDE only (every battle where either side is targeted) -
    the PERF-004 RECOMMENDED max scope. One-sided is deliberately not built.
  * Flag emission on targeted runs is restricted to the targeted teams
    (option b) - implemented in the runner, not here.

The index answers one question without enumerating battles: given the
canonical ordered full grid (row-major ``defender * N + attacker``, the locked
PKT enumeration order) filtered to battles where either side is targeted, what
pair sits at compact position ``k``?  A targeted defender contributes a row of
length ``N``; a non-targeted defender contributes a row containing only the
canonically ordered targeted attackers.  Prefix sums over those row lengths
give a gap-free compact index space of exactly ``2*s*N - s*s`` rows
(``s`` = targeted team count), preserving full-grid filter order - so a
targeted team's aggregate folds exactly the battles the full grid would have
folded for it.

Workers receive compact ``[start, end)`` ranges: one ``searchsorted`` seek at
the range start, then O(1) per battle (mirrors the prototype's ``iter_range``
and the screening runner's contiguous-range split).
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class SubsetSpec:
    """Normalized, order-independent subset request (hash/cache/pickle safe).

    ``modules`` and ``team_ids`` are sorted, de-duplicated tuples so the same
    request always produces the same spec (deterministic worker cache keys and
    reproducible snapshot recording). An empty spec means "no subset" and must
    never reach the index builder.
    """

    modules: tuple[str, ...] = ()
    team_ids: tuple[str, ...] = ()

    @staticmethod
    def build(modules=(), team_ids=()) -> "SubsetSpec":
        return SubsetSpec(
            tuple(sorted(set(modules))),
            tuple(sorted(set(team_ids))),
        )

    @property
    def active(self) -> bool:
        return bool(self.modules or self.team_ids)


def team_module_names(team) -> tuple[str, ...]:
    """The user-facing module names for membership tests.

    Real packets: ``TeamSpec.modules`` (ACTIVE_MODULES names). Pseudo packets:
    ``PseudoBenchmarkTeam.pseudo_modules`` (the labels shown in every pseudo
    catalog/output), falling back to ``modules`` - matching what the team's
    own ``modules_label`` renders, so what the user sees is what matches.
    """
    return tuple(getattr(team, "pseudo_modules", None) or team.modules)


def resolve_subset_mask(teams, spec: SubsetSpec):
    """Resolve ``spec`` against one packet's canonical team list.

    Returns ``(mask, matched_modules, matched_team_ids)`` where ``mask`` is a
    numpy bool array over ``teams`` (True = targeted) and the matched sets say
    which requested names found at least one team IN THIS PACKET. Per-packet
    zero matches are legal (a 5v5 team id matches nothing in the 2v2 packet);
    the DRIVER validates request coverage across the sizes it runs.
    """
    if not spec.active:
        raise ValueError("resolve_subset_mask called with an inactive SubsetSpec")
    module_targets = set(spec.modules)
    id_targets = set(spec.team_ids)
    mask = np.zeros(len(teams), dtype=np.bool_)
    matched_modules: set[str] = set()
    matched_team_ids: set[str] = set()
    for index, team in enumerate(teams):
        hit = False
        if id_targets and team.team_id in id_targets:
            matched_team_ids.add(team.team_id)
            hit = True
        if module_targets:
            overlap = module_targets.intersection(team_module_names(team))
            if overlap:
                matched_modules.update(overlap)
                hit = True
        if hit:
            mask[index] = True
    return mask, matched_modules, matched_team_ids


class EitherSideIndex:
    """Rank/unrank the canonical grid filtered by either-side membership."""

    __slots__ = (
        "team_count",
        "special_mask",
        "special_indices",
        "row_offsets",
        "total_rows",
    )

    def __init__(self, special_mask: np.ndarray):
        mask = np.asarray(special_mask, dtype=np.bool_)
        self.team_count = int(mask.shape[0])
        self.special_mask = mask
        self.special_indices = np.flatnonzero(mask).astype(np.int64)
        special_count = int(self.special_indices.shape[0])
        # Row lengths: N for a targeted defender, s otherwise; prefix sums give
        # the compact offset of each defender's row without enumerating battles.
        row_lengths = np.where(mask, np.int64(self.team_count), np.int64(special_count))
        self.row_offsets = np.zeros(self.team_count + 1, dtype=np.int64)
        np.cumsum(row_lengths, out=self.row_offsets[1:])
        self.total_rows = int(self.row_offsets[-1])
        if self.total_rows != self.closed_form_total:
            raise AssertionError(
                f"either-side row count {self.total_rows} != closed form "
                f"{self.closed_form_total} (s={special_count}, N={self.team_count})"
            )

    @property
    def special_count(self) -> int:
        return int(self.special_indices.shape[0])

    @property
    def closed_form_total(self) -> int:
        n = self.team_count
        s = self.special_count
        return 2 * s * n - s * s

    def pair_at(self, compact_index: int) -> tuple[int, int, int]:
        """Return ``(defender, attacker, full_grid_index)`` for one position."""
        if compact_index < 0 or compact_index >= self.total_rows:
            raise IndexError(compact_index)
        defender = int(np.searchsorted(self.row_offsets, compact_index, side="right")) - 1
        within_row = compact_index - int(self.row_offsets[defender])
        if self.special_mask[defender]:
            attacker = within_row
        else:
            attacker = int(self.special_indices[within_row])
        return defender, attacker, defender * self.team_count + attacker

    def iter_pairs(self, start: int, end: int):
        """Yield ``(defender, attacker, full_grid_index)`` over ``[start, end)``.

        One seek at ``start``, then O(1) per battle - the prototype's
        ``iter_range`` walk, preserving exact full-grid filter order.
        """
        if start < 0 or end < start or end > self.total_rows:
            raise ValueError(
                f"invalid compact range [{start}, {end}) for {self.total_rows} rows"
            )
        if start == end:
            return
        team_count = self.team_count
        offsets = self.row_offsets
        specials = self.special_indices
        defender = int(np.searchsorted(offsets, start, side="right")) - 1
        compact = start
        while compact < end:
            row_start = int(offsets[defender])
            row_end = int(offsets[defender + 1])
            within = compact - row_start
            take = min(end - compact, row_end - compact)
            if self.special_mask[defender]:
                for attacker in range(within, within + take):
                    yield defender, attacker, defender * team_count + attacker
                    compact += 1
            else:
                for attacker in specials[within : within + take]:
                    attacker = int(attacker)
                    yield defender, attacker, defender * team_count + attacker
                    compact += 1
            defender += 1

    def fill_pairs(self, start: int, count: int, buf_def, buf_at) -> None:
        """Fill ``count`` (defender, attacker) pairs from compact ``start``.

        Buffer-filling twin of :meth:`iter_pairs` for the batched kernel
        worker; identical walk, identical order.
        """
        filled = 0
        for defender, attacker, _full in self.iter_pairs(start, start + count):
            buf_def[filled] = defender
            buf_at[filled] = attacker
            filled += 1
        if filled != count:
            raise AssertionError(f"fill_pairs filled {filled} of {count}")


def naive_filtered_pairs(mask) -> list[tuple[int, int]]:
    """Definition oracle: walk the full grid, keep either-side battles.

    Kept deliberately dumb (the prototype's oracle shape) - conformance tests
    compare the index against THIS, never against itself.
    """
    mask = np.asarray(mask, dtype=np.bool_)
    team_count = int(mask.shape[0])
    return [
        (defender, attacker)
        for defender in range(team_count)
        for attacker in range(team_count)
        if mask[defender] or mask[attacker]
    ]
