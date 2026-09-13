from __future__ import annotations
from functools import lru_cache
from .models import Skill, UnitTemplate

SPEC_VERSION = 'Phase 6 Step 4 Generic Module Family Interaction Test Spec v0.6 PASS3 Corrected'

CORE_BUDGET = 2623.401
STAT_WEIGHTS = {'HP':1.0,'ATK':18.0,'DEF':30.0,'Speed':15.0}
BUFF_PCT = 0.15
BUFF_DURATION = 5
DOT_DURATION = 3
DOT_MULT = 0.20
NORMAL_SHIELD_DURATION = 5
COOLDOWN = 5
# DMG-003 basic attack multiplier. Recorded here for the config snapshot
# (OUT-006); the four engines currently carry the literal 0.80 inline.
BASIC_ATTACK_MULT = 0.80

# MOD-001 (ruled 16a, 2026-07-16): stable numeric module identity. Order is
# LOCKED (MODULE_PCTS insertion order); IDs must never be renumbered — shield
# and effect identity keys derive from them (module_id * 3 + skill slot).
MODULE_IDS = {
    'Basic Tank': 0,
    'Basic DPS': 1,
    'Basic Support': 2,
    'DEF Shield Taunt Tank': 3,
    'HP Shield Tank': 4,
    'Fast Taunt Tank': 5,
    'Single-Target Burst DPS': 6,
    'DoT DPS': 7,
    'Speed DPS': 8,
    'High-ATK Healer': 9,
    'Shield/HoT Support': 10,
}

SKILL_SLOT_IDS = {'s1': 0, 's2': 1, 'ult': 2}

# F6 (OUT-024, ruled 2026-07-16): screening analysis thresholds live in config
# and are recorded in every screening config snapshot. Analysis-layer only -
# NOT combat rules, so they ride config_hash, never combat_hash.
SCREENING_THRESHOLDS = {
    'dominance_win_rate': 0.70,
    'underperform_win_rate': 0.30,
    'stall_tick_cap_rate': 0.20,
    'no_counter_rate': 0.05,
    'low_counter_rate': 0.15,
    'outlier_hp_margin': 0.80,
    'long_battle_tick_factor': 0.90,
    'outlier_output_limit': 5000,
}


def skill_identity(module: str, skill_key: str) -> int:
    """MOD-019/EFF-001/DMG-008 identity: unique per (module, skill slot)."""
    return MODULE_IDS[module] * 3 + SKILL_SLOT_IDS[skill_key]


MODULE_PCTS = {
    'Basic Tank': ('Tank',36,23,16,25),
    'Basic DPS': ('DPS',20.5,46.5,8,25),
    'Basic Support': ('Support',34,25.5,15.5,25),
    'DEF Shield Taunt Tank': ('Tank',38,23,21,18),
    'HP Shield Tank': ('Tank',42,23,18,17),
    'Fast Taunt Tank': ('Tank',30,23,13,34),
    'Single-Target Burst DPS': ('DPS',20.5,52,8,19.5),
    'DoT DPS': ('DPS',18,48,7,27),
    'Speed DPS': ('DPS',20.5,38,8,33.5),
    'High-ATK Healer': ('Support',27,36,12,25),
    'Shield/HoT Support': ('Support',38,22,20,20),
}

def stats_from_pct(role, hp_pct, atk_pct, def_pct, spd_pct):
    return {
        'role': role,
        'hp': CORE_BUDGET * hp_pct / 100.0,
        'atk': CORE_BUDGET * atk_pct / 100.0 / STAT_WEIGHTS['ATK'],
        'defense': CORE_BUDGET * def_pct / 100.0 / STAT_WEIGHTS['DEF'],
        'speed': CORE_BUDGET * spd_pct / 100.0 / STAT_WEIGHTS['Speed'],
    }

def S(key, name, **kwargs):
    return Skill(key=key, name=name, cooldown=COOLDOWN, **kwargs)

