from __future__ import annotations

import numpy as np
from numba import njit

from .fast_opcode_core import (
    DMG_FULL,
    DMG_NONE,
    DMG_PARTIAL,
    DMG_SINGLE,
    E_BUFF,
    E_CC,
    E_DEBUFF,
    E_DOT,
    E_HOT,
    E_TAUNT,
    K_S1,
    K_S2,
    K_ULT,
    M_ACTIONS,
    M_BASICS,
    M_BUFF_APPLICATIONS,
    M_CC_APPLICATIONS,
    M_COOLDOWN_FREEZES,
    M_DAMAGE_DEALT,
    M_AOE_TARGET_COUNT,
    M_CONDITIONAL_TARGET_USES,
    M_DAMAGE_ABSORBED_BY_SHIELD,
    M_DAMAGE_PREVENTED_BY_DEF,
    M_DEFAULT_TARGET_USES,
    M_INVALID_TARGET_ATTEMPTS,
    M_FORCED_TARGET_USES,
    M_TARGETS_SELECTED,
    M_DAMAGE_TAKEN,
    M_DEBUFF_APPLICATIONS,
    M_DOT_APPLICATIONS,
    M_DOT_DAMAGE,
    M_DOT_TICKS,
    M_FORCED_BASICS,
    M_HEALING_DONE,
    M_HOT_HEALING,
    M_HP_DAMAGE_DEALT,
    M_LOST_CC,
    M_OVERHEALING,
    M_SHIELD_CREATED,
    M_SHIELD_DAMAGE_DEALT,
    M_SHIELD_EXPIRED,
    M_SHIELD_OVERWRITTEN,
    M_SHIELD_REMAINING_END,
    M_TAUNT_APPLICATIONS,
    M_TAUNT_FORCED_BASICS_CAUSED,
    METRIC_COUNT,
    METRIC_FIELD_TO_INDEX,
    SHIELD_DEF,
    SHIELD_HP,
    STAT_ATK,
    STAT_DEF,
    STAT_NONE,
    TARGET_ALL_ALLIES,
    TARGET_ALL_ENEMIES,
    TARGET_DEFAULT,
    TARGET_HIGH_ATK_ENEMY,
    TARGET_HIGH_SPEED_ENEMY,
    TARGET_LOW_HP_ALLY,
    TARGET_LOW_HP_ENEMY,
    TARGET_SELF,
    TARGET_TWO_LOW_HP_ALLIES,
    compile_team,
)
from .config import BUFF_PCT, DOT_MULT, MODULE_IDS, MODULE_PCTS
from .packet_runner import (
    ATTACKER_SIDE,
    BATTLE_FIELDS,
    DEFENDER_SIDE,
    EXPORTED_METRIC_FIELDS,
    SIDE_METRIC_FIELDS,
    TeamSpec,
    UNIT_METRIC_FIELDS,
)

MAX_UNITS = 10
MAX_EFFECTS = 4096
MAX_SHIELDS = 64
SKILL_WIDTH = 24
SIDE_METRIC_COUNT = 39


def numba_team_arrays(team: TeamSpec):
    compiled = compile_team(team)
    size = len(compiled.modules)
    hp = np.zeros(5, dtype=np.float64)
    atk = np.zeros(5, dtype=np.float64)
    defense = np.zeros(5, dtype=np.float64)
    speed = np.zeros(5, dtype=np.float64)
    row = np.zeros(5, dtype=np.int64)
    lane = np.zeros(5, dtype=np.int64)
    module_id = np.zeros(5, dtype=np.int64)
    skills = np.zeros((5, 3, SKILL_WIDTH), dtype=np.float64)
    for idx in range(size):
        hp[idx] = compiled.hp[idx]
        atk[idx] = compiled.atk[idx]
        defense[idx] = compiled.defense[idx]
        speed[idx] = compiled.speed[idx]
        row[idx] = compiled.row[idx]
        lane[idx] = compiled.lane[idx]
        module_id[idx] = MODULE_IDS[compiled.modules[idx]]
        for slot in range(3):
            for field in range(SKILL_WIDTH):
                skills[idx, slot, field] = compiled.skills[idx][slot][field]
    return hp, atk, defense, speed, row, lane, module_id, skills


def combine_team_arrays(defender_arrays, attacker_arrays):
    d_size = int(np.count_nonzero(defender_arrays[0]))
    a_size = int(np.count_nonzero(attacker_arrays[0]))
    n = d_size + a_size
    max_hp = np.zeros(MAX_UNITS, dtype=np.float64)
    atk = np.zeros(MAX_UNITS, dtype=np.float64)
    defense = np.zeros(MAX_UNITS, dtype=np.float64)
    speed = np.zeros(MAX_UNITS, dtype=np.float64)
    row = np.zeros(MAX_UNITS, dtype=np.int64)
    lane = np.zeros(MAX_UNITS, dtype=np.int64)
    team = np.zeros(MAX_UNITS, dtype=np.int64)
    module_id = np.zeros(MAX_UNITS, dtype=np.int64)
    skills = np.zeros((MAX_UNITS, 3, SKILL_WIDTH), dtype=np.float64)
    for src_arrays, offset, side_size, side in ((defender_arrays, 0, d_size, 0), (attacker_arrays, d_size, a_size, 1)):
        for idx in range(side_size):
            out = offset + idx
            max_hp[out] = src_arrays[0][idx]
            atk[out] = src_arrays[1][idx]
            defense[out] = src_arrays[2][idx]
            speed[out] = src_arrays[3][idx]
            row[out] = src_arrays[4][idx]
            lane[out] = src_arrays[5][idx]
            team[out] = side
            module_id[out] = src_arrays[6][idx]
            skills[out, :, :] = src_arrays[7][idx, :, :]
    return n, d_size, a_size, max_hp, atk, defense, speed, row, lane, team, module_id, skills


def combined_team_workspace(team_size: int):
    n = team_size * 2
    max_hp = np.zeros(MAX_UNITS, dtype=np.float64)
    atk = np.zeros(MAX_UNITS, dtype=np.float64)
    defense = np.zeros(MAX_UNITS, dtype=np.float64)
    speed = np.zeros(MAX_UNITS, dtype=np.float64)
    row = np.zeros(MAX_UNITS, dtype=np.int64)
    lane = np.zeros(MAX_UNITS, dtype=np.int64)
    team = np.zeros(MAX_UNITS, dtype=np.int64)
    module_id = np.zeros(MAX_UNITS, dtype=np.int64)
    skills = np.zeros((MAX_UNITS, 3, SKILL_WIDTH), dtype=np.float64)
    return n, team_size, team_size, max_hp, atk, defense, speed, row, lane, team, module_id, skills


def fill_combined_team_workspace(workspace, defender_arrays, attacker_arrays):
    _, d_size, a_size, max_hp, atk, defense, speed, row, lane, team, module_id, skills = workspace
    for src_arrays, offset, side_size, side in ((defender_arrays, 0, d_size, 0), (attacker_arrays, d_size, a_size, 1)):
        end = offset + side_size
        max_hp[offset:end] = src_arrays[0][:side_size]
        atk[offset:end] = src_arrays[1][:side_size]
        defense[offset:end] = src_arrays[2][:side_size]
        speed[offset:end] = src_arrays[3][:side_size]
        row[offset:end] = src_arrays[4][:side_size]
        lane[offset:end] = src_arrays[5][:side_size]
        team[offset:end] = side
        module_id[offset:end] = src_arrays[6][:side_size]
        skills[offset:end, :, :] = src_arrays[7][:side_size, :, :]
    return workspace


@njit(cache=True)
def _current_speed(idx, speed):
    # LOOP-003 read layer (ruled L1, 2026-07-16): single Speed read point;
    # Speed buffs/debuffs (6.3/6.4) plug in here.
    return speed[idx]


@njit(cache=True)
def _current_atk(idx, atk, atk_mod):
    value = atk[idx] * (1.0 + atk_mod[idx])
    return max(atk[idx] * .10, value)


@njit(cache=True)
def _current_def(idx, defense, def_mod, shield_count, shield_target, shield_remaining, shield_linked_def):
    pct = def_mod[idx]
    for i in range(shield_count):
        if shield_target[i] == idx and shield_remaining[i] > 0.0 and shield_linked_def[i] != 0.0:
            pct += shield_linked_def[i]
    value = defense[idx] * (1.0 + pct)
    if value > 0.0:
        return value
    return 0.0


@njit(cache=True)
def _remove_effect_at(pos, effect_count, e_kind, e_key, e_source, e_target, e_duration, e_created, e_stat, e_pct, e_value, e_taunter, e_id, atk_mod, def_mod):
    kind = e_kind[pos]
    target = e_target[pos]
    stat = e_stat[pos]
    pct = e_pct[pos]
    if kind == E_BUFF:
        if stat == STAT_ATK:
            atk_mod[target] -= pct
        elif stat == STAT_DEF:
            def_mod[target] -= pct
    elif kind == E_DEBUFF:
        if stat == STAT_ATK:
            atk_mod[target] += pct
        elif stat == STAT_DEF:
            def_mod[target] += pct
    last = effect_count - 1
    for i in range(pos, last):
        e_kind[i] = e_kind[i + 1]
        e_key[i] = e_key[i + 1]
        e_source[i] = e_source[i + 1]
        e_target[i] = e_target[i + 1]
        e_duration[i] = e_duration[i + 1]
        e_created[i] = e_created[i + 1]
        e_stat[i] = e_stat[i + 1]
        e_pct[i] = e_pct[i + 1]
        e_value[i] = e_value[i + 1]
        e_taunter[i] = e_taunter[i + 1]
        e_id[i] = e_id[i + 1]
    # Rebuild cached sums after removal to preserve exact ties.
    if stat == STAT_ATK or stat == STAT_DEF:
        total = 0.0
        for i in range(last):
            if e_target[i] == target and e_stat[i] == stat:
                if e_kind[i] == E_BUFF:
                    total += e_pct[i]
                elif e_kind[i] == E_DEBUFF:
                    total -= e_pct[i]
        if stat == STAT_ATK:
            atk_mod[target] = total
        else:
            def_mod[target] = total
    return last


@njit(cache=True)
def _find_effect_id(effect_count, e_id, wanted_id):
    for i in range(effect_count):
        if e_id[i] == wanted_id:
            return i
    return -1


@njit(cache=True)
def _control_snapshot(actor, effect_count, e_kind, e_target, e_id, snapshot):
    count = 0
    for i in range(effect_count):
        if e_target[i] == actor and (e_kind[i] == E_CC or e_kind[i] == E_TAUNT):
            snapshot[count] = e_id[i]
            count += 1
    return count


@njit(cache=True)
def _tick_control_snapshot(count, snapshot, effect_count, e_kind, e_key, e_source, e_target, e_duration, e_created, e_stat, e_pct, e_value, e_taunter, e_id, atk_mod, def_mod):
    for i in range(count):
        pos = _find_effect_id(effect_count, e_id, snapshot[i])
        if pos >= 0:
            e_duration[pos] -= 1
            if e_duration[pos] <= 0:
                effect_count = _remove_effect_at(pos, effect_count, e_kind, e_key, e_source, e_target, e_duration, e_created, e_stat, e_pct, e_value, e_taunter, e_id, atk_mod, def_mod)
    return effect_count


@njit(cache=True)
def _add_effect(kind, key, source, target, duration, stat, pct, value, taunter, tick, next_effect_id, effect_count, e_kind, e_key, e_source, e_target, e_duration, e_created, e_stat, e_pct, e_value, e_taunter, e_id, atk_mod, def_mod):
    if kind == E_DEBUFF:
        for i in range(effect_count):
            if e_kind[i] == kind and e_key[i] == key and e_source[i] == source and e_target[i] == target and e_stat[i] == stat:
                e_duration[i] = duration
                e_created[i] = tick
                return effect_count, next_effect_id
    if effect_count >= MAX_EFFECTS:
        # Fixed-size buffer guard: njit code does not bounds-check, so without
        # this the 129th concurrent effect would write past the array and
        # silently corrupt adjacent state. Never reached by current 11-module
        # content; future dense effect configurations may reach it.
        raise RuntimeError("effect array overflow: MAX_EFFECTS reached")
    pos = effect_count
    e_kind[pos] = kind
    e_key[pos] = key
    e_source[pos] = source
    e_target[pos] = target
    e_duration[pos] = duration
    e_created[pos] = tick
    e_stat[pos] = stat
    e_pct[pos] = pct
    e_value[pos] = value
    e_taunter[pos] = taunter
    e_id[pos] = next_effect_id
    if kind == E_BUFF:
        if stat == STAT_ATK:
            atk_mod[target] += pct
        elif stat == STAT_DEF:
            def_mod[target] += pct
    elif kind == E_DEBUFF:
        if stat == STAT_ATK:
            atk_mod[target] -= pct
        elif stat == STAT_DEF:
            def_mod[target] -= pct
    return effect_count + 1, next_effect_id + 1


@njit(cache=True)
def _remove_effects_for_target(target, effect_count, e_kind, e_key, e_source, e_target, e_duration, e_created, e_stat, e_pct, e_value, e_taunter, e_id, atk_mod, def_mod):
    i = effect_count - 1
    count = effect_count
    while i >= 0:
        if e_target[i] == target or e_source[i] == target:
            count = _remove_effect_at(i, count, e_kind, e_key, e_source, e_target, e_duration, e_created, e_stat, e_pct, e_value, e_taunter, e_id, atk_mod, def_mod)
        i -= 1
    return count


@njit(cache=True)
def _remove_shield_at(pos, shield_count, s_key, s_source, s_target, s_remaining, s_initial, s_created, s_duration, s_linked_hot, s_linked_def):
    last = shield_count - 1
    for i in range(pos, last):
        s_key[i] = s_key[i + 1]
        s_source[i] = s_source[i + 1]
        s_target[i] = s_target[i + 1]
        s_remaining[i] = s_remaining[i + 1]
        s_initial[i] = s_initial[i + 1]
        s_created[i] = s_created[i + 1]
        s_duration[i] = s_duration[i + 1]
        s_linked_hot[i] = s_linked_hot[i + 1]
        s_linked_def[i] = s_linked_def[i + 1]
    return last


@njit(cache=True)
def _apply_heal(actor, target, amount, hot, alive, hp, max_hp, metrics):
    if alive[target] == 0:
        return
    missing = max_hp[target] - hp[target]
    applied = amount if amount < missing else missing
    over = amount - applied if amount > applied else 0.0
    hp[target] += applied
    metrics[actor, M_HEALING_DONE] += applied
    metrics[actor, M_OVERHEALING] += over
    if hot:
        metrics[actor, M_HOT_HEALING] += applied


@njit(cache=True)
def _finish_damage_death(actor, target, alive, alive_counts, team, hp, deaths, death_count, shield_count, s_key, s_source, s_target, s_remaining, s_initial, s_created, s_duration, s_linked_hot, s_linked_def, effect_count, e_kind, e_key, e_source, e_target, e_duration, e_created, e_stat, e_pct, e_value, e_taunter, e_id, atk_mod, def_mod):
    if hp[target] <= 1.0e-9 and alive[target] == 1:
        alive[target] = 0
        alive_counts[team[target]] -= 1
        hp[target] = 0.0
        deaths[death_count, 0] = target
        deaths[death_count, 1] = actor
        death_count += 1
        effect_count = _remove_effects_for_target(target, effect_count, e_kind, e_key, e_source, e_target, e_duration, e_created, e_stat, e_pct, e_value, e_taunter, e_id, atk_mod, def_mod)
        i = shield_count - 1
        while i >= 0:
            if s_target[i] == target or s_source[i] == target:
                shield_count = _remove_shield_at(i, shield_count, s_key, s_source, s_target, s_remaining, s_initial, s_created, s_duration, s_linked_hot, s_linked_def)
            i -= 1
    return shield_count, effect_count, death_count


