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
    M_DAMAGE_PREVENTED,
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
    M_SHIELD_CONSUMED,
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
from .config import BUFF_PCT, DOT_MULT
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
MAX_EFFECTS = 128
MAX_SHIELDS = 64
SKILL_WIDTH = 24
SIDE_METRIC_COUNT = 32


def numba_team_arrays(team: TeamSpec):
    compiled = compile_team(team)
    size = len(compiled.modules)
    hp = np.zeros(5, dtype=np.float64)
    atk = np.zeros(5, dtype=np.float64)
    defense = np.zeros(5, dtype=np.float64)
    speed = np.zeros(5, dtype=np.float64)
    row = np.zeros(5, dtype=np.int64)
    lane = np.zeros(5, dtype=np.int64)
    skills = np.zeros((5, 3, SKILL_WIDTH), dtype=np.float64)
    for idx in range(size):
        hp[idx] = compiled.hp[idx]
        atk[idx] = compiled.atk[idx]
        defense[idx] = compiled.defense[idx]
        speed[idx] = compiled.speed[idx]
        row[idx] = compiled.row[idx]
        lane[idx] = compiled.lane[idx]
        for slot in range(3):
            for field in range(SKILL_WIDTH):
                skills[idx, slot, field] = compiled.skills[idx][slot][field]
    return hp, atk, defense, speed, row, lane, skills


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
            skills[out, :, :] = src_arrays[6][idx, :, :]
    return n, d_size, a_size, max_hp, atk, defense, speed, row, lane, team, skills


def combined_team_workspace(team_size: int):
    n = team_size * 2
    max_hp = np.zeros(MAX_UNITS, dtype=np.float64)
    atk = np.zeros(MAX_UNITS, dtype=np.float64)
    defense = np.zeros(MAX_UNITS, dtype=np.float64)
    speed = np.zeros(MAX_UNITS, dtype=np.float64)
    row = np.zeros(MAX_UNITS, dtype=np.int64)
    lane = np.zeros(MAX_UNITS, dtype=np.int64)
    team = np.zeros(MAX_UNITS, dtype=np.int64)
    skills = np.zeros((MAX_UNITS, 3, SKILL_WIDTH), dtype=np.float64)
    return n, team_size, team_size, max_hp, atk, defense, speed, row, lane, team, skills


def fill_combined_team_workspace(workspace, defender_arrays, attacker_arrays):
    _, d_size, a_size, max_hp, atk, defense, speed, row, lane, team, skills = workspace
    for src_arrays, offset, side_size, side in ((defender_arrays, 0, d_size, 0), (attacker_arrays, d_size, a_size, 1)):
        end = offset + side_size
        max_hp[offset:end] = src_arrays[0][:side_size]
        atk[offset:end] = src_arrays[1][:side_size]
        defense[offset:end] = src_arrays[2][:side_size]
        speed[offset:end] = src_arrays[3][:side_size]
        row[offset:end] = src_arrays[4][:side_size]
        lane[offset:end] = src_arrays[5][:side_size]
        team[offset:end] = side
        skills[offset:end, :, :] = src_arrays[6][:side_size, :, :]
    return workspace


@njit(cache=True)
def _current_atk(idx, atk, atk_mod):
    value = atk[idx] * (1.0 + atk_mod[idx])
    if value > 0.0:
        return value
    return 0.0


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
    return last


@njit(cache=True)
def _find_effect_id(effect_count, e_id, wanted_id):
    for i in range(effect_count):
        if e_id[i] == wanted_id:
            return i
    return -1


