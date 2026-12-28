"""Selected accepted neutral current rule-derived native checks."""
from __future__ import annotations
import unittest
import math
from idle_hero_sim.config import BUFF_PCT, COOLDOWN, DOT_MULT, SKILLSETS
from idle_hero_sim.fast_numba_core import combine_team_arrays,numba_battle_result,numba_battle_row,numba_team_arrays,simulate_numba_battle
from idle_hero_sim.fast_numba_runner import DEFAULT_WORKERS, PARITY_MAX_TICKS
from idle_hero_sim.fast_opcode_core import M_CC_APPLICATIONS,M_COOLDOWN_FREEZES,M_HP_DAMAGE_DEALT,M_LOST_CC,compile_team,opcode_battle_row
from idle_hero_sim.packet_runner import ACTIVE_MODULES,BATTLE_FIELDS,TeamSpec,count_rows,legal_teams
TOL=1e-6

def close(a: float, b: float, tol: float = TOL) -> bool:
    return abs(a - b) <= tol

def team(team_id: str, *modules: str) -> TeamSpec:
    return TeamSpec(team_id, tuple(modules), len(modules))

def compare_rows(expected: dict, actual: dict, ignored: set[str] | None = None) -> list[tuple[str, object, object]]:
    ignored = ignored or {"config_hash"}
    mismatches = []
    for field in BATTLE_FIELDS:
        if field in ignored:
            continue
        left = expected[field]
        right = actual[field]
        try:
            ok = math.isclose(float(left), float(right), rel_tol=0.0, abs_tol=TOL)
        except (TypeError, ValueError):
            ok = left == right
        if not ok:
            mismatches.append((field, left, right))
    return mismatches

def direct_numba_row(defender: TeamSpec, attacker: TeamSpec, max_ticks: int = PARITY_MAX_TICKS) -> dict:
    return numba_battle_row("direct", 1, defender, attacker, "hash", max_ticks)

def opcode_reference_row(defender: TeamSpec, attacker: TeamSpec, max_ticks: int = PARITY_MAX_TICKS) -> dict:
    return opcode_battle_row("direct", 1, compile_team(defender), compile_team(attacker), "hash", max_ticks)