@njit(cache=True)
def _apply_raw_damage(actor, target, raw_damage, raw_atk, n, alive, alive_counts, team, hp, defense, atk_mod, def_mod, metrics, deaths, death_count, shield_count, s_key, s_source, s_target, s_remaining, s_initial, s_created, s_duration, s_linked_hot, s_linked_def, effect_count, e_kind, e_key, e_source, e_target, e_duration, e_created, e_stat, e_pct, e_value, e_taunter, e_id, defer_death=False):
    if alive[target] == 0:
        return 0.0, shield_count, effect_count, death_count
    raw_remaining = raw_damage
    shield_hit = 0.0
    i = 0
    while i < shield_count:
        if s_target[i] != target or raw_remaining <= 0.0:
            i += 1
            continue
        consumed = s_remaining[i] if s_remaining[i] < raw_remaining else raw_remaining
        s_remaining[i] -= consumed
        raw_remaining -= consumed
        shield_hit += consumed
        # D6 (ruled 2026-07-16): caster-credited single absorption column.
        metrics[s_source[i], M_DAMAGE_ABSORBED_BY_SHIELD] += consumed
        if s_remaining[i] <= 1.0e-9:
            shield_count = _remove_shield_at(i, shield_count, s_key, s_source, s_target, s_remaining, s_initial, s_created, s_duration, s_linked_hot, s_linked_def)
            continue
        i += 1
    hp_damage = 0.0
    if raw_remaining > 1.0e-9:
        mitigated_overflow = 0.0
        if raw_atk > 1.0e-9:
            target_def = _current_def(target, defense, def_mod, shield_count, s_target, s_remaining, s_linked_def)
            eff = raw_atk - target_def * 0.5
            floor = raw_atk * 0.10
            if eff < floor:
                eff = floor
            mitigated_overflow = eff * (raw_remaining / raw_atk)
        hp_damage = mitigated_overflow
        if hp_damage > hp[target]:
            hp_damage = hp[target]
        hp[target] -= hp_damage
        # D6: DEF-prevented damage credits the defender.
        prevented = raw_remaining - mitigated_overflow
        if prevented > 0.0:
            metrics[target, M_DAMAGE_PREVENTED_BY_DEF] += prevented
    actual = shield_hit + hp_damage
    metrics[actor, M_DAMAGE_DEALT] += actual
    metrics[actor, M_HP_DAMAGE_DEALT] += hp_damage
    metrics[actor, M_SHIELD_DAMAGE_DEALT] += shield_hit
    metrics[target, M_DAMAGE_TAKEN] += hp_damage
    if not defer_death:
        shield_count, effect_count, death_count = _finish_damage_death(actor, target, alive, alive_counts, team, hp, deaths, death_count, shield_count, s_key, s_source, s_target, s_remaining, s_initial, s_created, s_duration, s_linked_hot, s_linked_def, effect_count, e_kind, e_key, e_source, e_target, e_duration, e_created, e_stat, e_pct, e_value, e_taunter, e_id, atk_mod, def_mod)
    return actual, shield_count, effect_count, death_count


@njit(cache=True)
def _apply_damage_mult(actor, target, mult, n, atk, defense, atk_mod, def_mod, alive, alive_counts, team, hp, metrics, deaths, death_count, shield_count, s_key, s_source, s_target, s_remaining, s_initial, s_created, s_duration, s_linked_hot, s_linked_def, effect_count, e_kind, e_key, e_source, e_target, e_duration, e_created, e_stat, e_pct, e_value, e_taunter, e_id, defer_death=False):
    raw_atk = _current_atk(actor, atk, atk_mod)
    return _apply_raw_damage(actor, target, raw_atk * mult, raw_atk, n, alive, alive_counts, team, hp, defense, atk_mod, def_mod, metrics, deaths, death_count, shield_count, s_key, s_source, s_target, s_remaining, s_initial, s_created, s_duration, s_linked_hot, s_linked_def, effect_count, e_kind, e_key, e_source, e_target, e_duration, e_created, e_stat, e_pct, e_value, e_taunter, e_id, defer_death)


@njit(cache=True)
def _default_target(actor, n, alive, team, row, lane):
    actor_lane = lane[actor]
    actor_team = team[actor]
    for r in range(3):
        for idx in range(n):
            if alive[idx] == 1 and team[idx] != actor_team and row[idx] == r and lane[idx] == actor_lane:
                return idx
        for l in range(3):
            for idx in range(n):
                if alive[idx] == 1 and team[idx] != actor_team and row[idx] == r and lane[idx] == l:
                    return idx
    return -1


@njit(cache=True)
def _best_enemy_current_atk(actor, n, alive, team, row, lane, atk, atk_mod):
    actor_team = team[actor]
    best = -1
    best_value = -1.0e100
    best_row = 0
    best_lane = 0
    for idx in range(n):
        if alive[idx] == 0 or team[idx] == actor_team:
            continue
        value = _current_atk(idx, atk, atk_mod)
        r = row[idx]
        l = lane[idx]
        if best < 0 or value > best_value or (value == best_value and (r < best_row or (r == best_row and l < best_lane))):
            best = idx
            best_value = value
            best_row = r
            best_lane = l
    return best


@njit(cache=True)
def _best_enemy_speed(actor, n, alive, team, row, lane, speed):
    actor_team = team[actor]
    best = -1
    best_value = -1.0e100
    best_row = 0
    best_lane = 0
    for idx in range(n):
        if alive[idx] == 0 or team[idx] == actor_team:
            continue
        value = _current_speed(idx, speed)
        r = row[idx]
        l = lane[idx]
        if best < 0 or value > best_value or (value == best_value and (r < best_row or (r == best_row and l < best_lane))):
            best = idx
            best_value = value
            best_row = r
            best_lane = l
    return best


@njit(cache=True)
def _best_hp_pct(actor, enemy, n, alive, team, row, lane, hp, max_hp):
    actor_team = team[actor]
    best = -1
    best_value = 1.0e100
    best_row = 0
    best_lane = 0
    for idx in range(n):
        if alive[idx] == 0 or ((team[idx] != actor_team) != enemy):
            continue
        value = hp[idx] / max_hp[idx] if max_hp[idx] != 0.0 else 0.0
        r = row[idx]
        l = lane[idx]
        if best < 0 or value < best_value or (value == best_value and (r < best_row or (r == best_row and l < best_lane))):
            best = idx
            best_value = value
            best_row = r
            best_lane = l
    return best


@njit(cache=True)
def _select_targets(actor, target_rule, n, alive, team, row, lane, hp, max_hp, atk, atk_mod, speed, targets):
    count = 0
    if target_rule == TARGET_DEFAULT:
        target = _default_target(actor, n, alive, team, row, lane)
        if target >= 0:
            targets[0] = target
            count = 1
    elif target_rule == TARGET_HIGH_ATK_ENEMY:
        target = _best_enemy_current_atk(actor, n, alive, team, row, lane, atk, atk_mod)
        if target >= 0:
            targets[0] = target
            count = 1
    elif target_rule == TARGET_HIGH_SPEED_ENEMY:
        target = _best_enemy_speed(actor, n, alive, team, row, lane, speed)
        if target >= 0:
            targets[0] = target
            count = 1
    elif target_rule == TARGET_LOW_HP_ENEMY:
        target = _best_hp_pct(actor, True, n, alive, team, row, lane, hp, max_hp)
        if target >= 0:
            targets[0] = target
            count = 1
    elif target_rule == TARGET_LOW_HP_ALLY:
        target = _best_hp_pct(actor, False, n, alive, team, row, lane, hp, max_hp)
        if target >= 0:
            targets[0] = target
            count = 1
    elif target_rule == TARGET_TWO_LOW_HP_ALLIES:
        actor_team = team[actor]
        first = -1
        second = -1
        first_pct = 0.0
        second_pct = 0.0
        first_row = 0
        first_lane = 0
        second_row = 0
        second_lane = 0
        for idx in range(n):
            if alive[idx] == 0 or team[idx] != actor_team:
                continue
            pct = hp[idx] / max_hp[idx] if max_hp[idx] != 0.0 else 0.0
            r = row[idx]
            l = lane[idx]
            if first < 0 or pct < first_pct or (pct == first_pct and (r < first_row or (r == first_row and l < first_lane))):
                second = first
                second_pct = first_pct
                second_row = first_row
                second_lane = first_lane
                first = idx
                first_pct = pct
                first_row = r
                first_lane = l
            elif second < 0 or pct < second_pct or (pct == second_pct and (r < second_row or (r == second_row and l < second_lane))):
                second = idx
                second_pct = pct
                second_row = r
                second_lane = l
        if first >= 0:
            targets[count] = first
            count += 1
        if second >= 0:
            targets[count] = second
            count += 1
    elif target_rule == TARGET_ALL_ALLIES:
        actor_team = team[actor]
        for idx in range(n):
            if alive[idx] == 1 and team[idx] == actor_team:
                targets[count] = idx
                count += 1
    elif target_rule == TARGET_ALL_ENEMIES:
        actor_team = team[actor]
        for idx in range(n):
            if alive[idx] == 1 and team[idx] != actor_team:
                targets[count] = idx
                count += 1
    elif target_rule == TARGET_SELF:
        targets[0] = actor
        count = 1
    return count


@njit(cache=True)
def _expand_damage_targets(actor, dmg_type, base_targets, base_count, n, alive, team, row, dmg_targets):
    if dmg_type == DMG_NONE or base_count == 0:
        return 0
    if dmg_type == DMG_SINGLE:
        dmg_targets[0] = base_targets[0]
        return 1
    actor_team = team[actor]
    count = 0
    if dmg_type == DMG_FULL:
        for idx in range(n):
            if alive[idx] == 1 and team[idx] != actor_team:
                dmg_targets[count] = idx
                count += 1
        return count
    if dmg_type == DMG_PARTIAL:
        target_row = row[base_targets[0]]
        for idx in range(n):
            if alive[idx] == 1 and team[idx] != actor_team and row[idx] == target_row:
                dmg_targets[count] = idx
                count += 1
    return count


@njit(cache=True)
def _apply_shield(actor, target, key, value, duration, linked_hot, linked_def, tick, metrics, shield_count, s_key, s_source, s_target, s_remaining, s_initial, s_created, s_duration, s_linked_hot, s_linked_def):
    i = 0
    count = shield_count
    while i < count:
        if s_target[i] == target and s_key[i] == key:
            # D6: caster-credited (the overwritten shield's caster).
            metrics[s_source[i], M_SHIELD_OVERWRITTEN] += s_remaining[i]
            count = _remove_shield_at(i, count, s_key, s_source, s_target, s_remaining, s_initial, s_created, s_duration, s_linked_hot, s_linked_def)
            continue
        i += 1
    if count >= MAX_SHIELDS:
        # Fixed-size buffer guard: see _add_effect. The 65th concurrent shield
        # would silently corrupt adjacent state without this.
        raise RuntimeError("shield array overflow: MAX_SHIELDS reached")
    pos = count
    s_key[pos] = key
    s_source[pos] = actor
    s_target[pos] = target
    s_remaining[pos] = value
    s_initial[pos] = value
    s_created[pos] = tick
    s_duration[pos] = duration
    s_linked_hot[pos] = linked_hot
    s_linked_def[pos] = linked_def
    metrics[actor, M_SHIELD_CREATED] += value
    return count + 1


@njit(cache=True)
def _apply_heal_screening(target, amount, alive, hp, max_hp):
    if alive[target] == 0:
        return
    missing = max_hp[target] - hp[target]
    applied = amount if amount < missing else missing
    hp[target] += applied


@njit(cache=True)
def _finish_damage_death_screening(actor, target, alive, alive_counts, team, hp, shield_count, s_key, s_source, s_target, s_remaining, s_initial, s_created, s_duration, s_linked_hot, s_linked_def, effect_count, e_kind, e_key, e_source, e_target, e_duration, e_created, e_stat, e_pct, e_value, e_taunter, e_id, atk_mod, def_mod):
    if hp[target] <= 1.0e-9 and alive[target] == 1:
        alive[target] = 0
        alive_counts[team[target]] -= 1
        hp[target] = 0.0
        effect_count = _remove_effects_for_target(target, effect_count, e_kind, e_key, e_source, e_target, e_duration, e_created, e_stat, e_pct, e_value, e_taunter, e_id, atk_mod, def_mod)
        i = shield_count - 1
        while i >= 0:
            if s_target[i] == target or s_source[i] == target:
                shield_count = _remove_shield_at(i, shield_count, s_key, s_source, s_target, s_remaining, s_initial, s_created, s_duration, s_linked_hot, s_linked_def)
            i -= 1
    return shield_count, effect_count


@njit(cache=True)
def _apply_raw_damage_screening(actor, target, raw_damage, raw_atk, alive, alive_counts, team, hp, defense, atk_mod, def_mod, shield_count, s_key, s_source, s_target, s_remaining, s_initial, s_created, s_duration, s_linked_hot, s_linked_def, effect_count, e_kind, e_key, e_source, e_target, e_duration, e_created, e_stat, e_pct, e_value, e_taunter, e_id, defer_death=False):
    if alive[target] == 0:
        return shield_count, effect_count
    raw_remaining = raw_damage
    i = 0
    while i < shield_count:
        if s_target[i] != target or raw_remaining <= 0.0:
            i += 1
            continue
        consumed = s_remaining[i] if s_remaining[i] < raw_remaining else raw_remaining
        s_remaining[i] -= consumed
        raw_remaining -= consumed
        if s_remaining[i] <= 1.0e-9:
            shield_count = _remove_shield_at(i, shield_count, s_key, s_source, s_target, s_remaining, s_initial, s_created, s_duration, s_linked_hot, s_linked_def)
            continue
        i += 1
    hp_damage = 0.0
    if raw_remaining > 1.0e-9:
        if raw_atk > 1.0e-9:
            target_def = _current_def(target, defense, def_mod, shield_count, s_target, s_remaining, s_linked_def)
            eff = raw_atk - target_def * 0.5
            floor = raw_atk * 0.10
            if eff < floor:
                eff = floor
            hp_damage = eff * (raw_remaining / raw_atk)
        if hp_damage > hp[target]:
            hp_damage = hp[target]
        hp[target] -= hp_damage
    if not defer_death:
        shield_count, effect_count = _finish_damage_death_screening(actor, target, alive, alive_counts, team, hp, shield_count, s_key, s_source, s_target, s_remaining, s_initial, s_created, s_duration, s_linked_hot, s_linked_def, effect_count, e_kind, e_key, e_source, e_target, e_duration, e_created, e_stat, e_pct, e_value, e_taunter, e_id, atk_mod, def_mod)
    return shield_count, effect_count


