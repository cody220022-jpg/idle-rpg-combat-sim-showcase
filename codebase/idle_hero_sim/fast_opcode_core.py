from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from .config import BUFF_PCT, DOT_MULT, MODULE_IDS, make_template
from .packet_runner import (
    ATTACKER_SIDE,
    BATTLE_FIELDS,
    DEFENDER_SIDE,
    EXPORTED_METRIC_FIELDS,
    FORMATION_SLOTS,
    SIDE_METRIC_FIELDS,
    TeamSpec,
)

ROW_ID = {"front": 0, "middle": 1, "back": 2}
LANE_ID = {"top": 0, "middle": 1, "bottom": 2}
ROW_LABELS = ("front", "middle", "back")
LANE_LABELS = ("top", "middle", "bottom")

K_S1 = 0
K_S2 = 1
K_ULT = 2
KEY_LABELS = ("s1", "s2", "ult")

DMG_NONE = 0
DMG_SINGLE = 1
DMG_PARTIAL = 2
DMG_FULL = 3

TARGET_DEFAULT = 0
TARGET_HIGH_ATK_ENEMY = 1
TARGET_HIGH_SPEED_ENEMY = 2
TARGET_LOW_HP_ENEMY = 3
TARGET_LOW_HP_ALLY = 4
TARGET_TWO_LOW_HP_ALLIES = 5
TARGET_ALL_ALLIES = 6
TARGET_ALL_ENEMIES = 7
TARGET_SELF = 8

SHIELD_NONE = 0
SHIELD_HP = 1
SHIELD_DEF = 2

E_DOT = 1
E_HOT = 2
E_BUFF = 3
E_DEBUFF = 4
E_TAUNT = 5
E_CC = 6

STAT_NONE = 0
STAT_ATK = 1
STAT_DEF = 2

M_ACTIONS = 0
M_BASICS = 1
M_FORCED_BASICS = 2
M_LOST_CC = 3
M_COOLDOWN_FREEZES = 4
M_DAMAGE_DEALT = 5
M_HP_DAMAGE_DEALT = 6
M_SHIELD_DAMAGE_DEALT = 7
M_DAMAGE_TAKEN = 8
M_HEALING_DONE = 9
M_OVERHEALING = 10
M_HOT_HEALING = 11
M_SHIELD_CREATED = 12
# D6 (ruled 2026-07-16): slot 13 = caster-credited raw shield absorption
# (replaces the recipient-keyed shield_consumed/damage_prevented pair);
# slot 17 = defender-credited DEF-prevented damage.
M_DAMAGE_ABSORBED_BY_SHIELD = 13
M_SHIELD_EXPIRED = 14
M_SHIELD_OVERWRITTEN = 15
M_SHIELD_REMAINING_END = 16
M_DAMAGE_PREVENTED_BY_DEF = 17
M_DOT_APPLICATIONS = 18
M_DOT_TICKS = 19
M_DOT_DAMAGE = 20
M_BUFF_APPLICATIONS = 21
M_DEBUFF_APPLICATIONS = 22
M_TAUNT_APPLICATIONS = 23
M_TAUNT_FORCED_BASICS_CAUSED = 24
M_CC_APPLICATIONS = 25
# TGT-017 targeting metrics (ruled S2, 2026-07-16).
M_TARGETS_SELECTED = 26
M_DEFAULT_TARGET_USES = 27
M_CONDITIONAL_TARGET_USES = 28
M_AOE_TARGET_COUNT = 29
M_INVALID_TARGET_ATTEMPTS = 30
# TGT-017 forced-targeting accounting (Cody ruling 2026-07-18, findings Part 17).
M_FORCED_TARGET_USES = 31
METRIC_COUNT = 32

METRIC_FIELD_TO_INDEX = {
    "actions": M_ACTIONS,
    "basics": M_BASICS,
    "forced_basics": M_FORCED_BASICS,
    "lost_actions_cc": M_LOST_CC,
    "cooldown_freezes": M_COOLDOWN_FREEZES,
    "damage_dealt": M_DAMAGE_DEALT,
    "hp_damage_dealt": M_HP_DAMAGE_DEALT,
    "shield_damage_dealt": M_SHIELD_DAMAGE_DEALT,
    "damage_taken": M_DAMAGE_TAKEN,
    "healing_done": M_HEALING_DONE,
    "overhealing": M_OVERHEALING,
    "hot_healing": M_HOT_HEALING,
    "shield_created": M_SHIELD_CREATED,
    "damage_absorbed_by_shield": M_DAMAGE_ABSORBED_BY_SHIELD,
    "shield_expired": M_SHIELD_EXPIRED,
    "shield_overwritten": M_SHIELD_OVERWRITTEN,
    "shield_remaining_end": M_SHIELD_REMAINING_END,
    "damage_prevented_by_def": M_DAMAGE_PREVENTED_BY_DEF,
    "dot_applications": M_DOT_APPLICATIONS,
    "dot_ticks": M_DOT_TICKS,
    "dot_damage": M_DOT_DAMAGE,
    "buff_applications": M_BUFF_APPLICATIONS,
    "debuff_applications": M_DEBUFF_APPLICATIONS,
    "taunt_applications": M_TAUNT_APPLICATIONS,
    "taunt_forced_basics_caused": M_TAUNT_FORCED_BASICS_CAUSED,
    "cc_applications": M_CC_APPLICATIONS,
    "targets_selected": M_TARGETS_SELECTED,
    "default_target_uses": M_DEFAULT_TARGET_USES,
    "conditional_target_uses": M_CONDITIONAL_TARGET_USES,
    "aoe_target_count": M_AOE_TARGET_COUNT,
    "invalid_target_attempts": M_INVALID_TARGET_ATTEMPTS,
    "forced_target_uses": M_FORCED_TARGET_USES,
}

