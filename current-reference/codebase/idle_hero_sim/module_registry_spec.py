"""LOCKED module-registry spec — the checklist's own numbers, transcribed.

MOD-020 requires the simulator to validate the module registry before packet
execution, and to "fail loudly if a skill multiplier or target rule changes
accidentally". A guard can only do that against an INDEPENDENT copy of the
locked values: comparing config against itself proves nothing. This module is
that copy, transcribed by hand from the checklist:

- ACTIVE / INACTIVE   -> MOD-002 (order is load-bearing: team IDs derive from
                         it) and MOD-003
- PROFILES            -> MOD-004 percentage table
- RAW_ELITE_L1        -> MOD-005 raw Elite Level 1 table
- SKILLS              -> MOD-007..017 skill packages, MOD-018 magnitudes,
                         MOD-019 compilation shape

Nothing here may be "fixed" by copying from config.py. If config and this file
disagree, one of them has drifted and that is exactly what the guard exists to
report. Added 2026-07-18 with Cody's approval, after the proof suite measured
validate_module_registry() catching 1 of 7 seeded registry mutations
(CONFORMANCE_FINDINGS_DETAIL.md Parts 14-15).
"""
from __future__ import annotations

# MOD-002 — the locked active pool, in the locked ORDER.
ACTIVE: tuple[str, ...] = (
    'Basic Tank',
    'DEF Shield Taunt Tank',
    'HP Shield Tank',
    'Basic DPS',
    'Single-Target Burst DPS',
    'Speed DPS',
    'Basic Support',
    'High-ATK Healer',
    'Shield/HoT Support',
    'Fast Taunt Tank',
    'DoT DPS',
)

# MOD-003 — no defined modules are inactive in the approved eleven-module pool.
INACTIVE: tuple[str, ...] = ()

# MOD-004 — role + HP/ATK/DEF/Speed percentage profile.
PROFILES: dict[str, tuple] = {
    'Basic Tank': ('Tank', 36, 23, 16, 25),
    'DEF Shield Taunt Tank': ('Tank', 38, 23, 21, 18),
    'HP Shield Tank': ('Tank', 42, 23, 18, 17),
    'Basic DPS': ('DPS', 20.5, 46.5, 8, 25),
    'Single-Target Burst DPS': ('DPS', 20.5, 52, 8, 19.5),
    'Speed DPS': ('DPS', 20.5, 38, 8, 33.5),
    'Basic Support': ('Support', 34, 25.5, 15.5, 25),
    'High-ATK Healer': ('Support', 27, 36, 12, 25),
    'Shield/HoT Support': ('Support', 38, 22, 20, 20),
    'Fast Taunt Tank': ('Tank', 30, 23, 13, 34),
    'DoT DPS': ('DPS', 18, 48, 7, 27),
}

# MOD-005 — raw Elite Level 1 HP/ATK/DEF/Speed (2dp).
RAW_ELITE_L1: dict[str, tuple[float, float, float, float]] = {
    'Basic Tank': (944.42, 33.52, 13.99, 43.72),
    'DEF Shield Taunt Tank': (996.89, 33.52, 18.36, 31.48),
    'HP Shield Tank': (1101.83, 33.52, 15.74, 29.73),
    'Basic DPS': (537.80, 67.77, 7.00, 43.72),
    'Single-Target Burst DPS': (537.80, 75.79, 7.00, 34.10),
    'Speed DPS': (537.80, 55.38, 7.00, 58.59),
    'Basic Support': (891.96, 37.16, 13.55, 43.72),
    'High-ATK Healer': (708.32, 52.47, 10.49, 43.72),
    'Shield/HoT Support': (996.89, 32.06, 17.49, 34.98),
    'Fast Taunt Tank': (787.02, 33.52, 11.37, 59.46),
    'DoT DPS': (472.21, 69.96, 6.12, 47.22),
}
RAW_TOLERANCE = 0.005  # the table is quoted to 2dp

# MOD-018 — generic stat rider magnitude/duration.
GENERIC_STAT_PCT = 0.15
GENERIC_STAT_DURATION = 5
# MOD-019 — every current active skill costs 5 owning-hero valid turns.
LOCKED_COOLDOWN = 5
# DMG-003 — the basic attack multiplier.
LOCKED_BASIC_MULT = 0.80
# VAL-004 required locked checks that MOD-020's ten did not cover:
# "default max_ticks = 500" and the runner worker default (Cody ruling L6,
# 2026-07-16: workers=1 everywhere until the ladders land). VAL-004's own
# validation list demands "Wrong default tick cap fails" and "Wrong worker
# default fails", so the static guard has to compare them.
LOCKED_MAX_TICKS = 500
LOCKED_WORKER_DEFAULT = 1
# VAL-004 "effect definitions": the generic Step 4 DoT (EFF-009). Added with
# the batch-17 work so VAL-0028's thirteenth aspect has a locked value to
# compare against rather than being covered only by behavioural tests.
LOCKED_DOT_MULT = 0.20
LOCKED_DOT_DURATION = 3