@njit(cache=True)
def _apply_damage_mult_screening(actor, target, mult, atk, defense, atk_mod, def_mod, alive, alive_counts, team, hp, shield_count, s_key, s_source, s_target, s_remaining, s_initial, s_created, s_duration, s_linked_hot, s_linked_def, effect_count, e_kind, e_key, e_source, e_target, e_duration, e_created, e_stat, e_pct, e_value, e_taunter, e_id, defer_death=False):
    raw_atk = _current_atk(actor, atk, atk_mod)
    return _apply_raw_damage_screening(actor, target, raw_atk * mult, raw_atk, alive, alive_counts, team, hp, defense, atk_mod, def_mod, shield_count, s_key, s_source, s_target, s_remaining, s_initial, s_created, s_duration, s_linked_hot, s_linked_def, effect_count, e_kind, e_key, e_source, e_target, e_duration, e_created, e_stat, e_pct, e_value, e_taunter, e_id, defer_death)


@njit(cache=True)
def _apply_shield_screening(actor, target, key, value, duration, linked_hot, linked_def, tick, shield_count, s_key, s_source, s_target, s_remaining, s_initial, s_created, s_duration, s_linked_hot, s_linked_def):
    i = 0
    count = shield_count
    while i < count:
        if s_target[i] == target and s_key[i] == key:
            count = _remove_shield_at(i, count, s_key, s_source, s_target, s_remaining, s_initial, s_created, s_duration, s_linked_hot, s_linked_def)
            continue
        i += 1
    if count >= MAX_SHIELDS:
        # Fixed-size buffer guard: see _add_effect / _apply_shield.
        raise RuntimeError("shield array overflow: MAX_SHIELDS reached")
    pos = count
    s_key[pos] = key
    s_source[pos] = actor
    s_target[pos] = target
    s_remaining[pos] = value
    s_initial[pos] = value
    s_created[pos] = tick
    s_duration[pos] = duration
    s_linked_hot[pos] = linked_hot
    s_linked_def[pos] = linked_def
    return count + 1


@njit(cache=True)
def _apply_heal_screening_u(actor, target, amount, hot, alive, hp, max_hp, metrics):
    # Path B step 2 - additive screening wrapper.
    # Screening loop does not call this until step 3.
    # Remove this block of 3 functions to revert step 2.
    _apply_heal_screening(target, amount, alive, hp, max_hp)


@njit(cache=True)
def _apply_damage_mult_screening_u(actor, target, mult, n, atk, defense, atk_mod, def_mod, alive, alive_counts, team, hp, metrics, deaths, death_count, shield_count, s_key, s_source, s_target, s_remaining, s_initial, s_created, s_duration, s_linked_hot, s_linked_def, effect_count, e_kind, e_key, e_source, e_target, e_duration, e_created, e_stat, e_pct, e_value, e_taunter, e_id):
    # Path B step 2 - additive screening wrapper.
    # Screening loop does not call this until step 3.
    # Remove this block of 3 functions to revert step 2.
    shield_count, effect_count = _apply_damage_mult_screening(actor, target, mult, atk, defense, atk_mod, def_mod, alive, alive_counts, team, hp, shield_count, s_key, s_source, s_target, s_remaining, s_initial, s_created, s_duration, s_linked_hot, s_linked_def, effect_count, e_kind, e_key, e_source, e_target, e_duration, e_created, e_stat, e_pct, e_value, e_taunter, e_id)
    return 0.0, shield_count, effect_count, death_count


@njit(cache=True)
def _apply_shield_screening_u(actor, target, key, value, duration, linked_hot, linked_def, tick, metrics, shield_count, s_key, s_source, s_target, s_remaining, s_initial, s_created, s_duration, s_linked_hot, s_linked_def):
    # Path B step 2 - additive screening wrapper.
    # Screening loop does not call this until step 3.
    # Remove this block of 3 functions to revert step 2.
    return _apply_shield_screening(actor, target, key, value, duration, linked_hot, linked_def, tick, shield_count, s_key, s_source, s_target, s_remaining, s_initial, s_created, s_duration, s_linked_hot, s_linked_def)


# Path B step 3, reworked in step 4 to Path A (no @njit dispatcher arguments).
# Dispatcher arguments count as "dynamic globals" and disable Numba disk caching,
# which forces a full JIT recompile in every spawned worker process. Removing them
# keeps simulate_numba_battle / simulate_numba_screening_summary cacheable.
# _record_application / _record_application_noop are retained but now UNUSED; kept
# so reverting to the dispatcher-injection form is a small edit.
@njit(cache=True)
def _record_application(metrics, unit, metric_idx):
    metrics[unit, metric_idx] += 1.0


@njit(cache=True)
def _record_application_noop(metrics, unit, metric_idx):
    pass


# Path A shared skill-effect helper. Always writes into the metrics array it is
# given: the full loop passes its real metrics; the screening loop passes a
# throwaway metrics buffer it discards. No injected functions -> cacheable.
@njit(cache=True)
def _apply_skill_effects(
    actor, key, skill, effect_targets, effect_count_targets, tick,
    atk, atk_mod, defense, def_mod, alive, team, hp, max_hp, metrics,
    shield_count, s_key, s_source, s_target, s_remaining, s_initial,
    s_created, s_duration, s_linked_hot, s_linked_def,
    effect_count, next_effect_id, e_kind, e_key, e_source, e_target,
    e_duration, e_created, e_stat, e_pct, e_value, e_taunter, e_id,
):
    if skill[5] > 0.0:
        amount = _current_atk(actor, atk, atk_mod) * skill[5]
        for ti in range(effect_count_targets):
            _apply_heal(actor, effect_targets[ti], amount, False, alive, hp, max_hp, metrics)
    if skill[21] > 0.0:
        # EFF-013 (ruled D15, 2026-07-16): store the per-tick MULT; the heal
        # recalculates from the caster's CURRENT ATK at tick time.
        per_tick = skill[21] / skill[22]
        for ti in range(effect_count_targets):
            effect_count, next_effect_id = _add_effect(E_HOT, key, actor, effect_targets[ti], int(skill[22]), STAT_NONE, 0.0, per_tick, -1, tick, next_effect_id, effect_count, e_kind, e_key, e_source, e_target, e_duration, e_created, e_stat, e_pct, e_value, e_taunter, e_id, atk_mod, def_mod)
    if int(skill[6]) != 0:
        for ti in range(effect_count_targets):
            target = effect_targets[ti]
            value = (_current_def(actor, defense, def_mod, shield_count, s_target, s_remaining, s_linked_def) if int(skill[6]) == SHIELD_DEF else max_hp[actor]) * skill[7]
            linked_hot = skill[20] if skill[20] != 0.0 else 0.0
            linked_def = BUFF_PCT if int(skill[16]) != 0 and int(skill[19]) != 0 else 0.0
            shield_count = _apply_shield(actor, target, key, value, int(skill[8]), linked_hot, linked_def, tick, metrics, shield_count, s_key, s_source, s_target, s_remaining, s_initial, s_created, s_duration, s_linked_hot, s_linked_def)
    if int(skill[9]) != 0:
        for ti in range(effect_count_targets):
            target = effect_targets[ti]
            if team[target] != team[actor] and alive[target] == 1:
                effect_count, next_effect_id = _add_effect(E_DOT, key, actor, target, int(skill[10]), STAT_NONE, 0.0, 0.0, -1, tick, next_effect_id, effect_count, e_kind, e_key, e_source, e_target, e_duration, e_created, e_stat, e_pct, e_value, e_taunter, e_id, atk_mod, def_mod)
                metrics[actor, M_DOT_APPLICATIONS] += 1.0
    if int(skill[17]) != 0:
        for ti in range(effect_count_targets):
            target = effect_targets[ti]
            if team[target] != team[actor] and alive[target] == 1:
                effect_count, next_effect_id = _add_effect(E_DEBUFF, key, actor, target, int(skill[18]), STAT_DEF, BUFF_PCT, 0.0, -1, tick, next_effect_id, effect_count, e_kind, e_key, e_source, e_target, e_duration, e_created, e_stat, e_pct, e_value, e_taunter, e_id, atk_mod, def_mod)
                metrics[actor, M_DEBUFF_APPLICATIONS] += 1.0
    if int(skill[15]) != 0:
        for ti in range(effect_count_targets):
            target = effect_targets[ti]
            if team[target] == team[actor] and alive[target] == 1:
                effect_count, next_effect_id = _add_effect(E_BUFF, key, actor, target, int(skill[18]), STAT_ATK, BUFF_PCT, 0.0, -1, tick, next_effect_id, effect_count, e_kind, e_key, e_source, e_target, e_duration, e_created, e_stat, e_pct, e_value, e_taunter, e_id, atk_mod, def_mod)
                metrics[actor, M_BUFF_APPLICATIONS] += 1.0
    if int(skill[16]) != 0 and int(skill[19]) == 0:
        for ti in range(effect_count_targets):
            target = effect_targets[ti]
            if team[target] == team[actor] and alive[target] == 1:
                effect_count, next_effect_id = _add_effect(E_BUFF, key, actor, target, int(skill[18]), STAT_DEF, BUFF_PCT, 0.0, -1, tick, next_effect_id, effect_count, e_kind, e_key, e_source, e_target, e_duration, e_created, e_stat, e_pct, e_value, e_taunter, e_id, atk_mod, def_mod)
                metrics[actor, M_BUFF_APPLICATIONS] += 1.0
    if int(skill[11]) != 0:
        for ti in range(effect_count_targets):
            target = effect_targets[ti]
            if team[target] != team[actor] and alive[target] == 1:
                ei = effect_count - 1
                while ei >= 0:
                    if e_kind[ei] == E_TAUNT and e_target[ei] == target and e_key[ei] == key:
                        effect_count = _remove_effect_at(ei, effect_count, e_kind, e_key, e_source, e_target, e_duration, e_created, e_stat, e_pct, e_value, e_taunter, e_id, atk_mod, def_mod)
                    ei -= 1
                effect_count, next_effect_id = _add_effect(E_TAUNT, key, actor, target, int(skill[12]), STAT_NONE, 0.0, 0.0, actor, tick, next_effect_id, effect_count, e_kind, e_key, e_source, e_target, e_duration, e_created, e_stat, e_pct, e_value, e_taunter, e_id, atk_mod, def_mod)
                metrics[actor, M_TAUNT_APPLICATIONS] += 1.0
    if int(skill[13]) != 0:
        for ti in range(effect_count_targets):
            target = effect_targets[ti]
            if team[target] != team[actor] and alive[target] == 1:
                effect_count, next_effect_id = _add_effect(E_CC, key, actor, target, int(skill[14]), STAT_NONE, 0.0, 0.0, -1, tick, next_effect_id, effect_count, e_kind, e_key, e_source, e_target, e_duration, e_created, e_stat, e_pct, e_value, e_taunter, e_id, atk_mod, def_mod)
                metrics[actor, M_CC_APPLICATIONS] += 1.0
    return shield_count, effect_count, next_effect_id