SKILLSETS = {
    'Basic Tank': [
        S('s1','Basic Tank S1 - Strike + DEF Debuff', damage_mult=1.50, damage_type='single', target_rule='default', def_debuff=True, buff_duration=BUFF_DURATION),
        S('s2','Basic Tank S2 - Self DEF Shield + DEF Buff', damage_type='none', target_rule='self', shield_kind='def', shield_mult=3.00, shield_duration=NORMAL_SHIELD_DURATION, def_buff=True, buff_linked_to_shield=True),
        S('ult','Basic Tank Ult - Partial AoE + DEF Debuff', damage_mult=1.40, damage_type='partial_aoe', target_rule='default', def_debuff=True, buff_duration=BUFF_DURATION),
    ],
    'Basic DPS': [
        S('s1','Basic DPS S1 - Single Target', damage_mult=1.70, damage_type='single', target_rule='default'),
        S('s2','Basic DPS S2 - Partial AoE', damage_mult=1.40, damage_type='partial_aoe', target_rule='default'),
        S('ult','Basic DPS Ult - Full AoE', damage_mult=2.00, damage_type='full_aoe', target_rule='all_enemies'),
    ],
    'Basic Support': [
        S('s1','Basic Support S1 - Regular Heal + ATK Buff', target_rule='lowest_hp_ally', heal_mult=1.80, atk_buff=True, buff_duration=BUFF_DURATION),
        S('s2','Basic Support S2 - Single Target Damage', damage_mult=1.50, damage_type='single', target_rule='default'),
        S('ult','Basic Support Ult - Team Heal + ATK Buff', target_rule='all_allies', heal_mult=1.80, atk_buff=True, buff_duration=BUFF_DURATION),
    ],
    'DEF Shield Taunt Tank': [
        S('s1','DEF Shield Taunt Tank S1 - Taunt Strike', damage_mult=1.20, damage_type='single', target_rule='highest_atk_enemy', applies_taunt=True, taunt_duration=2),
        S('s2','DEF Shield Taunt Tank S2 - DEF Shield + DEF Buff', target_rule='two_lowest_hp_allies', shield_kind='def', shield_mult=3.00, shield_duration=NORMAL_SHIELD_DURATION, def_buff=True, buff_linked_to_shield=True),
        S('ult','DEF Shield Taunt Tank Ult - Full AoE Damage', damage_mult=1.20, damage_type='full_aoe', target_rule='all_enemies'),
    ],
    'HP Shield Tank': [
        S('s1','HP Shield Tank S1 - Single Target', damage_mult=1.50, damage_type='single', target_rule='default'),
        S('s2','HP Shield Tank S2 - HP Shield', target_rule='two_lowest_hp_allies', shield_kind='hp', shield_mult=0.10, shield_duration=NORMAL_SHIELD_DURATION),
        S('ult','HP Shield Tank Ult - Team HP Shield', target_rule='all_allies', shield_kind='hp', shield_mult=0.10, shield_duration=None),
    ],
    'Fast Taunt Tank': [
        S('s1','Fast Taunt Tank S1 - Taunt Strike', damage_mult=0.70, damage_type='single', target_rule='highest_atk_enemy', applies_taunt=True, taunt_duration=2),
        S('s2','Fast Taunt Tank S2 - Fastest Enemy Taunt Strike', damage_mult=0.70, damage_type='single', target_rule='highest_speed_enemy', applies_taunt=True, taunt_duration=2),
        S('ult','Fast Taunt Tank Ult - Full AoE + DEF Debuff', damage_mult=0.90, damage_type='full_aoe', target_rule='all_enemies', def_debuff=True, buff_duration=BUFF_DURATION),
    ],
    'Single-Target Burst DPS': [
        S('s1','Burst DPS S1 - Single Target', damage_mult=1.70, damage_type='single', target_rule='default'),
        S('s2','Burst DPS S2 - Highest ATK Target', damage_mult=1.70, damage_type='single', target_rule='highest_atk_enemy'),
        S('ult','Burst DPS Ult - Lowest HP Target', damage_mult=2.70, damage_type='single', target_rule='lowest_hp_enemy'),
    ],
    'DoT DPS': [
        S('s1','DoT DPS S1 - Single Target + DoT', damage_mult=1.50, damage_type='single', target_rule='default', applies_dot=True, dot_duration=DOT_DURATION),
        S('s2','DoT DPS S2 - Partial AoE + DoT', damage_mult=1.20, damage_type='partial_aoe', target_rule='default', applies_dot=True, dot_duration=DOT_DURATION),
        S('ult','DoT DPS Ult - Full AoE + DoT', damage_mult=1.80, damage_type='full_aoe', target_rule='all_enemies', applies_dot=True, dot_duration=DOT_DURATION),
    ],
    'Speed DPS': [],
    'High-ATK Healer': [
        S('s1','High ATK Healer S1 - Heal + ATK Buff', target_rule='lowest_hp_ally', heal_mult=1.50, atk_buff=True, buff_duration=BUFF_DURATION),
        S('s2','High ATK Healer S2 - Single Target Damage', damage_mult=1.50, damage_type='single', target_rule='default'),
        S('ult','High ATK Healer Ult - Team Heal + ATK Buff', target_rule='all_allies', heal_mult=1.50, atk_buff=True, buff_duration=BUFF_DURATION),
    ],
    'Shield/HoT Support': [
        S('s1','Shield/HoT Support S1 - HP Shield', target_rule='two_lowest_hp_allies', shield_kind='hp', shield_mult=0.10, shield_duration=NORMAL_SHIELD_DURATION),
        S('s2','Shield/HoT Support S2 - HoT', target_rule='two_lowest_hp_allies', hot_total_mult=1.50, hot_duration=3),
        S('ult','Shield/HoT Support Ult - Team HP Shield + Linked HoT', target_rule='all_allies', shield_kind='hp', shield_mult=0.10, shield_duration=None, linked_hot_per_tick_mult=0.20),
    ],
}
# Speed DPS intentionally uses the exact same skill package as Basic DPS.
SKILLSETS['Speed DPS'] = SKILLSETS['Basic DPS']

@lru_cache(maxsize=None)
def make_template(module: str) -> UnitTemplate:
    role, hp_pct, atk_pct, def_pct, spd_pct = MODULE_PCTS[module]
    st = stats_from_pct(role, hp_pct, atk_pct, def_pct, spd_pct)
    return UnitTemplate(module=module, role=st['role'], hp=st['hp'], atk=st['atk'], defense=st['defense'], speed=st['speed'], skills=SKILLSETS[module])
