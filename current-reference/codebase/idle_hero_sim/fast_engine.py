from __future__ import annotations
from .crit import crit_factor
from contextlib import contextmanager
from .engine import hit_entry

from dataclasses import dataclass
from typing import Optional

from .config import BUFF_PCT, DOT_MULT
from .models import Metrics, Position, Skill, UnitTemplate

ROW_ORDER = ("front", "middle", "back")
LANE_ORDER = ("top", "middle", "bottom")
ROW_RANK = {row: idx for idx, row in enumerate(ROW_ORDER)}
LANE_RANK = {lane: idx for idx, lane in enumerate(LANE_ORDER)}


@dataclass(eq=False)
class FastEffect:
    kind: str
    source_skill_key: str
    source: int
    target: int
    duration: int
    created_tick: int
    stat: str = ""
    pct: float = 0.0
    value_per_tick: float = 0.0
    taunter: int = -1
    # EFF-016 storage fields (ruled W7, 2026-07-16): semantics land with the
    # first cleanse kit.
    can_be_cleansed: bool = True
    cleanse_category: str = ""


@dataclass(eq=False)
class FastShield:
    source_skill_key: str
    source: int
    target: int
    remaining: float
    initial: float
    created_tick: int
    duration: Optional[int]
    linked_hot_per_tick: float = 0.0
    linked_buff_stat: str = ""
    linked_buff_pct: float = 0.0


@dataclass(frozen=True)
class FastUnitView:
    engine: "FastBattleEngine"
    idx: int

    @property
    def id(self) -> str:
        return self.engine.ids[self.idx]

    @property
    def template(self) -> UnitTemplate:
        return self.engine.templates[self.idx]

    @property
    def team(self) -> str:
        return self.engine.teams[self.idx]

    @property
    def pos(self) -> Position:
        return self.engine.positions[self.idx]

    @property
    def hp(self) -> float:
        return self.engine.hp[self.idx]

    @property
    def accumulator(self) -> float:
        return self.engine.accumulator[self.idx]

    @property
    def alive(self) -> bool:
        return self.engine.alive[self.idx]

    @property
    def max_hp(self) -> float:
        return self.engine.max_hp[self.idx]

    @property
    def base_atk(self) -> float:
        return self.engine.base_atk[self.idx]

    @property
    def base_def(self) -> float:
        return self.engine.base_def[self.idx]

    @property
    def speed(self) -> float:
        return self.engine.base_speed[self.idx]

    @property
    def role(self) -> str:
        return self.engine.roles[self.idx]

    @property
    def module(self) -> str:
        return self.engine.modules[self.idx]