@njit(cache=True)
def simulate_numba_battle(n, d_n, max_ticks, max_hp, atk, defense, speed, row, lane, team, module_id, skills):
    tick = 0
    hp = max_hp.copy()
    alive = np.zeros(MAX_UNITS, dtype=np.int64)
    acc = np.zeros(MAX_UNITS, dtype=np.float64)
    seq = np.zeros(MAX_UNITS, dtype=np.int64)
    cooldowns = np.zeros((MAX_UNITS, 3), dtype=np.int64)
    atk_mod = np.zeros(MAX_UNITS, dtype=np.float64)
    def_mod = np.zeros(MAX_UNITS, dtype=np.float64)
    metrics = np.zeros((MAX_UNITS, METRIC_COUNT), dtype=np.float64)
    skill_casts = np.zeros((MAX_UNITS, 3), dtype=np.float64)
    target_counts = np.zeros((MAX_UNITS, MAX_UNITS), dtype=np.float64)
    # deaths columns: 0=dying unit, 1=killing actor, 2=death tick (stamped at
    # end of each tick so damage helpers stay tick-agnostic). F7e.
    deaths = np.zeros((MAX_UNITS, 3), dtype=np.int64)
    death_count = 0
    deaths_stamped = 0
    alive_counts = np.zeros(2, dtype=np.int64)
    alive_counts[0] = d_n
    alive_counts[1] = n - d_n
    for i in range(n):
        alive[i] = 1

    e_kind = np.zeros(MAX_EFFECTS, dtype=np.int64)
    e_key = np.zeros(MAX_EFFECTS, dtype=np.int64)
    e_source = np.zeros(MAX_EFFECTS, dtype=np.int64)
    e_target = np.zeros(MAX_EFFECTS, dtype=np.int64)
    e_duration = np.zeros(MAX_EFFECTS, dtype=np.int64)
    e_created = np.zeros(MAX_EFFECTS, dtype=np.int64)
    e_stat = np.zeros(MAX_EFFECTS, dtype=np.int64)
    e_pct = np.zeros(MAX_EFFECTS, dtype=np.float64)
    e_value = np.zeros(MAX_EFFECTS, dtype=np.float64)
    e_taunter = np.zeros(MAX_EFFECTS, dtype=np.int64)
    e_id = np.zeros(MAX_EFFECTS, dtype=np.int64)
    effect_count = 0
    next_effect_id = 1

    s_key = np.zeros(MAX_SHIELDS, dtype=np.int64)
    s_source = np.zeros(MAX_SHIELDS, dtype=np.int64)
    s_target = np.zeros(MAX_SHIELDS, dtype=np.int64)
    s_remaining = np.zeros(MAX_SHIELDS, dtype=np.float64)
    s_initial = np.zeros(MAX_SHIELDS, dtype=np.float64)
    s_created = np.zeros(MAX_SHIELDS, dtype=np.int64)
    s_duration = np.zeros(MAX_SHIELDS, dtype=np.int64)
    s_linked_hot = np.zeros(MAX_SHIELDS, dtype=np.float64)
    s_linked_def = np.zeros(MAX_SHIELDS, dtype=np.float64)
    shield_count = 0
    dead_taunter_events = 0
    remaining = max_ticks

    base_targets = np.zeros(MAX_UNITS, dtype=np.int64)
    dmg_targets = np.zeros(MAX_UNITS, dtype=np.int64)
    effect_targets = np.zeros(MAX_UNITS, dtype=np.int64)
    snap_ids = np.zeros(MAX_EFFECTS, dtype=np.int64)

    while remaining > 0 and alive_counts[0] > 0 and alive_counts[1] > 0:
        tick += 1
        # LOOP-004 ladder (ruled 2026-07-16): accumulator, current Speed,
        # (Power Level dormant), Team A before B, formation order last resort
        # (lower formation rank row*3+lane acts first).
        total = 0.0
        actor = -1
        actor_acc = -1.0e100
        actor_speed = -1.0e100
        actor_team_priority = -1
        actor_rank = 99
        for idx in range(n):
            if alive[idx] == 0:
                continue
            spd = _current_speed(idx, speed)
            value = acc[idx] + spd
            acc[idx] = value
            total += spd
            priority = 1 if team[idx] == 0 else 0
            rank = row[idx] * 3 + lane[idx]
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
        if actor < 0:
            break
        acc[actor] -= total

        snap_count = effect_count
        for si in range(snap_count):
            snap_ids[si] = e_id[si]
        for si in range(snap_count):
            pos = _find_effect_id(effect_count, e_id, snap_ids[si])
            if pos < 0 or e_created[pos] >= tick:
                continue
            kind = e_kind[pos]
            source = e_source[pos]
            target = e_target[pos]
            if alive[source] == 0:
                effect_count = _remove_effect_at(pos, effect_count, e_kind, e_key, e_source, e_target, e_duration, e_created, e_stat, e_pct, e_value, e_taunter, e_id, atk_mod, def_mod)
                continue
            if source != actor and (kind == E_DOT or kind == E_HOT or kind == E_BUFF or kind == E_DEBUFF):
                continue
            if kind == E_DOT:
                # LOOP-011 (ruled 4a, 2026-07-16): applied effects do not
                # require a living caster; only the TARGET must be alive.
                if alive[target] == 1:
                    actual, shield_count, effect_count, death_count = _apply_damage_mult(source, target, DOT_MULT, n, atk, defense, atk_mod, def_mod, alive, alive_counts, team, hp, metrics, deaths, death_count, shield_count, s_key, s_source, s_target, s_remaining, s_initial, s_created, s_duration, s_linked_hot, s_linked_def, effect_count, e_kind, e_key, e_source, e_target, e_duration, e_created, e_stat, e_pct, e_value, e_taunter, e_id)
                    metrics[source, M_DOT_TICKS] += 1.0
                    metrics[source, M_DOT_DAMAGE] += actual
                pos = _find_effect_id(effect_count, e_id, snap_ids[si])
                if pos < 0:
                    continue
                e_duration[pos] -= 1
                if e_duration[pos] <= 0:
                    effect_count = _remove_effect_at(pos, effect_count, e_kind, e_key, e_source, e_target, e_duration, e_created, e_stat, e_pct, e_value, e_taunter, e_id, atk_mod, def_mod)
            elif kind == E_HOT:
                if alive[target] == 1:
                    _apply_heal(source, target, _current_atk(source, atk, atk_mod) * e_value[pos], True, alive, hp, max_hp, metrics)
                pos = _find_effect_id(effect_count, e_id, snap_ids[si])
                if pos < 0:
                    continue
                e_duration[pos] -= 1
                if e_duration[pos] <= 0:
                    effect_count = _remove_effect_at(pos, effect_count, e_kind, e_key, e_source, e_target, e_duration, e_created, e_stat, e_pct, e_value, e_taunter, e_id, atk_mod, def_mod)
            elif kind == E_BUFF or kind == E_DEBUFF:
                e_duration[pos] -= 1
                if e_duration[pos] <= 0:
                    effect_count = _remove_effect_at(pos, effect_count, e_kind, e_key, e_source, e_target, e_duration, e_created, e_stat, e_pct, e_value, e_taunter, e_id, atk_mod, def_mod)

        si = 0
        while si < shield_count:
            if alive[s_source[si]] == 0:
                shield_count = _remove_shield_at(si, shield_count, s_key, s_source, s_target, s_remaining, s_initial, s_created, s_duration, s_linked_hot, s_linked_def)
                continue
            if s_source[si] == actor and s_created[si] < tick and s_linked_hot[si] > 0.0 and s_remaining[si] > 0.0:
                if alive[s_target[si]] == 1:
                    _apply_heal(s_source[si], s_target[si], _current_atk(s_source[si], atk, atk_mod) * s_linked_hot[si], True, alive, hp, max_hp, metrics)
            if s_source[si] == actor and s_duration[si] >= 0 and s_created[si] < tick:
                s_duration[si] -= 1
                if s_duration[si] <= 0:
                    metrics[s_source[si], M_SHIELD_EXPIRED] += s_remaining[si]
                    shield_count = _remove_shield_at(si, shield_count, s_key, s_source, s_target, s_remaining, s_initial, s_created, s_duration, s_linked_hot, s_linked_def)
                    continue
            si += 1

        if alive[actor] == 1:
            metrics[actor, M_ACTIONS] += 1.0
            cc_pos = -1
            taunt_pos = -1
            for ei in range(effect_count):
                if e_target[ei] != actor:
                    continue
                if e_kind[ei] == E_CC and cc_pos < 0:
                    cc_pos = ei
                elif e_kind[ei] == E_TAUNT and taunt_pos < 0:
                    taunt_pos = ei
                if cc_pos >= 0 and taunt_pos >= 0:
                    break
            if cc_pos >= 0:
                metrics[actor, M_LOST_CC] += 1.0
                metrics[actor, M_COOLDOWN_FREEZES] += 1.0
                ctl_count = _control_snapshot(actor, effect_count, e_kind, e_target, e_id, snap_ids)
                effect_count = _tick_control_snapshot(ctl_count, snap_ids, effect_count, e_kind, e_key, e_source, e_target, e_duration, e_created, e_stat, e_pct, e_value, e_taunter, e_id, atk_mod, def_mod)
            else:
                acted = False
                while taunt_pos >= 0:
                    target = e_taunter[taunt_pos]
                    if target < 0 or alive[target] == 0:
                        dead_taunter_events += 1
                        effect_count = _remove_effect_at(taunt_pos, effect_count, e_kind, e_key, e_source, e_target, e_duration, e_created, e_stat, e_pct, e_value, e_taunter, e_id, atk_mod, def_mod)
                        taunt_pos = -1
                        for ei in range(effect_count):
                            if e_target[ei] == actor and e_kind[ei] == E_TAUNT:
                                taunt_pos = ei
                                break
                        continue
                    ctl_count = _control_snapshot(actor, effect_count, e_kind, e_target, e_id, snap_ids)
                    metrics[actor, M_COOLDOWN_FREEZES] += 1.0
                    metrics[actor, M_BASICS] += 1.0
                    metrics[actor, M_FORCED_BASICS] += 1.0
                    # TGT-017 (ruled 2026-07-18): the forced basic resolves a
                    # target via the FORCED rule - a selection and a rule use.
                    metrics[actor, M_TARGETS_SELECTED] += 1.0
                    metrics[actor, M_FORCED_TARGET_USES] += 1.0
                    target_counts[actor, target] += 1.0
                    _, shield_count, effect_count, death_count = _apply_damage_mult(actor, target, 0.80, n, atk, defense, atk_mod, def_mod, alive, alive_counts, team, hp, metrics, deaths, death_count, shield_count, s_key, s_source, s_target, s_remaining, s_initial, s_created, s_duration, s_linked_hot, s_linked_def, effect_count, e_kind, e_key, e_source, e_target, e_duration, e_created, e_stat, e_pct, e_value, e_taunter, e_id)
                    metrics[target, M_TAUNT_FORCED_BASICS_CAUSED] += 1.0
                    effect_count = _tick_control_snapshot(ctl_count, snap_ids, effect_count, e_kind, e_key, e_source, e_target, e_duration, e_created, e_stat, e_pct, e_value, e_taunter, e_id, atk_mod, def_mod)
                    acted = True
                    break
                if not acted:
                    cds = cooldowns[actor]
                    for ci in range(3):
                        if cds[ci] > 0:
                            cds[ci] -= 1
                    slot = -1
                    actor_seq = seq[actor]
                    for offset in range(3):
                        idx = (actor_seq + offset) % 3
                        if cds[idx] <= 0:
                            seq[actor] = (idx + 1) % 3
                            slot = idx
                            break
                    if slot < 0:
                        target = _default_target(actor, n, alive, team, row, lane)
                        # TGT-017: basic attacks are default-targeting events.
                        metrics[actor, M_DEFAULT_TARGET_USES] += 1.0
                        if target < 0:
                            metrics[actor, M_INVALID_TARGET_ATTEMPTS] += 1.0
                        if target >= 0:
                            metrics[actor, M_TARGETS_SELECTED] += 1.0
                            metrics[actor, M_BASICS] += 1.0
                            target_counts[actor, target] += 1.0
                            _, shield_count, effect_count, death_count = _apply_damage_mult(actor, target, 0.80, n, atk, defense, atk_mod, def_mod, alive, alive_counts, team, hp, metrics, deaths, death_count, shield_count, s_key, s_source, s_target, s_remaining, s_initial, s_created, s_duration, s_linked_hot, s_linked_def, effect_count, e_kind, e_key, e_source, e_target, e_duration, e_created, e_stat, e_pct, e_value, e_taunter, e_id)
                    else:
                        skill = skills[actor, slot]
                        key = int(skill[0])
                        cooldown = int(skill[1])
                        dmg_mult = skill[2]
                        dmg_type = int(skill[3])
                        target_rule = int(skill[4])
                        skill_casts[actor, key] += 1.0
                        cooldowns[actor, key] = cooldown
                        base_count = _select_targets(actor, target_rule, n, alive, team, row, lane, hp, max_hp, atk, atk_mod, speed, base_targets)
                        # TGT-017 targeting metrics (ruled S2, 2026-07-16).
                        metrics[actor, M_TARGETS_SELECTED] += base_count
                        if target_rule == TARGET_DEFAULT:
                            metrics[actor, M_DEFAULT_TARGET_USES] += 1.0
                        else:
                            metrics[actor, M_CONDITIONAL_TARGET_USES] += 1.0
                        if base_count == 0:
                            metrics[actor, M_INVALID_TARGET_ATTEMPTS] += 1.0
                        dmg_count = _expand_damage_targets(actor, dmg_type, base_targets, base_count, n, alive, team, row, dmg_targets)
                        if dmg_type == DMG_PARTIAL or dmg_type == DMG_FULL:
                            metrics[actor, M_AOE_TARGET_COUNT] += dmg_count
                        for ti in range(dmg_count):
                            target = dmg_targets[ti]
                            target_counts[actor, target] += 1.0
                            _, shield_count, effect_count, death_count = _apply_damage_mult(actor, target, dmg_mult, n, atk, defense, atk_mod, def_mod, alive, alive_counts, team, hp, metrics, deaths, death_count, shield_count, s_key, s_source, s_target, s_remaining, s_initial, s_created, s_duration, s_linked_hot, s_linked_def, effect_count, e_kind, e_key, e_source, e_target, e_duration, e_created, e_stat, e_pct, e_value, e_taunter, e_id, True)
                        for ti in range(dmg_count):
                            target = dmg_targets[ti]
                            shield_count, effect_count, death_count = _finish_damage_death(actor, target, alive, alive_counts, team, hp, deaths, death_count, shield_count, s_key, s_source, s_target, s_remaining, s_initial, s_created, s_duration, s_linked_hot, s_linked_def, effect_count, e_kind, e_key, e_source, e_target, e_duration, e_created, e_stat, e_pct, e_value, e_taunter, e_id, atk_mod, def_mod)
                        effect_count_targets = base_count
                        for ti in range(base_count):
                            effect_targets[ti] = base_targets[ti]
                        if target_rule == TARGET_ALL_ENEMIES:
                            effect_count_targets = _select_targets(actor, TARGET_ALL_ENEMIES, n, alive, team, row, lane, hp, max_hp, atk, atk_mod, speed, effect_targets)
                        elif target_rule == TARGET_ALL_ALLIES:
                            effect_count_targets = _select_targets(actor, TARGET_ALL_ALLIES, n, alive, team, row, lane, hp, max_hp, atk, atk_mod, speed, effect_targets)
                        if (dmg_type == DMG_PARTIAL or dmg_type == DMG_FULL) and (int(skill[17]) != 0 or int(skill[9]) != 0):
                            effect_count_targets = dmg_count
                            for ti in range(dmg_count):
                                effect_targets[ti] = dmg_targets[ti]
                        if int(skill[23]) == 0:
                            shield_count, effect_count, next_effect_id = _apply_skill_effects(
                                actor, module_id[actor] * 3 + key, skill, effect_targets, effect_count_targets, tick,
                                atk, atk_mod, defense, def_mod, alive, team, hp, max_hp, metrics,
                                shield_count, s_key, s_source, s_target, s_remaining, s_initial,
                                s_created, s_duration, s_linked_hot, s_linked_def,
                                effect_count, next_effect_id, e_kind, e_key, e_source, e_target,
                                e_duration, e_created, e_stat, e_pct, e_value, e_taunter, e_id,
                            )
                            # --- Path B step 3: original inline block commented out below.
                            # --- Revert step 3 = delete the _apply_skill_effects call above and uncomment this block.
                            # if skill[5] > 0.0:
                            #     amount = _current_atk(actor, atk, atk_mod) * skill[5]
                            #     for ti in range(effect_count_targets):
                            #         _apply_heal(actor, effect_targets[ti], amount, False, alive, hp, max_hp, metrics)
                            # if skill[21] > 0.0:
                            #     per_tick = _current_atk(actor, atk, atk_mod) * skill[21] / skill[22]
                            #     for ti in range(effect_count_targets):
                            #         effect_count, next_effect_id = _add_effect(E_HOT, key, actor, effect_targets[ti], int(skill[22]), STAT_NONE, 0.0, per_tick, -1, tick, next_effect_id, effect_count, e_kind, e_key, e_source, e_target, e_duration, e_created, e_stat, e_pct, e_value, e_taunter, e_id, atk_mod, def_mod)
                            # if int(skill[6]) != 0:
                            #     for ti in range(effect_count_targets):
                            #         target = effect_targets[ti]
                            #         value = (_current_def(actor, defense, def_mod, shield_count, s_target, s_remaining, s_linked_def) if int(skill[6]) == SHIELD_DEF else max_hp[actor]) * skill[7]
                            #         linked_hot = _current_atk(actor, atk, atk_mod) * skill[20] if skill[20] != 0.0 else 0.0
                            #         linked_def = BUFF_PCT if int(skill[16]) != 0 and int(skill[19]) != 0 else 0.0
                            #         shield_count = _apply_shield(actor, target, key, value, int(skill[8]), linked_hot, linked_def, tick, metrics, shield_count, s_key, s_source, s_target, s_remaining, s_initial, s_created, s_duration, s_linked_hot, s_linked_def)
                            # if int(skill[9]) != 0:
                            #     for ti in range(effect_count_targets):
                            #         target = effect_targets[ti]
                            #         if team[target] != team[actor] and alive[target] == 1:
                            #             effect_count, next_effect_id = _add_effect(E_DOT, key, actor, target, int(skill[10]), STAT_NONE, 0.0, 0.0, -1, tick, next_effect_id, effect_count, e_kind, e_key, e_source, e_target, e_duration, e_created, e_stat, e_pct, e_value, e_taunter, e_id, atk_mod, def_mod)
                            #             metrics[actor, M_DOT_APPLICATIONS] += 1.0
                            # if int(skill[17]) != 0:
                            #     for ti in range(effect_count_targets):
                            #         target = effect_targets[ti]
                            #         if team[target] != team[actor] and alive[target] == 1:
                            #             effect_count, next_effect_id = _add_effect(E_DEBUFF, key, actor, target, int(skill[18]), STAT_DEF, BUFF_PCT, 0.0, -1, tick, next_effect_id, effect_count, e_kind, e_key, e_source, e_target, e_duration, e_created, e_stat, e_pct, e_value, e_taunter, e_id, atk_mod, def_mod)
                            #             metrics[actor, M_DEBUFF_APPLICATIONS] += 1.0
                            # if int(skill[15]) != 0:
                            #     for ti in range(effect_count_targets):
                            #         target = effect_targets[ti]
                            #         if team[target] == team[actor] and alive[target] == 1:
                            #             effect_count, next_effect_id = _add_effect(E_BUFF, key, actor, target, int(skill[18]), STAT_ATK, BUFF_PCT, 0.0, -1, tick, next_effect_id, effect_count, e_kind, e_key, e_source, e_target, e_duration, e_created, e_stat, e_pct, e_value, e_taunter, e_id, atk_mod, def_mod)
                            #             metrics[actor, M_BUFF_APPLICATIONS] += 1.0
                            # if int(skill[16]) != 0 and int(skill[19]) == 0:
                            #     for ti in range(effect_count_targets):
                            #         target = effect_targets[ti]
                            #         if team[target] == team[actor] and alive[target] == 1:
                            #             effect_count, next_effect_id = _add_effect(E_BUFF, key, actor, target, int(skill[18]), STAT_DEF, BUFF_PCT, 0.0, -1, tick, next_effect_id, effect_count, e_kind, e_key, e_source, e_target, e_duration, e_created, e_stat, e_pct, e_value, e_taunter, e_id, atk_mod, def_mod)
                            #             metrics[actor, M_BUFF_APPLICATIONS] += 1.0
                            # if int(skill[11]) != 0:
                            #     for ti in range(effect_count_targets):
                            #         target = effect_targets[ti]
                            #         if team[target] != team[actor] and alive[target] == 1:
                            #             ei = effect_count - 1
                            #             while ei >= 0:
                            #                 if e_kind[ei] == E_TAUNT and e_target[ei] == target and e_key[ei] == key:
                            #                     effect_count = _remove_effect_at(ei, effect_count, e_kind, e_key, e_source, e_target, e_duration, e_created, e_stat, e_pct, e_value, e_taunter, e_id, atk_mod, def_mod)
                            #                 ei -= 1
                            #             effect_count, next_effect_id = _add_effect(E_TAUNT, key, actor, target, int(skill[12]), STAT_NONE, 0.0, 0.0, actor, tick, next_effect_id, effect_count, e_kind, e_key, e_source, e_target, e_duration, e_created, e_stat, e_pct, e_value, e_taunter, e_id, atk_mod, def_mod)
                            #             metrics[actor, M_TAUNT_APPLICATIONS] += 1.0
                            # if int(skill[13]) != 0:
                            #     for ti in range(effect_count_targets):
                            #         target = effect_targets[ti]
                            #         if team[target] != team[actor] and alive[target] == 1:
                            #             effect_count, next_effect_id = _add_effect(E_CC, key, actor, target, int(skill[14]), STAT_NONE, 0.0, 0.0, -1, tick, next_effect_id, effect_count, e_kind, e_key, e_source, e_target, e_duration, e_created, e_stat, e_pct, e_value, e_taunter, e_id, atk_mod, def_mod)
                            #             metrics[actor, M_CC_APPLICATIONS] += 1.0
        while deaths_stamped < death_count:
            deaths[deaths_stamped, 2] = tick
            deaths_stamped += 1
        remaining -= 1

    for si in range(shield_count):
        metrics[s_source[si], M_SHIELD_REMAINING_END] += s_remaining[si]
    return tick, alive_counts, hp, alive, metrics, skill_casts, target_counts, deaths, death_count, dead_taunter_events