@njit(cache=True)
def _add_effect(kind, key, source, target, duration, stat, pct, value, taunter, tick, next_effect_id, effect_count, e_kind, e_key, e_source, e_target, e_duration, e_created, e_stat, e_pct, e_value, e_taunter, e_id, atk_mod, def_mod):
    if effect_count >= MAX_EFFECTS:
        # Fixed-size buffer guard: njit code does not bounds-check, so without
        # this the 129th concurrent effect would write past the array and
        # silently corrupt adjacent state. Never reached by current 9-module
        # content; future uncapped-stacking kits can reach it.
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
        if e_target[i] == target:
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
def _apply_raw_damage(actor, target, raw_damage, raw_atk, n, alive, alive_counts, team, hp, defense, atk_mod, def_mod, metrics, deaths, death_count, shield_count, s_key, s_source, s_target, s_remaining, s_initial, s_created, s_duration, s_linked_hot, s_linked_def, effect_count, e_kind, e_key, e_source, e_target, e_duration, e_created, e_stat, e_pct, e_value, e_taunter, e_id):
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
        metrics[target, M_SHIELD_CONSUMED] += consumed
        metrics[target, M_DAMAGE_PREVENTED] += consumed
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
    actual = shield_hit + hp_damage
    metrics[actor, M_DAMAGE_DEALT] += actual
    metrics[actor, M_HP_DAMAGE_DEALT] += hp_damage
    metrics[actor, M_SHIELD_DAMAGE_DEALT] += shield_hit
    metrics[target, M_DAMAGE_TAKEN] += hp_damage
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
            if s_target[i] == target:
                shield_count = _remove_shield_at(i, shield_count, s_key, s_source, s_target, s_remaining, s_initial, s_created, s_duration, s_linked_hot, s_linked_def)
            i -= 1
    return actual, shield_count, effect_count, death_count


@njit(cache=True)
def _apply_damage_mult(actor, target, mult, n, atk, defense, atk_mod, def_mod, alive, alive_counts, team, hp, metrics, deaths, death_count, shield_count, s_key, s_source, s_target, s_remaining, s_initial, s_created, s_duration, s_linked_hot, s_linked_def, effect_count, e_kind, e_key, e_source, e_target, e_duration, e_created, e_stat, e_pct, e_value, e_taunter, e_id):
    raw_atk = _current_atk(actor, atk, atk_mod)
    return _apply_raw_damage(actor, target, raw_atk * mult, raw_atk, n, alive, alive_counts, team, hp, defense, atk_mod, def_mod, metrics, deaths, death_count, shield_count, s_key, s_source, s_target, s_remaining, s_initial, s_created, s_duration, s_linked_hot, s_linked_def, effect_count, e_kind, e_key, e_source, e_target, e_duration, e_created, e_stat, e_pct, e_value, e_taunter, e_id)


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
        value = speed[idx]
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
            metrics[target, M_SHIELD_OVERWRITTEN] += s_remaining[i]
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
    metrics[target, M_SHIELD_CREATED] += value
    return count + 1


@njit(cache=True)
def _apply_heal_screening(target, amount, alive, hp, max_hp):
    if alive[target] == 0:
        return
    missing = max_hp[target] - hp[target]
    applied = amount if amount < missing else missing
    hp[target] += applied


@njit(cache=True)
def _apply_raw_damage_screening(actor, target, raw_damage, raw_atk, alive, alive_counts, team, hp, defense, atk_mod, def_mod, shield_count, s_key, s_source, s_target, s_remaining, s_initial, s_created, s_duration, s_linked_hot, s_linked_def, effect_count, e_kind, e_key, e_source, e_target, e_duration, e_created, e_stat, e_pct, e_value, e_taunter, e_id):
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
    if hp[target] <= 1.0e-9 and alive[target] == 1:
        alive[target] = 0
        alive_counts[team[target]] -= 1
        hp[target] = 0.0
        effect_count = _remove_effects_for_target(target, effect_count, e_kind, e_key, e_source, e_target, e_duration, e_created, e_stat, e_pct, e_value, e_taunter, e_id, atk_mod, def_mod)
        i = shield_count - 1
        while i >= 0:
            if s_target[i] == target:
                shield_count = _remove_shield_at(i, shield_count, s_key, s_source, s_target, s_remaining, s_initial, s_created, s_duration, s_linked_hot, s_linked_def)
            i -= 1
    return shield_count, effect_count