TARGET_RULE_ID = {
    "default": TARGET_DEFAULT,
    "highest_atk_enemy": TARGET_HIGH_ATK_ENEMY,
    "highest_speed_enemy": TARGET_HIGH_SPEED_ENEMY,
    "lowest_hp_enemy": TARGET_LOW_HP_ENEMY,
    "lowest_hp_ally": TARGET_LOW_HP_ALLY,
    "two_lowest_hp_allies": TARGET_TWO_LOW_HP_ALLIES,
    "all_allies": TARGET_ALL_ALLIES,
    "all_enemies": TARGET_ALL_ENEMIES,
    "self": TARGET_SELF,
}
DMG_TYPE_ID = {None: DMG_NONE, "none": DMG_NONE, "single": DMG_SINGLE, "partial_aoe": DMG_PARTIAL, "full_aoe": DMG_FULL}
SHIELD_KIND_ID = {None: SHIELD_NONE, "": SHIELD_NONE, "hp": SHIELD_HP, "def": SHIELD_DEF}
SKILL_KEY_ID = {"s1": K_S1, "s2": K_S2, "ult": K_ULT}


@dataclass(frozen=True)
class OpcodeTeam:
    spec: TeamSpec
    modules: tuple[str, ...]
    hp: tuple[float, ...]
    atk: tuple[float, ...]
    defense: tuple[float, ...]
    speed: tuple[float, ...]
    row: tuple[int, ...]
    lane: tuple[int, ...]
    skills: tuple[tuple[tuple, tuple, tuple], ...]


def compile_skill(skill) -> tuple:
    pure_damage_only = (
        skill.heal_mult <= 0
        and not skill.shield_kind
        and not skill.applies_dot
        and not skill.applies_taunt
        and not skill.applies_cc
        and not skill.atk_buff
        and not skill.def_buff
        and not skill.def_debuff
        and skill.linked_hot_per_tick_mult <= 0
        and skill.hot_total_mult <= 0
    )
    return (
        SKILL_KEY_ID[skill.key],
        skill.cooldown,
        skill.damage_mult,
        DMG_TYPE_ID[skill.damage_type],
        TARGET_RULE_ID[skill.target_rule],
        skill.heal_mult,
        SHIELD_KIND_ID[skill.shield_kind],
        skill.shield_mult,
        -1 if skill.shield_duration is None else skill.shield_duration,
        1 if skill.applies_dot else 0,
        skill.dot_duration,
        1 if skill.applies_taunt else 0,
        skill.taunt_duration,
        1 if skill.applies_cc else 0,
        skill.cc_duration,
        1 if skill.atk_buff else 0,
        1 if skill.def_buff else 0,
        1 if skill.def_debuff else 0,
        skill.buff_duration or 5,
        1 if skill.buff_linked_to_shield else 0,
        skill.linked_hot_per_tick_mult,
        skill.hot_total_mult,
        skill.hot_duration,
        1 if pure_damage_only else 0,
    )


def compile_team(team: TeamSpec) -> OpcodeTeam:
    hp = []
    atk = []
    defense = []
    speed = []
    rows = []
    lanes = []
    skills = []
    for module, (row, lane) in zip(team.modules, team.formation_slots):
        template = make_template(module)
        hp.append(template.hp)
        atk.append(template.atk)
        defense.append(template.defense)
        speed.append(template.speed)
        rows.append(ROW_ID[row])
        lanes.append(LANE_ID[lane])
        skills.append(tuple(compile_skill(skill) for skill in template.skills))
    return OpcodeTeam(team, tuple(team.modules), tuple(hp), tuple(atk), tuple(defense), tuple(speed), tuple(rows), tuple(lanes), tuple(skills))


def compile_teams(teams: list[TeamSpec]) -> list[OpcodeTeam]:
    return [compile_team(team) for team in teams]


