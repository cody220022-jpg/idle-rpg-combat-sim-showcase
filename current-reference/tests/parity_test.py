"""Parity test: simulate_numba_battle vs simulate_numba_screening_summary.

Runs battles through both Numba combat loops and asserts that the observable
battle outcomes are identical for every battle:

  - team_a_wins / team_b_wins      (derived from per-side alive counts)
  - tick_cap_reached               (both sides alive at end of loop)
  - ticks_elapsed                  (final tick value)
  - final HP                       (compared as per-side HP sums; see note)

Modes:
  --mode legal-5v5  (default) Full PKT-003/PKT-004 compliant 5v5 broad packet:
                    all C(11,5)=462 legal teams vs all 462, ordered with mirrors
                    = 462 x 462 = 213,444 pairings. This is the production
                    scenario; it must pass before any loop refactor.
  --mode random     Fuzz coverage. Random PKT-003-legal teams (no duplicate
                    modules, fixed size per battle) drawn via legal_teams().

NOTE ON "final HP per unit":
simulate_numba_screening_summary returns only per-SIDE HP sums (team_a_hp,
team_b_hp), not per-unit HP. simulate_numba_battle returns the full per-unit
hp[] array. The strongest HP comparison observable against the *current*
screening signature is therefore the per-side sum, compared with exact float
equality. True per-unit parity cannot be asserted without changing the
screening function's return signature.

SCOPE: this test only proves the two loops agree WITH EACH OTHER. It does NOT
validate either loop against the checklist combat formulas. The VAL-005..VAL-009
formula-correctness suites are separate and are not built here.

Run:
    python -m tests.parity_test --mode legal-5v5
    python -m tests.parity_test --mode random --battles 1000
"""

from __future__ import annotations

import argparse
import random
import sys
from itertools import product
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from codebase.idle_hero_sim.fast_numba_core import (  # noqa: E402
    combine_team_arrays,
    numba_team_arrays,
    simulate_numba_battle,
    simulate_numba_screening_summary,
)
from codebase.idle_hero_sim.fast_packet_runner import DEFAULT_MAX_TICKS  # noqa: E402
from codebase.idle_hero_sim.packet_runner import TeamSpec, legal_teams  # noqa: E402


def side_hp_sums(n: int, hp, alive, team) -> tuple[float, float]:
    a_hp = 0.0
    b_hp = 0.0
    for idx in range(n):
        if alive[idx] == 0:
            continue
        if team[idx] == 0:
            a_hp += hp[idx]
        else:
            b_hp += hp[idx]
    return a_hp, b_hp


def outcome_fields(a_alive: int, b_alive: int) -> dict:
    return {
        "team_a_wins": a_alive > 0 and b_alive == 0,
        "team_b_wins": b_alive > 0 and a_alive == 0,
        "tick_cap_reached": a_alive > 0 and b_alive > 0,
    }


def run_one(combined, max_ticks: int) -> tuple[dict, dict]:
    n, d_n, _a_n, max_hp, atk, defense, speed, row, lane, team, module_id, skills = combined

    (
        b_tick,
        b_alive_counts,
        b_hp,
        b_alive,
        _metrics,
        _skill_casts,
        _target_counts,
        _deaths,
        _death_count,
        _dead_taunter_events,
    ) = simulate_numba_battle(n, d_n, max_ticks, max_hp, atk, defense, speed, row, lane, team, module_id, skills)

    s_tick, s_a_alive, s_b_alive, s_a_hp, s_b_hp = simulate_numba_screening_summary(
        n, d_n, max_ticks, max_hp, atk, defense, speed, row, lane, team, module_id, skills
    )

    b_a_alive = int(b_alive_counts[0])
    b_b_alive = int(b_alive_counts[1])
    b_a_hp, b_b_hp = side_hp_sums(n, b_hp, b_alive, team)

    battle = {
        "ticks_elapsed": int(b_tick),
        "team_a_hp": b_a_hp,
        "team_b_hp": b_b_hp,
        "team_a_alive": b_a_alive,
        "team_b_alive": b_b_alive,
        **outcome_fields(b_a_alive, b_b_alive),
    }
    screening = {
        "ticks_elapsed": int(s_tick),
        "team_a_hp": s_a_hp,
        "team_b_hp": s_b_hp,
        "team_a_alive": int(s_a_alive),
        "team_b_alive": int(s_b_alive),
        **outcome_fields(int(s_a_alive), int(s_b_alive)),
    }
    return battle, screening


