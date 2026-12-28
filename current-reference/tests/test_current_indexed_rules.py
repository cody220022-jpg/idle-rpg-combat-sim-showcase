"""Selected current rule-derived tests for this generic execution path."""
import unittest
from idle_hero_sim.config import BUFF_PCT, COOLDOWN, DOT_MULT, SKILLSETS, make_template
from idle_hero_sim.fast_engine import FastBattleEngine, FastEffect, fast_unit_spec
from idle_hero_sim.models import Position, Skill, UnitTemplate

TOL=1e-6

def close(a: float, b: float, tol: float = TOL) -> bool:
    return abs(a - b) <= tol

def custom_template(module="Test", role="DPS", hp=1000, atk=100, defense=20, speed=50, skills=None):
    if skills is None:
        skills = [Skill("s1", "s1", damage_mult=1.0, damage_type="single")]
    return UnitTemplate(module, role, hp, atk, defense, speed, skills)

def fast_engine_pair(src_template=None, tgt_template=None):
    src_template = src_template or custom_template(module="Src")
    tgt_template = tgt_template or custom_template(module="Tgt", defense=20)
    return FastBattleEngine(
        [
            fast_unit_spec("Src", src_template, "A"),
            fast_unit_spec("Tgt", tgt_template, "B"),
        ]
    )