class FastBattleEngine:
    """Generic indexed reference path, using current shared combat rules."""

    def __init__(self, unit_specs: list[tuple[str, UnitTemplate, str, Position]], include_self_as_ally: bool = True, crit=None):
        self.crit = crit
        self.include_self_as_ally = include_self_as_ally
        self.tick = 0
        self.metrics = Metrics()
        self.ids = [uid for uid, _, _, _ in unit_specs]
        self.id_to_idx = {uid: idx for idx, uid in enumerate(self.ids)}
        self.templates = [template for _, template, _, _ in unit_specs]
        self.teams = [team for _, _, team, _ in unit_specs]
        self.positions = [pos for _, _, _, pos in unit_specs]
        # TGT-015 formation rank (front top=0 .. back bottom=8) for the
        # LOOP-004 last-resort actor tie-break.
        _row_rank = {"front": 0, "middle": 1, "back": 2}
        _lane_rank = {"top": 0, "middle": 1, "bottom": 2}
        self.formation_rank = [
            _row_rank[pos.row] * 3 + _lane_rank[pos.lane] for pos in self.positions
        ]
        self.modules = [template.module for template in self.templates]
        self.roles = [template.role for template in self.templates]
        self.max_hp = [template.hp for template in self.templates]
        self.hp = [template.hp for template in self.templates]
        self.base_atk = [template.atk for template in self.templates]
        self.base_def = [template.defense for template in self.templates]
        self.base_speed = [template.speed for template in self.templates]
        self.alive = [True for _ in unit_specs]
        self.accumulator = [0.0 for _ in unit_specs]
        self.skills = [template.skills for template in self.templates]
        self.cooldowns = [{skill.key: 0 for skill in template.skills} for template in self.templates]
        self.sequence_index = [0 for _ in unit_specs]
        self.atk_pct_mod = [0.0 for _ in unit_specs]
        self.def_pct_mod = [0.0 for _ in unit_specs]
        self.crit_mod = [0.0] * len(self.ids)
        self.crit_damage_mod = [0.0] * len(self.ids)
        self.speed_mod = [0.0] * len(self.ids)
        self.effects: list[FastEffect] = []
        self.shields: list[FastShield] = []
        self.alive_team_counts = {"A": self.teams.count("A"), "B": self.teams.count("B")}
        self.side_unit_ids = {
            "A": [uid for uid, team in zip(self.ids, self.teams) if team == "A"],
            "B": [uid for uid, team in zip(self.ids, self.teams) if team == "B"],
        }
        self.units = [FastUnitView(self, idx) for idx in range(len(unit_specs))]
        for uid in self.ids:
            self.metrics.actions[uid] = 0
            self.metrics.basics[uid] = 0
            self.metrics.forced_basics[uid] = 0
            self.metrics.lost_actions_cc[uid] = 0
            self.metrics.cooldown_freezes[uid] = 0
            self.metrics.damage_dealt[uid] = 0
            self.metrics.hp_damage_dealt[uid] = 0
            self.metrics.shield_damage_dealt[uid] = 0
            self.metrics.damage_taken[uid] = 0
            self.metrics.healing_done[uid] = 0
            self.metrics.overhealing[uid] = 0
            self.metrics.hot_healing[uid] = 0
            self.metrics.shield_created[uid] = 0
            self.metrics.damage_absorbed_by_shield[uid] = 0
            self.metrics.shield_expired[uid] = 0
            self.metrics.shield_overwritten[uid] = 0
            self.metrics.shield_remaining_end[uid] = 0
            self.metrics.damage_prevented_by_def[uid] = 0
            self.metrics.targets_selected[uid] = 0
            self.metrics.default_target_uses[uid] = 0
            self.metrics.conditional_target_uses[uid] = 0
            self.metrics.aoe_target_count[uid] = 0
            self.metrics.invalid_target_attempts[uid] = 0
            self.metrics.forced_target_uses[uid] = 0
            self.metrics.dot_applications[uid] = 0
            self.metrics.dot_ticks[uid] = 0
            self.metrics.dot_damage[uid] = 0
            self.metrics.buff_applications[uid] = 0
            self.metrics.debuff_applications[uid] = 0
            self.metrics.taunt_applications[uid] = 0
            self.metrics.taunt_forced_basics_caused[uid] = 0
            self.metrics.cc_applications[uid] = 0
            self.metrics.skill_casts[uid] = {"s1": 0, "s2": 0, "ult": 0}

    def get_unit(self, uid: str) -> Optional[FastUnitView]:
        idx = self.id_to_idx.get(uid)
        return None if idx is None else self.units[idx]

    def living_indexes(self) -> list[int]:
        return [idx for idx, alive in enumerate(self.alive) if alive]

    def current_speed_idx(self,idx):
        pct=self.speed_mod[idx]
        return max(self.base_speed[idx]*.10,self.base_speed[idx]*(1.+pct))
    def current_crit_damage_bonus(self,idx):
        return self.crit_damage_mod[idx]
    def current_crit_bonus(self,idx):
        return self.crit_mod[idx]
    def current_atk_idx(self,idx):
        pct=self.atk_pct_mod[idx]
        return max(self.base_atk[idx]*.10,self.base_atk[idx]*(1.+pct))
    def current_def_idx(self,idx):
        pct=self.def_pct_mod[idx]
        if getattr(self,'_hit_capture_def',False):return pct
        group=getattr(self,'_hit',None)
        if group is not None and idx in group['defense']:pct=group['defense'][idx]
        for shield in self.shields:
            if shield.target==idx and shield.linked_buff_stat=='DEF' and shield.remaining>0:
                pct+=shield.linked_buff_pct
        return max(0.,self.base_def[idx]*(1.+pct))

    def add_effect(self, effect: FastEffect):
        if effect.kind=='debuff':
            for old in self.effects:
                if old.kind==effect.kind and old.source_skill_key==effect.source_skill_key and old.source==effect.source and old.target==effect.target and old.stat==effect.stat:
                    old.duration=effect.duration;old.created_tick=effect.created_tick
                    return
        self.effects.append(effect)
        if effect.stat == "CRIT_DMG" and effect.kind in ("buff","debuff"): self.crit_damage_mod[effect.target] += effect.pct if effect.kind == "buff" else -effect.pct
        if effect.stat == "Speed" and effect.kind in ("buff","debuff"): self.speed_mod[effect.target] += effect.pct if effect.kind == "buff" else -effect.pct
        if effect.kind == "buff":
            if effect.stat == "ATK":
                self.atk_pct_mod[effect.target] += effect.pct
            elif effect.stat == "DEF":
                self.def_pct_mod[effect.target] += effect.pct
            elif effect.stat == "CRIT":
                self.crit_mod[effect.target] += effect.pct
        elif effect.kind == "debuff":
            if effect.stat == "ATK":
                self.atk_pct_mod[effect.target] -= effect.pct
            elif effect.stat == "DEF":
                self.def_pct_mod[effect.target] -= effect.pct
            elif effect.stat == "CRIT":
                self.crit_mod[effect.target] -= effect.pct

    def remove_effect(self, effect: FastEffect):
        try:
            self.effects.remove(effect)
        except ValueError:
            return
        if effect.stat == "CRIT_DMG" and effect.kind in ("buff","debuff"): self.crit_damage_mod[effect.target] -= effect.pct if effect.kind == "buff" else -effect.pct
        if effect.stat == "Speed" and effect.kind in ("buff","debuff"): self.speed_mod[effect.target] -= effect.pct if effect.kind == "buff" else -effect.pct
        if effect.kind == "buff":
            if effect.stat == "ATK":
                self.atk_pct_mod[effect.target] -= effect.pct
            elif effect.stat == "DEF":
                self.def_pct_mod[effect.target] -= effect.pct
            elif effect.stat == "CRIT":
                self.crit_mod[effect.target] -= effect.pct
        elif effect.kind == "debuff":
            if effect.stat == "ATK":
                self.atk_pct_mod[effect.target] += effect.pct
            elif effect.stat == "DEF":
                self.def_pct_mod[effect.target] += effect.pct
            elif effect.stat == "CRIT":
                self.crit_mod[effect.target] += effect.pct
        # EFF-006 / TGT-013: rebuild live sums; subtraction can break exact ties.
        caches = {'ATK':self.atk_pct_mod, 'DEF':self.def_pct_mod, 'CRIT':self.crit_mod,
                  'Speed':self.speed_mod, 'CRIT_DMG':self.crit_damage_mod}
        if effect.stat in caches:
            caches[effect.stat][effect.target] = sum(e.pct if e.kind == 'buff' else -e.pct
                for e in self.effects if e.target == effect.target and e.stat == effect.stat and e.kind in ('buff','debuff'))

    def remove_effects_for_target(self,target):
        for effect in list(self.effects):
            if effect.target==target or effect.source==target:self.remove_effect(effect)

    def current_atk(self, unit: FastUnitView) -> float:
        return self.current_atk_idx(unit.idx)

    def current_def(self, unit: FastUnitView) -> float:
        return self.current_def_idx(unit.idx)

    def effective_atk_idx(self, attacker: int, defender: int) -> float:
        atk = self.current_atk_idx(attacker)
        defense = self.current_def_idx(defender)
        return max(atk - defense * 0.5, atk * 0.10)

    def choose_actor(self) -> Optional[int]:
        # LOOP-004 ladder (ruled 2026-07-16): accumulator, current Speed,
        # (Power Level dormant), Team A before B, formation order last resort
        # (lower formation rank acts first).
        total_speed = 0.0
        actor = -1
        actor_acc = -1.0e100
        actor_speed = -1.0e100
        actor_team_priority = -1
        actor_rank = 99
        for idx, is_alive in enumerate(self.alive):
            if not is_alive:
                continue
            speed = self.current_speed_idx(idx)
            acc = self.accumulator[idx] + speed
            self.accumulator[idx] = acc
            total_speed += speed
            team_priority = 1 if self.teams[idx] == "A" else 0
            rank = self.formation_rank[idx]
            if acc > actor_acc or (
                acc == actor_acc
                and (
                    speed > actor_speed
                    or (
                        speed == actor_speed
                        and (
                            team_priority > actor_team_priority
                            or (team_priority == actor_team_priority and rank < actor_rank)
                        )
                    )
                )
            ):
                actor = idx
                actor_acc = acc
                actor_speed = speed
                actor_team_priority = team_priority
                actor_rank = rank
        if actor < 0:
            return None
        self.accumulator[actor] -= total_speed
        return actor

    def tick_once(self) -> Optional[int]:
        self.tick += 1
        actor = self.choose_actor()
        if actor is None:
            return None
        self.global_timer_phase(actor)
        if self.alive[actor]:
            self.actor_action_phase(actor)
        return actor

    def run(self, max_ticks: int = 500) -> Metrics:
        remaining = max_ticks
        while remaining > 0:
            if self.alive_team_counts.get("A", 0) <= 0 or self.alive_team_counts.get("B", 0) <= 0:
                break
            self.tick_once()
            remaining -= 1
        for shield in self.shields:
            self.metrics.inc(self.metrics.shield_remaining_end, self.ids[shield.source], shield.remaining)
        return self.metrics

    def global_timer_phase(self, actor: int):
        for effect in list(self.effects):
            if effect not in self.effects: continue  # TIME-001: earlier events may remove snapshotted effects.
            # TIME-001: source death ends effects; caster clocks ignore other actors.
            if not self.alive[effect.source]:
                self.remove_effect(effect)
                continue
            if effect.kind in ("dot", "hot", "buff", "debuff") and effect.source != actor:
                continue
            if effect.created_tick >= self.tick:
                continue
            if effect.kind == "dot":
                # TIME-001 supersedes old LOOP-011 caster-death persistence.
                if self.alive[effect.target]:
                    mult = DOT_MULT
                    actual = self.apply_damage_multiplier(effect.source, effect.target, mult, "dot")
                    source_id = self.ids[effect.source]
                    dot_ticks = self.metrics.dot_ticks
                    dot_damage = self.metrics.dot_damage
                    dot_ticks[source_id] += 1
                    dot_damage[source_id] += actual
                if effect not in self.effects:
                    continue
                effect.duration -= 1
                if effect.duration <= 0:
                    self.remove_effect(effect)
            elif effect.kind == "hot":
                if self.alive[effect.target]:
                    self.apply_heal(effect.source, effect.target, self.current_atk_idx(effect.source) * effect.value_per_tick, is_hot=True)
                if effect not in self.effects:
                    continue
                effect.duration -= 1
                if effect.duration <= 0:
                    self.remove_effect(effect)
            elif effect.kind in ("buff", "debuff"):
                if effect not in self.effects: continue
                if effect not in self.effects:
                    continue
                effect.duration -= 1
                if effect.duration <= 0:
                    self.remove_effect(effect)

        for shield in list(self.shields):
            if not self.alive[shield.source]:
                if shield in self.shields: self.shields.remove(shield)
                continue
            if shield.source == actor and shield.created_tick < self.tick and shield.linked_hot_per_tick > 0 and shield.remaining > 0:
                if self.alive[shield.target]:
                    self.apply_heal(shield.source, shield.target, self.current_atk_idx(shield.source) * shield.linked_hot_per_tick, is_hot=True)
            if shield.source == actor and shield.duration is not None and shield.created_tick < self.tick:
                shield.duration -= 1
                if shield.duration <= 0:
                    source_id = self.ids[shield.source]
                    shield_expired = self.metrics.shield_expired
                    shield_expired[source_id] += shield.remaining
                    try:
                        self.shields.remove(shield)
                    except ValueError:
                        pass

    def control_snapshot(self, actor):
        # CTRL-001: identity snapshot excludes controls created during a forced hit.
        return [effect for effect in self.effects if effect.target == actor and effect.kind in ('cc','taunt')]

    def tick_control_timers(self, actor, snapshot=None):
        # CTRL-001: all concurrent CC/taunt clocks spend the same affected turn.
        for effect in self.control_snapshot(actor) if snapshot is None else snapshot:
            if any(current is effect for current in self.effects):
                effect.duration -= 1
                if effect.duration <= 0: self.remove_effect(effect)

    def cc_immune(self,target):
        return self.debuff_immune(target) or any(e.kind=='buff' and e.stat=='CC_IMMUNE' and e.target==target for e in self.effects)
    def debuff_immune(self,target):
        return any(e.kind=='buff' and e.stat=='IMMUNE' and e.target==target for e in self.effects)

    def actor_action_phase(self, actor: int):
        actor_id = self.ids[actor]
        actions = self.metrics.actions
        if not self.alive[actor]:return
        actions[actor_id] += 1
        cc = None
        taunt = None
        for effect in self.effects:
            if effect.target != actor:
                continue
            if effect.kind == "cc" and cc is None:
                cc = effect
            elif effect.kind == "taunt" and taunt is None:
                taunt = effect
            if cc is not None and taunt is not None:
                break
        if cc is not None:
            self.metrics.lost_actions_cc[actor_id] += 1
            self.metrics.cooldown_freezes[actor_id] += 1
            self.tick_control_timers(actor)
            return

        while taunt is not None:
            target = taunt.taunter
            if target < 0 or not self.alive[target]:
                # Dead-taunter rule (LOOP-008/TGT-003, Cody ruling; ported
                # from fast_opcode_core per ruling 14a, 2026-07-16): the taunt
                # is removed and the actor proceeds under normal action rules.
                self.remove_effect(taunt)
                taunt = None
                for effect in self.effects:
                    if effect.target == actor and effect.kind == "taunt":
                        taunt = effect
                        break
                continue
            controls = self.control_snapshot(actor)
            cooldown_freezes = self.metrics.cooldown_freezes
            cooldown_freezes[actor_id] += 1
            # TGT-017 (ruled 2026-07-18): the forced basic resolves a target via
            # the FORCED rule, so it is a target selection and a forced-rule use.
            self.metrics.targets_selected[actor_id] += 1
            self.metrics.forced_target_uses[actor_id] += 1
            self.basic_attack(actor,target,True)
            target_id = self.ids[target]
            caused = self.metrics.taunt_forced_basics_caused
            caused[target_id] += 1
            self.tick_control_timers(actor, controls)
            return

        for key in self.cooldowns[actor]:
            if self.cooldowns[actor][key] > 0:
                self.cooldowns[actor][key] -= 1
        skill = self.choose_skill(actor)
        if skill is None:
            targets = self.select_targets(actor, "default")
            # TGT-017: basic attacks are default-targeting events too.
            actor_id = self.ids[actor]
            self.metrics.targets_selected[actor_id] += len(targets)
            self.metrics.default_target_uses[actor_id] += 1
            if not targets:
                self.metrics.invalid_target_attempts[actor_id] += 1
            if targets:
                self.basic_attack(actor,targets[0],False)
            return
        self.cast_skill(actor,skill)

    def active_effect(self, target: int, kind: str) -> Optional[FastEffect]:
        for effect in self.effects:
            if effect.kind == kind and effect.target == target:
                return effect
        return None

    def choose_skill(self, actor: int) -> Optional[Skill]:
        ordered = self.skills[actor]
        for offset in range(len(ordered)):
            idx = (self.sequence_index[actor] + offset) % len(ordered)
            skill = ordered[idx]
            if self.cooldowns[actor].get(skill.key, 0) <= 0:
                self.sequence_index[actor] = (idx + 1) % len(ordered)
                return skill
        return None

    def basic_attack(self,actor,target,forced=False):
        self.metrics.basics[self.ids[actor]]+=1
        if forced:self.metrics.forced_basics[self.ids[actor]]+=1
        self.record_target(actor,target)
        self.apply_damage_multiplier(actor,target,.80,source='basic')

    def cast_skill(self, actor: int, skill: Skill):
        actor_id = self.ids[actor]
        actor_skill_casts = self.metrics.skill_casts[actor_id]
        actor_skill_casts[skill.key] += 1
        self.cooldowns[actor][skill.key] = skill.cooldown
        base_targets = self.select_targets(actor, skill.target_rule)
        # TGT-017 targeting metrics (ruled S2, 2026-07-16).
        self.metrics.targets_selected[actor_id] += len(base_targets)
        if skill.target_rule == "default":
            self.metrics.default_target_uses[actor_id] += 1
        else:
            self.metrics.conditional_target_uses[actor_id] += 1
        if not base_targets:
            self.metrics.invalid_target_attempts[actor_id] += 1
        dmg_targets = self.expand_damage_targets(actor, base_targets, skill.damage_type)
        if skill.damage_type in ("partial_aoe", "full_aoe"):
            self.metrics.aoe_target_count[actor_id] += len(dmg_targets)
        with self.hit_group():
            for target in dmg_targets:
                self.record_target(actor, target)
                self.apply_damage_multiplier(actor, target, skill.damage_mult, skill.key)

        effect_targets = base_targets
        if skill.target_rule == "all_enemies":
            effect_targets = self.enemies_of(actor)
        elif skill.target_rule == "all_allies":
            effect_targets = self.allies_of(actor, include_self=self.include_self_as_ally)
        if skill.damage_type in ("partial_aoe", "full_aoe") and (skill.def_debuff or skill.applies_dot):
            effect_targets = dmg_targets

        if skill.heal_mult > 0:
            for target in effect_targets:
                self.apply_heal(actor, target, self.current_atk_idx(actor) * skill.heal_mult, is_hot=False)
        if skill.hot_total_mult > 0:
            # EFF-013 (ruled D15, 2026-07-16): store the per-tick MULT; the
            # heal recalculates from the caster's CURRENT ATK at tick time.
            per_tick = skill.hot_total_mult / skill.hot_duration
            for target in effect_targets:
                self.add_effect(FastEffect("hot", f"{self.modules[actor]}|{skill.key}", actor, target, skill.hot_duration, self.tick, value_per_tick=per_tick))
        if skill.shield_kind:
            for target in effect_targets:
                value = (self.current_def_idx(actor) if skill.shield_kind == "def" else self.max_hp[actor]) * skill.shield_mult
                linked_hot = skill.linked_hot_per_tick_mult if skill.linked_hot_per_tick_mult else 0.0
                linked_stat = "DEF" if skill.def_buff and skill.buff_linked_to_shield else ""
                linked_pct = BUFF_PCT if linked_stat else 0.0
                self.apply_shield(actor, target, skill.key, value, skill.shield_duration, linked_hot, linked_stat, linked_pct)
        if skill.applies_dot:
            for target in effect_targets:
                if self.teams[target] != self.teams[actor] and self.alive[target]:
                    if not self.debuff_immune(target):
                        self.add_effect(FastEffect("dot", f"{self.modules[actor]}|{skill.key}", actor, target, skill.dot_duration, self.tick))
                        dot_applications = self.metrics.dot_applications
                        dot_applications[actor_id] += 1
        if skill.def_debuff:
            for target in effect_targets:
                if self.teams[target] != self.teams[actor] and self.alive[target]:
                    if not self.debuff_immune(target):
                        self.add_effect(FastEffect("debuff", f"{self.modules[actor]}|{skill.key}", actor, target, skill.buff_duration or 5, self.tick, stat="DEF", pct=BUFF_PCT))
                        debuff_applications = self.metrics.debuff_applications
                        debuff_applications[actor_id] += 1
        if skill.atk_buff:
            for target in effect_targets:
                if self.teams[target] == self.teams[actor] and self.alive[target]:
                    self.add_effect(FastEffect("buff", f"{self.modules[actor]}|{skill.key}", actor, target, skill.buff_duration or 5, self.tick, stat="ATK", pct=BUFF_PCT))
                    buff_applications = self.metrics.buff_applications
                    buff_applications[actor_id] += 1
        if skill.def_buff and not skill.buff_linked_to_shield:
            for target in effect_targets:
                if self.teams[target] == self.teams[actor] and self.alive[target]:
                    self.add_effect(FastEffect("buff", f"{self.modules[actor]}|{skill.key}", actor, target, skill.buff_duration or 5, self.tick, stat="DEF", pct=BUFF_PCT))
                    buff_applications = self.metrics.buff_applications
                    buff_applications[actor_id] += 1
        if skill.applies_taunt:
            for target in effect_targets:
                if self.teams[target] != self.teams[actor] and self.alive[target] and not self.cc_immune(target):
                    # EFF-001 (ruled 16a): module-scoped taunt identity - same
                    # skill refreshes; different modules' taunts coexist.
                    sid = f"{self.modules[actor]}|{skill.key}"
                    for effect in list(self.effects):
                        if effect.kind == "taunt" and effect.target == target and effect.source_skill_key == sid:
                            self.remove_effect(effect)
                    self.add_effect(FastEffect("taunt", sid, actor, target, skill.taunt_duration, self.tick, taunter=actor))
                    taunt_applications = self.metrics.taunt_applications
                    taunt_applications[actor_id] += 1
        if skill.applies_cc:
            for target in effect_targets:
                if self.teams[target] != self.teams[actor] and self.alive[target] and not self.cc_immune(target):
                    self.add_effect(FastEffect("cc", f"{self.modules[actor]}|{skill.key}", actor, target, skill.cc_duration, self.tick))
                    cc_applications = self.metrics.cc_applications
                    cc_applications[actor_id] += 1

    def apply_shield(
        self,
        actor: int,
        target: int,
        skill_key: str,
        value: float,
        duration: Optional[int],
        linked_hot: float = 0.0,
        linked_buff_stat: str = "",
        linked_buff_pct: float = 0.0,
    ):
        # DMG-008/MOD-019 (ruled 3a/16a, 2026-07-16): shield identity is the
        # (module, skill slot) pair - same skill re-cast overwrites its own;
        # DIFFERENT skills' shields coexist.
        scoped_key = f"{self.modules[actor]}|{skill_key}"
        for shield in list(self.shields):
            if shield.target == target and shield.source_skill_key == scoped_key:
                # D6: caster-credited (the overwritten shield's caster).
                source_id = self.ids[shield.source]
                shield_overwritten = self.metrics.shield_overwritten
                shield_overwritten[source_id] += shield.remaining
                self.shields.remove(shield)
        self.shields.append(FastShield(scoped_key, actor, target, value, value, self.tick, duration, linked_hot, linked_buff_stat, linked_buff_pct))
        actor_id = self.ids[actor]
        shield_created = self.metrics.shield_created
        shield_created[actor_id] += value

    def apply_heal(self, actor: int, target: int, amount: float, is_hot: bool = False, can_crit=True):
        if not self.alive[target]:
            return
        # CRIT-001: independent direct/periodic heal before missing-HP cap.
        from .crit import crit_factor
        if can_crit: amount *= crit_factor(self.crit, actor, True, self.current_crit_bonus(actor), self.current_crit_damage_bonus(actor))
        missing = self.max_hp[target] - self.hp[target]
        applied = min(amount, missing)
        over = max(0.0, amount - applied)
        self.hp[target] += applied
        actor_id = self.ids[actor]
        healing_done = self.metrics.healing_done
        overhealing = self.metrics.overhealing
        healing_done[actor_id] += applied
        overhealing[actor_id] += over
        if is_hot:
            hot_healing = self.metrics.hot_healing
            hot_healing[actor_id] += applied

    @contextmanager
    def hit_group(self):
        current=getattr(self,'_hit',None)
        if current is not None:
            yield current
            return
        self._hit_capture_def=True
        defenses={i:self.current_def_idx(i) for i in self.living_indexes()}
        self._hit_capture_def=False
        group={'defense':defenses,'pieces':[],'actual':0.}
        self._hit=group
        try:
            yield group
            self.hit_finish(group)
        finally:self._hit=None

    def hit_finish(self,group):
        pieces=group['pieces']
        if not pieces:return
        targets={};sources={}
        for p in pieces:targets[p['target']]=p['target'];sources[p['target']]=p['actor']
        available={key:self.hp[target] for key,target in targets.items()}
        for p in pieces:
            actor=p['actor'];target=p['target'];hp_damage=min(available[target],p['incoming'])
            available[target]-=hp_damage;p['actual']=hp_damage+p['shield']
            self.metrics.damage_dealt[self.ids[actor]]+=hp_damage+p['shield']
            self.metrics.hp_damage_dealt[self.ids[actor]]+=hp_damage
            self.metrics.shield_damage_dealt[self.ids[actor]]+=p['shield']
            self.metrics.damage_taken[self.ids[target]]+=hp_damage
        for target,remaining in available.items():self.hp[target]=remaining
        dead=[target for target,value in available.items() if value<=1e-9 and self.alive[target]]
        for target in dead:
            self.alive[target]=False;self.hp[target]=0.
            self.alive_team_counts[self.teams[target]]-=1
            self.metrics.deaths.append({'tick':self.tick,'unit':self.ids[target],'source':self.ids[sources[target]]})
        for target in dead:
            self.remove_effects_for_target(target)
            self.shields[:]=[s for s in self.shields if s.target!=target and s.source!=target]
        self._hit=None
        group['actual']=sum(p['actual'] for p in pieces)

    @hit_entry
    def apply_damage_multiplier(self,actor,target,multiplier,source):
        if not self.alive[target]:return 0.
        raw_atk=self.current_atk_idx(actor)
        raw=raw_atk*multiplier*crit_factor(self.crit,actor,False,self.current_crit_bonus(actor),self.current_crit_damage_bonus(actor))
        return self.apply_raw_damage(actor,target,raw,source,raw_atk=raw_atk)

    @hit_entry
    def apply_raw_damage(self,actor,target,raw_damage,source,raw_atk=None):
        if not self.alive[target]:return 0.
        raw_remaining=raw_damage;shield_hit=0.
        for shield in list(self.shields):
            if shield.target!=target or raw_remaining<=0:continue
            consumed=min(shield.remaining,raw_remaining)
            shield.remaining-=consumed;raw_remaining-=consumed;shield_hit+=consumed
            self.metrics.damage_absorbed_by_shield[self.ids[shield.source]]+=consumed
            if shield.remaining<1e-9:self.shields.remove(shield)
        incoming=0.
        if raw_remaining>=1e-9:
            if raw_atk is None:raw_atk=self.current_atk_idx(actor)
            mitigated=0.
            if raw_atk>0.:
                effective=max(raw_atk-self.current_def_idx(target)*.5,raw_atk*.10)
                mitigated=effective*(raw_remaining/raw_atk)
            incoming=mitigated
            self.metrics.damage_prevented_by_def[self.ids[target]]+=max(0.,raw_remaining-mitigated)
        self._hit['pieces'].append(dict(actor=actor,target=target,incoming=incoming,shield=shield_hit,actual=0.))
        return 0.

    def record_target(self, actor: int, target: int):
        actor_id = self.ids[actor]
        target_id = self.ids[target]
        target_counts = self.metrics.target_counts
        actor_counts = target_counts.get(actor_id)
        if actor_counts is None:
            actor_counts = {}
            target_counts[actor_id] = actor_counts
        actor_counts[target_id] = actor_counts.get(target_id, 0) + 1

    def enemies_of(self, actor: int) -> list[int]:
        team = self.teams[actor]
        return [idx for idx, alive in enumerate(self.alive) if alive and self.teams[idx] != team]

    def allies_of(self, actor: int, include_self: bool = True) -> list[int]:
        team = self.teams[actor]
        return [idx for idx, alive in enumerate(self.alive) if alive and self.teams[idx] == team and (include_self or idx != actor)]

    def hp_pct(self, idx: int) -> float:
        return self.hp[idx] / self.max_hp[idx] if self.max_hp[idx] else 0.0

    def default_target(self, actor: int, transformed=False) -> list[int]:
        actor_lane = self.positions[actor].lane
        best_by_row_lane: dict[tuple[str, str], int] = {}
        team = self.teams[actor]
        for idx, alive in enumerate(self.alive):
            if alive and self.teams[idx] != team:
                pos = self.positions[idx]
                key = (pos.row, pos.lane)
                if key not in best_by_row_lane:
                    best_by_row_lane[key] = idx
        for row in ROW_ORDER:
            same_lane = best_by_row_lane.get((row, actor_lane))
            if same_lane is not None:
                return [same_lane]
            for lane in LANE_ORDER:
                target = best_by_row_lane.get((row, lane))
                if target is not None:
                    return [target]
        return []

    def select_targets(self, actor: int, rule: str) -> list[int]:
        if rule == 'two_lowest_actual_hp_allies':
            return sorted(self.allies_of(actor,include_self=True),key=lambda i:(self.hp[i],self.formation_rank[i]))[:2]
        if rule == 'two_highest_atk_enemies':
            return sorted(self.enemies_of(actor),key=lambda i:(-self.current_atk_idx(i),self.formation_rank[i]))[:2]
        if rule in ('highest_atk_ally', 'two_highest_atk_allies', 'three_highest_atk_allies'):
            return sorted(self.allies_of(actor,include_self=True),key=lambda i:(-self.current_atk_idx(i),self.formation_rank[i]))[:1 if rule == 'highest_atk_ally' else 3 if rule == 'three_highest_atk_allies' else 2]
        if rule == "default":
            return self.default_target(actor)
        if rule == "highest_atk_enemy":
            best = self.best_enemy(actor, lambda idx: self.current_atk_idx(idx), high=True)
            return [] if best is None else [best]
        if rule == "highest_speed_enemy":
            best = self.best_enemy(actor, self.current_speed_idx, high=True)
            return [] if best is None else [best]
        if rule == "lowest_hp_enemy":
            best = self.best_enemy(actor, self.hp_pct, high=False)
            return [] if best is None else [best]
        if rule == "lowest_hp_ally":
            best = self.best_ally(actor, self.hp_pct, high=False)
            return [] if best is None else [best]
        if rule == "two_lowest_hp_allies":
            return self.two_lowest_hp_allies(actor)
        if rule == "all_allies":
            return self.allies_of(actor, include_self=self.include_self_as_ally)
        if rule == "all_enemies":
            return self.enemies_of(actor)
        if rule == "self":
            return [actor]
        raise ValueError(f"Unknown target rule: {rule}")

    def best_enemy(self, actor: int, value_func, high: bool) -> Optional[int]:
        team = self.teams[actor]
        best = None
        best_value = None
        best_row = 0
        best_lane = 0
        for idx, alive in enumerate(self.alive):
            if not alive or self.teams[idx] == team:
                continue
            pos = self.positions[idx]
            value = value_func(idx)
            row = ROW_RANK[pos.row]
            lane = LANE_RANK[pos.lane]
            if best is None:
                best = idx; best_value = value; best_row = row; best_lane = lane
            elif high:
                if value > best_value or (value == best_value and (row < best_row or (row == best_row and lane < best_lane))):
                    best = idx; best_value = value; best_row = row; best_lane = lane
            else:
                if value < best_value or (value == best_value and (row < best_row or (row == best_row and lane < best_lane))):
                    best = idx; best_value = value; best_row = row; best_lane = lane
        return best

    def best_ally(self, actor: int, value_func, high: bool) -> Optional[int]:
        team = self.teams[actor]
        include_self = self.include_self_as_ally
        best = None
        best_value = None
        best_row = 0
        best_lane = 0
        for idx, alive in enumerate(self.alive):
            if not alive or self.teams[idx] != team or (not include_self and idx == actor):
                continue
            pos = self.positions[idx]
            value = value_func(idx)
            row = ROW_RANK[pos.row]
            lane = LANE_RANK[pos.lane]
            if best is None:
                best = idx; best_value = value; best_row = row; best_lane = lane
            elif high:
                if value > best_value or (value == best_value and (row < best_row or (row == best_row and lane < best_lane))):
                    best = idx; best_value = value; best_row = row; best_lane = lane
            else:
                if value < best_value or (value == best_value and (row < best_row or (row == best_row and lane < best_lane))):
                    best = idx; best_value = value; best_row = row; best_lane = lane
        return best

    def two_lowest_hp_allies(self, actor: int) -> list[int]:
        team = self.teams[actor]
        include_self = self.include_self_as_ally
        first = None
        first_key = None
        second = None
        second_key = None
        for idx, alive in enumerate(self.alive):
            if not alive or self.teams[idx] != team or (not include_self and idx == actor):
                continue
            pos = self.positions[idx]
            key = (self.hp_pct(idx), ROW_RANK[pos.row], LANE_RANK[pos.lane])
            if first is None or key < first_key:
                second = first
                second_key = first_key
                first = idx
                first_key = key
            elif second is None or key < second_key:
                second = idx
                second_key = key
        result = []
        if first is not None:
            result.append(first)
        if second is not None:
            result.append(second)
        return result

    def expand_damage_targets(self, actor: int, base_targets: list[int], damage_type: str) -> list[int]:
        if damage_type in ("none", None) or not base_targets:
            return []
        if damage_type == "single":
            return base_targets[:1]
        if damage_type == "full_aoe":
            return self.enemies_of(actor)
        if damage_type == "partial_aoe":
            row = self.positions[base_targets[0]].row
            return [idx for idx in self.enemies_of(actor) if self.positions[idx].row == row]
        raise ValueError(f"Unknown damage type: {damage_type}")


def fast_unit_spec(uid: str, template: UnitTemplate, team: str, row: str = "front", lane: str = "middle"):
    return uid, template, team, Position(row=row, lane=lane)