def check_pairings(pairings, arrays_by_id: dict, max_ticks: int, total: int, progress_every: int) -> list[dict]:
    """pairings: iterable of (defender TeamSpec, attacker TeamSpec)."""
    mismatches: list[dict] = []
    for i, (defender, attacker) in enumerate(pairings):
        combined = combine_team_arrays(arrays_by_id[defender.team_id], arrays_by_id[attacker.team_id])
        battle, screening = run_one(combined, max_ticks)
        diff = {k: (battle[k], screening[k]) for k in battle if battle[k] != screening[k]}
        if diff:
            mismatches.append(
                {
                    "battle_index": i,
                    "defender_modules": defender.modules,
                    "attacker_modules": attacker.modules,
                    "diff": diff,
                }
            )
        if progress_every and (i + 1) % progress_every == 0:
            print(f"  ... {i + 1}/{total} battles run, {len(mismatches)} mismatches so far")
    return mismatches


def build_legal_5v5():
    teams = legal_teams(5)
    arrays_by_id = {t.team_id: numba_team_arrays(t) for t in teams}
    pairings = product(teams, teams)
    total = len(teams) * len(teams)
    return pairings, arrays_by_id, total


def build_random(rng: random.Random, battles: int):
    # Cache compiled arrays per legal team, per size, on demand.
    legal_by_size: dict[int, list[TeamSpec]] = {}
    arrays_by_id: dict = {}

    def get_legal(size: int) -> list[TeamSpec]:
        if size not in legal_by_size:
            teams = legal_teams(size)
            legal_by_size[size] = teams
            for t in teams:
                arrays_by_id[t.team_id] = numba_team_arrays(t)
        return legal_by_size[size]

    pairings = []
    for _ in range(battles):
        size = rng.randint(1, 5)  # fixed team size per battle (PKT-003)
        teams = get_legal(size)
        defender = rng.choice(teams)
        attacker = rng.choice(teams)
        pairings.append((defender, attacker))
    return pairings, arrays_by_id, battles


def main() -> int:
    parser = argparse.ArgumentParser(description="Parity test for the two Numba combat loops.")
    parser.add_argument("--mode", choices=["legal-5v5", "random"], default="legal-5v5", help="Test scenario.")
    parser.add_argument("--battles", type=int, default=1000, help="Random-mode battle count (ignored in legal-5v5).")
    parser.add_argument("--seed", type=int, default=12345, help="RNG seed for random mode.")
    parser.add_argument("--max-ticks", type=int, default=DEFAULT_MAX_TICKS, help="Per-battle tick cap.")
    parser.add_argument("--max-report", type=int, default=10, help="Max mismatching battles to print in detail.")
    args = parser.parse_args()

    if args.mode == "legal-5v5":
        pairings, arrays_by_id, total = build_legal_5v5()
        scenario = "legal-5v5 (PKT-003/PKT-004 broad packet: 462 x 462 ordered, mirrors included)"
    else:
        rng = random.Random(args.seed)
        pairings, arrays_by_id, total = build_random(rng, args.battles)
        scenario = f"random fuzz (PKT-003-legal teams, seed {args.seed})"

    progress_every = 1000
    mismatches = check_pairings(pairings, arrays_by_id, args.max_ticks, total, progress_every)

    print()
    print(f"Mode:                {args.mode}")
    print(f"Scenario:            {scenario}")
    print(f"Battles run:         {total}")
    print(f"Max ticks:           {args.max_ticks}")
    print(f"Mismatching battles: {len(mismatches)}")
    print(
        "HP comparison:       per-SIDE HP sums, exact float equality "
        "(screening returns sums only; per-unit not observable)"
    )

    if mismatches:
        print("\nFAIL")
        for m in mismatches[: args.max_report]:
            print(f"\n  battle #{m['battle_index']}")
            print(f"    defender: {m['defender_modules']}")
            print(f"    attacker: {m['attacker_modules']}")
            for field, (b_val, s_val) in m["diff"].items():
                print(f"    {field}: battle={b_val!r}  screening={s_val!r}")
        if len(mismatches) > args.max_report:
            print(f"\n  ... and {len(mismatches) - args.max_report} more")
        return 1

    print("\nPASS - all battles produced identical outcomes across both loops.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
