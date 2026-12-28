"""Selected rule-derived tests from the current accepted generic fixture suite."""
import unittest
from idle_hero_sim.config import make_template, SKILLSETS, BUFF_PCT
from idle_hero_sim.models import UnitTemplate, Skill, Effect, Position
from idle_hero_sim.engine import BattleEngine, make_unit
from idle_hero_sim import targeting

TOL = 1e-6

def close(a,b,tol=TOL):
    return abs(a-b) <= tol

def custom_template(module='Test', role='DPS', hp=1000, atk=100, defense=20, speed=50, skills=None):
    if skills is None:
        skills = [Skill('s1','s1',damage_mult=1.0,damage_type='single')]
    return UnitTemplate(module, role, hp, atk, defense, speed, skills)

class CurrentRules(unittest.TestCase):
    def test_46_loop003_current_speed_layer_returns_base_until_speed_buffs(self):
        """LOOP-003 read layer (ruled L1, 2026-07-16): current_speed() exists
        as the single Speed read point and returns base Speed exactly while
        no Speed buffs/debuffs are implemented."""
        units = [make_unit(f"U{i}", make_template(m), "A") for i, m in enumerate(SKILLSETS.keys())]
        e = BattleEngine(units)
        for u in units:
            self.assertEqual(e.current_speed(u), u.template.speed)

    def test_44_dmg008_different_skills_shields_coexist_same_skill_overwrites(self):
        """DMG-008 (ruled 3a/16a, 2026-07-16), hand-derived from rule text:
        same target + same source skill = overwrite that skill's previous
        shield; DIFFERENT shield skills coexist. Two modules' ult shields on
        one ally must both exist; re-casting one module's ult replaces only
        its own shield."""
        tank = make_unit("TANK", make_template("HP Shield Tank"), "A")
        support = make_unit("SUP", make_template("Shield/HoT Support"), "A", row="middle", lane="top")
        ally = make_unit("ALLY", make_template("Basic Tank"), "A", row="middle", lane="bottom")
        e = BattleEngine([tank, support, ally])
        e.apply_shield(tank, ally, "ult", 100.0, None)
        e.apply_shield(support, ally, "ult", 50.0, None)
        self.assertEqual(len([s for s in e.shields if s.target_unit_id == "ALLY"]), 2)
        self.assertEqual(sum(e.metrics.shield_overwritten.values()), 0)
        e.apply_shield(tank, ally, "ult", 80.0, None)
        shields = [s for s in e.shields if s.target_unit_id == "ALLY"]
        self.assertEqual(len(shields), 2)
        # D6: overwrite credits the overwritten shield's CASTER (the tank).
        self.assertEqual(e.metrics.shield_overwritten["TANK"], 100.0)
        self.assertEqual(sorted(s.remaining for s in shields), [50.0, 80.0])

    def test_45_eff001_different_modules_taunts_coexist(self):
        """EFF-001 (ruled 16a): module-scoped taunt identity - two different
        taunt modules taunting the same target coexist (the pre-fix latent
        bug would overwrite one with the other via the bare 's1' label)."""
        t1 = make_unit("T1", make_template("DEF Shield Taunt Tank"), "A")
        t2 = make_unit("T2", make_template("Fast Taunt Tank"), "A", row="middle", lane="top")
        enemy = make_unit("ENEMY", make_template("Basic DPS"), "B")
        e = BattleEngine([t1, t2, enemy])
        e.tick = 1
        e.cast_skill(t1, t1.template.skills[0])
        e.cast_skill(t2, t2.template.skills[0])
        taunts = [fx for fx in e.effects if fx.kind == "taunt" and fx.target_unit_id == "ENEMY"]
        self.assertEqual(len(taunts), 2)
        self.assertEqual({fx.taunter_id for fx in taunts}, {"T1", "T2"})

    def test_43_eff013_hot_recalculates_from_current_caster_atk(self):
        """EFF-013 (ruled D15, 2026-07-16), hand-derived: a HoT's per-tick
        heal follows the caster's CURRENT ATK - a mid-effect ATK buff raises
        subsequent ticks. Caster ATK 100, mult 0.5: tick 1 heals 50; after a
        +15% ATK buff, tick 2 heals 57.5 exactly."""
        caster = make_unit("CASTER", custom_template(atk=100), "A")
        ally = make_unit("ALLY", custom_template(hp=1000), "A", row="middle", lane="top")
        e = BattleEngine([caster, ally])
        ally.hp = 500.0
        e.effects.append(Effect("hot", "s2", "CASTER", "ALLY", 3, 0, value_per_tick=0.5))
        e.tick = 1
        e.global_timer_phase(caster)
        self.assertEqual(ally.hp, 550.0)
        e.effects.append(Effect("buff", "bs", "CASTER", "CASTER", 5, 1, stat="ATK", pct=0.15))
        e.tick = 2
        e.global_timer_phase(caster)
        self.assertEqual(ally.hp, 550.0 + 57.5)

    def test_42_loop011_source_effects_end_on_death(self):
        """TIME-001: source death ends periodic effects and all shield pools,
        including durationless pools on living recipients."""
        units = [
            make_unit("CASTER", make_template("Basic Support"), "A", row="middle", lane="top"),
            make_unit("ALLY", make_template("Basic Tank"), "A"),
            make_unit("ENEMY", make_template("Basic DPS"), "B"),
        ]
        e = BattleEngine(units)
        caster = e.get_unit("CASTER"); ally = e.get_unit("ALLY"); enemy = e.get_unit("ENEMY")
        ally.hp = 100.0
        enemy.hp = 500.0
        e.effects.append(Effect("hot", "s2", "CASTER", "ALLY", 3, 0, value_per_tick=0.5))
        e.effects.append(Effect("dot", "s1", "CASTER", "ENEMY", 3, 0))
        e.tick = 5
        e.apply_shield(caster, ally, "ult", 50.0, None, linked_hot=0.2)
        caster.alive = False
        e.tick = 6
        e.global_timer_phase(ally)
        self.assertEqual(ally.hp, 100.0)
        self.assertEqual(enemy.hp, 500.0)
        self.assertFalse(e.effects)
        self.assertFalse(e.shields)

    def test_41_loop008_dead_taunter_taunt_removed_actor_acts_normally(self):
        """LOOP-008 dead-taunter rule (Cody ruling; ported to the reference
        engine per ruling 14a, 2026-07-16), hand-derived: when the stored
        taunter is dead at the taunted hero's action, the taunt is REMOVED and
        the actor proceeds under normal action rules - cooldowns tick, the
        next available skill casts, no cooldown freeze, no wasted action."""
        actor_t = make_template("Basic DPS")
        dead_taunter_t = make_template("DEF Shield Taunt Tank")
        bystander_t = make_template("Basic Tank")
        units = [
            make_unit("ACTOR", actor_t, "A"),
            make_unit("DEAD_TAUNTER", dead_taunter_t, "B", row="back", lane="top"),
            make_unit("BYSTANDER", bystander_t, "B", row="middle", lane="top"),
        ]
        engine = BattleEngine(units)
        taunter = engine.get_unit("DEAD_TAUNTER")
        taunter.alive = False
        engine.effects.append(Effect(
            kind="taunt", source_skill_key="s1", source_unit_id="DEAD_TAUNTER",
            target_unit_id="ACTOR", duration=2, created_tick=0,
            taunter_id="DEAD_TAUNTER",
        ))
        actor = engine.get_unit("ACTOR")
        actor.cooldowns["s1"] = 2
        engine.actor_action_phase(actor)
        self.assertFalse([e for e in engine.effects if e.kind == "taunt"])
        self.assertEqual(actor.cooldowns["s1"], 1)
        self.assertEqual(engine.metrics.cooldown_freezes.get("ACTOR", 0), 0)
        self.assertEqual(engine.metrics.skill_casts["ACTOR"]["s2"], 1)

    def test_40_loop004_formation_order_breaks_same_team_full_tie(self):
        """LOOP-004 ladder final level (ruled 2026-07-16), hand-derived from
        rule text: a same-team tie on accumulator, Speed, and team resolves by
        formation order (lower rank acts first). Internal list order would
        wrongly pick the DPS (index 0, back top, rank 6) over the Support
        (middle top, rank 3) - the exact violation shape from claim 1."""
        units = [
            make_unit("A1_DPS", make_template("Basic DPS"), "A", row="back", lane="top"),
            make_unit("A2_SUP", make_template("Basic Support"), "A", row="middle", lane="top"),
            make_unit("B1_TANK", make_template("DEF Shield Taunt Tank"), "B"),
        ]
        engine = BattleEngine(units)
        actor = engine.choose_actor()
        self.assertEqual(actor.id, "A2_SUP")

    def test_01_damage_formula(self):
        a = make_unit('A', custom_template(atk=100, defense=5), 'A')
        d = make_unit('D', custom_template(atk=1, defense=40), 'B')
        e = BattleEngine([a,d])
        self.assertTrue(close(e.effective_atk(a,d), 80.0))
        d2 = make_unit('D2', custom_template(atk=1, defense=1000), 'B')
        e2 = BattleEngine([a,d2])
        self.assertTrue(close(e2.effective_atk(a,d2), 10.0))

    def test_02_dot_formula_and_global_timing(self):
        src = make_unit('Src', custom_template(atk=100, defense=5), 'A')
        tgt = make_unit('Tgt', custom_template(hp=1000, atk=1, defense=20), 'B')
        e = BattleEngine([src,tgt])
        e.effects.append(Effect('dot','dot_skill','Src','Tgt',3,0))
        damages = []
        for tick in [1,2,3]:
            before = tgt.hp
            e.tick = tick
            e.global_timer_phase(src)
            damages.append(before - tgt.hp)
        self.assertEqual(len([x for x in damages if x > 0]), 3)
        self.assertTrue(all(close(x, 18.0) for x in damages))
        self.assertEqual(len([fx for fx in e.effects if fx.kind == 'dot']), 0)
        self.assertEqual(e.metrics.dot_ticks['Src'], 3)

    def test_03_healing_formula(self):
        healer = make_unit('Heal', custom_template(atk=50), 'A')
        target = make_unit('Ally', custom_template(hp=1000), 'A')
        target.hp = 800
        e = BattleEngine([healer,target])
        e.apply_heal(healer, target, healer.base_atk * 1.80)
        self.assertTrue(close(target.hp, 890.0))
        self.assertTrue(close(e.metrics.healing_done['Heal'], 90.0))

    def test_04_shield_duration_caster_ticking(self):
        caster = make_unit('Caster', custom_template(defense=10), 'A')
        tgt = make_unit('Tgt', custom_template(), 'A')
        e = BattleEngine([caster,tgt])
        e.tick = 0
        e.apply_shield(caster, tgt, 'normal_shield', 100, 5)
        self.assertEqual(len(e.shields), 1)
        for tick in range(1,6):
            e.tick = tick
            e.global_timer_phase(caster)
        self.assertEqual(len(e.shields), 0)
        # D6: expiry credits the shield's caster.
        self.assertTrue(close(e.metrics.shield_expired['Caster'], 100.0))

    def test_05_same_skill_shield_overwrite(self):
        c1 = make_unit('C1', custom_template(), 'A')
        c2 = make_unit('C2', custom_template(), 'A')
        tgt = make_unit('Tgt', custom_template(), 'A')
        e = BattleEngine([c1,c2,tgt])
        e.apply_shield(c1,tgt,'same_skill',100,5)
        e.apply_shield(c2,tgt,'same_skill',60,5)
        self.assertEqual(len(e.shields), 1)
        self.assertTrue(close(e.shields[0].remaining, 60))
        # D6: overwrite credits the overwritten shield's caster (C1); same
        # module + same skill slot = same skill, so the overwrite stands.
        self.assertTrue(close(e.metrics.shield_overwritten['C1'], 100))

    def test_06_ultimate_shield_no_expire(self):
        c = make_unit('C', custom_template(), 'A')
        tgt = make_unit('Tgt', custom_template(), 'A')
        e = BattleEngine([c,tgt])
        e.apply_shield(c,tgt,'ult',100,None)
        for tick in range(1,11):
            e.tick = tick; e.global_timer_phase(c)
        self.assertEqual(len(e.shields), 1)
        self.assertTrue(close(e.shields[0].remaining, 100))

    def test_07_shield_linked_hot_ticks_while_shield_exists(self):
        c = make_unit('C', custom_template(atk=100), 'A')
        tgt = make_unit('Tgt', custom_template(hp=1000), 'A')
        tgt.hp = 900
        e = BattleEngine([c,tgt])
        e.apply_shield(c,tgt,'ult',100,None,linked_hot=0.2)  # D15: mult; caster ATK 100 -> 20/tick
        for tick in range(1,4):
            e.tick = tick; e.global_timer_phase(c)
        self.assertTrue(close(tgt.hp, 960))
        self.assertTrue(close(e.metrics.hot_healing['C'], 60))
        # Break shield, HoT stops.
        enemy = make_unit('Enemy', custom_template(atk=500), 'B')
        e.units.append(enemy)
        e.apply_damage(enemy,tgt,200,'test')
        before = tgt.hp
        e.tick = 4; e.global_timer_phase(c)
        self.assertTrue(close(tgt.hp, before))

    def test_08_taunt_owner_turn_duration_and_cooldown_freeze(self):
        taunter = make_unit('Taunter', custom_template(hp=1000, defense=0), 'A')
        target = make_unit('Target', make_template('Basic DPS'), 'B')
        e = BattleEngine([taunter,target])
        # Give target a used S1 cooldown and taunt from taunter.
        target.cooldowns['s1'] = 4
        e.effects.append(Effect('taunt','taunt_skill','Taunter','Target',2,0,taunter_id='Taunter'))
        # Non-target actor phase should not tick target taunt.
        e.tick = 1; e.actor_action_phase(taunter)
        self.assertEqual([fx.duration for fx in e.effects if fx.kind=='taunt'][0], 2)
        # Target's next two actions are forced basics; cooldown frozen.
        e.tick = 2; e.actor_action_phase(target)
        self.assertEqual(target.cooldowns['s1'], 4)
        self.assertEqual(e.metrics.forced_basics['Target'], 1)
        self.assertEqual([fx.duration for fx in e.effects if fx.kind=='taunt'][0], 1)
        e.tick = 3; e.actor_action_phase(target)
        self.assertEqual(target.cooldowns['s1'], 4)
        self.assertEqual(e.metrics.forced_basics['Target'], 2)
        self.assertFalse(any(fx.kind=='taunt' for fx in e.effects))

    def test_09_cc_owner_turn_duration_and_cooldown_freeze(self):
        a = make_unit('A', make_template('Basic DPS'), 'A')
        b = make_unit('B', custom_template(), 'B')
        e = BattleEngine([a,b])
        a.cooldowns['s1'] = 4
        e.effects.append(Effect('cc','cc_skill','B','A',1,0))
        e.tick = 1; e.actor_action_phase(b)
        self.assertEqual([fx.duration for fx in e.effects if fx.kind=='cc'][0], 1)
        e.tick = 2; e.actor_action_phase(a)
        self.assertEqual(a.cooldowns['s1'], 4)
        self.assertEqual(e.metrics.lost_actions_cc['A'], 1)
        self.assertFalse(any(fx.kind=='cc' for fx in e.effects))

    def test_10_skill_rotation_preserved_after_taunt(self):
        taunter = make_unit('Taunter', custom_template(hp=5000, defense=0), 'A')
        target = make_unit('Target', make_template('Basic DPS'), 'B')
        e = BattleEngine([taunter,target])
        # Normal S1.
        e.tick = 1; e.actor_action_phase(target)
        self.assertEqual(e.metrics.skill_casts['Target']['s1'], 1)
        # Taunt one action.
        e.effects.append(Effect('taunt','taunt_skill','Taunter','Target',1,1,taunter_id='Taunter'))
        e.tick = 2; e.actor_action_phase(target)
        # Next normal action should be S2, not repeat S1 or skip to ult.
        e.tick = 3; e.actor_action_phase(target)
        self.assertEqual(e.metrics.skill_casts['Target']['s2'], 1)

    def test_11_def_debuff_application_and_duration(self):
        tank = make_unit('Tank', make_template('Basic Tank'), 'A')
        enemy = make_unit('Enemy', custom_template(defense=100), 'B')
        e = BattleEngine([tank,enemy])
        e.tick = 1; e.cast_skill(tank, SKILLSETS['Basic Tank'][0])
        self.assertTrue(close(e.current_def(enemy), 85.0))
        # Newly applied effect does not tick same tick; then expires after 5 caster turns.
        for tick in range(2,7):
            e.tick = tick; e.global_timer_phase(tank)
        self.assertTrue(close(e.current_def(enemy), 100.0))
        self.assertEqual(e.metrics.debuff_applications['Tank'], 1)

    def test_12_atk_buff_application_and_duration(self):
        healer = make_unit('Healer', make_template('Basic Support'), 'A')
        ally = make_unit('Ally', custom_template(hp=1000, atk=100), 'A')
        ally.hp = 500
        e = BattleEngine([healer,ally])
        e.tick = 1; e.cast_skill(healer, SKILLSETS['Basic Support'][0])
        self.assertTrue(close(e.current_atk(ally), 115.0))
        for tick in range(2,7):
            e.tick = tick; e.global_timer_phase(healer)
        self.assertTrue(close(e.current_atk(ally), 100.0))
        self.assertEqual(e.metrics.buff_applications['Healer'], 1)

    def test_13_def_buff_while_shield_active(self):
        tank = make_unit('Tank', make_template('Basic Tank'), 'A')
        e = BattleEngine([tank])
        e.tick = 1; e.cast_skill(tank, SKILLSETS['Basic Tank'][1])
        buffed = tank.base_def * 1.15
        self.assertTrue(close(e.current_def(tank), buffed))
        # Break shield. Buff should disappear.
        enemy = make_unit('Enemy', custom_template(atk=1000), 'B')
        e.units.append(enemy)
        e.apply_damage(enemy, tank, 9999, 'break')
        self.assertTrue(close(e.current_def(tank), tank.base_def))
