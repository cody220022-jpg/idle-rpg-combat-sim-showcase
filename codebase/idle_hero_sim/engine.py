from __future__ import annotations
from dataclasses import asdict
from typing import Optional
from .models import Unit, UnitTemplate, Position, Skill, Effect, ShieldPool, Metrics
from . import targeting
from .config import BUFF_PCT, DOT_MULT

class BattleEngine:
    def __init__(self, units: list[Unit], include_self_as_ally: bool=True):
        self.units = units
        self.units_by_id = {u.id: u for u in units}
        self.alive_team_counts = {'A': 0, 'B': 0}
        for u in units:
            if u.alive:
                self.alive_team_counts[u.team] = self.alive_team_counts.get(u.team, 0) + 1
        self.include_self_as_ally = include_self_as_ally
        self.tick = 0
        self.metrics = Metrics()
        self.effects: list[Effect] = []
        self.shields: list[ShieldPool] = []
        for u in self.units:
            self.metrics.actions.setdefault(u.id, 0)
            self.metrics.basics.setdefault(u.id, 0)
            self.metrics.skill_casts.setdefault(u.id, {'s1':0,'s2':0,'ult':0})

    def alive_units(self):
        return [u for u in self.units if u.alive]

    def enemies_alive(self, team):
        return [u for u in self.units if u.alive and u.team != team]

    def effective_atk(self, attacker: Unit, defender: Unit) -> float:
        atk = self.current_atk(attacker)
        d = self.current_def(defender)
        return max(atk - d * 0.5, atk * 0.10)

    def current_speed(self, u: Unit) -> float:
        # LOOP-003 read layer (ruled L1, 2026-07-16): the single Speed read
        # point. Returns base Speed until Speed buffs/debuffs ship (6.3/6.4);
        # they plug in here and nowhere else.
        return u.template.speed

    def current_atk(self, u: Unit) -> float:
        pct = 0.0
        for e in self.effects:
            if e.target_unit_id == u.id and e.kind == 'buff' and e.stat == 'ATK': pct += e.pct
            if e.target_unit_id == u.id and e.kind == 'debuff' and e.stat == 'ATK': pct -= e.pct
        return max(0.0, u.template.atk * (1.0 + pct))

    def current_def(self, u: Unit) -> float:
        pct = 0.0
        for e in self.effects:
            if e.target_unit_id == u.id and e.kind == 'buff' and e.stat == 'DEF': pct += e.pct
            if e.target_unit_id == u.id and e.kind == 'debuff' and e.stat == 'DEF': pct -= e.pct
        # Linked shield DEF buffs are computed from active shields.
        for s in self.shields:
            if s.target_unit_id == u.id and s.linked_buff_stat == 'DEF' and s.remaining > 0: pct += s.linked_buff_pct
        return max(0.0, u.template.defense * (1.0 + pct))

    def get_unit(self, uid: str) -> Optional[Unit]:
        return self.units_by_id.get(uid)

    def choose_actor(self) -> Optional[Unit]:
        alive = []
        total_speed = 0.0
        for u in self.units:
            if not u.alive:
                continue
            speed = self.current_speed(u)
            u.accumulator += speed
            total_speed += speed
            alive.append(u)
        if not alive: return None
        # LOOP-004 ladder (ruled 2026-07-16): accumulator, current Speed,
        # (Power Level dormant), Team A before B, formation order last resort
        # (front-to-back then top-to-bottom; lower rank acts first).
        def key(u):
            team_priority = 1 if u.team == 'A' else 0
            formation_rank = targeting.ROW_RANK[u.pos.row] * 3 + targeting.LANE_RANK[u.pos.lane]
            return (u.accumulator, self.current_speed(u), team_priority, -formation_rank)
        actor = max(alive, key=key)
        actor.accumulator -= total_speed
        return actor

    def tick_once(self) -> Optional[Unit]:
        self.tick += 1
        actor = self.choose_actor()
        if actor is None: return None
        self.global_timer_phase(actor)
        if actor.alive:
            self.actor_action_phase(actor)
        self.cleanup_dead()
        return actor

    def global_timer_phase(self, actor: Unit):
        # DoT, HoT, global buffs/debuffs, shield durations, shield-linked HoT.
        # Do not tick effects created this same global tick.
        for e in list(self.effects):
            if e.created_tick >= self.tick:
                continue
            if e.kind == 'dot':
                # LOOP-011 (ruled 4a, 2026-07-16): applied effects do not
                # require a living caster; only the TARGET must be alive.
                src = self.get_unit(e.source_unit_id); tgt = self.get_unit(e.target_unit_id)
                if src and tgt and tgt.alive:
                    actual = self.apply_damage_multiplier(src, tgt, DOT_MULT, source='dot')
                    self.metrics.inc(self.metrics.dot_ticks, src.id)
                    self.metrics.inc(self.metrics.dot_damage, src.id, actual)
                if e not in self.effects:
                    continue
                e.duration -= 1
                if e.duration <= 0 and e in self.effects: self.effects.remove(e)
            elif e.kind == 'hot':
                src = self.get_unit(e.source_unit_id); tgt = self.get_unit(e.target_unit_id)
                if src and tgt and tgt.alive:
                    self.apply_heal(src, tgt, self.current_atk(src) * e.value_per_tick, is_hot=True)
                if e not in self.effects:
                    continue
                e.duration -= 1
                if e.duration <= 0 and e in self.effects: self.effects.remove(e)
            elif e.kind in ('buff','debuff'):
                if e not in self.effects:
                    continue
                e.duration -= 1
                if e.duration <= 0 and e in self.effects: self.effects.remove(e)
        # Shield-linked HoT and shield global expiration.
        for s in list(self.shields):
            if s.created_tick < self.tick and s.linked_hot_per_tick > 0 and s.remaining > 0:
                src = self.get_unit(s.source_unit_id); tgt = self.get_unit(s.target_unit_id)
                if src and tgt and tgt.alive:
                    self.apply_heal(src, tgt, self.current_atk(src) * s.linked_hot_per_tick, is_hot=True)
            if s.duration is not None and s.created_tick < self.tick:
                s.duration -= 1
                if s.duration <= 0 and s in self.shields:
                    self.metrics.inc(self.metrics.shield_expired, s.source_unit_id, s.remaining)
                    self.shields.remove(s)
        # Acting-hero personal timers are checked but cooldowns tick later only if normal action.

    def active_taunt(self, actor: Unit) -> Optional[Effect]:
        for e in self.effects:
            if e.kind == 'taunt' and e.target_unit_id == actor.id:
                return e
        return None

    def active_cc(self, actor: Unit) -> Optional[Effect]:
        for e in self.effects:
            if e.kind == 'cc' and e.target_unit_id == actor.id:
                return e
        return None

    def actor_action_phase(self, actor: Unit):
        self.metrics.inc(self.metrics.actions, actor.id)
        # CC takes priority over taunt.
        cc = self.active_cc(actor)
        if cc:
            # SKILL-013 + Cody ruling D (2026-07-17): "they both tick down
            # there is nothing about taunt freezing anywhere." The affected
            # hero's own turn DID occur, so both control durations decrement
            # even though CC consumes the action.
            taunt = self.active_taunt(actor)
            cc.duration -= 1
            self.metrics.inc(self.metrics.lost_actions_cc, actor.id)
            self.metrics.inc(self.metrics.cooldown_freezes, actor.id)
            if cc.duration <= 0 and cc in self.effects: self.effects.remove(cc)
            if taunt:
                taunt.duration -= 1
                if taunt.duration <= 0 and taunt in self.effects: self.effects.remove(taunt)
            return
        taunt = self.active_taunt(actor)
        while taunt:
            target = self.get_unit(taunt.taunter_id) if taunt.taunter_id else None
            if not (target and target.alive):
                # Dead-taunter rule (LOOP-008/TGT-003, Cody ruling; ported
                # from fast_opcode_core per ruling 14a, 2026-07-16): the taunt
                # is removed and the actor proceeds under normal action rules.
                if taunt in self.effects: self.effects.remove(taunt)
                taunt = self.active_taunt(actor)
                continue
            # Taunt duration ticks on affected hero's own turn, but still forces this action.
            taunt.duration -= 1
            self.metrics.inc(self.metrics.cooldown_freezes, actor.id)
            # TGT-017 (ruled 2026-07-18): the forced basic resolves a target via
            # the FORCED rule, so it is a target selection and a forced-rule use.
            self.metrics.inc(self.metrics.targets_selected, actor.id)
            self.metrics.inc(self.metrics.forced_target_uses, actor.id)
            self.basic_attack(actor, target, forced=True)
            self.metrics.inc(self.metrics.taunt_forced_basics_caused, target.id)
            if taunt.duration <= 0 and taunt in self.effects: self.effects.remove(taunt)
            return
        # Normal action: tick cooldowns first, then use next available skill in S1 -> S2 -> Ult order.
        for k in actor.cooldowns:
            if actor.cooldowns[k] > 0: actor.cooldowns[k] -= 1
        skill = self.choose_skill(actor)
        if skill is None:
            targets = targeting.default_target(actor, self.units)
            # TGT-017: basic attacks are default-targeting events too.
            self.metrics.inc(self.metrics.targets_selected, actor.id, len(targets))
            self.metrics.inc(self.metrics.default_target_uses, actor.id)
            if not targets:
                self.metrics.inc(self.metrics.invalid_target_attempts, actor.id)
            if targets: self.basic_attack(actor, targets[0], forced=False)
            return
        self.cast_skill(actor, skill)

    def choose_skill(self, actor: Unit) -> Optional[Skill]:
        ordered = actor.template.skills
        # Preserve global priority order. If next in rotation is unavailable, follow cooldown availability from current index.
        for offset in range(len(ordered)):
            idx = (actor.sequence_index + offset) % len(ordered)
            sk = ordered[idx]
            if actor.cooldowns.get(sk.key, 0) <= 0:
                actor.sequence_index = (idx + 1) % len(ordered)
                return sk
        return None

    def basic_attack(self, actor: Unit, target: Unit, forced: bool=False):
        self.metrics.inc(self.metrics.basics, actor.id)
        if forced: self.metrics.inc(self.metrics.forced_basics, actor.id)
        self.record_target(actor, target)
        self.apply_damage_multiplier(actor, target, 0.80, source='basic')

    def record_target(self, actor: Unit, target: Unit):
        self.metrics.target_counts.setdefault(actor.id, {})
        self.metrics.target_counts[actor.id][target.id] = self.metrics.target_counts[actor.id].get(target.id, 0) + 1

    def cast_skill(self, actor: Unit, skill: Skill):
        self.metrics.skill_casts.setdefault(actor.id, {'s1':0,'s2':0,'ult':0})
        self.metrics.skill_casts[actor.id][skill.key] = self.metrics.skill_casts[actor.id].get(skill.key, 0) + 1
        actor.cooldowns[skill.key] = skill.cooldown
        base_targets = targeting.select_targets(actor, self.units, skill.target_rule, include_self=self.include_self_as_ally, current_atk_func=self.current_atk, current_speed_func=self.current_speed)
        # TGT-017 targeting metrics (ruled S2, 2026-07-16).
        self.metrics.inc(self.metrics.targets_selected, actor.id, len(base_targets))
        if skill.target_rule == 'default':
            self.metrics.inc(self.metrics.default_target_uses, actor.id)
        else:
            self.metrics.inc(self.metrics.conditional_target_uses, actor.id)
        if not base_targets:
            self.metrics.inc(self.metrics.invalid_target_attempts, actor.id)
        # Damage targets may expand from default target.
        dmg_targets = targeting.expand_damage_targets(actor, self.units, base_targets, skill.damage_type)
        if skill.damage_type in ('partial_aoe', 'full_aoe'):
            self.metrics.inc(self.metrics.aoe_target_count, actor.id, len(dmg_targets))
        for t in dmg_targets:
            self.record_target(actor, t)
            self.apply_damage_multiplier(actor, t, skill.damage_mult, source=skill.key)
        effect_targets = base_targets
        if skill.target_rule == 'all_enemies': effect_targets = targeting.enemies_of(actor, self.units)
        if skill.target_rule == 'all_allies': effect_targets = targeting.allies_of(actor, self.units, include_self=self.include_self_as_ally)
        # For partial AoE debuffs/dots, effects apply to damage targets.
        if skill.damage_type in ('partial_aoe','full_aoe') and (skill.def_debuff or skill.applies_dot):
            effect_targets = dmg_targets
        # Healing/shields may target allies.
        if skill.heal_mult > 0:
            for t in effect_targets:
                self.apply_heal(actor, t, self.current_atk(actor) * skill.heal_mult, is_hot=False)
        if skill.hot_total_mult > 0:
            # EFF-013 (ruled D15, 2026-07-16): store the per-tick MULT; the
            # heal recalculates from the caster's CURRENT ATK at tick time.
            per_tick = skill.hot_total_mult / skill.hot_duration
            for t in effect_targets:
                self.effects.append(Effect('hot', f"{actor.template.module}|{skill.key}", actor.id, t.id, skill.hot_duration, self.tick, value_per_tick=per_tick))
        if skill.shield_kind:
            for t in effect_targets:
                val = (self.current_def(actor) if skill.shield_kind == 'def' else actor.max_hp) * skill.shield_mult
                linked_hot = skill.linked_hot_per_tick_mult if skill.linked_hot_per_tick_mult else 0.0
                linked_stat = 'DEF' if skill.def_buff and skill.buff_linked_to_shield else None
                linked_pct = BUFF_PCT if linked_stat else 0.0
                self.apply_shield(actor, t, skill.key, val, skill.shield_duration, linked_hot, linked_stat, linked_pct)
        if skill.applies_dot:
            for t in effect_targets:
                if t.team != actor.team and t.alive:
                    self.effects.append(Effect('dot', f"{actor.template.module}|{skill.key}", actor.id, t.id, skill.dot_duration, self.tick))
                    self.metrics.inc(self.metrics.dot_applications, actor.id)
        if skill.def_debuff:
            for t in effect_targets:
                if t.team != actor.team and t.alive:
                    self.effects.append(Effect('debuff', f"{actor.template.module}|{skill.key}", actor.id, t.id, skill.buff_duration or 5, self.tick, stat='DEF', pct=BUFF_PCT))
                    self.metrics.inc(self.metrics.debuff_applications, actor.id)
        if skill.atk_buff:
            for t in effect_targets:
                if t.team == actor.team and t.alive:
                    self.effects.append(Effect('buff', f"{actor.template.module}|{skill.key}", actor.id, t.id, skill.buff_duration or 5, self.tick, stat='ATK', pct=BUFF_PCT))
                    self.metrics.inc(self.metrics.buff_applications, actor.id)
        if skill.def_buff and not skill.buff_linked_to_shield:
            for t in effect_targets:
                if t.team == actor.team and t.alive:
                    self.effects.append(Effect('buff', f"{actor.template.module}|{skill.key}", actor.id, t.id, skill.buff_duration or 5, self.tick, stat='DEF', pct=BUFF_PCT))
                    self.metrics.inc(self.metrics.buff_applications, actor.id)
        if skill.applies_taunt:
            for t in effect_targets:
                if t.team != actor.team and t.alive:
                    # EFF-001 (ruled 16a): taunt identity is module-scoped -
                    # the SAME skill re-taunt refreshes; different modules'
                    # taunts coexist (no cross-module overwrite).
                    sid = f"{actor.template.module}|{skill.key}"
                    self.effects = [e for e in self.effects if not (e.kind == 'taunt' and e.target_unit_id == t.id and e.source_skill_key == sid)]
                    self.effects.append(Effect('taunt', sid, actor.id, t.id, skill.taunt_duration, self.tick, taunter_id=actor.id))
                    self.metrics.inc(self.metrics.taunt_applications, actor.id)
        if skill.applies_cc:
            for t in effect_targets:
                if t.team != actor.team and t.alive:
                    self.effects.append(Effect('cc', f"{actor.template.module}|{skill.key}", actor.id, t.id, skill.cc_duration, self.tick))
                    self.metrics.inc(self.metrics.cc_applications, actor.id)

    def apply_shield(self, actor: Unit, target: Unit, skill_key: str, value: float, duration: Optional[int], linked_hot: float=0.0, linked_buff_stat: Optional[str]=None, linked_buff_pct: float=0.0):
        # DMG-008/MOD-019 (ruled 3a/16a, 2026-07-16): shield identity is the
        # (module, skill slot) pair. The same skill re-cast overwrites its own
        # previous shield on that target; DIFFERENT skills' shields coexist.
        scoped_key = f"{actor.template.module}|{skill_key}"
        for s in list(self.shields):
            if s.target_unit_id == target.id and s.source_skill_key == scoped_key:
                # D6: caster-credited (the overwritten shield's caster).
                self.metrics.inc(self.metrics.shield_overwritten, s.source_unit_id, s.remaining)
                self.shields.remove(s)
        self.shields.append(ShieldPool(scoped_key, actor.id, target.id, value, value, self.tick, duration, linked_hot, linked_buff_stat, linked_buff_pct))
        self.metrics.inc(self.metrics.shield_created, actor.id, value)

    def apply_heal(self, actor: Unit, target: Unit, amount: float, is_hot: bool=False):
        if not target.alive: return
        missing = target.max_hp - target.hp
        applied = min(amount, missing)
        over = max(0.0, amount - applied)
        target.hp += applied
        self.metrics.inc(self.metrics.healing_done, actor.id, applied)
        self.metrics.inc(self.metrics.overhealing, actor.id, over)
        if is_hot:
            self.metrics.inc(self.metrics.hot_healing, actor.id, applied)

    def apply_damage_multiplier(self, actor: Unit, target: Unit, multiplier: float, source: str) -> float:
        """Apply a normal combat damage event from a skill/basic/DoT multiplier.

        Shield rule: shields are hit by raw damage with no Effective ATK / DEF mitigation.
        Only raw damage that overflows past shields is converted back into its remaining
        multiplier and then reduced by the target's current DEF through Effective ATK.

        Raw Damage = Current ATK Ã— Multiplier
        Shield absorbs Raw Damage first.
        Remaining Multiplier = Raw Overflow / Current ATK
        HP Damage = Effective ATK Ã— Remaining Multiplier
        """
        raw_atk = self.current_atk(actor)
        raw_damage = raw_atk * multiplier
        return self.apply_raw_damage(actor, target, raw_damage, source)

    def apply_damage(self, actor: Unit, target: Unit, amount: float, source: str):
        """Backward-compatible wrapper for tests/manual calls.

        The amount is treated as raw incoming damage, not pre-mitigated damage.
        """
        return self.apply_raw_damage(actor, target, amount, source)

    def apply_raw_damage(self, actor: Unit, target: Unit, raw_damage: float, source: str) -> float:
        if not target.alive:
            return 0.0

        raw_remaining = raw_damage
        shield_hit = 0.0

        # Shields absorb raw unmitigated damage FIFO. They do not use the target's DEF
        # and do not use the shield caster's DEF after creation.
        for s in list(self.shields):
            if s.target_unit_id != target.id or raw_remaining <= 0:
                continue
            consumed = min(s.remaining, raw_remaining)
            s.remaining -= consumed
            raw_remaining -= consumed
            shield_hit += consumed
            # D6 (ruled 2026-07-16): raw shield absorption credits the
            # CASTER of the shield (single column; the old recipient-keyed
            # shield_consumed/damage_prevented duplicate pair is retired).
            self.metrics.inc(self.metrics.damage_absorbed_by_shield, s.source_unit_id, consumed)
            if s.remaining <= 1e-9:
                self.shields.remove(s)

        hp_damage = 0.0
        if raw_remaining > 1e-9:
            raw_atk = self.current_atk(actor)
            if raw_atk > 1e-9:
                remaining_multiplier = raw_remaining / raw_atk
                mitigated_overflow = self.effective_atk(actor, target) * remaining_multiplier
            else:
                mitigated_overflow = 0.0
            hp_damage = min(target.hp, mitigated_overflow)
            target.hp -= hp_damage
            # D6: DEF-prevented damage credits the DEFENDER whose stat did it
            # (raw HP-stage damage minus what actually landed).
            self.metrics.inc(self.metrics.damage_prevented_by_def, target.id, max(0.0, raw_remaining - mitigated_overflow))

        actual_damage = shield_hit + hp_damage
        self.metrics.inc(self.metrics.damage_dealt, actor.id, actual_damage)
        self.metrics.inc(self.metrics.hp_damage_dealt, actor.id, hp_damage)
        self.metrics.inc(self.metrics.shield_damage_dealt, actor.id, shield_hit)
        self.metrics.inc(self.metrics.damage_taken, target.id, hp_damage)

        if target.hp <= 1e-9 and target.alive:
            target.alive = False
            self.alive_team_counts[target.team] -= 1
            target.hp = 0.0
            self.metrics.deaths.append({'tick':self.tick,'unit':target.id,'source':actor.id})
            # Remove effects/shields on dead target.
            for e in list(self.effects):
                if e.target_unit_id == target.id:
                    self.effects.remove(e)
            for s in list(self.shields):
                if s.target_unit_id == target.id:
                    self.shields.remove(s)
        return actual_damage

    def cleanup_dead(self):
        pass

    def run(self, max_ticks=500):
        # LOOP-002 (ruled F5, 2026-07-16): default = the broad-screening 500
        # cap; parity/diagnostic callers pass 1000 explicitly.
        while max_ticks > 0:
            if self.alive_team_counts.get('A', 0) <= 0 or self.alive_team_counts.get('B', 0) <= 0:
                break
            self.tick_once(); max_ticks -= 1
        for s in self.shields:
            self.metrics.inc(self.metrics.shield_remaining_end, s.source_unit_id, s.remaining)
        return self.metrics

def make_unit(uid: str, template: UnitTemplate, team: str, row='front', lane='middle') -> Unit:
    return Unit(uid, template, team, Position(row=row, lane=lane))