class OpcodeBattle:
    def __init__(self, defender: OpcodeTeam, attacker: OpcodeTeam):
        self.defender = defender
        self.attacker = attacker
        d_n = len(defender.modules)
        a_n = len(attacker.modules)
        self.n = d_n + a_n
        self.tick = 0
        self.ids = [
            f"A{i + 1}_{module.replace('/', '_').replace(' ', '_')}"
            for i, module in enumerate(defender.modules)
        ] + [
            f"B{i + 1}_{module.replace('/', '_').replace(' ', '_')}"
            for i, module in enumerate(attacker.modules)
        ]
        self.modules = list(defender.modules + attacker.modules)
        # MOD-001/MOD-019 (ruled 16a): stable numeric module identity per unit.
        self.module_id = [MODULE_IDS[m] for m in self.modules]
        self.team = [0] * d_n + [1] * a_n
        self.row = list(defender.row + attacker.row)
        self.lane = list(defender.lane + attacker.lane)
        # TGT-015 formation rank (front top=0 .. back bottom=8) for the
        # LOOP-004 last-resort actor tie-break.
        self.formation_rank = [self.row[i] * 3 + self.lane[i] for i in range(self.n)]
        self.max_hp = list(defender.hp + attacker.hp)
        self.hp = list(defender.hp + attacker.hp)
        self.atk = list(defender.atk + attacker.atk)
        self.defense = list(defender.defense + attacker.defense)
        self.speed = list(defender.speed + attacker.speed)
        self.skills = list(defender.skills + attacker.skills)
        self.alive = [1] * self.n
        self.alive_counts = [d_n, a_n]
        self.acc = [0.0] * self.n
        self.seq = [0] * self.n
        self.cooldowns = [[0, 0, 0] for _ in range(self.n)]
        self.atk_mod = [0.0] * self.n
        self.def_mod = [0.0] * self.n
        self.effects = []
        self.shields = []
        self.metrics = [[0 for _ in range(METRIC_COUNT)] for _ in range(self.n)]
        self.skill_casts = [[0, 0, 0] for _ in range(self.n)]
        self.target_counts = [[0 for _ in range(self.n)] for _ in range(self.n)]
        self.deaths = []
        self.dead_taunter_events = []

    def current_speed(self, idx: int) -> float:
        # LOOP-003 read layer (ruled L1, 2026-07-16): single Speed read point;
        # Speed buffs/debuffs (6.3/6.4) plug in here.
        return self.speed[idx]

    def current_atk(self, idx: int) -> float:
        value = self.atk[idx] * (1.0 + self.atk_mod[idx])
        return value if value > 0 else 0.0

    def current_def(self, idx: int) -> float:
        pct = self.def_mod[idx]
        for shield in self.shields:
            if shield[2] == idx and shield[3] > 0 and shield[8]:
                pct += shield[8]
        value = self.defense[idx] * (1.0 + pct)
        return value if value > 0 else 0.0

    def add_effect(self, kind: int, key: int, source: int, target: int, duration: int, stat: int = STAT_NONE, pct: float = 0.0, value: float = 0.0, taunter: int = -1):
        # Indices 10/11 = EFF-016 cleanse storage (ruled W7, 2026-07-16):
        # cleansable flag + category; semantics land with the first cleanse kit.
        self.effects.append([kind, key, source, target, duration, self.tick, stat, pct, value, taunter, 1, kind])
        if kind == E_BUFF:
            if stat == STAT_ATK:
                self.atk_mod[target] += pct
            elif stat == STAT_DEF:
                self.def_mod[target] += pct
        elif kind == E_DEBUFF:
            if stat == STAT_ATK:
                self.atk_mod[target] -= pct
            elif stat == STAT_DEF:
                self.def_mod[target] -= pct

    def remove_effect_at(self, pos: int):
        effect = self.effects.pop(pos)
        kind = effect[0]
        target = effect[3]
        stat = effect[6]
        pct = effect[7]
        if kind == E_BUFF:
            if stat == STAT_ATK:
                self.atk_mod[target] -= pct
            elif stat == STAT_DEF:
                self.def_mod[target] -= pct
        elif kind == E_DEBUFF:
            if stat == STAT_ATK:
                self.atk_mod[target] += pct
            elif stat == STAT_DEF:
                self.def_mod[target] += pct

    def remove_effect_obj(self, effect):
        try:
            pos = self.effects.index(effect)
        except ValueError:
            return
        self.remove_effect_at(pos)

    def remove_effects_for_target(self, target: int):
        i = len(self.effects) - 1
        while i >= 0:
            if self.effects[i][3] == target:
                self.remove_effect_at(i)
            i -= 1

    def run(self, max_ticks: int):
        remaining = max_ticks
        while remaining > 0 and self.alive_counts[0] > 0 and self.alive_counts[1] > 0:
            self.tick += 1
            actor = self.choose_actor()
            if actor < 0:
                break
            self.global_timer_phase()
            if self.alive[actor]:
                self.actor_action(actor)
            remaining -= 1
        for shield in self.shields:
            self.metrics[shield[1]][M_SHIELD_REMAINING_END] += shield[3]

    def choose_actor(self) -> int:
        # LOOP-004 ladder (ruled 2026-07-16): accumulator, current Speed,
        # (Power Level dormant), Team A before B, formation order last resort
        # (lower formation rank acts first).
        total = 0.0
        actor = -1
        actor_acc = -1.0e100
        actor_speed = -1.0e100
        actor_team_priority = -1
        actor_rank = 99
        alive = self.alive
        acc = self.acc
        rank_list = self.formation_rank
        for idx in range(self.n):
            if not alive[idx]:
                continue
            spd = self.current_speed(idx)
            value = acc[idx] + spd
            acc[idx] = value
            total += spd
            priority = 1 if self.team[idx] == 0 else 0
            rank = rank_list[idx]
            if value > actor_acc or (
                value == actor_acc
                and (
                    spd > actor_speed
                    or (
                        spd == actor_speed
                        and (
                            priority > actor_team_priority
                            or (priority == actor_team_priority and rank < actor_rank)
                        )
                    )
                )
            ):
                actor = idx
                actor_acc = value
                actor_speed = spd
                actor_team_priority = priority
                actor_rank = rank
        if actor >= 0:
            acc[actor] -= total
        return actor

    def global_timer_phase(self):
        snapshot = list(self.effects)
        for effect in snapshot:
            if effect not in self.effects or effect[5] >= self.tick:
                continue
            kind = effect[0]
            source = effect[2]
            target = effect[3]
            if kind == E_DOT:
                # LOOP-011 (ruled 4a, 2026-07-16): applied effects do not
                # require a living caster; only the TARGET must be alive.
                if self.alive[target]:
                    actual = self.apply_damage_mult(source, target, DOT_MULT)
                    self.metrics[source][M_DOT_TICKS] += 1
                    self.metrics[source][M_DOT_DAMAGE] += actual
                if effect not in self.effects:
                    continue
                effect[4] -= 1
                if effect[4] <= 0:
                    self.remove_effect_obj(effect)
            elif kind == E_HOT:
                if self.alive[target]:
                    self.apply_heal(source, target, self.current_atk(source) * effect[8], True)
                if effect not in self.effects:
                    continue
                effect[4] -= 1
                if effect[4] <= 0:
                    self.remove_effect_obj(effect)
            elif kind == E_BUFF or kind == E_DEBUFF:
                effect[4] -= 1
                if effect[4] <= 0:
                    self.remove_effect_obj(effect)

        for shield in list(self.shields):
            if shield[5] < self.tick and shield[7] > 0 and shield[3] > 0:
                if self.alive[shield[2]]:
                    self.apply_heal(shield[1], shield[2], self.current_atk(shield[1]) * shield[7], True)
            if shield[6] >= 0 and shield[5] < self.tick:
                shield[6] -= 1
                if shield[6] <= 0:
                    self.metrics[shield[1]][M_SHIELD_EXPIRED] += shield[3]
                    try:
                        self.shields.remove(shield)
                    except ValueError:
                        pass

    def actor_action(self, actor: int):
        self.metrics[actor][M_ACTIONS] += 1
        cc = None
        taunt = None
        for effect in self.effects:
            if effect[3] != actor:
                continue
            if effect[0] == E_CC and cc is None:
                cc = effect
            elif effect[0] == E_TAUNT and taunt is None:
                taunt = effect
            if cc is not None and taunt is not None:
                break
        if cc is not None:
            # SKILL-013 + Cody ruling D (2026-07-17): the affected hero's own
            # turn occurred, so BOTH control durations tick even though CC
            # consumes the action. (The scan no longer stops at the CC, or the
            # taunt would be missed whenever it sits later in the list.)
            cc[4] -= 1
            self.metrics[actor][M_LOST_CC] += 1
            self.metrics[actor][M_COOLDOWN_FREEZES] += 1
            if cc[4] <= 0:
                self.remove_effect_obj(cc)
            if taunt is not None:
                taunt[4] -= 1
                if taunt[4] <= 0:
                    self.remove_effect_obj(taunt)
            return
        while taunt is not None:
            target = taunt[9]
            if target < 0 or not self.alive[target]:
                self.dead_taunter_events.append((self.tick, actor, target))
                self.remove_effect_obj(taunt)
                taunt = None
                for effect in self.effects:
                    if effect[3] == actor and effect[0] == E_TAUNT:
                        taunt = effect
                        break
                continue
            taunt[4] -= 1
            self.metrics[actor][M_COOLDOWN_FREEZES] += 1
            # TGT-017 (ruled 2026-07-18): the forced basic resolves a target via
            # the FORCED rule, so it is a target selection and a forced-rule use.
            self.metrics[actor][M_TARGETS_SELECTED] += 1
            self.metrics[actor][M_FORCED_TARGET_USES] += 1
            self.basic_attack(actor, target, True)
            self.metrics[target][M_TAUNT_FORCED_BASICS_CAUSED] += 1
            if taunt[4] <= 0:
                self.remove_effect_obj(taunt)
            return
        cds = self.cooldowns[actor]
        for i in range(3):
            if cds[i] > 0:
                cds[i] -= 1
        slot = self.choose_skill(actor)
        if slot < 0:
            target = self.default_target(actor)
            # TGT-017: basic attacks are default-targeting events too.
            self.metrics[actor][M_DEFAULT_TARGET_USES] += 1
            if target >= 0:
                self.metrics[actor][M_TARGETS_SELECTED] += 1
                self.basic_attack(actor, target, False)
            else:
                self.metrics[actor][M_INVALID_TARGET_ATTEMPTS] += 1
            return
        self.cast_skill(actor, slot)

    def choose_skill(self, actor: int) -> int:
        cds = self.cooldowns[actor]
        seq = self.seq[actor]
        for offset in range(3):
            idx = (seq + offset) % 3
            if cds[idx] <= 0:
                self.seq[actor] = (idx + 1) % 3
                return idx
        return -1

    def basic_attack(self, actor: int, target: int, forced: bool):
        self.metrics[actor][M_BASICS] += 1
        if forced:
            self.metrics[actor][M_FORCED_BASICS] += 1
        self.target_counts[actor][target] += 1
        self.apply_damage_mult(actor, target, 0.80)

    def cast_skill(self, actor: int, slot: int):
        skill = self.skills[actor][slot]
        key, cooldown, dmg_mult, dmg_type, target_rule = skill[0], skill[1], skill[2], skill[3], skill[4]
        self.skill_casts[actor][key] += 1
        self.cooldowns[actor][key] = cooldown
        if skill[23]:
            self.cast_pure_damage_skill(actor, dmg_mult, dmg_type, target_rule)
            return
        base = self.select_targets(actor, target_rule)
        # TGT-017 targeting metrics (ruled S2, 2026-07-16).
        self.metrics[actor][M_TARGETS_SELECTED] += len(base)
        if target_rule == TARGET_DEFAULT:
            self.metrics[actor][M_DEFAULT_TARGET_USES] += 1
        else:
            self.metrics[actor][M_CONDITIONAL_TARGET_USES] += 1
        if not base:
            self.metrics[actor][M_INVALID_TARGET_ATTEMPTS] += 1
        dmg_targets = self.expand_damage_targets(actor, base, dmg_type)
        if dmg_type == DMG_PARTIAL or dmg_type == DMG_FULL:
            self.metrics[actor][M_AOE_TARGET_COUNT] += len(dmg_targets)
        for target in dmg_targets:
            self.target_counts[actor][target] += 1
            self.apply_damage_mult(actor, target, dmg_mult)

        effects = base
        if target_rule == TARGET_ALL_ENEMIES:
            effects = self.enemies(actor)
        elif target_rule == TARGET_ALL_ALLIES:
            effects = self.allies(actor)
        if (dmg_type == DMG_PARTIAL or dmg_type == DMG_FULL) and (skill[17] or skill[9]):
            effects = dmg_targets

        if skill[5] > 0:
            amount = self.current_atk(actor) * skill[5]
            for target in effects:
                self.apply_heal(actor, target, amount, False)
        # EFF-001/DMG-008/MOD-019 (ruled 3a/16a, 2026-07-16): effect and
        # shield identity is module-scoped - module_id * 3 + skill slot.
        # `key` (the bare slot) remains for cooldowns and cast metrics only.
        sid = self.module_id[actor] * 3 + key
        if skill[21] > 0:
            # EFF-013 (ruled D15, 2026-07-16): store the per-tick MULT; the
            # heal recalculates from the caster's CURRENT ATK at tick time.
            per_tick = skill[21] / skill[22]
            for target in effects:
                self.add_effect(E_HOT, sid, actor, target, skill[22], value=per_tick)
        if skill[6]:
            for target in effects:
                value = (self.current_def(actor) if skill[6] == SHIELD_DEF else self.max_hp[actor]) * skill[7]
                linked_hot = skill[20] if skill[20] else 0.0
                linked_def = BUFF_PCT if skill[16] and skill[19] else 0.0
                self.apply_shield(actor, target, sid, value, skill[8], linked_hot, linked_def)
        if skill[9]:
            for target in effects:
                if self.team[target] != self.team[actor] and self.alive[target]:
                    self.add_effect(E_DOT, sid, actor, target, skill[10])
                    self.metrics[actor][M_DOT_APPLICATIONS] += 1
        if skill[17]:
            for target in effects:
                if self.team[target] != self.team[actor] and self.alive[target]:
                    self.add_effect(E_DEBUFF, sid, actor, target, skill[18], stat=STAT_DEF, pct=BUFF_PCT)
                    self.metrics[actor][M_DEBUFF_APPLICATIONS] += 1
        if skill[15]:
            for target in effects:
                if self.team[target] == self.team[actor] and self.alive[target]:
                    self.add_effect(E_BUFF, sid, actor, target, skill[18], stat=STAT_ATK, pct=BUFF_PCT)
                    self.metrics[actor][M_BUFF_APPLICATIONS] += 1
        if skill[16] and not skill[19]:
            for target in effects:
                if self.team[target] == self.team[actor] and self.alive[target]:
                    self.add_effect(E_BUFF, sid, actor, target, skill[18], stat=STAT_DEF, pct=BUFF_PCT)
                    self.metrics[actor][M_BUFF_APPLICATIONS] += 1
        if skill[11]:
            for target in effects:
                if self.team[target] != self.team[actor] and self.alive[target]:
                    for effect in list(self.effects):
                        if effect[0] == E_TAUNT and effect[3] == target and effect[1] == sid:
                            self.remove_effect_obj(effect)
                    self.add_effect(E_TAUNT, sid, actor, target, skill[12], taunter=actor)
                    self.metrics[actor][M_TAUNT_APPLICATIONS] += 1
        if skill[13]:
            for target in effects:
                if self.team[target] != self.team[actor] and self.alive[target]:
                    self.add_effect(E_CC, sid, actor, target, skill[14])
                    self.metrics[actor][M_CC_APPLICATIONS] += 1

    def cast_pure_damage_skill(self, actor: int, dmg_mult: float, dmg_type: int, target_rule: int):
        if dmg_type == DMG_NONE:
            return
        team = self.team[actor]
        # TGT-017 counters mirror the reference engine's generic cast path
        # exactly (selection counted before damage semantics are equivalent
        # because AoE hits each pre-selected target exactly once).
        if dmg_type == DMG_FULL and target_rule == TARGET_ALL_ENEMIES:
            hit = 0
            for target in range(self.n):
                if self.alive[target] and self.team[target] != team:
                    self.target_counts[actor][target] += 1
                    self.apply_damage_mult(actor, target, dmg_mult)
                    hit += 1
            self.metrics[actor][M_TARGETS_SELECTED] += hit
            self.metrics[actor][M_CONDITIONAL_TARGET_USES] += 1
            if hit == 0:
                self.metrics[actor][M_INVALID_TARGET_ATTEMPTS] += 1
            self.metrics[actor][M_AOE_TARGET_COUNT] += hit
            return
        if target_rule == TARGET_DEFAULT:
            target = self.default_target(actor)
        elif target_rule == TARGET_HIGH_ATK_ENEMY:
            target = self.best_enemy_current_atk(actor)
        elif target_rule == TARGET_HIGH_SPEED_ENEMY:
            target = self.best_enemy_speed(actor)
        elif target_rule == TARGET_LOW_HP_ENEMY:
            target = self.best_hp_pct(actor, enemy=True)
        else:
            base = self.select_targets(actor, target_rule)
            self.metrics[actor][M_TARGETS_SELECTED] += len(base)
            if target_rule == TARGET_DEFAULT:
                self.metrics[actor][M_DEFAULT_TARGET_USES] += 1
            else:
                self.metrics[actor][M_CONDITIONAL_TARGET_USES] += 1
            if not base:
                self.metrics[actor][M_INVALID_TARGET_ATTEMPTS] += 1
            dmg_targets = self.expand_damage_targets(actor, base, dmg_type)
            if dmg_type == DMG_PARTIAL or dmg_type == DMG_FULL:
                self.metrics[actor][M_AOE_TARGET_COUNT] += len(dmg_targets)
            for target in dmg_targets:
                self.target_counts[actor][target] += 1
                self.apply_damage_mult(actor, target, dmg_mult)
            return
        if target_rule == TARGET_DEFAULT:
            self.metrics[actor][M_DEFAULT_TARGET_USES] += 1
        else:
            self.metrics[actor][M_CONDITIONAL_TARGET_USES] += 1
        if target < 0:
            self.metrics[actor][M_INVALID_TARGET_ATTEMPTS] += 1
            return
        self.metrics[actor][M_TARGETS_SELECTED] += 1
        if dmg_type == DMG_SINGLE:
            self.target_counts[actor][target] += 1
            self.apply_damage_mult(actor, target, dmg_mult)
        elif dmg_type == DMG_PARTIAL:
            row = self.row[target]
            hit = 0
            for idx in range(self.n):
                if self.alive[idx] and self.team[idx] != team and self.row[idx] == row:
                    self.target_counts[actor][idx] += 1
                    self.apply_damage_mult(actor, idx, dmg_mult)
                    hit += 1
            self.metrics[actor][M_AOE_TARGET_COUNT] += hit

    def apply_shield(self, actor: int, target: int, key: int, value: float, duration: int, linked_hot: float, linked_def: float):
        for shield in list(self.shields):
            if shield[2] == target and shield[0] == key:
                # D6: caster-credited (the overwritten shield's caster).
                self.metrics[shield[1]][M_SHIELD_OVERWRITTEN] += shield[3]
                self.shields.remove(shield)
        self.shields.append([key, actor, target, value, value, self.tick, duration, linked_hot, linked_def])
        self.metrics[actor][M_SHIELD_CREATED] += value

    def apply_heal(self, actor: int, target: int, amount: float, hot: bool):
        if not self.alive[target]:
            return
        missing = self.max_hp[target] - self.hp[target]
        applied = amount if amount < missing else missing
        over = amount - applied if amount > applied else 0.0
        self.hp[target] += applied
        self.metrics[actor][M_HEALING_DONE] += applied
        self.metrics[actor][M_OVERHEALING] += over
        if hot:
            self.metrics[actor][M_HOT_HEALING] += applied

    def apply_damage_mult(self, actor: int, target: int, mult: float) -> float:
        raw_atk = self.current_atk(actor)
        return self.apply_raw_damage(actor, target, raw_atk * mult, raw_atk)

    def apply_raw_damage(self, actor: int, target: int, raw_damage: float, raw_atk: float) -> float:
        if not self.alive[target]:
            return 0.0
        raw_remaining = raw_damage
        shield_hit = 0.0
        for shield in list(self.shields):
            if shield[2] != target or raw_remaining <= 0:
                continue
            consumed = shield[3] if shield[3] < raw_remaining else raw_remaining
            shield[3] -= consumed
            raw_remaining -= consumed
            shield_hit += consumed
            # D6 (ruled 2026-07-16): caster-credited single absorption column.
            self.metrics[shield[1]][M_DAMAGE_ABSORBED_BY_SHIELD] += consumed
            if shield[3] <= 1e-9:
                self.shields.remove(shield)
        hp_damage = 0.0
        if raw_remaining > 1e-9:
            mitigated_overflow = 0.0
            if raw_atk > 1e-9:
                defense = self.current_def(target)
                eff = raw_atk - defense * 0.5
                floor = raw_atk * 0.10
                if eff < floor:
                    eff = floor
                mitigated_overflow = eff * (raw_remaining / raw_atk)
            hp_damage = mitigated_overflow
            if hp_damage > self.hp[target]:
                hp_damage = self.hp[target]
            self.hp[target] -= hp_damage
            # D6: DEF-prevented damage credits the defender.
            prevented = raw_remaining - mitigated_overflow
            if prevented > 0.0:
                self.metrics[target][M_DAMAGE_PREVENTED_BY_DEF] += prevented
        actual = shield_hit + hp_damage
        self.metrics[actor][M_DAMAGE_DEALT] += actual
        self.metrics[actor][M_HP_DAMAGE_DEALT] += hp_damage
        self.metrics[actor][M_SHIELD_DAMAGE_DEALT] += shield_hit
        self.metrics[target][M_DAMAGE_TAKEN] += hp_damage
        if self.hp[target] <= 1e-9 and self.alive[target]:
            self.alive[target] = 0
            self.alive_counts[self.team[target]] -= 1
            self.hp[target] = 0.0
            self.deaths.append((self.tick, target, actor))
            self.remove_effects_for_target(target)
            self.shields = [shield for shield in self.shields if shield[2] != target]
        return actual

    def enemies(self, actor: int) -> list[int]:
        team = self.team[actor]
        return [idx for idx in range(self.n) if self.alive[idx] and self.team[idx] != team]

    def allies(self, actor: int) -> list[int]:
        team = self.team[actor]
        return [idx for idx in range(self.n) if self.alive[idx] and self.team[idx] == team]

    def default_target(self, actor: int) -> int:
        actor_lane = self.lane[actor]
        team = self.team[actor]
        best = {}
        for idx in range(self.n):
            if self.alive[idx] and self.team[idx] != team:
                key = (self.row[idx], self.lane[idx])
                if key not in best:
                    best[key] = idx
        for row in (0, 1, 2):
            target = best.get((row, actor_lane))
            if target is not None:
                return target
            for lane in (0, 1, 2):
                target = best.get((row, lane))
                if target is not None:
                    return target
        return -1

    def select_targets(self, actor: int, rule: int) -> list[int]:
        if rule == TARGET_DEFAULT:
            target = self.default_target(actor)
            return [] if target < 0 else [target]
        if rule == TARGET_HIGH_ATK_ENEMY:
            target = self.best_enemy_current_atk(actor)
            return [] if target < 0 else [target]
        if rule == TARGET_HIGH_SPEED_ENEMY:
            target = self.best_enemy_speed(actor)
            return [] if target < 0 else [target]
        if rule == TARGET_LOW_HP_ENEMY:
            target = self.best_hp_pct(actor, enemy=True)
            return [] if target < 0 else [target]
        if rule == TARGET_LOW_HP_ALLY:
            target = self.best_hp_pct(actor, enemy=False)
            return [] if target < 0 else [target]
        if rule == TARGET_TWO_LOW_HP_ALLIES:
            return self.two_lowest_hp_allies(actor)
        if rule == TARGET_ALL_ALLIES:
            return self.allies(actor)
        if rule == TARGET_ALL_ENEMIES:
            return self.enemies(actor)
        if rule == TARGET_SELF:
            return [actor]
        return []

    def best_enemy_current_atk(self, actor: int) -> int:
        team = self.team[actor]
        best = -1
        best_value = -1.0e100
        best_row = 0
        best_lane = 0
        for idx in range(self.n):
            if not self.alive[idx] or self.team[idx] == team:
                continue
            value = self.current_atk(idx)
            row = self.row[idx]
            lane = self.lane[idx]
            if best < 0 or value > best_value or (value == best_value and (row < best_row or (row == best_row and lane < best_lane))):
                best = idx; best_value = value; best_row = row; best_lane = lane
        return best

    def best_enemy_speed(self, actor: int) -> int:
        team = self.team[actor]
        best = -1
        best_value = -1.0e100
        best_row = 0
        best_lane = 0
        for idx in range(self.n):
            if not self.alive[idx] or self.team[idx] == team:
                continue
            value = self.current_speed(idx)
            row = self.row[idx]
            lane = self.lane[idx]
            if best < 0 or value > best_value or (value == best_value and (row < best_row or (row == best_row and lane < best_lane))):
                best = idx; best_value = value; best_row = row; best_lane = lane
        return best

    def best_hp_pct(self, actor: int, enemy: bool) -> int:
        team = self.team[actor]
        best = -1
        best_value = 1.0e100
        best_row = 0
        best_lane = 0
        for idx in range(self.n):
            if not self.alive[idx] or ((self.team[idx] != team) != enemy):
                continue
            value = self.hp[idx] / self.max_hp[idx] if self.max_hp[idx] else 0.0
            row = self.row[idx]
            lane = self.lane[idx]
            if best < 0 or value < best_value or (value == best_value and (row < best_row or (row == best_row and lane < best_lane))):
                best = idx; best_value = value; best_row = row; best_lane = lane
        return best

    def two_lowest_hp_allies(self, actor: int) -> list[int]:
        team = self.team[actor]
        first = -1
        second = -1
        first_key = None
        second_key = None
        for idx in range(self.n):
            if not self.alive[idx] or self.team[idx] != team:
                continue
            key = (self.hp[idx] / self.max_hp[idx] if self.max_hp[idx] else 0.0, self.row[idx], self.lane[idx])
            if first < 0 or key < first_key:
                second = first
                second_key = first_key
                first = idx
                first_key = key
            elif second < 0 or key < second_key:
                second = idx
                second_key = key
        result = []
        if first >= 0:
            result.append(first)
        if second >= 0:
            result.append(second)
        return result

    def expand_damage_targets(self, actor: int, base: list[int], damage_type: int) -> list[int]:
        if damage_type == DMG_NONE or not base:
            return []
        if damage_type == DMG_SINGLE:
            return base[:1]
        if damage_type == DMG_FULL:
            return self.enemies(actor)
        if damage_type == DMG_PARTIAL:
            row = self.row[base[0]]
            team = self.team[actor]
            targets = []
            for idx in range(self.n):
                if self.alive[idx] and self.team[idx] != team and self.row[idx] == row:
                    targets.append(idx)
            return targets
        return []