@njit(cache=True)
def _apply_damage_mult_screening(actor, target, mult, atk, defense, atk_mod, def_mod, alive, alive_counts, team, hp, shield_count, s_key, s_source, s_target, s_remaining, s_initial, s_created, s_duration, s_linked_hot, s_linked_def, effect_count, e_kind, e_key, e_source, e_target, e_duration, e_created, e_stat, e_pct, e_value, e_taunter, e_id):
    raw_atk = _current_atk(actor, atk, atk_mod)
    return _apply_raw_damage_screening(actor, target, raw_atk * mult, raw_atk, alive, alive_counts, team, hp, defense, atk_mod, def_mod, shield_count, s_key, s_source, s_target, s_remaining, s_initial, s_created, s_duration, s_linked_hot, s_linked_def, effect_count, e_kind, e_key, e_source, e_target, e_duration, e_created, e_stat, e_pct, e_value, e_taunter, e_id)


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
        per_tick = _current_atk(actor, atk, atk_mod) * skill[21] / skill[22]
        for ti in range(effect_count_targets):
            effect_count, next_effect_id = _add_effect(E_HOT, key, actor, effect_targets[ti], int(skill[22]), STAT_NONE, 0.0, per_tick, -1, tick, next_effect_id, effect_count, e_kind, e_key, e_source, e_target, e_duration, e_created, e_stat, e_pct, e_value, e_taunter, e_id, atk_mod, def_mod)
    if int(skill[6]) != 0:
        for ti in range(effect_count_targets):
            target = effect_targets[ti]
            value = (_current_def(actor, defense, def_mod, shield_count, s_target, s_remaining, s_linked_def) if int(skill[6]) == SHIELD_DEF else max_hp[actor]) * skill[7]
            linked_hot = _current_atk(actor, atk, atk_mod) * skill[20] if skill[20] != 0.0 else 0.0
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
def simulate_numba_battle(n, d_n, max_ticks, max_hp, atk, defense, speed, row, lane, team, skills):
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
    deaths = np.zeros((MAX_UNITS, 2), dtype=np.int64)
    death_count = 0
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
        total = 0.0
        actor = -1
        actor_acc = -1.0e100
        actor_speed = -1.0e100
        actor_team_priority = -1
        for idx in range(n):
            if alive[idx] == 0:
                continue
            spd = speed[idx]
            value = acc[idx] + spd
            acc[idx] = value
            total += spd
            priority = 1 if team[idx] == 0 else 0
            if value > actor_acc or (value == actor_acc and (spd > actor_speed or (spd == actor_speed and priority > actor_team_priority))):
                actor = idx
                actor_acc = value
                actor_speed = spd
                actor_team_priority = priority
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
            if kind == E_DOT:
                if alive[source] == 1 and alive[target] == 1:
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
                if alive[source] == 1 and alive[target] == 1:
                    _apply_heal(source, target, e_value[pos], True, alive, hp, max_hp, metrics)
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
            if s_created[si] < tick and s_linked_hot[si] > 0.0 and s_remaining[si] > 0.0:
                if alive[s_source[si]] == 1 and alive[s_target[si]] == 1:
                    _apply_heal(s_source[si], s_target[si], s_linked_hot[si], True, alive, hp, max_hp, metrics)
            if s_duration[si] >= 0 and s_created[si] < tick:
                s_duration[si] -= 1
                if s_duration[si] <= 0:
                    metrics[s_target[si], M_SHIELD_EXPIRED] += s_remaining[si]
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
                if e_kind[ei] == E_CC:
                    cc_pos = ei
                    break
                if e_kind[ei] == E_TAUNT and taunt_pos < 0:
                    taunt_pos = ei
            if cc_pos >= 0:
                e_duration[cc_pos] -= 1
                metrics[actor, M_LOST_CC] += 1.0
                metrics[actor, M_COOLDOWN_FREEZES] += 1.0
                if e_duration[cc_pos] <= 0:
                    effect_count = _remove_effect_at(cc_pos, effect_count, e_kind, e_key, e_source, e_target, e_duration, e_created, e_stat, e_pct, e_value, e_taunter, e_id, atk_mod, def_mod)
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
                    e_duration[taunt_pos] -= 1
                    metrics[actor, M_COOLDOWN_FREEZES] += 1.0
                    metrics[actor, M_BASICS] += 1.0
                    metrics[actor, M_FORCED_BASICS] += 1.0
                    target_counts[actor, target] += 1.0
                    _, shield_count, effect_count, death_count = _apply_damage_mult(actor, target, 0.80, n, atk, defense, atk_mod, def_mod, alive, alive_counts, team, hp, metrics, deaths, death_count, shield_count, s_key, s_source, s_target, s_remaining, s_initial, s_created, s_duration, s_linked_hot, s_linked_def, effect_count, e_kind, e_key, e_source, e_target, e_duration, e_created, e_stat, e_pct, e_value, e_taunter, e_id)
                    metrics[target, M_TAUNT_FORCED_BASICS_CAUSED] += 1.0
                    taunt_pos = _find_effect_id(effect_count, e_id, e_id[taunt_pos]) if taunt_pos < effect_count else -1
                    if taunt_pos >= 0 and e_duration[taunt_pos] <= 0:
                        effect_count = _remove_effect_at(taunt_pos, effect_count, e_kind, e_key, e_source, e_target, e_duration, e_created, e_stat, e_pct, e_value, e_taunter, e_id, atk_mod, def_mod)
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
                        dmg_count = _expand_damage_targets(actor, dmg_type, base_targets, base_count, n, alive, team, row, dmg_targets)
                        for ti in range(dmg_count):
                            target = dmg_targets[ti]
                            target_counts[actor, target] += 1.0
                            _, shield_count, effect_count, death_count = _apply_damage_mult(actor, target, dmg_mult, n, atk, defense, atk_mod, def_mod, alive, alive_counts, team, hp, metrics, deaths, death_count, shield_count, s_key, s_source, s_target, s_remaining, s_initial, s_created, s_duration, s_linked_hot, s_linked_def, effect_count, e_kind, e_key, e_source, e_target, e_duration, e_created, e_stat, e_pct, e_value, e_taunter, e_id)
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
                                actor, key, skill, effect_targets, effect_count_targets, tick,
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
        remaining -= 1

    for si in range(shield_count):
        metrics[s_target[si], M_SHIELD_REMAINING_END] += s_remaining[si]
    return tick, alive_counts, hp, alive, metrics, skill_casts, target_counts, deaths, death_count, dead_taunter_events


