from __future__ import annotations
import csv, inspect, json, math, subprocess, tempfile, unittest
from pathlib import Path
from .config import make_template, SKILLSETS, BUFF_PCT, SPEC_VERSION
from .models import UnitTemplate, Skill, Effect, Position
from .engine import BattleEngine, make_unit
from .packet_runner import ACTIVE_MODULES, BATTLE_FIELDS, DEFAULT_WORKERS, UNIT_METRIC_FIELDS, TeamSpec, assign_formation_slots, battle_row, count_rows, legal_teams, main as packet_runner_main, packet_pairs, pure_duplicate_control_team, run_packet, run_smoke
from . import packet_runner as packet_runner_module
from . import targeting
from unittest.mock import patch

TOL = 1e-6

def close(a,b,tol=TOL):
    return abs(a-b) <= tol

def custom_template(module='Test', role='DPS', hp=1000, atk=100, defense=20, speed=50, skills=None):
    if skills is None:
        skills = [Skill('s1','s1',damage_mult=1.0,damage_type='single')]
    return UnitTemplate(module, role, hp, atk, defense, speed, skills)

class ValidationTests(unittest.TestCase):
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

    def test_04_shield_duration_global_ticking(self):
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
        self.assertTrue(close(e.metrics.shield_expired['Tgt'], 100.0))

    def test_05_same_skill_shield_overwrite(self):
        c1 = make_unit('C1', custom_template(), 'A')
        c2 = make_unit('C2', custom_template(), 'A')
        tgt = make_unit('Tgt', custom_template(), 'A')
        e = BattleEngine([c1,c2,tgt])
        e.apply_shield(c1,tgt,'same_skill',100,5)
        e.apply_shield(c2,tgt,'same_skill',60,5)
        self.assertEqual(len(e.shields), 1)
        self.assertTrue(close(e.shields[0].remaining, 60))
        self.assertTrue(close(e.metrics.shield_overwritten['Tgt'], 100))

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
        e.apply_shield(c,tgt,'ult',100,None,linked_hot=20)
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
        # Newly applied effect does not tick same tick; then expires after 5 global ticks.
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

    def test_14_burst_dps_targeting(self):
        burst = make_unit('Burst', make_template('Single-Target Burst DPS'), 'A', row='back', lane='middle')
        high_atk = make_unit('HighATK', custom_template(hp=1000, atk=999, defense=0), 'B', row='back', lane='top')
        low_hp = make_unit('LowHP', custom_template(hp=1000, atk=10, defense=0), 'B', row='front', lane='middle')
        low_hp.hp = 100
        e = BattleEngine([burst, high_atk, low_hp])
        e.tick = 1; e.cast_skill(burst, SKILLSETS['Single-Target Burst DPS'][1])
        self.assertIn('HighATK', e.metrics.target_counts['Burst'])
        e.tick = 2; e.cast_skill(burst, SKILLSETS['Single-Target Burst DPS'][2])
        self.assertIn('LowHP', e.metrics.target_counts['Burst'])

    def test_15_highest_atk_targeting_uses_current_total_atk(self):
        burst = make_unit('Burst', make_template('Single-Target Burst DPS'), 'A', row='back', lane='middle')
        base_high = make_unit('BaseHigh', custom_template(hp=1000, atk=100, defense=0), 'B', row='front', lane='top')
        buffed_lower_base = make_unit('BuffedLowerBase', custom_template(hp=1000, atk=90, defense=0), 'B', row='front', lane='middle')
        e = BattleEngine([burst, base_high, buffed_lower_base])
        e.effects.append(Effect('buff', 'test_buff', 'BuffSource', 'BuffedLowerBase', 5, 0, stat='ATK', pct=0.50))
        self.assertTrue(e.current_atk(buffed_lower_base) > e.current_atk(base_high))
        e.tick = 1; e.cast_skill(burst, SKILLSETS['Single-Target Burst DPS'][1])
        self.assertIn('BuffedLowerBase', e.metrics.target_counts['Burst'])
        self.assertNotIn('BaseHigh', e.metrics.target_counts['Burst'])

    def test_15_speed_dps_identical_skill_package_to_basic_dps(self):
        basic = SKILLSETS['Basic DPS']
        speed = SKILLSETS['Speed DPS']
        self.assertEqual([(s.key,s.name,s.damage_mult,s.damage_type,s.target_rule) for s in speed], [(s.key,s.name,s.damage_mult,s.damage_type,s.target_rule) for s in basic])

    def test_16_default_targeting_front_across_then_top_to_bottom(self):
        actor = make_unit('Actor', custom_template(), 'A', row='back', lane='bottom')
        front_top = make_unit('FrontTop', custom_template(), 'B', row='front', lane='top')
        front_mid = make_unit('FrontMid', custom_template(), 'B', row='front', lane='middle')
        front_bottom = make_unit('FrontBottom', custom_template(), 'B', row='front', lane='bottom')
        e = BattleEngine([actor,front_top,front_mid,front_bottom])
        self.assertEqual(targeting.default_target(actor,e.units)[0].id, 'FrontBottom')
        front_bottom.alive = False
        self.assertEqual(targeting.default_target(actor,e.units)[0].id, 'FrontTop')

    def test_17_metrics_accounting_damage_shield_heal_overheal(self):
        src = make_unit('Src', custom_template(atk=100, defense=0), 'A')
        tgt = make_unit('Tgt', custom_template(hp=1000, defense=0), 'B')
        healer = make_unit('Healer', custom_template(atk=100), 'B')
        e = BattleEngine([src,tgt,healer])
        e.apply_shield(healer,tgt,'shield',50,5)
        e.apply_damage(src,tgt,100,'test')
        self.assertTrue(close(e.metrics.shield_consumed['Tgt'],50))
        self.assertTrue(close(e.metrics.damage_prevented['Tgt'],50))
        self.assertTrue(close(e.metrics.hp_damage_dealt['Src'],50))
        self.assertTrue(close(tgt.hp,950))
        e.apply_heal(healer,tgt,100)
        self.assertTrue(close(e.metrics.healing_done['Healer'],50))
        self.assertTrue(close(e.metrics.overhealing['Healer'],50))


    def test_18_shields_take_raw_damage_then_hp_overflow_is_mitigated(self):
        src = make_unit('Src', custom_template(atk=100, defense=0), 'A')
        tgt = make_unit('Tgt', custom_template(hp=1000, defense=60), 'B')
        e = BattleEngine([src,tgt])
        e.apply_shield(tgt, tgt, 'shield', 80, 5)

        # Raw damage is 100 ATK × 200% = 200.
        # Shield takes 80 raw damage with no DEF mitigation.
        # Raw overflow = 120, which is 1.2 remaining multiplier.
        # Effective ATK for HP portion = max(100 - 60*0.5, 10) = 70.
        # HP damage = 70 × 1.2 = 84.
        e.apply_damage_multiplier(src, tgt, 2.0, 'test_skill')
        self.assertTrue(close(e.metrics.shield_consumed['Tgt'], 80.0))
        self.assertTrue(close(e.metrics.hp_damage_dealt['Src'], 84.0))
        self.assertTrue(close(tgt.hp, 916.0))
        self.assertFalse(e.shields)

    def test_19_module_configs_include_latest_v04_changes(self):
        bt = SKILLSETS['Basic Tank']
        self.assertTrue(bt[0].def_debuff)
        self.assertTrue(bt[1].def_buff and bt[1].buff_linked_to_shield)
        self.assertTrue(bt[2].def_debuff)
        bs = SKILLSETS['Basic Support']
        self.assertTrue(close(bs[0].heal_mult,1.80) and bs[0].atk_buff)
        self.assertTrue(close(bs[2].heal_mult,1.80) and bs[2].atk_buff)
        dst = SKILLSETS['DEF Shield Taunt Tank']
        self.assertTrue(dst[1].def_buff and dst[1].buff_linked_to_shield)
        ftt = SKILLSETS['Fast Taunt Tank']
        self.assertEqual((ftt[0].target_rule, ftt[0].damage_type, ftt[0].taunt_duration), ('highest_atk_enemy', 'single', 2))
        self.assertTrue(ftt[0].applies_taunt)
        self.assertEqual((ftt[1].target_rule, ftt[1].damage_type, ftt[1].taunt_duration), ('highest_speed_enemy', 'single', 2))
        self.assertTrue(ftt[1].applies_taunt)
        self.assertFalse(ftt[1].def_debuff)
        self.assertEqual((ftt[2].target_rule, ftt[2].damage_type), ('all_enemies', 'full_aoe'))
        self.assertTrue(ftt[2].def_debuff)
        self.assertFalse(ftt[2].applies_taunt)
        hp_tank = SKILLSETS['HP Shield Tank']
        self.assertTrue(close(hp_tank[1].shield_mult, 0.10))
        self.assertTrue(close(hp_tank[2].shield_mult, 0.10))
        self.assertTrue(close(SKILLSETS['Basic Tank'][1].shield_mult, 3.00))
        self.assertTrue(close(SKILLSETS['DEF Shield Taunt Tank'][1].shield_mult, 3.00))
        self.assertTrue(close(SKILLSETS['Shield/HoT Support'][0].shield_mult, 0.10))
        self.assertTrue(close(SKILLSETS['Shield/HoT Support'][2].shield_mult, 0.10))
        high = SKILLSETS['High-ATK Healer']
        self.assertTrue(high[0].atk_buff and high[2].atk_buff)

    def test_19b_highest_speed_enemy_targeting_uses_current_speed(self):
        actor = make_unit('Actor', custom_template(), 'A')
        slow_front = make_unit('SlowFront', custom_template(speed=20), 'B', row='front', lane='middle')
        fast_back = make_unit('FastBack', custom_template(speed=80), 'B', row='back', lane='bottom')
        fast_tie = make_unit('FastTie', custom_template(speed=80), 'B', row='middle', lane='top')
        targets = targeting.select_targets(actor, [actor, slow_front, fast_back, fast_tie], 'highest_speed_enemy')
        self.assertEqual([target.id for target in targets], ['FastTie'])

    def test_20_packet_runner_legal_team_counts(self):
        expected = {1: 9, 2: 36, 3: 84, 4: 126, 5: 126}
        for team_size, count in expected.items():
            teams = legal_teams(team_size)
            self.assertEqual(len(teams), count)
            self.assertTrue(all(len(set(team.modules)) == team_size for team in teams))

    def test_21_packet_runner_expected_row_counts(self):
        rows = {row['packet_name']: row for row in count_rows()}
        self.assertEqual(rows['1v1_all_vs_all']['expected_rows'], 81)
        self.assertEqual(rows['2v2_all_vs_all']['expected_rows'], 1296)
        self.assertEqual(rows['3v3_all_vs_all']['expected_rows'], 7056)
        self.assertEqual(rows['4v4_all_vs_all']['expected_rows'], 15876)
        self.assertEqual(rows['5v5_all_vs_all']['expected_rows'], 15876)
        self.assertEqual(rows['all_normal_packets_total']['expected_rows'], 40185)
        self.assertEqual(rows['pure_duplicate_control_vs_legal_field']['expected_rows'], 252)

    def test_22_packet_runner_control_team_is_isolated_duplicate(self):
        control = pure_duplicate_control_team()
        self.assertTrue(control.is_control)
        self.assertNotEqual(len(set(control.modules)), len(control.modules))
        self.assertFalse(any(team.modules == control.modules for team in legal_teams(5)))

    def test_23_packet_runner_shards_by_defender_blocks(self):
        self.assertEqual(len(list(packet_pairs('5v5', shard_start=0, shard_end=1))), 126)
        self.assertEqual(len(list(packet_pairs('5v5', shard_start=1, shard_end=2))), 126)
        first_block = list(packet_pairs('1v1', shard_start=0, shard_end=1))
        self.assertEqual(len(first_block), 9)
        self.assertEqual({defender.team_id for _, defender, _ in first_block}, {'1v1_T0001'})

    def test_24_packet_runner_pure_duplicate_control_positions(self):
        control = pure_duplicate_control_team()
        self.assertEqual(
            assign_formation_slots(control),
            (
                ('front', 'middle'),
                ('back', 'top'),
                ('back', 'bottom'),
                ('middle', 'top'),
                ('middle', 'bottom'),
            ),
        )

    def test_25_packet_runner_normal_role_shell_positions(self):
        team = TeamSpec(
            'test_normal_1T_2D_2S',
            ('Basic Tank', 'Basic DPS', 'Single-Target Burst DPS', 'Basic Support', 'High-ATK Healer'),
            5,
        )
        self.assertEqual(
            assign_formation_slots(team),
            (
                ('front', 'middle'),
                ('back', 'top'),
                ('back', 'bottom'),
                ('middle', 'top'),
                ('middle', 'bottom'),
            ),
        )

    def test_26_packet_runner_no_tank_positions_without_collision(self):
        team = TeamSpec(
            'test_no_tank',
            ('Basic DPS', 'Single-Target Burst DPS', 'Speed DPS', 'Basic Support', 'High-ATK Healer'),
            5,
        )
        slots = assign_formation_slots(team)
        self.assertEqual(len(slots), 5)
        self.assertEqual(len(set(slots)), 5)
        self.assertEqual(slots[3:], (('middle', 'top'), ('middle', 'bottom')))

    def test_27_packet_runner_all_dps_positions_without_collision(self):
        team = TeamSpec(
            'test_all_dps',
            ('Basic DPS', 'Single-Target Burst DPS', 'Speed DPS', 'Basic DPS', 'Single-Target Burst DPS'),
            5,
        )
        slots = assign_formation_slots(team)
        self.assertEqual(
            slots,
            (
                ('back', 'top'),
                ('back', 'bottom'),
                ('middle', 'top'),
                ('middle', 'bottom'),
                ('front', 'middle'),
            ),
        )
        self.assertEqual(len(set(slots)), 5)

    def test_28_packet_runner_all_support_positions_without_collision(self):
        team = TeamSpec(
            'test_all_support',
            ('Basic Support', 'High-ATK Healer', 'Shield/HoT Support', 'Basic Support', 'High-ATK Healer'),
            5,
        )
        slots = assign_formation_slots(team)
        self.assertEqual(
            slots,
            (
                ('middle', 'top'),
                ('middle', 'bottom'),
                ('back', 'top'),
                ('back', 'bottom'),
                ('front', 'middle'),
            ),
        )
        self.assertEqual(len(set(slots)), 5)

    def test_29_packet_runner_formation_assignment_is_deterministic(self):
        team = TeamSpec(
            'test_deterministic',
            ('High-ATK Healer', 'DEF Shield Taunt Tank', 'Speed DPS', 'Basic Support', 'HP Shield Tank'),
            5,
        )
        first = assign_formation_slots(team)
        for _ in range(20):
            self.assertEqual(assign_formation_slots(team), first)

    def test_30_spec_version_label_is_v06_pass3_corrected(self):
        self.assertEqual(SPEC_VERSION, 'Phase 6 Step 4 Generic Module Family Interaction Test Spec v0.6 PASS3 Corrected')

    def test_31_packet_battle_rows_include_required_metric_fields(self):
        required = [
            'team_a_actions',
            'team_b_actions',
            'team_a_damage_dealt',
            'team_b_damage_dealt',
            'team_a_shield_remaining_end',
            'team_b_shield_remaining_end',
            'team_a_death_count',
            'team_b_death_count',
            'team_a_target_events',
            'team_b_target_events',
        ]
        for field in required:
            self.assertIn(field, BATTLE_FIELDS)
        teams = legal_teams(1)
        row = battle_row('schema_probe', 1, teams[0], teams[1], 'test_hash')
        for field in required:
            self.assertIn(field, row)

    def test_32_smoke_output_writes_expanded_schema_and_unit_metrics(self):
        with tempfile.TemporaryDirectory() as tmp:
            output_dir = Path(tmp)
            run_smoke(output_dir, max_rows=1)
            battle_path = output_dir / 'smoke_test_battles.csv'
            unit_path = output_dir / 'smoke_unit_metrics.csv'
            self.assertTrue(battle_path.exists())
            self.assertTrue(unit_path.exists())
            with battle_path.open(newline='') as handle:
                battle_reader = csv.DictReader(handle)
                self.assertIn('team_a_actions', battle_reader.fieldnames)
                self.assertIn('team_b_damage_dealt', battle_reader.fieldnames)
                rows = list(battle_reader)
                self.assertEqual(len(rows), 1)
            with unit_path.open(newline='') as handle:
                unit_reader = csv.DictReader(handle)
                for field in UNIT_METRIC_FIELDS:
                    self.assertIn(field, unit_reader.fieldnames)
                unit_rows = list(unit_reader)
                self.assertEqual(len(unit_rows), 2)

    def test_33_source_docs_only_include_accepted_fast_taunt_update(self):
        repo_root = Path(__file__).resolve().parents[2]
        status_result = subprocess.run(
            ['git', 'status', '--short', '--', 'source_docs'],
            cwd=repo_root,
            text=True,
            encoding='utf-8',
            capture_output=True,
            check=False,
        )
        self.assertEqual(status_result.returncode, 0)
        changed = {line.strip() for line in status_result.stdout.splitlines() if line.strip()}
        if not changed:
            return

        source_doc_path = 'source_docs/Idle_Hero_RPG_Phase6_Combat_Frameworks_Combat_System_and_Hero_Roster_GROUPED.md'
        self.assertEqual(changed, {f'M {source_doc_path}'})

        diff_result = subprocess.run(
            ['git', 'diff', '--unified=0', '--', source_doc_path],
            cwd=repo_root,
            text=True,
            encoding='utf-8',
            capture_output=True,
            check=False,
        )
        self.assertEqual(diff_result.returncode, 0)
        diff_lines = diff_result.stdout.splitlines()
        changed_diff_lines = [
            line for line in diff_lines
            if line[:1] in {'+', '-'} and not line.startswith(('+++ ', '--- '))
        ]
        expected_changed_diff_lines = [
            '- Skill 1                 Single-target damage, 120%; taunt highest-ATK enemy for 2 affected-hero turns',
            '+ Skill 1                 Single-target damage, 120%; targets highest current ATK enemy; applies Taunt for 2 affected-hero turns',
            '- Skill 2                 Partial AoE damage, 120%; applies DEF debuff to all hit enemies for 5 global ticks',
            '+ Skill 2                 Single-target damage, 120%; targets highest current Speed enemy; applies Taunt for 2 affected-hero turns',
            '- Ultimate                Taunt all enemy heroes for 2 affected-hero turns, no damage',
            '-  NOTE: Validates whether Speed makes taunt timing valuable.',
            '+ Ultimate                Full AoE damage, 120%; applies DEF debuff to all hit enemies for 5 global ticks; does not apply Taunt',
            '+  NOTE: Fast Taunt Tank rework accepted as current provisional Step 4 candidate after 5v5 control testing.',
            '+  Rework improved the original full-team Ultimate Taunt baseline and the 1-turn duration-only test, but remains',
            '+  YELLOW-pass rather than final GREEN because 27 / 210 Fast Taunt-containing teams remained dominant/oppressive in',
            '+  the stripped generic module environment. Remaining watchlist packages are Fast Taunt + DoT/Speed DPS, especially',
            '+  with Shield/HoT Support or HP Shield Tank. Retest after Cleanse Support and other deferred counter modules are',
            '+  introduced.',
            '- • Fast Taunt Tank Skill 2 lacked the new DEF debuff.',
            '+ • Fast Taunt Tank was later moved to the current provisional Step 4 rework candidate after 5v5 control testing.',
        ]
        self.assertEqual(changed_diff_lines, expected_changed_diff_lines)

    def test_34_packet_runner_parallel_matches_serial_slice(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            serial_dir = root / 'serial'
            parallel_dir = root / 'parallel'
            serial_summary = run_packet(serial_dir, '2v2', max_rows=25, workers=1, batch_size=7, progress_every=0)
            parallel_summary = run_packet(parallel_dir, '2v2', max_rows=25, workers=2, batch_size=7, progress_every=0)
            self.assertEqual(serial_summary['rows_written'], 25)
            self.assertEqual(parallel_summary['rows_written'], 25)
            with (serial_dir / 'packet_2v2_battles.csv').open(newline='') as handle:
                serial_rows = list(csv.DictReader(handle))
            with (parallel_dir / 'packet_2v2_battles.csv').open(newline='') as handle:
                parallel_rows = list(csv.DictReader(handle))
            self.assertEqual(serial_rows, parallel_rows)

    def test_35_active_module_pool_is_approved_nine_modules(self):
        self.assertEqual(
            ACTIVE_MODULES,
            [
                'Basic Tank',
                'DEF Shield Taunt Tank',
                'HP Shield Tank',
                'Basic DPS',
                'Single-Target Burst DPS',
                'Speed DPS',
                'Basic Support',
                'High-ATK Healer',
                'Shield/HoT Support',
            ],
        )
        self.assertNotIn('Fast Taunt Tank', ACTIVE_MODULES)
        self.assertNotIn('DoT DPS', ACTIVE_MODULES)
        self.assertIn('Fast Taunt Tank', SKILLSETS)
        self.assertIn('DoT DPS', SKILLSETS)

    def test_36_packet_generation_excludes_inactive_modules(self):
        inactive = {'Fast Taunt Tank', 'DoT DPS'}
        for packet in ['1v1', '2v2', '3v3', '4v4', '5v5', 'control_vs_field']:
            for _, defender, attacker in packet_pairs(packet):
                self.assertFalse(inactive.intersection(defender.modules))
                self.assertFalse(inactive.intersection(attacker.modules))

    def test_37_default_workers_is_8_and_cli_override_still_works(self):
        self.assertEqual(DEFAULT_WORKERS, 8)
        self.assertEqual(inspect.signature(run_packet).parameters['workers'].default, 8)
        captured = {}

        def fake_run_packet(output_dir, packet, **kwargs):
            captured['workers'] = kwargs['workers']
            return {
                'packet': packet,
                'rows_written': 0,
                'rows_skipped_by_resume': 0,
                'unit_metrics_emitted': False,
                'unit_metric_rows_written': 0,
                'tick_cap_rows': 0,
                'workers': kwargs['workers'],
                'batch_size': kwargs['batch_size'],
                'progress_every': kwargs['progress_every'],
                'elapsed_seconds': 0,
                'rows_per_second': None,
            }

        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(packet_runner_module, 'run_packet', side_effect=fake_run_packet):
                packet_runner_main([
                    '--mode', 'run-packet',
                    '--output-dir', tmp,
                    '--packet', '1v1',
                    '--max-rows', '1',
                    '--workers', '3',
                    '--progress-every', '0',
                ])
        self.assertEqual(captured['workers'], 3)


def run_validation_report(output_dir: str | Path):
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(ValidationTests)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    tests = []
    # unittest result doesn't list successes directly; reconstruct from suite.
    total = result.testsRun
    failures = [{'test': str(t), 'traceback': tb} for t,tb in result.failures + result.errors]
    report = {
        'spec_version': SPEC_VERSION,
        'tests_run': total,
        'failures': len(failures),
        'passed': total - len(failures),
        'success': result.wasSuccessful(),
        'failure_details': failures,
    }
    output_dir = Path(output_dir); output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir/'validation_report.json').write_text(json.dumps(report, indent=2))
    lines = [
        'Idle Hero RPG - Step 4 Simulator Validation Report',
        f'Spec: {SPEC_VERSION}',
        f'Tests run: {total}',
        f'Passed: {total - len(failures)}',
        f'Failures/errors: {len(failures)}',
        f'Success: {result.wasSuccessful()}',
    ]
    if failures:
        lines.append('\nFailures:')
        for f in failures:
            lines.append(f"- {f['test']}\n{f['traceback']}")
    else:
        lines.append('\nAll deterministic validation tests passed.')
    (output_dir/'validation_report.txt').write_text('\n'.join(lines))
    return report

if __name__ == '__main__':
    run_validation_report(Path(__file__).resolve().parents[1] / 'validation_outputs')