def team_metric_totals(battle: OpcodeBattle, side: int) -> dict[str, int | float]:
    indexes = [idx for idx in range(battle.n) if battle.team[idx] == side]
    rows = {}
    metrics = battle.metrics
    for field in EXPORTED_METRIC_FIELDS:
        if field.startswith("skill_casts_"):
            slot = SKILL_KEY_ID[field.removeprefix("skill_casts_")]
            rows[field] = sum(battle.skill_casts[idx][slot] for idx in indexes)
        elif field == "target_events":
            rows[field] = sum(sum(battle.target_counts[idx]) for idx in indexes)
        elif field == "unique_targets":
            rows[field] = sum(sum(1 for value in battle.target_counts[idx] if value) for idx in indexes)
        elif field == "damage_prevented_total":
            # D6 derived: own shields' absorption + own DEF prevention.
            rows[field] = sum(metrics[idx][M_DAMAGE_ABSORBED_BY_SHIELD] + metrics[idx][M_DAMAGE_PREVENTED_BY_DEF] for idx in indexes)
        else:
            metric_idx = METRIC_FIELD_TO_INDEX[field]
            rows[field] = sum(metrics[idx][metric_idx] for idx in indexes)
    rows["death_count"] = sum(1 for _, target, _ in battle.deaths if battle.team[target] == side)
    return rows