@njit(cache=True)
def simulate_numba_summary(n, d_n, max_ticks, max_hp, atk, defense, speed, row, lane, team, module_id, skills):
    tick, alive_counts, hp, alive, metrics, skill_casts, target_counts, deaths, death_count, _ = simulate_numba_battle(
        n, d_n, max_ticks, max_hp, atk, defense, speed, row, lane, team, module_id, skills
    )
    team_a_hp = 0.0
    team_b_hp = 0.0
    for idx in range(n):
        if alive[idx] == 0:
            continue
        if team[idx] == 0:
            team_a_hp += hp[idx]
        else:
            team_b_hp += hp[idx]
    totals = _side_metric_totals_array(metrics, skill_casts, target_counts, deaths, death_count, team, n)
    return tick, alive_counts[0], alive_counts[1], team_a_hp, team_b_hp, totals


@njit(cache=True)
def simulate_numba_compact_summary(n, d_n, max_ticks, max_hp, atk, defense, speed, row, lane, team, module_id, skills):
    tick, alive_counts, hp, alive, _, _, _, _, _, _ = simulate_numba_battle(
        n, d_n, max_ticks, max_hp, atk, defense, speed, row, lane, team, module_id, skills
    )
    team_a_hp = 0.0
    team_b_hp = 0.0
    for idx in range(n):
        if alive[idx] == 0:
            continue
        if team[idx] == 0:
            team_a_hp += hp[idx]
        else:
            team_b_hp += hp[idx]
    return tick, alive_counts[0], alive_counts[1], team_a_hp, team_b_hp


@njit(cache=True)
def simulate_numba_screening_summary(n, d_n, max_ticks, max_hp, atk, defense, speed, row, lane, team, module_id, skills):
    tick = 0
    hp = max_hp.copy()
    alive = np.zeros(MAX_UNITS, dtype=np.int64)
    acc = np.zeros(MAX_UNITS, dtype=np.float64)
    seq = np.zeros(MAX_UNITS, dtype=np.int64)
    cooldowns = np.zeros((MAX_UNITS, 3), dtype=np.int64)
    atk_mod = np.zeros(MAX_UNITS, dtype=np.float64)
    def_mod = np.zeros(MAX_UNITS, dtype=np.float64)
    alive_counts = np.zeros(2, dtype=np.int64)
    alive_counts[0] = d_n
    alive_counts[1] = n - d_n
    for i in range(n):
        alive[i] = 1

    e_kind = np.zeros(MAX_EFFECTS, dtype=np.int64)
    e_key = np.zeros(MAX_EFFECTS, dtype=np.int64)
    e_source = np.zeros(MAX_EFFECTS, dtype=np.int64)
    e_target = np.zeros(MAX_EFFECTS, dtype=np.int64)
    e_duration = np.zeros(MAX_EFFECTS, dtype=np.int64)
    e_created = np.zeros(MAX_EFFECTS, dtype=np.int64)
    e_stat = np.zeros(MAX_EFFECTS, dtype=np.int64)
    e_pct = np.zeros(MAX_EFFECTS, dtype=np.float64)
    e_value = np.zeros(MAX_EFFECTS, dtype=np.float64)
    e_taunter = np.zeros(MAX_EFFECTS, dtype=np.int64)
    e_id = np.zeros(MAX_EFFECTS, dtype=np.int64)
    effect_count = 0
    next_effect_id = 1

    s_key = np.zeros(MAX_SHIELDS, dtype=np.int64)
    s_source = np.zeros(MAX_SHIELDS, dtype=np.int64)
    s_target = np.zeros(MAX_SHIELDS, dtype=np.int64)
    s_remaining = np.zeros(MAX_SHIELDS, dtype=np.float64)
    s_initial = np.zeros(MAX_SHIELDS, dtype=np.float64)
    s_created = np.zeros(MAX_SHIELDS, dtype=np.int64)
    s_duration = np.zeros(MAX_SHIELDS, dtype=np.int64)
    s_linked_hot = np.zeros(MAX_SHIELDS, dtype=np.float64)
    s_linked_def = np.zeros(MAX_SHIELDS, dtype=np.float64)
    shield_count = 0
    remaining = max_ticks

    base_targets = np.zeros(MAX_UNITS, dtype=np.int64)
    dmg_targets = np.zeros(MAX_UNITS, dtype=np.int64)
    effect_targets = np.zeros(MAX_UNITS, dtype=np.int64)
    snap_ids = np.zeros(MAX_EFFECTS, dtype=np.int64)
    # Path B step 3: dummy metrics buffer to satisfy _apply_skill_effects' uniform
    # signature. Screening's injected _u/no-op functions never write it. Revert
    # step 3 = remove this line.
    metrics = np.zeros((MAX_UNITS, METRIC_COUNT), dtype=np.float64)

    while remaining > 0 and alive_counts[0] > 0 and alive_counts[1] > 0:
        tick += 1
        # LOOP-004 ladder (ruled 2026-07-16): accumulator, current Speed,
        # (Power Level dormant), Team A before B, formation order last resort
        # (lower formation rank row*3+lane acts first).
        total = 0.0
        actor = -1
        actor_acc = -1.0e100
        actor_speed = -1.0e100
        actor_team_priority = -1
        actor_rank = 99
        for idx in range(n):
            if alive[idx] == 0:
                continue
            spd = _current_speed(idx, speed)
            value = acc[idx] + spd
            acc[idx] = value
            total += spd
            priority = 1 if team[idx] == 0 else 0
            rank = row[idx] * 3 + lane[idx]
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
        if actor < 0:
            break
        acc[actor] -= total

        snap_count = effect_count
        for si in range(snap_count):
            snap_ids[si] = e_id[si]
        for si in range(snap_count):
            pos = _find_effect_id(effect_count, e_id, snap_ids[si])
            if pos < 0 or e_created[pos] >= tick:
                continue
            kind = e_kind[pos]
            source = e_source[pos]
            target = e_target[pos]
            if alive[source] == 0:
                effect_count = _remove_effect_at(pos, effect_count, e_kind, e_key, e_source, e_target, e_duration, e_created, e_stat, e_pct, e_value, e_taunter, e_id, atk_mod, def_mod)
                continue
            if source != actor and (kind == E_DOT or kind == E_HOT or kind == E_BUFF or kind == E_DEBUFF):
                continue
            if kind == E_DOT:
                # LOOP-011 (ruled 4a, 2026-07-16): applied effects do not
                # require a living caster; only the TARGET must be alive.
                if alive[target] == 1:
                    shield_count, effect_count = _apply_damage_mult_screening(source, target, DOT_MULT, atk, defense, atk_mod, def_mod, alive, alive_counts, team, hp, shield_count, s_key, s_source, s_target, s_remaining, s_initial, s_created, s_duration, s_linked_hot, s_linked_def, effect_count, e_kind, e_key, e_source, e_target, e_duration, e_created, e_stat, e_pct, e_value, e_taunter, e_id)
                pos = _find_effect_id(effect_count, e_id, snap_ids[si])
                if pos < 0:
                    continue
                e_duration[pos] -= 1
                if e_duration[pos] <= 0:
                    effect_count = _remove_effect_at(pos, effect_count, e_kind, e_key, e_source, e_target, e_duration, e_created, e_stat, e_pct, e_value, e_taunter, e_id, atk_mod, def_mod)
            elif kind == E_HOT:
                if alive[target] == 1:
                    _apply_heal_screening(target, _current_atk(source, atk, atk_mod) * e_value[pos], alive, hp, max_hp)
                pos = _find_effect_id(effect_count, e_id, snap_ids[si])
                if pos < 0:
                    continue
                e_duration[pos] -= 1
                if e_duration[pos] <= 0:
                    effect_count = _remove_effect_at(pos, effect_count, e_kind, e_key, e_source, e_target, e_duration, e_created, e_stat, e_pct, e_value, e_taunter, e_id, atk_mod, def_mod)
            elif kind == E_BUFF or kind == E_DEBUFF:
                e_duration[pos] -= 1
                if e_duration[pos] <= 0:
                    effect_count = _remove_effect_at(pos, effect_count, e_kind, e_key, e_source, e_target, e_duration, e_created, e_stat, e_pct, e_value, e_taunter, e_id, atk_mod, def_mod)

        si = 0
        while si < shield_count:
            if alive[s_source[si]] == 0:
                shield_count = _remove_shield_at(si, shield_count, s_key, s_source, s_target, s_remaining, s_initial, s_created, s_duration, s_linked_hot, s_linked_def)
                continue
            if s_source[si] == actor and s_created[si] < tick and s_linked_hot[si] > 0.0 and s_remaining[si] > 0.0:
                if alive[s_target[si]] == 1:
                    _apply_heal_screening(s_target[si], _current_atk(s_source[si], atk, atk_mod) * s_linked_hot[si], alive, hp, max_hp)
            if s_source[si] == actor and s_duration[si] >= 0 and s_created[si] < tick:
                s_duration[si] -= 1
                if s_duration[si] <= 0:
                    shield_count = _remove_shield_at(si, shield_count, s_key, s_source, s_target, s_remaining, s_initial, s_created, s_duration, s_linked_hot, s_linked_def)
                    continue
            si += 1

        if alive[actor] == 1:
            cc_pos = -1
            taunt_pos = -1
            for ei in range(effect_count):
                if e_target[ei] != actor:
                    continue
                if e_kind[ei] == E_CC:
                    cc_pos = ei
                    break
                if e_kind[ei] == E_TAUNT and taunt_pos < 0:
                    taunt_pos = ei
            if cc_pos >= 0:
                ctl_count = _control_snapshot(actor, effect_count, e_kind, e_target, e_id, snap_ids)
                effect_count = _tick_control_snapshot(ctl_count, snap_ids, effect_count, e_kind, e_key, e_source, e_target, e_duration, e_created, e_stat, e_pct, e_value, e_taunter, e_id, atk_mod, def_mod)
            else:
                acted = False
                while taunt_pos >= 0:
                    target = e_taunter[taunt_pos]
                    if target < 0 or alive[target] == 0:
                        effect_count = _remove_effect_at(taunt_pos, effect_count, e_kind, e_key, e_source, e_target, e_duration, e_created, e_stat, e_pct, e_value, e_taunter, e_id, atk_mod, def_mod)
                        taunt_pos = -1
                        for ei in range(effect_count):
                            if e_target[ei] == actor and e_kind[ei] == E_TAUNT:
                                taunt_pos = ei
                                break
                        continue
                    ctl_count = _control_snapshot(actor, effect_count, e_kind, e_target, e_id, snap_ids)
                    shield_count, effect_count = _apply_damage_mult_screening(actor, target, 0.80, atk, defense, atk_mod, def_mod, alive, alive_counts, team, hp, shield_count, s_key, s_source, s_target, s_remaining, s_initial, s_created, s_duration, s_linked_hot, s_linked_def, effect_count, e_kind, e_key, e_source, e_target, e_duration, e_created, e_stat, e_pct, e_value, e_taunter, e_id)
                    effect_count = _tick_control_snapshot(ctl_count, snap_ids, effect_count, e_kind, e_key, e_source, e_target, e_duration, e_created, e_stat, e_pct, e_value, e_taunter, e_id, atk_mod, def_mod)
                    acted = True
                    break
                if not acted:
                    cds = cooldowns[actor]
                    for ci in range(3):
                        if cds[ci] > 0:
                            cds[ci] -= 1
                    slot = -1
                    actor_seq = seq[actor]
                    for offset in range(3):
                        idx = (actor_seq + offset) % 3
                        if cds[idx] <= 0:
                            seq[actor] = (idx + 1) % 3
                            slot = idx
                            break
                    if slot < 0:
                        target = _default_target(actor, n, alive, team, row, lane)
                        if target >= 0:
                            shield_count, effect_count = _apply_damage_mult_screening(actor, target, 0.80, atk, defense, atk_mod, def_mod, alive, alive_counts, team, hp, shield_count, s_key, s_source, s_target, s_remaining, s_initial, s_created, s_duration, s_linked_hot, s_linked_def, effect_count, e_kind, e_key, e_source, e_target, e_duration, e_created, e_stat, e_pct, e_value, e_taunter, e_id)
                    else:
                        skill = skills[actor, slot]
                        key = int(skill[0])
                        cooldown = int(skill[1])
                        dmg_mult = skill[2]
                        dmg_type = int(skill[3])
                        target_rule = int(skill[4])
                        cooldowns[actor, key] = cooldown
                        base_count = _select_targets(actor, target_rule, n, alive, team, row, lane, hp, max_hp, atk, atk_mod, speed, base_targets)
                        dmg_count = _expand_damage_targets(actor, dmg_type, base_targets, base_count, n, alive, team, row, dmg_targets)
                        for ti in range(dmg_count):
                            target = dmg_targets[ti]
                            shield_count, effect_count = _apply_damage_mult_screening(actor, target, dmg_mult, atk, defense, atk_mod, def_mod, alive, alive_counts, team, hp, shield_count, s_key, s_source, s_target, s_remaining, s_initial, s_created, s_duration, s_linked_hot, s_linked_def, effect_count, e_kind, e_key, e_source, e_target, e_duration, e_created, e_stat, e_pct, e_value, e_taunter, e_id, True)
                        for ti in range(dmg_count):
                            target = dmg_targets[ti]
                            shield_count, effect_count = _finish_damage_death_screening(actor, target, alive, alive_counts, team, hp, shield_count, s_key, s_source, s_target, s_remaining, s_initial, s_created, s_duration, s_linked_hot, s_linked_def, effect_count, e_kind, e_key, e_source, e_target, e_duration, e_created, e_stat, e_pct, e_value, e_taunter, e_id, atk_mod, def_mod)
                        effect_count_targets = base_count
                        for ti in range(base_count):
                            effect_targets[ti] = base_targets[ti]
                        if target_rule == TARGET_ALL_ENEMIES:
                            effect_count_targets = _select_targets(actor, TARGET_ALL_ENEMIES, n, alive, team, row, lane, hp, max_hp, atk, atk_mod, speed, effect_targets)
                        elif target_rule == TARGET_ALL_ALLIES:
                            effect_count_targets = _select_targets(actor, TARGET_ALL_ALLIES, n, alive, team, row, lane, hp, max_hp, atk, atk_mod, speed, effect_targets)
                        if (dmg_type == DMG_PARTIAL or dmg_type == DMG_FULL) and (int(skill[17]) != 0 or int(skill[9]) != 0):
                            effect_count_targets = dmg_count
                            for ti in range(dmg_count):
                                effect_targets[ti] = dmg_targets[ti]
                        if int(skill[23]) == 0:
                            shield_count, effect_count, next_effect_id = _apply_skill_effects(
                                actor, module_id[actor] * 3 + key, skill, effect_targets, effect_count_targets, tick,
                                atk, atk_mod, defense, def_mod, alive, team, hp, max_hp, metrics,
                                shield_count, s_key, s_source, s_target, s_remaining, s_initial,
                                s_created, s_duration, s_linked_hot, s_linked_def,
                                effect_count, next_effect_id, e_kind, e_key, e_source, e_target,
                                e_duration, e_created, e_stat, e_pct, e_value, e_taunter, e_id,
                            )
                            # --- Path B step 3: original inline block commented out below.
                            # --- Revert step 3 = delete the _apply_skill_effects call above and uncomment this block.
                            # if skill[5] > 0.0:
                            #     amount = _current_atk(actor, atk, atk_mod) * skill[5]
                            #     for ti in range(effect_count_targets):
                            #         _apply_heal_screening(effect_targets[ti], amount, alive, hp, max_hp)
                            # if skill[21] > 0.0:
                            #     per_tick = _current_atk(actor, atk, atk_mod) * skill[21] / skill[22]
                            #     for ti in range(effect_count_targets):
                            #         effect_count, next_effect_id = _add_effect(E_HOT, key, actor, effect_targets[ti], int(skill[22]), STAT_NONE, 0.0, per_tick, -1, tick, next_effect_id, effect_count, e_kind, e_key, e_source, e_target, e_duration, e_created, e_stat, e_pct, e_value, e_taunter, e_id, atk_mod, def_mod)
                            # if int(skill[6]) != 0:
                            #     for ti in range(effect_count_targets):
                            #         target = effect_targets[ti]
                            #         value = (_current_def(actor, defense, def_mod, shield_count, s_target, s_remaining, s_linked_def) if int(skill[6]) == SHIELD_DEF else max_hp[actor]) * skill[7]
                            #         linked_hot = _current_atk(actor, atk, atk_mod) * skill[20] if skill[20] != 0.0 else 0.0
                            #         linked_def = BUFF_PCT if int(skill[16]) != 0 and int(skill[19]) != 0 else 0.0
                            #         shield_count = _apply_shield_screening(actor, target, key, value, int(skill[8]), linked_hot, linked_def, tick, shield_count, s_key, s_source, s_target, s_remaining, s_initial, s_created, s_duration, s_linked_hot, s_linked_def)
                            # if int(skill[9]) != 0:
                            #     for ti in range(effect_count_targets):
                            #         target = effect_targets[ti]
                            #         if team[target] != team[actor] and alive[target] == 1:
                            #             effect_count, next_effect_id = _add_effect(E_DOT, key, actor, target, int(skill[10]), STAT_NONE, 0.0, 0.0, -1, tick, next_effect_id, effect_count, e_kind, e_key, e_source, e_target, e_duration, e_created, e_stat, e_pct, e_value, e_taunter, e_id, atk_mod, def_mod)
                            # if int(skill[17]) != 0:
                            #     for ti in range(effect_count_targets):
                            #         target = effect_targets[ti]
                            #         if team[target] != team[actor] and alive[target] == 1:
                            #             effect_count, next_effect_id = _add_effect(E_DEBUFF, key, actor, target, int(skill[18]), STAT_DEF, BUFF_PCT, 0.0, -1, tick, next_effect_id, effect_count, e_kind, e_key, e_source, e_target, e_duration, e_created, e_stat, e_pct, e_value, e_taunter, e_id, atk_mod, def_mod)
                            # if int(skill[15]) != 0:
                            #     for ti in range(effect_count_targets):
                            #         target = effect_targets[ti]
                            #         if team[target] == team[actor] and alive[target] == 1:
                            #             effect_count, next_effect_id = _add_effect(E_BUFF, key, actor, target, int(skill[18]), STAT_ATK, BUFF_PCT, 0.0, -1, tick, next_effect_id, effect_count, e_kind, e_key, e_source, e_target, e_duration, e_created, e_stat, e_pct, e_value, e_taunter, e_id, atk_mod, def_mod)
                            # if int(skill[16]) != 0 and int(skill[19]) == 0:
                            #     for ti in range(effect_count_targets):
                            #         target = effect_targets[ti]
                            #         if team[target] == team[actor] and alive[target] == 1:
                            #             effect_count, next_effect_id = _add_effect(E_BUFF, key, actor, target, int(skill[18]), STAT_DEF, BUFF_PCT, 0.0, -1, tick, next_effect_id, effect_count, e_kind, e_key, e_source, e_target, e_duration, e_created, e_stat, e_pct, e_value, e_taunter, e_id, atk_mod, def_mod)
                            # if int(skill[11]) != 0:
                            #     for ti in range(effect_count_targets):
                            #         target = effect_targets[ti]
                            #         if team[target] != team[actor] and alive[target] == 1:
                            #             ei = effect_count - 1
                            #             while ei >= 0:
                            #                 if e_kind[ei] == E_TAUNT and e_target[ei] == target and e_key[ei] == key:
                            #                     effect_count = _remove_effect_at(ei, effect_count, e_kind, e_key, e_source, e_target, e_duration, e_created, e_stat, e_pct, e_value, e_taunter, e_id, atk_mod, def_mod)
                            #                 ei -= 1
                            #             effect_count, next_effect_id = _add_effect(E_TAUNT, key, actor, target, int(skill[12]), STAT_NONE, 0.0, 0.0, actor, tick, next_effect_id, effect_count, e_kind, e_key, e_source, e_target, e_duration, e_created, e_stat, e_pct, e_value, e_taunter, e_id, atk_mod, def_mod)
                            # if int(skill[13]) != 0:
                            #     for ti in range(effect_count_targets):
                            #         target = effect_targets[ti]
                            #         if team[target] != team[actor] and alive[target] == 1:
                            #             effect_count, next_effect_id = _add_effect(E_CC, key, actor, target, int(skill[14]), STAT_NONE, 0.0, 0.0, -1, tick, next_effect_id, effect_count, e_kind, e_key, e_source, e_target, e_duration, e_created, e_stat, e_pct, e_value, e_taunter, e_id, atk_mod, def_mod)
        remaining -= 1

    team_a_hp = 0.0
    team_b_hp = 0.0
    for idx in range(n):
        if alive[idx] == 0:
            continue
        if team[idx] == 0:
            team_a_hp += hp[idx]
        else:
            team_b_hp += hp[idx]
    return tick, alive_counts[0], alive_counts[1], team_a_hp, team_b_hp