class FastValidationTests(unittest.TestCase):
    def test_19_loop003_current_speed_layer_returns_base_until_speed_buffs(self):
        """LOOP-003 read layer (ruled L1): single Speed read point; returns
        base Speed exactly while no Speed buffs exist."""
        e = FastBattleEngine([
            fast_unit_spec(f"U{i}", make_template(m), "A")
            for i, m in enumerate(list(SKILLSETS.keys())[:5])
        ])
        for idx in range(5):
            self.assertEqual(e.current_speed_idx(idx), e.base_speed[idx])

    def test_18_dmg008_different_skills_shields_coexist_same_skill_overwrites(self):
        """DMG-008 (ruled 3a/16a, 2026-07-16), hand-derived: different
        modules' ult shields coexist; same skill re-cast overwrites its own."""
        e = FastBattleEngine([
            fast_unit_spec("TANK", make_template("HP Shield Tank"), "A"),
            fast_unit_spec("SUP", make_template("Shield/HoT Support"), "A", row="middle", lane="top"),
            fast_unit_spec("ALLY", make_template("Basic Tank"), "A", row="middle", lane="bottom"),
        ])
        e.apply_shield(0, 2, "ult", 100.0, None)
        e.apply_shield(1, 2, "ult", 50.0, None)
        self.assertEqual(len([s for s in e.shields if s.target == 2]), 2)
        self.assertEqual(sum(e.metrics.shield_overwritten.values()), 0)
        e.apply_shield(0, 2, "ult", 80.0, None)
        shields = [s for s in e.shields if s.target == 2]
        self.assertEqual(len(shields), 2)
        # D6: overwrite credits the overwritten shield's caster (the tank).
        self.assertEqual(e.metrics.shield_overwritten["TANK"], 100.0)
        self.assertEqual(sorted(s.remaining for s in shields), [50.0, 80.0])

    def test_17_eff013_hot_recalculates_from_current_caster_atk(self):
        """EFF-013 (ruled D15, 2026-07-16), hand-derived: caster ATK 100,
        mult 0.5 -> tick 1 heals 50; after +15% ATK buff -> tick 2 heals
        57.5 exactly."""
        e = FastBattleEngine([
            fast_unit_spec("CASTER", custom_template(atk=100), "A"),
            fast_unit_spec("ALLY", custom_template(hp=1000), "A", row="middle", lane="top"),
        ])
        e.hp[1] = 500.0
        e.add_effect(FastEffect("hot", "s2", 0, 1, 3, 0, value_per_tick=0.5))
        e.tick = 1
        e.global_timer_phase(0)
        self.assertEqual(e.hp[1], 550.0)
        e.add_effect(FastEffect("buff", "bs", 0, 0, 5, 1, stat="ATK", pct=0.15))
        e.tick = 2
        e.global_timer_phase(0)
        self.assertEqual(e.hp[1], 550.0 + 57.5)

    def test_16_loop011_source_effects_end_on_death(self):
        """TIME-001: source death ends periodic effects and all shield pools,
        including durationless pools on living recipients."""
        e = FastBattleEngine([
            fast_unit_spec("CASTER", make_template("Basic Support"), "A", row="middle", lane="top"),
            fast_unit_spec("ALLY", make_template("Basic Tank"), "A"),
            fast_unit_spec("ENEMY", make_template("Basic DPS"), "B"),
        ])
        e.hp[1] = 100.0
        e.hp[2] = 500.0
        e.add_effect(FastEffect("hot", "s2", 0, 1, 3, 0, value_per_tick=0.5))
        e.add_effect(FastEffect("dot", "s1", 0, 2, 3, 0))
        e.tick = 5
        e.apply_shield(0, 1, "ult", 50.0, None, linked_hot=0.2)
        e.alive[0] = False
        e.alive_team_counts["A"] -= 1
        e.tick = 6
        e.global_timer_phase(0)
        self.assertEqual(e.hp[1], 100.0)
        self.assertEqual(e.hp[2], 500.0)
        self.assertFalse(e.effects)
        self.assertFalse(e.shields)

    def test_15_loop008_dead_taunter_taunt_removed_actor_acts_normally(self):
        """LOOP-008 dead-taunter rule (ported per ruling 14a, 2026-07-16),
        hand-derived: dead taunter at action time -> taunt removed, cooldowns
        tick, next available skill casts, no freeze, no wasted action."""
        e = FastBattleEngine([
            fast_unit_spec("DEAD_TAUNTER", make_template("DEF Shield Taunt Tank"), "B", row="back", lane="top"),
            fast_unit_spec("ACTOR", make_template("Basic DPS"), "A"),
            fast_unit_spec("BYSTANDER", make_template("Basic Tank"), "B", row="middle", lane="top"),
        ])
        e.alive[0] = False
        e.alive_team_counts["B"] -= 1
        e.add_effect(FastEffect("taunt", "s1", 0, 1, 2, e.tick, taunter=0))
        e.cooldowns[1]["s1"] = 2
        e.actor_action_phase(1)
        self.assertFalse([x for x in e.effects if x.kind == "taunt"])
        self.assertEqual(e.cooldowns[1]["s1"], 1)
        self.assertEqual(e.metrics.cooldown_freezes.get("ACTOR", 0), 0)
        self.assertEqual(e.metrics.skill_casts["ACTOR"]["s2"], 1)

    def test_14_loop004_formation_order_breaks_same_team_full_tie(self):
        """LOOP-004 ladder final level (ruled 2026-07-16), hand-derived:
        same-team full tie resolves by formation order, not list order."""
        fast = FastBattleEngine([
            fast_unit_spec("A1_DPS", make_template("Basic DPS"), "A", row="back", lane="top"),
            fast_unit_spec("A2_SUP", make_template("Basic Support"), "A", row="middle", lane="top"),
            fast_unit_spec("B1_TANK", make_template("DEF Shield Taunt Tank"), "B"),
        ])
        self.assertEqual(fast.choose_actor(), 1)

    def test_02_formula_damage_shield_heal_dot_hot(self):
        e = fast_engine_pair(custom_template(atk=100, defense=5), custom_template(defense=40))
        self.assertTrue(close(e.effective_atk_idx(0, 1), 80.0))
        e_floor = fast_engine_pair(custom_template(atk=100), custom_template(defense=1000))
        self.assertTrue(close(e_floor.effective_atk_idx(0, 1), 10.0))

        e.apply_shield(1, 1, "shield", 80, 5)
        e.apply_damage_multiplier(0, 1, 2.0, "test")
        # D6: caster-credited absorption (self-shield -> Tgt cast it).
        self.assertTrue(close(e.metrics.damage_absorbed_by_shield["Tgt"], 80.0))
        self.assertTrue(close(e.metrics.hp_damage_dealt["Src"], 96.0))

        healer_template = custom_template(module="Heal", atk=50)
        ally_template = custom_template(module="Ally", hp=1000)
        heal_engine = FastBattleEngine([
            fast_unit_spec("Heal", healer_template, "A"),
            fast_unit_spec("Ally", ally_template, "A"),
        ])
        heal_engine.hp[1] = 800
        heal_engine.apply_heal(0, 1, heal_engine.current_atk_idx(0) * 1.8)
        self.assertTrue(close(heal_engine.hp[1], 890.0))

        dot_engine = fast_engine_pair(custom_template(atk=100), custom_template(hp=1000, defense=20))
        dot_engine.add_effect(FastEffect("dot", "dot", 0, 1, 3, 0))
        damages = []
        for tick in (1, 2, 3):
            before = dot_engine.hp[1]
            dot_engine.tick = tick
            dot_engine.global_timer_phase(0)
            damages.append(before - dot_engine.hp[1])
        self.assertEqual(damages, [18.0, 18.0, 18.0])

    def test_03_dedicated_dot_vs_shield_raw_overflow(self):
        e = fast_engine_pair(custom_template(atk=100), custom_template(hp=1000, defense=60))
        e.apply_shield(1, 1, "shield", 10, 5)
        e.add_effect(FastEffect("dot", "dot", 0, 1, 1, 0))
        e.tick = 1
        e.global_timer_phase(0)
        self.assertTrue(close(e.metrics.damage_absorbed_by_shield["Tgt"], 10.0))
        self.assertTrue(close(e.metrics.hp_damage_dealt["Src"], 7.0))
        self.assertTrue(close(e.hp[1], 993.0))

    def test_04_turn_order_tie_and_tick_cap(self):
        fast = FastBattleEngine([
            fast_unit_spec("A1", custom_template(speed=50), "A"),
            fast_unit_spec("B1", custom_template(speed=50), "B"),
        ])
        self.assertEqual(fast.choose_actor(), 0)
        fast_cap = fast_engine_pair(custom_template(atk=0), custom_template(atk=0))
        fast_cap.run(max_ticks=3)
        self.assertEqual(fast_cap.tick, 3)
        self.assertTrue(fast_cap.alive[0] and fast_cap.alive[1])

    def test_05_new_effects_do_not_tick_immediately_and_actor_dot_death_loses_action(self):
        e = fast_engine_pair(custom_template(atk=500), custom_template(hp=50, defense=0, speed=100))
        e.tick = 1
        e.add_effect(FastEffect("dot", "dot", 0, 1, 1, 1))
        e.global_timer_phase(0)
        self.assertTrue(e.alive[1])
        e.tick = 2
        e.global_timer_phase(0)
        self.assertFalse(e.alive[1])

    def test_06_cooldown_rotation_taunt_cc(self):
        taunter = make_template("DEF Shield Taunt Tank")
        dps = make_template("Basic DPS")
        e = FastBattleEngine([
            fast_unit_spec("Taunter", taunter, "A"),
            fast_unit_spec("DPS", dps, "B"),
        ])
        e.actor_action_phase(1)
        self.assertEqual(e.metrics.skill_casts["DPS"]["s1"], 1)
        e.add_effect(FastEffect("taunt", "taunt", 0, 1, 1, e.tick, taunter=0))
        e.cooldowns[1]["s1"] = 4
        e.actor_action_phase(1)
        self.assertEqual(e.cooldowns[1]["s1"], 4)
        self.assertEqual(e.metrics.forced_basics["DPS"], 1)
        e.actor_action_phase(1)
        self.assertEqual(e.metrics.skill_casts["DPS"]["s2"], 1)

        e.add_effect(FastEffect("cc", "cc", 0, 1, 1, e.tick))
        e.cooldowns[1]["s2"] = 4
        e.actor_action_phase(1)
        self.assertEqual(e.cooldowns[1]["s2"], 4)
        self.assertEqual(e.metrics.lost_actions_cc["DPS"], 1)

    def test_07_buffs_debuffs_stacking_expiration_and_linked_hot(self):
        e = FastBattleEngine([fast_unit_spec("A", custom_template(atk=100, defense=100), "A")])
        e.add_effect(FastEffect("buff", "b1", 0, 0, 5, 0, stat="ATK", pct=0.15))
        e.add_effect(FastEffect("buff", "b2", 0, 0, 5, 0, stat="ATK", pct=0.15))
        self.assertTrue(close(e.current_atk_idx(0), 130.0))
        for tick in range(1, 6):
            e.tick = tick
            e.global_timer_phase(0)
        self.assertTrue(close(e.current_atk_idx(0), 100.0))

        hot = FastBattleEngine([
            fast_unit_spec("Caster", custom_template(atk=100), "A"),
            fast_unit_spec("Target", custom_template(hp=1000), "A"),
            fast_unit_spec("Enemy", custom_template(atk=500), "B"),
        ])
        hot.hp[1] = 900
        hot.apply_shield(0, 1, "ult", 100, None, linked_hot=0.2)  # D15: mult; caster ATK 100 -> 20/tick
        hot.tick = 1
        hot.global_timer_phase(0)
        self.assertTrue(close(hot.hp[1], 920))
        hot.apply_raw_damage(2, 1, 200, "break")
        before = hot.hp[1]
        hot.tick = 2
        hot.global_timer_phase(0)
        self.assertTrue(close(hot.hp[1], before))

    def test_13_direct_dot_and_cc_expected_values(self):
        dot_skill = SKILLSETS["DoT DPS"][0]
        fast = FastBattleEngine([
            fast_unit_spec("Src", make_template("DoT DPS"), "A"),
            fast_unit_spec("Tgt", custom_template(module="Target", hp=1000, defense=20), "B"),
        ])
        fast.tick = 1
        fast.cast_skill(0, dot_skill)
        for tick in range(2, 5):
            fast.tick = tick
            fast.global_timer_phase(0)
        raw_atk = fast.current_atk_idx(0)
        direct = max(raw_atk - fast.current_def_idx(1) * 0.5, raw_atk * 0.10) * dot_skill.damage_mult
        dot_tick = max(raw_atk - fast.current_def_idx(1) * 0.5, raw_atk * 0.10) * DOT_MULT
        self.assertTrue(close(fast.hp[1], 1000 - direct - dot_tick * 3))
        self.assertTrue(close(fast.metrics.dot_damage["Src"], dot_tick * 3))