def _rint2(value):
    from .binary_unit_metrics import rint_hundredths
    return rint_hundredths(value)


def side_metric_columns(battle: OpcodeBattle) -> dict[str, int | float]:
    columns = {}
    totals = {"A": team_metric_totals(battle, 0), "B": team_metric_totals(battle, 1)}
    for prefix, side in (("team_a", "A"), ("defender", DEFENDER_SIDE), ("team_b", "B"), ("attacker", ATTACKER_SIDE)):
        side_totals = totals[side]
        from .binary_unit_metrics import round_recorded_metric
        for field in SIDE_METRIC_FIELDS:
            columns[f"{prefix}_{field}"] = round_recorded_metric(side_totals[field], field)
    return columns


def interpret_result(battle: OpcodeBattle) -> dict[str, str | int | float]:
    alive_a = battle.alive_counts[0]
    alive_b = battle.alive_counts[1]
    if alive_a and alive_b:
        raw_outcome = "tick_cap_unresolved"
        raw_winner_side = ""
    elif alive_a:
        raw_outcome = "team_b_eliminated"
        raw_winner_side = "A"
    elif alive_b:
        raw_outcome = "team_a_eliminated"
        raw_winner_side = "B"
    else:
        raw_outcome = "mutual_elimination"
        raw_winner_side = ""
    arena_winner_side = "B" if raw_outcome == "team_a_eliminated" else "A"
    arena_outcome = "attacker_clear" if arena_winner_side == "B" else "defender_hold"
    team_a_hp = sum(battle.hp[idx] for idx in range(battle.n) if battle.alive[idx] and battle.team[idx] == 0)
    team_b_hp = sum(battle.hp[idx] for idx in range(battle.n) if battle.alive[idx] and battle.team[idx] == 1)
    max_hp_a = sum(battle.max_hp[idx] for idx in range(battle.n) if battle.team[idx] == 0)
    max_hp_b = sum(battle.max_hp[idx] for idx in range(battle.n) if battle.team[idx] == 1)
    return {
        "raw_outcome": raw_outcome,
        "raw_winner_side": raw_winner_side,
        "arena_outcome": arena_outcome,
        "arena_winner_side": arena_winner_side,
        "tick_cap_reached": int(raw_outcome == "tick_cap_unresolved"),
        "team_a_alive": alive_a,
        "team_b_alive": alive_b,
        "team_a_hp_remaining": _rint2(team_a_hp),
        "team_b_hp_remaining": _rint2(team_b_hp),
        # F7d: percentage of the side's total starting HP still standing.
        "team_a_hp_remaining_pct": round(team_a_hp / max_hp_a, 6) if max_hp_a else 0.0,
        "team_b_hp_remaining_pct": round(team_b_hp / max_hp_b, 6) if max_hp_b else 0.0,
    }