def stacked_screening_pools(arrays, team_size: int):
    # Pools are only valid for a uniform-size team list; team_size comes from
    # the team SPEC (never from padded array width — the padded slots are zeros).
    team_count = len(arrays)
    pool_hp = np.stack([team_arrays[0] for team_arrays in arrays])
    pool_atk = np.stack([team_arrays[1] for team_arrays in arrays])
    pool_def = np.stack([team_arrays[2] for team_arrays in arrays])
    pool_speed = np.stack([team_arrays[3] for team_arrays in arrays])
    pool_row = np.stack([team_arrays[4] for team_arrays in arrays])
    pool_lane = np.stack([team_arrays[5] for team_arrays in arrays])
    pool_module = np.stack([team_arrays[6] for team_arrays in arrays])
    pool_skills = np.stack([team_arrays[7] for team_arrays in arrays])
    for pool in (pool_hp, pool_atk, pool_def, pool_speed, pool_row, pool_lane, pool_module):
        if pool.shape != (team_count, 5):
            raise ValueError(f"stacked screening pool shape {pool.shape} != ({team_count}, 5)")
    if pool_skills.shape != (team_count, 5, 3, SKILL_WIDTH):
        raise ValueError(f"stacked screening skills shape {pool_skills.shape}")
    if not (1 <= team_size <= 5):
        raise ValueError(f"invalid screening team_size {team_size}")
    return pool_hp, pool_atk, pool_def, pool_speed, pool_row, pool_lane, pool_module, pool_skills


@njit(cache=True)
def simulate_numba_screening_range(
    team_count, team_size, max_ticks, start_row, end_row,
    pool_hp, pool_atk, pool_def, pool_speed, pool_row, pool_lane, pool_module, pool_skills,
):
    # Batch form of the screening row range: one dispatch per RANGE instead of
    # per battle. Per-battle semantics are simulate_numba_screening_summary
    # unchanged; this only moves the workspace fill and the integer stat fold
    # in-kernel. Slots >= 2*team_size stay zero, matching the zero-initialized
    # combined_team_workspace the per-battle path used.
    n = team_size * 2
    max_hp = np.zeros(MAX_UNITS, dtype=np.float64)
    atk = np.zeros(MAX_UNITS, dtype=np.float64)
    defense = np.zeros(MAX_UNITS, dtype=np.float64)
    speed = np.zeros(MAX_UNITS, dtype=np.float64)
    row = np.zeros(MAX_UNITS, dtype=np.int64)
    lane = np.zeros(MAX_UNITS, dtype=np.int64)
    team = np.zeros(MAX_UNITS, dtype=np.int64)
    module_id = np.zeros(MAX_UNITS, dtype=np.int64)
    skills = np.zeros((MAX_UNITS, 3, SKILL_WIDTH), dtype=np.float64)

    team_battles = np.zeros(team_count, dtype=np.int64)
    team_wins = np.zeros(team_count, dtype=np.int64)
    team_attack_battles = np.zeros(team_count, dtype=np.int64)
    team_attack_wins = np.zeros(team_count, dtype=np.int64)
    team_defense_battles = np.zeros(team_count, dtype=np.int64)
    team_defense_wins = np.zeros(team_count, dtype=np.int64)
    team_tick_cap_count = np.zeros(team_count, dtype=np.int64)
    team_tick_sum = np.zeros(team_count, dtype=np.int64)
    attacker_clears = 0
    defender_holds = 0
    tick_cap_rows = 0
    tick_sum_total = 0
    rows_processed = 0

    for row_index in range(start_row, end_row):
        defender_idx = row_index // team_count
        attacker_idx = row_index % team_count
        for i in range(team_size):
            out = team_size + i
            max_hp[i] = pool_hp[defender_idx, i]
            atk[i] = pool_atk[defender_idx, i]
            defense[i] = pool_def[defender_idx, i]
            speed[i] = pool_speed[defender_idx, i]
            row[i] = pool_row[defender_idx, i]
            lane[i] = pool_lane[defender_idx, i]
            team[i] = 0
            module_id[i] = pool_module[defender_idx, i]
            max_hp[out] = pool_hp[attacker_idx, i]
            atk[out] = pool_atk[attacker_idx, i]
            defense[out] = pool_def[attacker_idx, i]
            speed[out] = pool_speed[attacker_idx, i]
            row[out] = pool_row[attacker_idx, i]
            lane[out] = pool_lane[attacker_idx, i]
            team[out] = 1
            module_id[out] = pool_module[attacker_idx, i]
            for slot in range(3):
                for field in range(SKILL_WIDTH):
                    skills[i, slot, field] = pool_skills[defender_idx, i, slot, field]
                    skills[out, slot, field] = pool_skills[attacker_idx, i, slot, field]

        tick, alive_a, alive_b, _hp_a, _hp_b = simulate_numba_screening_summary(
            n, team_size, max_ticks, max_hp, atk, defense, speed, row, lane, team, module_id, skills
        )
        # outcome_from_alive semantics: attacker_clear iff team A eliminated
        # with B alive; everything else is defender_hold; tick_cap iff both alive.
        attacker_won = 1 if (alive_a == 0 and alive_b > 0) else 0
        defender_won = 1 - attacker_won
        tick_cap = 1 if (alive_a > 0 and alive_b > 0) else 0
        tick_int = np.int64(tick)

        team_battles[defender_idx] += 1
        team_defense_battles[defender_idx] += 1
        if defender_won == 1:
            team_defense_wins[defender_idx] += 1
            team_wins[defender_idx] += 1
        team_tick_cap_count[defender_idx] += tick_cap
        team_tick_sum[defender_idx] += tick_int

        team_battles[attacker_idx] += 1
        team_attack_battles[attacker_idx] += 1
        if attacker_won == 1:
            team_attack_wins[attacker_idx] += 1
            team_wins[attacker_idx] += 1
        team_tick_cap_count[attacker_idx] += tick_cap
        team_tick_sum[attacker_idx] += tick_int

        tick_cap_rows += tick_cap
        attacker_clears += attacker_won
        defender_holds += defender_won
        tick_sum_total += int(tick_int)
        rows_processed += 1

    return (
        rows_processed, attacker_clears, defender_holds, tick_cap_rows, tick_sum_total,
        team_battles, team_wins, team_attack_battles, team_attack_wins,
        team_defense_battles, team_defense_wins, team_tick_cap_count, team_tick_sum,
    )


def numba_battle_result(defender: TeamSpec, attacker: TeamSpec, max_ticks: int):
    arrays = combine_team_arrays(numba_team_arrays(defender), numba_team_arrays(attacker))
    return simulate_numba_battle(*arrays[:2], max_ticks, *arrays[3:])