# MOD-007..015 — the locked skill packages. Only the fields MOD-020 names are
# asserted: multiplier, targeting rule, cooldown, and payload shape.
_DPS_KIT = {
    's1': dict(damage_mult=1.70, damage_type='single', target_rule='default'),
    's2': dict(damage_mult=1.40, damage_type='partial_aoe', target_rule='default'),
    'ult': dict(damage_mult=2.00, damage_type='full_aoe', target_rule='all_enemies'),
}
SKILLS: dict[str, dict[str, dict]] = {
    'Basic Tank': {
        's1': dict(damage_mult=1.50, damage_type='single', target_rule='default',
                   def_debuff=True),
        's2': dict(target_rule='self', shield_kind='def', shield_mult=3.00,
                   shield_duration=5, def_buff=True, buff_linked_to_shield=True),
        'ult': dict(damage_mult=1.40, damage_type='partial_aoe', target_rule='default',
                    def_debuff=True),
    },
    'DEF Shield Taunt Tank': {
        's1': dict(damage_mult=1.20, damage_type='single',
                   target_rule='highest_atk_enemy', applies_taunt=True, taunt_duration=2),
        's2': dict(target_rule='two_lowest_hp_allies', shield_kind='def',
                   shield_mult=3.00, shield_duration=5, def_buff=True,
                   buff_linked_to_shield=True),
        'ult': dict(damage_mult=1.20, damage_type='full_aoe', target_rule='all_enemies'),
    },
    'HP Shield Tank': {
        's1': dict(damage_mult=1.50, damage_type='single', target_rule='default'),
        's2': dict(target_rule='two_lowest_hp_allies', shield_kind='hp',
                   shield_mult=0.10, shield_duration=5),
        'ult': dict(target_rule='all_allies', shield_kind='hp', shield_mult=0.10,
                    shield_duration=None),
    },
    'Basic DPS': _DPS_KIT,
    'Single-Target Burst DPS': {
        's1': dict(damage_mult=1.70, damage_type='single', target_rule='default'),
        's2': dict(damage_mult=1.70, damage_type='single',
                   target_rule='highest_atk_enemy'),
        'ult': dict(damage_mult=2.70, damage_type='single',
                    target_rule='lowest_hp_enemy'),
    },
    # MOD-012: Speed DPS uses the same package as Basic DPS; only stats differ.
    'Speed DPS': _DPS_KIT,
    'Basic Support': {
        's1': dict(target_rule='lowest_hp_ally', heal_mult=1.80, atk_buff=True),
        's2': dict(damage_mult=1.50, damage_type='single', target_rule='default'),
        'ult': dict(target_rule='all_allies', heal_mult=1.80, atk_buff=True),
    },
    'High-ATK Healer': {
        # MOD-014 is explicit: 150%, NOT Basic Support's 180%.
        's1': dict(target_rule='lowest_hp_ally', heal_mult=1.50, atk_buff=True),
        's2': dict(damage_mult=1.50, damage_type='single', target_rule='default'),
        'ult': dict(target_rule='all_allies', heal_mult=1.50, atk_buff=True),
    },
    'Shield/HoT Support': {
        's1': dict(target_rule='two_lowest_hp_allies', shield_kind='hp',
                   shield_mult=0.10, shield_duration=5),
        's2': dict(target_rule='two_lowest_hp_allies', hot_total_mult=1.50,
                   hot_duration=3),
        'ult': dict(target_rule='all_allies', shield_kind='hp', shield_mult=0.10,
                    shield_duration=None, linked_hot_per_tick_mult=0.20),
    },
    'Fast Taunt Tank': {
        's1': dict(damage_mult=0.70, damage_type='single',
                   target_rule='highest_atk_enemy', applies_taunt=True, taunt_duration=2),
        's2': dict(damage_mult=0.70, damage_type='single',
                   target_rule='highest_speed_enemy', applies_taunt=True, taunt_duration=2),
        'ult': dict(damage_mult=0.90, damage_type='full_aoe',
                    target_rule='all_enemies', def_debuff=True),
    },
    'DoT DPS': {
        's1': dict(damage_mult=1.50, damage_type='single', target_rule='default',
                   applies_dot=True, dot_duration=3),
        's2': dict(damage_mult=1.20, damage_type='partial_aoe', target_rule='default',
                   applies_dot=True, dot_duration=3),
        'ult': dict(damage_mult=1.80, damage_type='full_aoe', target_rule='all_enemies',
                    applies_dot=True, dot_duration=3),
    },
}

SLOTS: tuple[str, ...] = ('s1', 's2', 'ult')