def opcode_battle_row(packet_name: str, battle_index: int, defender: OpcodeTeam, attacker: OpcodeTeam, config_hash: str, max_ticks: int) -> dict:
    battle = OpcodeBattle(defender, attacker)
    battle.run(max_ticks)
    result = interpret_result(battle)
    winner_side = result["raw_winner_side"]
    row = {
        "winner_team_id": defender.spec.team_id if winner_side == "A" else attacker.spec.team_id if winner_side == "B" else "",
        "packet_name": packet_name,
        "battle_index": battle_index,
        "team_a_id": defender.spec.team_id,
        "team_b_id": attacker.spec.team_id,
        "defender_team_id": defender.spec.team_id,
        "attacker_team_id": attacker.spec.team_id,
        "defender_side": DEFENDER_SIDE,
        "attacker_side": ATTACKER_SIDE,
        "team_a_modules": defender.spec.modules_label,
        "team_b_modules": attacker.spec.modules_label,
        "defender_modules": defender.spec.modules_label,
        "attacker_modules": attacker.spec.modules_label,
        "team_a_role_shell": defender.spec.role_shell,
        "team_b_role_shell": attacker.spec.role_shell,
        "tick_count": battle.tick,
        "config_hash": config_hash,
        **result,
        **side_metric_columns(battle),
    }
    return {field: row[field] for field in BATTLE_FIELDS}