@njit(cache=True)
def simulate_numba_summary(n, d_n, max_ticks, max_hp, atk, defense, speed, row, lane, team, skills):
    tick, alive_counts, hp, alive, metrics, skill_casts, target_counts, deaths, death_count, _ = simulate_numba_battle(
        n, d_n, max_ticks, max_hp, atk, defense, speed, row, lane, team, skills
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
def simulate_numba_compact_summary(n, d_n, max_ticks, max_hp, atk, defense, speed, row, lane, team, skills):
    tick, alive_counts, hp, alive, _, _, _, _, _, _ = simulate_numba_battle(
        n, d_n, max_ticks, max_hp, atk, defense, speed, row, lane, team, skills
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
def simulate_numba_screening_summary(n, d_n, max_ticks, max_hp, atk, defense, speed, row, lane, team, skills):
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
        total = 0.0
        actor = -1
        actor_acc = -1.0e100
        actor_speed = -1.0e100
        actor_team_priority = -1
        for idx in range(n):
            if alive[idx] == 0:
                continue
            spd = speed[idx]
            value = acc[idx] + spd
            acc[idx] = value
            total += spd
            priority = 1 if team[idx] == 0 else 0
            if value > actor_acc or (value == actor_acc and (spd > actor_speed or (spd == actor_speed and priority > actor_team_priority))):
                actor = idx
                actor_acc = value
                actor_speed = spd
                actor_team_priority = priority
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
            if kind == E_DOT:
                if alive[source] == 1 and alive[target] == 1:
                    shield_count, effect_count = _apply_damage_mult_screening(source, target, DOT_MULT, atk, defense, atk_mod, def_mod, alive, alive_counts, team, hp, shield_count, s_key, s_source, s_target, s_remaining, s_initial, s_created, s_duration, s_linked_hot, s_linked_def, effect_count, e_kind, e_key, e_source, e_target, e_duration, e_created, e_stat, e_pct, e_value, e_taunter, e_id)
                pos = _find_effect_id(effect_count, e_id, snap_ids[si])
                if pos < 0:
                    continue
                e_duration[pos] -= 1
                if e_duration[pos] <= 0:
                    effect_count = _remove_effect_at(pos, effect_count, e_kind, e_key, e_source, e_target, e_duration, e_created, e_stat, e_pct, e_value, e_taunter, e_id, atk_mod, def_mod)
            elif kind == E_HOT:
                if alive[source] == 1 and alive[target] == 1:
                    _apply_heal_screening(target, e_value[pos], alive, hp, max_hp)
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
            if s_created[si] < tick and s_linked_hot[si] > 0.0 and s_remaining[si] > 0.0:
                if alive[s_source[si]] == 1 and alive[s_target[si]] == 1:
                    _apply_heal_screening(s_target[si], s_linked_hot[si], alive, hp, max_hp)
            if s_duration[si] >= 0 and s_created[si] < tick:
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
                e_duration[cc_pos] -= 1
                if e_duration[cc_pos] <= 0:
                    effect_count = _remove_effect_at(cc_pos, effect_count, e_kind, e_key, e_source, e_target, e_duration, e_created, e_stat, e_pct, e_value, e_taunter, e_id, atk_mod, def_mod)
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
                    e_duration[taunt_pos] -= 1
                    shield_count, effect_count = _apply_damage_mult_screening(actor, target, 0.80, atk, defense, atk_mod, def_mod, alive, alive_counts, team, hp, shield_count, s_key, s_source, s_target, s_remaining, s_initial, s_created, s_duration, s_linked_hot, s_linked_def, effect_count, e_kind, e_key, e_source, e_target, e_duration, e_created, e_stat, e_pct, e_value, e_taunter, e_id)
                    taunt_pos = _find_effect_id(effect_count, e_id, e_id[taunt_pos]) if taunt_pos < effect_count else -1
                    if taunt_pos >= 0 and e_duration[taunt_pos] <= 0:
                        effect_count = _remove_effect_at(taunt_pos, effect_count, e_kind, e_key, e_source, e_target, e_duration, e_created, e_stat, e_pct, e_value, e_taunter, e_id, atk_mod, def_mod)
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
                            shield_count, effect_count = _apply_damage_mult_screening(actor, target, dmg_mult, atk, defense, atk_mod, def_mod, alive, alive_counts, team, hp, shield_count, s_key, s_source, s_target, s_remaining, s_initial, s_created, s_duration, s_linked_hot, s_linked_def, effect_count, e_kind, e_key, e_source, e_target, e_duration, e_created, e_stat, e_pct, e_value, e_taunter, e_id)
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
                                actor, key, skill, effect_targets, effect_count_targets, tick,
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
        totals[side, 16] += metrics[idx, M_SHIELD_CONSUMED]
        totals[side, 17] += metrics[idx, M_SHIELD_EXPIRED]
        totals[side, 18] += metrics[idx, M_SHIELD_OVERWRITTEN]
        totals[side, 19] += metrics[idx, M_SHIELD_REMAINING_END]
        totals[side, 20] += metrics[idx, M_DAMAGE_PREVENTED]
        totals[side, 21] += metrics[idx, M_DOT_APPLICATIONS]
        totals[side, 22] += metrics[idx, M_DOT_TICKS]
        totals[side, 23] += metrics[idx, M_DOT_DAMAGE]
        totals[side, 24] += metrics[idx, M_BUFF_APPLICATIONS]
        totals[side, 25] += metrics[idx, M_DEBUFF_APPLICATIONS]
        totals[side, 26] += metrics[idx, M_TAUNT_APPLICATIONS]
        totals[side, 27] += metrics[idx, M_TAUNT_FORCED_BASICS_CAUSED]
        totals[side, 28] += metrics[idx, M_CC_APPLICATIONS]
        target_events = 0.0
        unique_targets = 0.0
        for target in range(n):
            count = target_counts[idx, target]
            target_events += count
            if count != 0.0:
                unique_targets += 1.0
        totals[side, 29] += target_events
        totals[side, 30] += unique_targets
    for i in range(death_count):
        totals[team_arr[deaths[i, 0]], 31] += 1.0
    return totals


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
    team_a_hp = round(float(team_a_hp_raw), 6)
    team_b_hp = round(float(team_b_hp_raw), 6)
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
        config_hash,
    ]
    for side_idx in (0, 1):
        side_totals = totals[side_idx]
        for field_idx, field in enumerate(SIDE_METRIC_FIELDS):
            value = side_totals[field_idx]
            values.append(int(value) if field == "death_count" else value)
    return values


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
    for idx in range(n):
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
        round(float(team_a_hp), 6),
        round(float(team_b_hp), 6),
        config_hash,
    ]
    totals = _side_metric_totals_array(metrics, skill_casts, target_counts, deaths, death_count, team_arr, n)
    for side_idx in (0, 1):
        side_totals = totals[side_idx]
        for field_idx, field in enumerate(SIDE_METRIC_FIELDS):
            value = side_totals[field_idx]
            values.append(int(value) if field == "death_count" else value)

    row_names = ("front", "middle", "back")
    lane_names = ("top", "middle", "bottom")
    defender_modules = _team_display_modules(defender)
    attacker_modules = _team_display_modules(attacker)
    unit_rows: list[list] = []
    for idx in range(n):
        side = DEFENDER_SIDE if team_arr[idx] == 0 else ATTACKER_SIDE
        local_idx = idx if idx < d_n else idx - d_n
        module = defender_modules[local_idx] if idx < d_n else attacker_modules[local_idx]
        unit_id = f"{side}{local_idx + 1}_{module.replace('/', '_').replace(' ', '_')}"
        row_values = [
            packet_name,
            battle_index,
            unit_id,
            side,
            "defender" if side == DEFENDER_SIDE else "attacker",
            module,
            row_names[int(row_arr[idx])],
            lane_names[int(lane_arr[idx])],
            int(alive[idx]),
            round(float(hp[idx]), 6),
            round(float(max_hp[idx]), 6),
        ]
        for field in EXPORTED_METRIC_FIELDS:
            if field.startswith("skill_casts_"):
                slot = {"skill_casts_s1": K_S1, "skill_casts_s2": K_S2, "skill_casts_ult": K_ULT}[field]
                value = skill_casts[idx, slot]
            elif field == "target_events":
                value = float(np.sum(target_counts[idx, :n]))
            elif field == "unique_targets":
                value = int(np.count_nonzero(target_counts[idx, :n]))
            else:
                value = metrics[idx, METRIC_FIELD_TO_INDEX[field]]
            row_values.append(round(float(value), 6) if isinstance(value, float) or hasattr(value, "item") else value)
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
    for idx in range(n):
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
        round(float(team_a_hp), 6),
        round(float(team_b_hp), 6),
        config_hash,
    ]
    totals = _side_metric_totals_array(metrics, skill_casts, target_counts, deaths, death_count, team_arr, n)
    for side_idx in (0, 1):
        side_totals = totals[side_idx]
        for field_idx, field in enumerate(SIDE_METRIC_FIELDS):
            value = side_totals[field_idx]
            values.append(int(value) if field == "death_count" else value)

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
        unit_columns["packet_name"].append(packet_name)
        unit_columns["unit_id"].append(f"{side}{local_idx + 1}_{module.replace('/', '_').replace(' ', '_')}")
        unit_columns["side"].append(side)
        unit_columns["team_role"].append("defender" if side == DEFENDER_SIDE else "attacker")
        unit_columns["module"].append(module)
        unit_columns["row"].append(row_names[int(row_arr[idx])])
        unit_columns["lane"].append(lane_names[int(lane_arr[idx])])

    # Numeric unit columns flow as decoupled float64/int64 ARRAYS end-to-end (no
    # per-cell .tolist() boxing); the runner concatenates and the encoder consumes
    # arrays directly. Copies are forced (np.array, not np.asarray) so a returned
    # column never aliases simulate_numba_battle's reused buffers. OUT-013/OUT-018.
    unit_columns["battle_index"] = np.full(n, battle_index, dtype=np.int64)
    unit_columns["alive_end"] = np.array(alive[:n], dtype=np.int64)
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
        else:
            column = metrics_slice[:, METRIC_FIELD_TO_INDEX[field]]
        unit_columns[field] = np.array(column, dtype=np.float64)
    return values, unit_columns