class FastNumbaValidationTests(unittest.TestCase):
    def test_12_dmg008_numba_matches_opcode_on_shield_pair_matchups(self):
        """DMG-008 conformance transfer (ruled 3a/16a): the opcode engine is
        hand-anchored by fast_opcode_validation test_09; numba must match it
        exactly on 2v2 matchups where two shield modules coexist on one team
        (the pre-fix behavior overwrote cross-module)."""
        scenarios = [
            (team("coex_d1", "HP Shield Tank", "Shield/HoT Support"), team("coex_a1", "Basic DPS", "Speed DPS")),
            (team("coex_d2", "DEF Shield Taunt Tank", "HP Shield Tank"), team("coex_a2", "Basic DPS", "Single-Target Burst DPS")),
            (team("coex_d3", "Basic DPS", "Speed DPS"), team("coex_a3", "HP Shield Tank", "Shield/HoT Support")),
        ]
        for defender, attacker in scenarios:
            with self.subTest(d=defender.team_id, a=attacker.team_id):
                expected = opcode_reference_row(defender, attacker)
                actual = direct_numba_row(defender, attacker)
                self.assertEqual(compare_rows(expected, actual), [])

    def test_11_loop011_numba_matches_opcode_on_support_death_matchups(self):
        """TIME-001 / LOOP-011 conformance transfer: the opcode
        engine is hand-anchored by fast_opcode_validation test_07; numba must
        match it exactly on 2v2 matchups engineered so the Shield/HoT Support
        source dies: owned HoTs and all source shield pools end immediately."""
        scenarios = [
            (team("own_d1", "Shield/HoT Support", "Basic Tank"), team("own_a1", "Single-Target Burst DPS", "Basic DPS")),
            (team("own_d2", "Shield/HoT Support", "HP Shield Tank"), team("own_a2", "Basic DPS", "Speed DPS")),
            (team("own_d3", "Basic DPS", "Single-Target Burst DPS"), team("own_a3", "Shield/HoT Support", "Basic Support")),
        ]
        for defender, attacker in scenarios:
            with self.subTest(d=defender.team_id, a=attacker.team_id):
                expected = opcode_reference_row(defender, attacker)
                actual = direct_numba_row(defender, attacker)
                self.assertEqual(compare_rows(expected, actual), [])

    def test_10_loop004_formation_order_breaks_same_team_full_tie(self):
        """LOOP-004 ladder final level (ruled 2026-07-16), hand-derived:
        defender (Basic DPS back-top rank 6 idx 0, Basic Support middle-top
        rank 3 idx 1, both Speed 25) - the Support must take tick 1's action
        (s1 cast), not the list-order DPS."""
        arrays = combine_team_arrays(
            numba_team_arrays(team("tie_d", "Basic DPS", "Basic Support")),
            numba_team_arrays(team("tie_a", "DEF Shield Taunt Tank", "HP Shield Tank")),
        )
        result = simulate_numba_battle(*arrays[:2], 1, *arrays[3:])
        skill_casts = result[5]
        self.assertEqual(int(skill_casts[1][0]), 1)
        self.assertEqual(int(skill_casts[0][0]), 0)

    def test_01_static_registry_defaults_packet_counts_and_schema(self):
        self.assertEqual(ACTIVE_MODULES, [
            "Basic Tank",
            "DEF Shield Taunt Tank",
            "HP Shield Tank",
            "Basic DPS",
            "Single-Target Burst DPS",
            "Speed DPS",
            "Basic Support",
            "High-ATK Healer",
            "Shield/HoT Support",
            "Fast Taunt Tank",
            "DoT DPS",
        ])
        self.assertIn("Fast Taunt Tank", SKILLSETS)
        self.assertIn("DoT DPS", SKILLSETS)
        self.assertEqual(DEFAULT_WORKERS, 1)
        self.assertEqual(COOLDOWN, 5)
        self.assertTrue(close(BUFF_PCT, 0.15))
        self.assertTrue(close(DOT_MULT, 0.20))
        rows = {row["packet_name"]: row for row in count_rows()}
        self.assertEqual(rows["1v1_all_vs_all"]["expected_rows"], 121)
        self.assertEqual(rows["2v2_all_vs_all"]["expected_rows"], 3025)
        self.assertEqual(rows["3v3_all_vs_all"]["expected_rows"], 27225)
        self.assertEqual(rows["4v4_all_vs_all"]["expected_rows"], 108900)
        self.assertEqual(rows["5v5_all_vs_all"]["expected_rows"], 213444)
        self.assertEqual(rows["pure_duplicate_control_vs_legal_field"]["expected_rows"], 924)
        row = direct_numba_row(team("d", "Basic DPS"), team("a", "Basic Tank"), max_ticks=1)
        self.assertEqual(list(row.keys()), BATTLE_FIELDS)

    def test_02_effective_atk_and_direct_damage_exact_first_action(self):
        defender = team("d", "Basic DPS")
        attacker = team("a", "Basic Tank")
        result = numba_battle_result(defender, attacker, 1)
        metrics = result[4]
        atk = 67.7711925
        target_def = 13.991471999999998
        expected_eff = max(atk - target_def * 0.5, atk * 0.10)
        self.assertTrue(close(metrics[0, M_HP_DAMAGE_DEALT], expected_eff * 1.7))

    def test_03_direct_numba_matches_opcode_for_core_mechanic_scenarios(self):
        scenarios = [
            ("damage", team("d", "Basic DPS"), team("a", "Basic Tank")),
            ("raw_shield_overflow", team("d", "HP Shield Tank"), team("a", "Basic DPS")),
            ("def_shield_taunt", team("d", "DEF Shield Taunt Tank"), team("a", "Basic DPS")),
            ("healing_overheal", team("d", "High-ATK Healer"), team("a", "Basic DPS")),
            ("hot_and_linked_shield", team("d", "Shield/HoT Support"), team("a", "Basic DPS")),
            ("buff_debuff_expiration", team("d", "Basic Support"), team("a", "Basic Tank")),
            ("speed_accumulator", team("d", "Speed DPS"), team("a", "Basic DPS")),
            ("dot_active_direct", team("d", "DoT DPS"), team("a", "Basic Tank")),
            ("fast_taunt_active_direct", team("d", "Fast Taunt Tank"), team("a", "Basic DPS")),
            ("aoe_multi_target", team("d", "Basic DPS", "Speed DPS"), team("a", "Basic Tank", "Basic Support")),
            ("lowest_hp_and_high_atk", team("d", "Single-Target Burst DPS", "Basic DPS"), team("a", "Basic Tank", "High-ATK Healer")),
        ]
        for name, defender, attacker in scenarios:
            with self.subTest(name=name):
                expected = opcode_reference_row(defender, attacker)
                actual = direct_numba_row(defender, attacker)
                self.assertEqual(compare_rows(expected, actual), [])

    def test_04_no_immediate_dot_tick_and_later_dot_ticks(self):
        defender = team("d", "DoT DPS")
        attacker = team("a", "Basic Tank")
        first_tick = direct_numba_row(defender, attacker, max_ticks=1)
        self.assertEqual(first_tick["team_a_dot_applications"], 1.0)
        self.assertEqual(first_tick["team_a_dot_ticks"], 0.0)
        self.assertEqual(first_tick["team_a_dot_damage"], 0.0)
        later = direct_numba_row(defender, attacker, max_ticks=10)
        self.assertGreater(later["team_a_dot_ticks"], 0.0)
        self.assertGreater(later["team_a_dot_damage"], 0.0)

    def test_05_taunt_cc_cooldown_freeze_and_basic_fallback_metrics(self):
        taunt = direct_numba_row(team("d", "DEF Shield Taunt Tank"), team("a", "Basic DPS"), max_ticks=20)
        self.assertGreater(taunt["team_a_taunt_applications"], 0.0)
        self.assertGreater(taunt["team_b_forced_basics"], 0.0)
        self.assertGreater(taunt["team_b_cooldown_freezes"], 0.0)
        arrays = combine_team_arrays(numba_team_arrays(team("d", "Basic DPS")), numba_team_arrays(team("a", "Basic DPS")))
        skills = arrays[-1].copy()
        skills[0, 0, 2] = 0.0
        skills[0, 0, 13] = 1.0
        skills[0, 0, 14] = 1.0
        skills[0, 0, 23] = 0.0
        cc_result = simulate_numba_battle(*arrays[:2], 3, *arrays[3:-1], skills)
        metrics = cc_result[4]
        self.assertGreater(metrics[0, M_CC_APPLICATIONS], 0.0)
        self.assertGreater(metrics[1, M_LOST_CC], 0.0)
        self.assertGreater(metrics[1, M_COOLDOWN_FREEZES], 0.0)
        fallback = direct_numba_row(team("d", "Basic DPS"), team("a", "Basic Tank"), max_ticks=12)
        self.assertGreater(fallback["team_a_basics"], 0.0)