def side_metric_totals_numba(result, team_arr: np.ndarray, side: int, n: int) -> dict[str, int | float]:
    _, _, _, _, metrics, skill_casts, target_counts, deaths, death_count, _ = result
    indexes = [idx for idx in range(n) if team_arr[idx] == side]
    rows: dict[str, int | float] = {}
    for field in EXPORTED_METRIC_FIELDS:
        if field.startswith("skill_casts_"):
            slot = {"skill_casts_s1": K_S1, "skill_casts_s2": K_S2, "skill_casts_ult": K_ULT}[field]
            rows[field] = sum(skill_casts[idx, slot] for idx in indexes)
        elif field == "target_events":
            rows[field] = sum(float(np.sum(target_counts[idx, :n])) for idx in indexes)
        elif field == "unique_targets":
            rows[field] = sum(int(np.count_nonzero(target_counts[idx, :n])) for idx in indexes)
        elif field == "damage_prevented_total":
            # D6 derived: own shields' absorption + own DEF prevention.
            rows[field] = sum(metrics[idx, M_DAMAGE_ABSORBED_BY_SHIELD] + metrics[idx, M_DAMAGE_PREVENTED_BY_DEF] for idx in indexes)
        else:
            rows[field] = sum(metrics[idx, METRIC_FIELD_TO_INDEX[field]] for idx in indexes)
    rows["death_count"] = sum(1 for i in range(death_count) if team_arr[deaths[i, 0]] == side)
    return rows


@njit(cache=True)
def _side_metric_totals_array(metrics, skill_casts, target_counts, deaths, death_count, team_arr, n):
    totals = np.zeros((2, SIDE_METRIC_COUNT), dtype=np.float64)
    for idx in range(n):
        side = team_arr[idx]
        totals[side, 0] += metrics[idx, M_ACTIONS]
        totals[side, 1] += metrics[idx, M_BASICS]
        totals[side, 2] += metrics[idx, M_FORCED_BASICS]
        totals[side, 3] += metrics[idx, M_LOST_CC]
        totals[side, 4] += metrics[idx, M_COOLDOWN_FREEZES]
        totals[side, 5] += skill_casts[idx, K_S1]
        totals[side, 6] += skill_casts[idx, K_S2]
        totals[side, 7] += skill_casts[idx, K_ULT]
        totals[side, 8] += metrics[idx, M_DAMAGE_DEALT]
        totals[side, 9] += metrics[idx, M_HP_DAMAGE_DEALT]
        totals[side, 10] += metrics[idx, M_SHIELD_DAMAGE_DEALT]
        totals[side, 11] += metrics[idx, M_DAMAGE_TAKEN]
        totals[side, 12] += metrics[idx, M_HEALING_DONE]
        totals[side, 13] += metrics[idx, M_OVERHEALING]
        totals[side, 14] += metrics[idx, M_HOT_HEALING]
        totals[side, 15] += metrics[idx, M_SHIELD_CREATED]
        totals[side, 16] += metrics[idx, M_DAMAGE_ABSORBED_BY_SHIELD]
        totals[side, 17] += metrics[idx, M_SHIELD_EXPIRED]
        totals[side, 18] += metrics[idx, M_SHIELD_OVERWRITTEN]
        totals[side, 19] += metrics[idx, M_SHIELD_REMAINING_END]
        totals[side, 20] += metrics[idx, M_DAMAGE_PREVENTED_BY_DEF]
        totals[side, 21] += metrics[idx, M_DOT_APPLICATIONS]
        totals[side, 22] += metrics[idx, M_DOT_TICKS]
        totals[side, 23] += metrics[idx, M_DOT_DAMAGE]
        totals[side, 24] += metrics[idx, M_BUFF_APPLICATIONS]
        totals[side, 25] += metrics[idx, M_DEBUFF_APPLICATIONS]
        totals[side, 26] += metrics[idx, M_TAUNT_APPLICATIONS]
        totals[side, 27] += metrics[idx, M_TAUNT_FORCED_BASICS_CAUSED]
        totals[side, 28] += metrics[idx, M_CC_APPLICATIONS]
        # TGT-017 targeting metrics (positions match EXPORTED_METRIC_FIELDS).
        totals[side, 29] += metrics[idx, M_TARGETS_SELECTED]
        totals[side, 30] += metrics[idx, M_DEFAULT_TARGET_USES]
        totals[side, 31] += metrics[idx, M_CONDITIONAL_TARGET_USES]
        totals[side, 32] += metrics[idx, M_AOE_TARGET_COUNT]
        totals[side, 33] += metrics[idx, M_INVALID_TARGET_ATTEMPTS]
        # D6 derived total: own shields' absorption + own DEF prevention.
        totals[side, 34] += metrics[idx, M_DAMAGE_ABSORBED_BY_SHIELD] + metrics[idx, M_DAMAGE_PREVENTED_BY_DEF]
        target_events = 0.0
        unique_targets = 0.0
        for target in range(n):
            count = target_counts[idx, target]
            target_events += count
            if count != 0.0:
                unique_targets += 1.0
        totals[side, 35] += target_events
        totals[side, 36] += unique_targets
        # TGT-017 forced-targeting accounting (appended 2026-07-18, so the
        # earlier positions are untouched and death_count shifts to 38).
        totals[side, 37] += metrics[idx, M_FORCED_TARGET_USES]
    for i in range(death_count):
        totals[team_arr[deaths[i, 0]], 38] += 1.0
    return totals


def _winner_team_id(raw_winner_side: str, defender: TeamSpec, attacker: TeamSpec) -> str:
    if raw_winner_side == "A":
        return defender.team_id
    if raw_winner_side == "B":
        return attacker.team_id
    return ""


def _side_max_hp_totals(arrays) -> tuple[float, float]:
    n = arrays[0]
    max_hp_arr = arrays[3]
    team_arr = arrays[9]
    max_hp_a = 0.0
    max_hp_b = 0.0
    for idx in range(n):
        if team_arr[idx] == 0:
            max_hp_a += float(max_hp_arr[idx])
        else:
            max_hp_b += float(max_hp_arr[idx])
    return max_hp_a, max_hp_b


def numba_battle_row(packet_name: str, battle_index: int, defender: TeamSpec, attacker: TeamSpec, config_hash: str, max_ticks: int) -> dict:
    arrays = combine_team_arrays(numba_team_arrays(defender), numba_team_arrays(attacker))
    return numba_battle_row_from_arrays(packet_name, battle_index, defender, attacker, config_hash, max_ticks, arrays)


def numba_battle_row_from_arrays(packet_name: str, battle_index: int, defender: TeamSpec, attacker: TeamSpec, config_hash: str, max_ticks: int, arrays) -> dict:
    values = numba_battle_values_from_arrays(packet_name, battle_index, defender, attacker, config_hash, max_ticks, arrays)
    return dict(zip(BATTLE_FIELDS, values))


def numba_battle_values_from_arrays(packet_name: str, battle_index: int, defender: TeamSpec, attacker: TeamSpec, config_hash: str, max_ticks: int, arrays) -> list:
    tick, alive_a_raw, alive_b_raw, team_a_hp_raw, team_b_hp_raw, totals = simulate_numba_summary(*arrays[:2], max_ticks, *arrays[3:])
    alive_a = int(alive_a_raw)
    alive_b = int(alive_b_raw)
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
    team_a_hp = _rint2(team_a_hp_raw)
    team_b_hp = _rint2(team_b_hp_raw)
    max_hp_a, max_hp_b = _side_max_hp_totals(arrays)
    values = [
        packet_name,
        battle_index,
        defender.team_id,
        attacker.team_id,
        DEFENDER_SIDE,
        ATTACKER_SIDE,
        defender.modules_label,
        attacker.modules_label,
        defender.role_shell,
        attacker.role_shell,
        tick,
        raw_outcome,
        raw_winner_side,
        int(raw_outcome == "tick_cap_unresolved"),
        alive_a,
        alive_b,
        team_a_hp,
        team_b_hp,
        _winner_team_id(raw_winner_side, defender, attacker),
        round(float(team_a_hp_raw) / max_hp_a, 6) if max_hp_a else 0.0,
        round(float(team_b_hp_raw) / max_hp_b, 6) if max_hp_b else 0.0,
        config_hash,
    ]
    for side_idx in (0, 1):
        side_totals = totals[side_idx]
        for field_idx, field in enumerate(SIDE_METRIC_FIELDS):
            value = side_totals[field_idx]
            values.append(int(value) if field == "death_count" else _round_recorded(value, field))
    return values


def _rint2(value):
    from .binary_unit_metrics import rint_hundredths
    return rint_hundredths(value)


def _round_recorded(value, field):
    # Recording-layer precision (Cody ruling 2026-07-21): lazy import keeps
    # module load order unchanged; the authority set lives with the declared
    # types in binary_unit_metrics.
    from .binary_unit_metrics import round_recorded_metric
    return round_recorded_metric(value, field)


def _team_display_modules(team: TeamSpec) -> tuple[str, ...]:
    return tuple(getattr(team, "summary_modules", team.modules))


def numba_battle_values_and_unit_rows_from_arrays(
    packet_name: str,
    battle_index: int,
    defender: TeamSpec,
    attacker: TeamSpec,
    config_hash: str,
    max_ticks: int,
    arrays,
) -> tuple[list, list[list]]:
    n, d_n = arrays[0], arrays[1]
    max_hp = arrays[3]
    row_arr = arrays[7]
    lane_arr = arrays[8]
    team_arr = arrays[9]
    result = simulate_numba_battle(*arrays[:2], max_ticks, *arrays[3:])
    tick, alive_counts, hp, alive, metrics, skill_casts, target_counts, deaths, death_count, _ = result
    alive_a = int(alive_counts[0])
    alive_b = int(alive_counts[1])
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
    team_a_hp = 0.0
    team_b_hp = 0.0
    max_hp_a_total = 0.0
    max_hp_b_total = 0.0
    for idx in range(n):
        if team_arr[idx] == 0:
            max_hp_a_total += float(max_hp[idx])
        else:
            max_hp_b_total += float(max_hp[idx])
        if alive[idx] == 0:
            continue
        if team_arr[idx] == 0:
            team_a_hp += hp[idx]
        else:
            team_b_hp += hp[idx]
    values = [
        packet_name,
        battle_index,
        defender.team_id,
        attacker.team_id,
        DEFENDER_SIDE,
        ATTACKER_SIDE,
        defender.modules_label,
        attacker.modules_label,
        defender.role_shell,
        attacker.role_shell,
        int(tick),
        raw_outcome,
        raw_winner_side,
        int(raw_outcome == "tick_cap_unresolved"),
        alive_a,
        alive_b,
        _rint2(team_a_hp),
        _rint2(team_b_hp),
        _winner_team_id(raw_winner_side, defender, attacker),
        round(float(team_a_hp) / max_hp_a_total, 6) if max_hp_a_total else 0.0,
        round(float(team_b_hp) / max_hp_b_total, 6) if max_hp_b_total else 0.0,
        config_hash,
    ]
    totals = _side_metric_totals_array(metrics, skill_casts, target_counts, deaths, death_count, team_arr, n)
    for side_idx in (0, 1):
        side_totals = totals[side_idx]
        for field_idx, field in enumerate(SIDE_METRIC_FIELDS):
            value = side_totals[field_idx]
            values.append(int(value) if field == "death_count" else _round_recorded(value, field))

    row_names = ("front", "middle", "back")
    lane_names = ("top", "middle", "bottom")
    defender_modules = _team_display_modules(defender)
    attacker_modules = _team_display_modules(attacker)
    death_tick_by_idx = {int(deaths[i, 0]): int(deaths[i, 2]) for i in range(death_count)}
    unit_rows: list[list] = []
    for idx in range(n):
        side = DEFENDER_SIDE if team_arr[idx] == 0 else ATTACKER_SIDE
        local_idx = idx if idx < d_n else idx - d_n
        module = defender_modules[local_idx] if idx < d_n else attacker_modules[local_idx]
        unit_id = f"{side}{local_idx + 1}_{module.replace('/', '_').replace(' ', '_')}"
        canonical_module = (defender.modules if idx < d_n else attacker.modules)[local_idx]
        row_values = [
            packet_name,
            battle_index,
            unit_id,
            side,
            defender.team_id if idx < d_n else attacker.team_id,
            "defender" if side == DEFENDER_SIDE else "attacker",
            module,
            MODULE_PCTS[canonical_module][0],
            row_names[int(row_arr[idx])],
            lane_names[int(lane_arr[idx])],
            int(alive[idx]),
            -1 if alive[idx] else death_tick_by_idx.get(idx, -1),
            _rint2(hp[idx]),
            _rint2(max_hp[idx]),
        ]
        for field in EXPORTED_METRIC_FIELDS:
            if field.startswith("skill_casts_"):
                slot = {"skill_casts_s1": K_S1, "skill_casts_s2": K_S2, "skill_casts_ult": K_ULT}[field]
                value = skill_casts[idx, slot]
            elif field == "target_events":
                value = float(np.sum(target_counts[idx, :n]))
            elif field == "unique_targets":
                value = int(np.count_nonzero(target_counts[idx, :n]))
            elif field == "damage_prevented_total":
                value = metrics[idx, M_DAMAGE_ABSORBED_BY_SHIELD] + metrics[idx, M_DAMAGE_PREVENTED_BY_DEF]
            else:
                value = metrics[idx, METRIC_FIELD_TO_INDEX[field]]
            row_values.append(_rint2(value) if isinstance(value, float) or hasattr(value, "item") else value)
        unit_rows.append(row_values)
    if len(unit_rows) and len(unit_rows[0]) != len(UNIT_METRIC_FIELDS):
        raise RuntimeError("Numba unit metric row does not match UNIT_METRIC_FIELDS")
    return values, unit_rows


