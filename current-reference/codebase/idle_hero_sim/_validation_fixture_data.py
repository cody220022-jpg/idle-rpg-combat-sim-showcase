"""ROSTER-001: neutral historical fixtures, never imported by normal production.
Only explicit validation activation may load these definitions. These are data,
not a second combat engine; every probe runs the current implementation.
"""
from .config import S, BUFF_DURATION, NORMAL_SHIELD_DURATION, DOT_DURATION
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
SKILLSETS['Speed DPS'] = SKILLSETS['Basic DPS']
SPEC_VERSION = 'Phase 6 Step 4 Generic Module Family Interaction Test Spec v0.6 PASS3 Corrected'
ACTIVE_MODULES = [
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
]
PURE_DUPLICATE_CONTROL_MODULES = [
    "Basic Tank",
    "Basic DPS",
    "Basic DPS",
    "Basic Support",
    "Basic Support",
]
