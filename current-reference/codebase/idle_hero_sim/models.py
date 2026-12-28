from __future__ import annotations
from dataclasses import dataclass, field
from typing import Callable, Optional, Literal, Any

Role = Literal['Tank','DPS','Support']
StatName = Literal['ATK','DEF','Speed']
TeamName = Literal['A','B']
Row = Literal['front','middle','back']
Lane = Literal['top','middle','bottom']

@dataclass(frozen=True)
class Position:
    row: Row
    lane: Lane

@dataclass
class Skill:
    key: str
    name: str
    cooldown: int = 5
    damage_mult: float = 0.0
    damage_type: str = 'single'  # single, partial_aoe, full_aoe, none
    target_rule: str = 'default'  # default, highest_atk_enemy, lowest_hp_enemy, lowest_hp_ally, two_lowest_hp_allies, all_allies, all_enemies, self
    heal_mult: float = 0.0
    shield_kind: Optional[str] = None  # hp, def
    shield_mult: float = 0.0
    shield_duration: Optional[int] = None  # None = no natural expiration
    applies_dot: bool = False
    dot_duration: int = 3
    applies_taunt: bool = False
    taunt_duration: int = 2
    applies_cc: bool = False
    cc_duration: int = 1
    atk_buff: bool = False
    def_buff: bool = False
    def_debuff: bool = False
    buff_duration: Optional[int] = 5
    buff_linked_to_shield: bool = False
    linked_hot_per_tick_mult: float = 0.0
    hot_total_mult: float = 0.0
    hot_duration: int = 3

@dataclass
class Effect:
    kind: str  # dot, hot, buff, debuff, taunt, cc
    source_skill_key: str
    source_unit_id: str
    target_unit_id: str
    duration: int
    created_tick: int
    stat: Optional[StatName] = None
    pct: float = 0.0
    value_per_tick: float = 0.0
    taunter_id: Optional[str] = None
    pending_remove: bool = False
    # EFF-016 storage fields (ruled W7, 2026-07-16): cleanse semantics land
    # with the first cleanse kit; storage exists now so no second schema
    # change is needed then.
    can_be_cleansed: bool = True
    cleanse_category: str = ""

@dataclass
class ShieldPool:
    source_skill_key: str
    source_unit_id: str
    target_unit_id: str
    remaining: float
    initial: float
    created_tick: int
    duration: Optional[int]
    linked_hot_per_tick: float = 0.0
    linked_buff_stat: Optional[StatName] = None
    linked_buff_pct: float = 0.0
    pending_remove: bool = False

@dataclass
class UnitTemplate:
    module: str
    role: Role
    hp: float
    atk: float
    defense: float
    speed: float
    skills: list[Skill]

@dataclass
class Metrics:
    actions: dict[str,int] = field(default_factory=dict)
    skill_casts: dict[str,dict[str,int]] = field(default_factory=dict)
    basics: dict[str,int] = field(default_factory=dict)
    forced_basics: dict[str,int] = field(default_factory=dict)
    lost_actions_cc: dict[str,int] = field(default_factory=dict)
    cooldown_freezes: dict[str,int] = field(default_factory=dict)
    damage_dealt: dict[str,float] = field(default_factory=dict)
    hp_damage_dealt: dict[str,float] = field(default_factory=dict)
    shield_damage_dealt: dict[str,float] = field(default_factory=dict)
    damage_taken: dict[str,float] = field(default_factory=dict)
    healing_done: dict[str,float] = field(default_factory=dict)
    overhealing: dict[str,float] = field(default_factory=dict)
    hot_healing: dict[str,float] = field(default_factory=dict)
    # D6 ruling (2026-07-16): every shield metric is CASTER-credited (the
    # hero whose skill made the shield), matching heal/damage attribution.
    shield_created: dict[str,float] = field(default_factory=dict)
    damage_absorbed_by_shield: dict[str,float] = field(default_factory=dict)
    shield_expired: dict[str,float] = field(default_factory=dict)
    shield_overwritten: dict[str,float] = field(default_factory=dict)
    shield_remaining_end: dict[str,float] = field(default_factory=dict)
    # Defender-credited: raw HP-stage damage minus what actually landed
    # (the defender's DEF stat did the preventing).
    damage_prevented_by_def: dict[str,float] = field(default_factory=dict)
    # TGT-017 targeting metrics (all actor-credited).
    targets_selected: dict[str,int] = field(default_factory=dict)
    default_target_uses: dict[str,int] = field(default_factory=dict)
    conditional_target_uses: dict[str,int] = field(default_factory=dict)
    aoe_target_count: dict[str,int] = field(default_factory=dict)
    invalid_target_attempts: dict[str,int] = field(default_factory=dict)
    # TGT-017 forced-targeting accounting (added 2026-07-18 on Cody's ruling,
    # findings ledger Parts 16b/17): a taunt-forced basic resolves a target via
    # the FORCED rule, so it counts here and in targets_selected. Before this
    # the forced trigger site incremented no TGT-017 counter at all.
    forced_target_uses: dict[str,int] = field(default_factory=dict)
    dot_applications: dict[str,int] = field(default_factory=dict)
    dot_ticks: dict[str,int] = field(default_factory=dict)
    dot_damage: dict[str,float] = field(default_factory=dict)
    buff_applications: dict[str,int] = field(default_factory=dict)
    debuff_applications: dict[str,int] = field(default_factory=dict)
    taunt_applications: dict[str,int] = field(default_factory=dict)
    taunt_forced_basics_caused: dict[str,int] = field(default_factory=dict)
    cc_applications: dict[str,int] = field(default_factory=dict)
    effects_cleansed: dict[str,int] = field(default_factory=dict)  # Cleansed instance count.
    target_counts: dict[str,dict[str,int]] = field(default_factory=dict)
    deaths: list[dict[str,Any]] = field(default_factory=list)

    def inc(self, d: dict, key: str, amount=1):
        d[key] = d.get(key, 0) + amount

@dataclass
class Unit:
    id: str
    template: UnitTemplate
    team: TeamName
    pos: Position
    hp: float = 0.0
    accumulator: float = 0.0
    cooldowns: dict[str,int] = field(default_factory=dict)
    sequence_index: int = 0
    alive: bool = True

    def __post_init__(self):
        self.hp = self.template.hp
        self.cooldowns = {s.key:0 for s in self.template.skills}

    @property
    def max_hp(self): return self.template.hp
    @property
    def base_atk(self): return self.template.atk
    @property
    def base_def(self): return self.template.defense
    @property
    def speed(self): return self.template.speed
    @property
    def role(self): return self.template.role
    @property
    def module(self): return self.template.module
