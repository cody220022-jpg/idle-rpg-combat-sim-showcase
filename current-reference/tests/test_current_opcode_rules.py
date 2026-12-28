"""Selected current rule-derived tests for this generic execution path."""
import unittest
from idle_hero_sim.config import BUFF_PCT, COOLDOWN, DOT_MULT, SKILLSETS
from idle_hero_sim.fast_opcode_core import E_BUFF,E_CC,E_DOT,E_HOT,E_TAUNT,STAT_ATK,M_COOLDOWN_FREEZES,M_DOT_DAMAGE,M_FORCED_BASICS,M_HP_DAMAGE_DEALT,M_LOST_CC,M_DAMAGE_ABSORBED_BY_SHIELD,M_SHIELD_OVERWRITTEN,OpcodeBattle,compile_team
from idle_hero_sim.packet_runner import ACTIVE_MODULES, TeamSpec, legal_teams

TOL=1e-6

def close(a: float, b: float, tol: float = TOL) -> bool:
    return abs(a - b) <= tol

def single_team(module: str):
    if module not in ACTIVE_MODULES:
        return compile_team(TeamSpec(f"direct_{module}", (module,), 1))
    return compile_team(legal_teams(1)[ACTIVE_MODULES.index(module)])

class FastOpcodeValidationTests(unittest.TestCase):
    def test_09_dmg008_different_skills_shields_coexist_same_skill_overwrites(self):
        """DMG-008 (ruled 3a/16a, 2026-07-16), hand-derived: different
        modules' ult shields coexist; same skill re-cast overwrites its own.
        Identity keys are module_id*3 + slot."""
        defender = TeamSpec("coex_d", ("HP Shield Tank", "Shield/HoT Support"), 2)
        attacker = TeamSpec("coex_a", ("Basic DPS", "Speed DPS"), 2)
        b = OpcodeBattle(compile_team(defender), compile_team(attacker))
        sid_tank = b.module_id[0] * 3 + 2
        sid_sup = b.module_id[1] * 3 + 2
        b.apply_shield(0, 1, sid_tank, 100.0, -1, 0.0, 0.0)
        b.apply_shield(1, 1, sid_sup, 50.0, -1, 0.0, 0.0)
        self.assertEqual(len([s for s in b.shields if s[2] == 1]), 2)
        self.assertEqual(sum(row[M_SHIELD_OVERWRITTEN] for row in b.metrics), 0)
        b.apply_shield(0, 1, sid_tank, 80.0, -1, 0.0, 0.0)
        shields = [s for s in b.shields if s[2] == 1]
        self.assertEqual(len(shields), 2)
        # D6: overwrite credits the overwritten shield's caster (idx 0).
        self.assertEqual(b.metrics[0][M_SHIELD_OVERWRITTEN], 100.0)
        self.assertEqual(sorted(s[3] for s in shields), [50.0, 80.0])

    def test_08_eff013_hot_recalculates_from_current_caster_atk(self):
        """EFF-013 (ruled D15, 2026-07-16), hand-derived: HoT per-tick heal
        follows the caster's CURRENT ATK - a +15% ATK buff raises the next
        tick by exactly 15%."""
        defender = TeamSpec("recalc_d", ("Basic Support", "Basic Tank"), 2)
        attacker = TeamSpec("recalc_a", ("Basic DPS", "Single-Target Burst DPS"), 2)
        b = OpcodeBattle(compile_team(defender), compile_team(attacker))
        b.hp[1] = 100.0
        b.add_effect(E_HOT, 1, 0, 1, 3, value=0.5)
        b.tick = 1
        b.global_timer_phase(0)
        atk = b.atk[0]
        h1 = atk * 0.5
        self.assertEqual(b.hp[1], 100.0 + h1)
        b.add_effect(E_BUFF, 1, 0, 0, 5, stat=STAT_ATK, pct=0.15)
        b.tick = 2
        b.global_timer_phase(0)
        h2 = (atk * (1.0 + 0.15)) * 0.5
        self.assertEqual(b.hp[1], (100.0 + h1) + h2)

    def test_07_loop011_source_effects_end_on_death(self):
        """TIME-001: source death ends periodic effects and all shield pools,
        including durationless pools on living recipients."""
        defender = TeamSpec("own_d", ("Basic Support", "Basic Tank"), 2)
        attacker = TeamSpec("own_a", ("Basic DPS", "Single-Target Burst DPS"), 2)
        b = OpcodeBattle(compile_team(defender), compile_team(attacker))
        b.hp[1] = 100.0
        b.hp[2] = 500.0
        b.add_effect(E_HOT, 1, 0, 1, 3, value=0.5)
        b.add_effect(E_DOT, 0, 0, 2, 3)
        b.shields.append([2, 0, 1, 50.0, 50.0, 0, -1, 0.2, 0.0])
        b.alive[0] = 0
        b.alive_counts[0] -= 1
        b.tick = 6
        b.global_timer_phase(0)
        self.assertEqual(b.hp[1], 100.0)
        self.assertEqual(b.hp[2], 500.0)
        self.assertFalse(b.effects)
        self.assertFalse(b.shields)

    def test_06_loop004_formation_order_breaks_same_team_full_tie(self):
        """LOOP-004 ladder final level (ruled 2026-07-16), hand-derived:
        defender team (Basic DPS, Basic Support) puts the DPS at back-top
        (rank 6, index 0) and the Support at middle-top (rank 3, index 1);
        both share Speed 25. The Support must act first."""
        defender = TeamSpec("tie_d", ("Basic DPS", "Basic Support"), 2)
        attacker = TeamSpec("tie_a", ("DEF Shield Taunt Tank", "HP Shield Tank"), 2)
        battle = OpcodeBattle(compile_team(defender), compile_team(attacker))
        self.assertEqual(battle.choose_actor(), 1)

    def test_02_formula_shield_heal_hot_dot(self):
        battle = OpcodeBattle(single_team("Basic DPS"), single_team("Basic Tank"))
        atk = battle.current_atk(0)
        defense = battle.current_def(1)
        expected_eff = max(atk - defense * 0.5, atk * 0.10)
        battle.apply_damage_mult(0, 1, 1.0)
        self.assertTrue(close(battle.metrics[0][M_HP_DAMAGE_DEALT], expected_eff))

        shield = OpcodeBattle(single_team("Basic DPS"), single_team("Basic Tank"))
        shield.apply_shield(1, 1, 1, 80, 5, 0, 0)
        shield.apply_damage_mult(0, 1, 2.0)
        self.assertTrue(close(shield.metrics[1][M_DAMAGE_ABSORBED_BY_SHIELD], 80.0))
        self.assertGreater(shield.metrics[0][M_HP_DAMAGE_DEALT], 0)

        healer = OpcodeBattle(single_team("High-ATK Healer"), single_team("Basic DPS"))
        healer.hp[0] -= 200
        amount = healer.current_atk(0) * 1.50
        healer.apply_heal(0, 0, amount, False)
        self.assertTrue(close(healer.hp[0], min(healer.max_hp[0], healer.max_hp[0] - 200 + amount)))

        dot = OpcodeBattle(single_team("DoT DPS"), single_team("Basic Tank"))
        dot.add_effect(E_DOT, 0, 0, 1, 1)
        dot.tick = 1
        before = dot.hp[1]
        dot.global_timer_phase(0)
        self.assertLess(dot.hp[1], before)
        self.assertGreater(dot.metrics[0][M_DOT_DAMAGE], 0)

    def test_03_accumulator_cooldown_taunt_cc_and_dead_taunter_checklist(self):
        battle = OpcodeBattle(single_team("Basic DPS"), single_team("Basic DPS"))
        self.assertEqual(battle.choose_actor(), 0)
        battle.actor_action(0)
        self.assertEqual(battle.skill_casts[0][0], 1)
        battle.add_effect(E_TAUNT, 0, 1, 0, 1, taunter=1)
        battle.cooldowns[0][0] = 4
        battle.actor_action(0)
        self.assertEqual(battle.cooldowns[0][0], 4)
        self.assertEqual(battle.metrics[0][M_FORCED_BASICS], 1)

        cc = OpcodeBattle(single_team("Basic DPS"), single_team("Basic DPS"))
        cc.add_effect(E_CC, 0, 1, 0, 1)
        cc.cooldowns[0][0] = 4
        cc.actor_action(0)
        self.assertEqual(cc.cooldowns[0][0], 4)
        self.assertEqual(cc.metrics[0][M_LOST_CC], 1)
        self.assertEqual(cc.metrics[0][M_COOLDOWN_FREEZES], 1)

        dead_taunter = OpcodeBattle(single_team("Basic DPS"), single_team("Basic DPS"))
        dead_taunter.alive[1] = 0
        dead_taunter.alive_counts[1] = 0
        dead_taunter.add_effect(E_TAUNT, 0, 1, 0, 1, taunter=1)
        dead_taunter.actor_action(0)
        self.assertEqual(dead_taunter.metrics[0][M_FORCED_BASICS], 0)
        self.assertEqual(dead_taunter.skill_casts[0][0], 1)