def numba_battle_values_and_unit_columns_from_arrays(
    packet_name: str,
    battle_index: int,
    defender: TeamSpec,
    attacker: TeamSpec,
    config_hash: str,
    max_ticks: int,
    arrays,
) -> tuple[list, dict[str, list]]:
    n, d_n = arrays[0], arrays[1]
    max_hp = arrays[3]
    row_arr = arrays[7]
    lane_arr = arrays[8]
    team_arr = arrays[9]
    result = simulate_numba_battle(*arrays[:2], max_ticks, *arrays[3:])
    tick, alive_counts, hp, alive, metrics, skill_casts, target_counts, deaths, death_count, _ = result
    alive_a = int(alive_counts[0])
    alive_b = int(alive_counts[1])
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
    team_a_hp = 0.0
    team_b_hp = 0.0
    max_hp_a_total = 0.0
    max_hp_b_total = 0.0
    for idx in range(n):
        if team_arr[idx] == 0:
            max_hp_a_total += float(max_hp[idx])
        else:
            max_hp_b_total += float(max_hp[idx])
        if alive[idx] == 0:
            continue
        if team_arr[idx] == 0:
            team_a_hp += hp[idx]
        else:
            team_b_hp += hp[idx]
    values = [
        packet_name,
        battle_index,
        defender.team_id,
        attacker.team_id,
        DEFENDER_SIDE,
        ATTACKER_SIDE,
        defender.modules_label,
        attacker.modules_label,
        defender.role_shell,
        attacker.role_shell,
        int(tick),
        raw_outcome,
        raw_winner_side,
        int(raw_outcome == "tick_cap_unresolved"),
        alive_a,
        alive_b,
        _rint2(team_a_hp),
        _rint2(team_b_hp),
        _winner_team_id(raw_winner_side, defender, attacker),
        round(float(team_a_hp) / max_hp_a_total, 6) if max_hp_a_total else 0.0,
        round(float(team_b_hp) / max_hp_b_total, 6) if max_hp_b_total else 0.0,
        config_hash,
    ]
    totals = _side_metric_totals_array(metrics, skill_casts, target_counts, deaths, death_count, team_arr, n)
    for side_idx in (0, 1):
        side_totals = totals[side_idx]
        for field_idx, field in enumerate(SIDE_METRIC_FIELDS):
            value = side_totals[field_idx]
            values.append(int(value) if field == "death_count" else _round_recorded(value, field))

    row_names = ("front", "middle", "back")
    lane_names = ("top", "middle", "bottom")
    defender_modules = _team_display_modules(defender)
    attacker_modules = _team_display_modules(attacker)
    unit_columns = {field: [] for field in UNIT_METRIC_FIELDS}
    # Identity/string columns still resolve per unit (unit_id needs module names);
    # every numeric column below is vectorized with no per-cell round/sum/dict-lookup
    # per checklist OUT-013 fast-core requirement.
    for idx in range(n):
        side = DEFENDER_SIDE if team_arr[idx] == 0 else ATTACKER_SIDE
        local_idx = idx if idx < d_n else idx - d_n
        module = defender_modules[local_idx] if idx < d_n else attacker_modules[local_idx]
        canonical_module = (defender.modules if idx < d_n else attacker.modules)[local_idx]
        unit_columns["packet_name"].append(packet_name)
        unit_columns["unit_id"].append(f"{side}{local_idx + 1}_{module.replace('/', '_').replace(' ', '_')}")
        unit_columns["side"].append(side)
        unit_columns["team_id"].append(defender.team_id if idx < d_n else attacker.team_id)
        unit_columns["team_role"].append("defender" if side == DEFENDER_SIDE else "attacker")
        unit_columns["module"].append(module)
        unit_columns["role"].append(MODULE_PCTS[canonical_module][0])
        unit_columns["row"].append(row_names[int(row_arr[idx])])
        unit_columns["lane"].append(lane_names[int(lane_arr[idx])])

    # Numeric unit columns flow as decoupled float64/int64 ARRAYS end-to-end (no
    # per-cell .tolist() boxing); the runner concatenates and the encoder consumes
    # arrays directly. Copies are forced (np.array, not np.asarray) so a returned
    # column never aliases simulate_numba_battle's reused buffers. OUT-013/OUT-018.
    unit_columns["battle_index"] = np.full(n, battle_index, dtype=np.int64)
    unit_columns["alive_end"] = np.array(alive[:n], dtype=np.int64)
    # F7e death_tick: -1 while alive; the kernel stamps deaths[:, 2] per tick.
    death_tick_col = np.full(n, -1, dtype=np.int64)
    for i in range(death_count):
        death_tick_col[int(deaths[i, 0])] = int(deaths[i, 2])
    unit_columns["death_tick"] = death_tick_col
    # Store RAW float64 (no per-cell round); 6-dp quantization is applied once at
    # export, byte-identical to the canonical round(float(v),6) path.
    unit_columns["hp_end"] = np.array(hp[:n], dtype=np.float64)
    unit_columns["max_hp"] = np.array(max_hp[:n], dtype=np.float64)
    target_block = target_counts[:n, :n]
    target_events = target_block.sum(axis=1)
    unique_targets = np.count_nonzero(target_block, axis=1)
    metrics_slice = metrics[:n]
    for field in EXPORTED_METRIC_FIELDS:
        if field == "skill_casts_s1":
            column = skill_casts[:n, K_S1]
        elif field == "skill_casts_s2":
            column = skill_casts[:n, K_S2]
        elif field == "skill_casts_ult":
            column = skill_casts[:n, K_ULT]
        elif field == "target_events":
            column = target_events
        elif field == "unique_targets":
            column = unique_targets
        elif field == "damage_prevented_total":
            column = metrics_slice[:, M_DAMAGE_ABSORBED_BY_SHIELD] + metrics_slice[:, M_DAMAGE_PREVENTED_BY_DEF]
        else:
            column = metrics_slice[:, METRIC_FIELD_TO_INDEX[field]]
        unit_columns[field] = np.array(column, dtype=np.float64)
    return values, unit_columns


# ---------------------------------------------------------------------------
# Mode-2 compiled-fold batch kernel (MODE2_COMPILED_FOLD_DESIGN.md, Cody "go"
# 2026-07-21). One njit call simulates a BATCH of battles and folds, in-kernel:
#   * the 24 declared-integer side metrics (int64 adds - exact by arithmetic)
#   * the outcome integers (battles/wins/losses/draws/tick-cap/survived/
#     alive_sum/ticks_sum) and ticks min/max
#   * float extrema for the snapshot fields (comparisons only, bit-exact)
# and returns per battle only what the exact-Decimal Python fold still owns:
# the 15 fractional side metrics and the raw team HP (rounded + folded in
# Python so round() semantics stay byte-identical to the old values layer).
# Slots follow team_aggregate: 0 = defender/team_a acc, 1 = attacker/team_b
# acc, 2 = overall (outcome-only, like update_values). Metric partials touch
# slots 0/1 only, exactly as _fold_metrics_values only touches slot accs.
# ---------------------------------------------------------------------------


def stacked_team_pools(arrays, team_size):
    """Stack the per-team array tuples into [n_teams, ...] pools for the batch
    kernel. Values are the SAME float64/int64 data the per-battle workspace
    fill copies today - stacking changes layout, not one bit of content.

    ``team_size`` is the REAL team size (len(team.modules)) - the per-team
    arrays are zero-padded to a fixed slot count, and reading the padded
    length as the team size would fight every battle with ghost units (caught
    by the old-vs-new referee before this ever shipped)."""
    n_teams = len(arrays)
    pool_hp = np.zeros((n_teams, team_size), dtype=np.float64)
    pool_atk = np.zeros((n_teams, team_size), dtype=np.float64)
    pool_def = np.zeros((n_teams, team_size), dtype=np.float64)
    pool_spd = np.zeros((n_teams, team_size), dtype=np.float64)
    pool_row = np.zeros((n_teams, team_size), dtype=np.int64)
    pool_lane = np.zeros((n_teams, team_size), dtype=np.int64)
    pool_mod = np.zeros((n_teams, team_size), dtype=np.int64)
    pool_skills = np.zeros((n_teams, team_size, 3, SKILL_WIDTH), dtype=np.float64)
    for t, src in enumerate(arrays):
        pool_hp[t, :] = src[0][:team_size]
        pool_atk[t, :] = src[1][:team_size]
        pool_def[t, :] = src[2][:team_size]
        pool_spd[t, :] = src[3][:team_size]
        pool_row[t, :] = src[4][:team_size]
        pool_lane[t, :] = src[5][:team_size]
        pool_mod[t, :] = src[6][:team_size]
        pool_skills[t, :, :, :] = src[7][:team_size, :, :]
    return pool_hp, pool_atk, pool_def, pool_spd, pool_row, pool_lane, pool_mod, pool_skills


@njit(cache=True)
def simulate_numba_aggregate_batch(
    batch_n,
    team_size,
    max_ticks,
    def_idx,
    atk_idx,
    pool_hp,
    pool_atk,
    pool_def,
    pool_spd,
    pool_row,
    pool_lane,
    pool_mod,
    pool_skills,
    int_cols,
    float_cols,
    int_partials,      # [T, 2, n_int] int64 (slot 0=a, 1=b)
    outcome_partials,  # [T, 3, 8] int64: battles,wins,losses,draws,tcap,survived,alive_sum,ticks_sum
    ticks_min,         # [T, 3] int64 (sentinel: max_ticks + 1)
    ticks_max,         # [T, 3] int64 (sentinel: -1)
    shield_min,        # [T, 2] float64 (sentinel: +inf)
    shield_max,        # [T, 2] float64 (sentinel: -inf)
    unique_max,        # [T, 2] float64 (sentinel: -inf)
    shield_col,        # int: SIDE_METRIC index of shield_remaining_end
    unique_col,        # int: SIDE_METRIC index of unique_targets
    float_cents,       # [T, 2, n_float] int64 - CENTS FOLD (phase 2, Cody 'go'
                       # 2026-07-23): recorded hundredths are whole cents, so
                       # the fractional metrics fold EXACTLY as int64 in-kernel.
    float_exp2,        # [T, 2, n_float] int64 - 1 if ANY folded entry had
                       # cents%10 != 0 (the Decimal sum's exponent is the min
                       # entry exponent; this flag reproduces it exactly).
    hp_cents,          # [T, 3] int64 (slots a/b/overall)
    hp_exp2,           # [T, 3] int64
    hp_min,            # [T, 3] float64 RECORDED values (sentinel +inf)
    hp_max,            # [T, 3] float64 RECORDED values (sentinel -inf)
    meta_out,          # [batch_n, 3] int64: tick, alive_a, alive_b
):
    n = team_size * 2
    w_hp = np.zeros(MAX_UNITS, dtype=np.float64)
    w_atk = np.zeros(MAX_UNITS, dtype=np.float64)
    w_def = np.zeros(MAX_UNITS, dtype=np.float64)
    w_spd = np.zeros(MAX_UNITS, dtype=np.float64)
    w_row = np.zeros(MAX_UNITS, dtype=np.int64)
    w_lane = np.zeros(MAX_UNITS, dtype=np.int64)
    w_team = np.zeros(MAX_UNITS, dtype=np.int64)
    w_mod = np.zeros(MAX_UNITS, dtype=np.int64)
    w_skills = np.zeros((MAX_UNITS, 3, SKILL_WIDTH), dtype=np.float64)
    n_int = int_cols.shape[0]
    n_float = float_cols.shape[0]
    for i in range(batch_n):
        d = def_idx[i]
        a = atk_idx[i]
        for u in range(team_size):
            w_hp[u] = pool_hp[d, u]
            w_atk[u] = pool_atk[d, u]
            w_def[u] = pool_def[d, u]
            w_spd[u] = pool_spd[d, u]
            w_row[u] = pool_row[d, u]
            w_lane[u] = pool_lane[d, u]
            w_team[u] = 0
            w_mod[u] = pool_mod[d, u]
            for s in range(3):
                for k in range(SKILL_WIDTH):
                    w_skills[u, s, k] = pool_skills[d, u, s, k]
            v = team_size + u
            w_hp[v] = pool_hp[a, u]
            w_atk[v] = pool_atk[a, u]
            w_def[v] = pool_def[a, u]
            w_spd[v] = pool_spd[a, u]
            w_row[v] = pool_row[a, u]
            w_lane[v] = pool_lane[a, u]
            w_team[v] = 1
            w_mod[v] = pool_mod[a, u]
            for s in range(3):
                for k in range(SKILL_WIDTH):
                    w_skills[v, s, k] = pool_skills[a, u, s, k]
        tick, alive_a, alive_b, hp_a, hp_b, totals = simulate_numba_summary(
            n, team_size, max_ticks, w_hp, w_atk, w_def, w_spd, w_row, w_lane, w_team, w_mod, w_skills
        )
        meta_out[i, 0] = tick
        meta_out[i, 1] = alive_a
        meta_out[i, 2] = alive_b
        # Recorded hundredths via THE unified algorithm (np.rint on v*100 -
        # bit-identical to every Python site's rint_hundredths).
        hp_a_c = np.int64(np.rint(hp_a * 100.0))
        hp_b_c = np.int64(np.rint(hp_b * 100.0))
        hp_a_rec = np.rint(hp_a * 100.0) / 100.0
        hp_b_rec = np.rint(hp_b * 100.0) / 100.0
        for hpick in range(4):
            if hpick == 0:
                ht, hslot, hc, hv = d, 0, hp_a_c, hp_a_rec
            elif hpick == 1:
                ht, hslot, hc, hv = d, 2, hp_a_c, hp_a_rec
            elif hpick == 2:
                ht, hslot, hc, hv = a, 1, hp_b_c, hp_b_rec
            else:
                ht, hslot, hc, hv = a, 2, hp_b_c, hp_b_rec
            hp_cents[ht, hslot] += hc
            if hc % 10 != 0:
                hp_exp2[ht, hslot] = 1
            if hv < hp_min[ht, hslot]:
                hp_min[ht, hslot] = hv
            if hv > hp_max[ht, hslot]:
                hp_max[ht, hslot] = hv
        tcap = 1 if (alive_a > 0 and alive_b > 0) else 0
        won_a = 1 if (alive_a > 0 and alive_b == 0) else 0
        won_b = 1 if (alive_b > 0 and alive_a == 0) else 0
        draw = 1 if (won_a == 0 and won_b == 0) else 0
        # defender record: slot 0 (a) + slot 2 (overall); attacker: 1 + 2.
        for pick in range(4):
            if pick == 0:
                t_idx, slot, won, lost, alive_cnt = d, 0, won_a, won_b, alive_a
            elif pick == 1:
                t_idx, slot, won, lost, alive_cnt = d, 2, won_a, won_b, alive_a
            elif pick == 2:
                t_idx, slot, won, lost, alive_cnt = a, 1, won_b, won_a, alive_b
            else:
                t_idx, slot, won, lost, alive_cnt = a, 2, won_b, won_a, alive_b
            outcome_partials[t_idx, slot, 0] += 1
            outcome_partials[t_idx, slot, 1] += won
            outcome_partials[t_idx, slot, 2] += lost
            outcome_partials[t_idx, slot, 3] += draw
            outcome_partials[t_idx, slot, 4] += tcap
            if alive_cnt > 0:
                outcome_partials[t_idx, slot, 5] += 1
            outcome_partials[t_idx, slot, 6] += alive_cnt
            outcome_partials[t_idx, slot, 7] += tick
            if tick < ticks_min[t_idx, slot]:
                ticks_min[t_idx, slot] = tick
            if tick > ticks_max[t_idx, slot]:
                ticks_max[t_idx, slot] = tick
        for pair in range(2):
            if pair == 0:
                t_idx, slot, side = d, 0, 0
            else:
                t_idx, slot, side = a, 1, 1
            for k in range(n_int):
                int_partials[t_idx, slot, k] += np.int64(totals[side, int_cols[k]])
            sv = totals[side, shield_col]
            if sv < shield_min[t_idx, slot]:
                shield_min[t_idx, slot] = sv
            if sv > shield_max[t_idx, slot]:
                shield_max[t_idx, slot] = sv
            uv = totals[side, unique_col]
            if uv > unique_max[t_idx, slot]:
                unique_max[t_idx, slot] = uv
        for k in range(n_float):
            c0 = np.int64(np.rint(totals[0, float_cols[k]] * 100.0))
            c1 = np.int64(np.rint(totals[1, float_cols[k]] * 100.0))
            float_cents[d, 0, k] += c0
            float_cents[a, 1, k] += c1
            if c0 % 10 != 0:
                float_exp2[d, 0, k] = 1
            if c1 % 10 != 0:
                float_exp2[a, 1, k] = 1
