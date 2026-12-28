from __future__ import annotations
from functools import lru_cache
from .models import Skill, UnitTemplate

SPEC_VERSION = 'Neutral test fixture registry'

# TIME-001 / OUT-006: clocks and source death change the combat hash.
TIMING_RULES = {
    'rule': 'TIME-001',
    'dot_hot_buff_clock': 'caster_turn_pre_action',
    'source_death': 'remove_source_effects_and_all_shield_pools',
    'creation_turn_counts': False,
    'disabled_caster_clock_runs': True,
    'stat_debuff_clock': 'caster_turn_pre_action',
    'control_clock': 'affected_hero_turn',
    'shield_pool_clock': 'caster_turn_pre_action_or_durationless',
}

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
    """Unique identity per generic module and skill slot."""
    return content_identity(module) * 3 + SKILL_SLOT_IDS[skill_key]


def content_identity(name: str) -> int:
    return MODULE_IDS[name]


def stats_from_pct(role, hp_pct, atk_pct, def_pct, spd_pct, *, name=None):
    return {
        "role": role,
        "hp": CORE_BUDGET * hp_pct / 100.0,
        "atk": CORE_BUDGET * atk_pct / 100.0 / STAT_WEIGHTS["ATK"],
        "defense": CORE_BUDGET * def_pct / 100.0 / STAT_WEIGHTS["DEF"],
        "speed": CORE_BUDGET * spd_pct / 100.0 / STAT_WEIGHTS["Speed"],
    }


def S(key, name, **kwargs):
    return Skill(key=key, name=name, cooldown=COOLDOWN, **kwargs)


ROLE_PCTS = {"Tank": (36,23,16,25), "DPS": (20.5,46.5,8,25),
             "Support": (34,25.5,15.5,25)}
VALIDATION_FIXTURES = True
ROSTER_NAME = "generic"
BASE_CRIT_RATE = 0.15
HERO_CRIT_RATES = {}
HERO_CORE_SHARES = {}


def production_crit_rate(name):
    return BASE_CRIT_RATE


def core_shares(role, name=None):
    return ROLE_PCTS[role]


def role_stats(role, name=None):
    from types import SimpleNamespace
    return SimpleNamespace(**stats_from_pct(role, *core_shares(role, name), name=name))


from . import _validation_fixture_data as _fixtures
from copy import deepcopy
SPEC_VERSION = _fixtures.SPEC_VERSION
MODULE_IDS = deepcopy(_fixtures.MODULE_IDS)
MODULE_PCTS = deepcopy(_fixtures.MODULE_PCTS)
SKILLSETS = deepcopy(_fixtures.SKILLSETS)
ACTIVE_NAMES = list(_fixtures.ACTIVE_MODULES)
CONTROL_NAMES = list(_fixtures.PURE_DUPLICATE_CONTROL_MODULES)


@lru_cache(maxsize=None)
def make_template(module: str) -> UnitTemplate:
    if module not in MODULE_IDS:
        raise KeyError(f"Unknown generic fixture module: {module}")
    st = stats_from_pct(*MODULE_PCTS[module], name=module)
    return UnitTemplate(module=module, skills=SKILLSETS[module], **st)
