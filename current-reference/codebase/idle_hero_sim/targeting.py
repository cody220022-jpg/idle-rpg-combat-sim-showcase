from __future__ import annotations
from typing import Callable, Iterable
from .models import Unit

ROW_ORDER = ['front','middle','back']
LANE_ORDER = ['top','middle','bottom']
ROW_RANK = {row: idx for idx, row in enumerate(ROW_ORDER)}
LANE_RANK = {lane: idx for idx, lane in enumerate(LANE_ORDER)}

def living(units: Iterable[Unit]):
    return [u for u in units if u.alive]

def enemies_of(actor: Unit, units: list[Unit]) -> list[Unit]:
    return [u for u in units if u.alive and u.team != actor.team]

def allies_of(actor: Unit, units: list[Unit], include_self=True) -> list[Unit]:
    return [u for u in units if u.alive and u.team == actor.team and (include_self or u.id != actor.id)]

def hp_pct(u: Unit) -> float:
    return u.hp / u.max_hp if u.max_hp else 0.0

def default_target(actor: Unit, units: list[Unit]) -> list[Unit]:
    enemies = enemies_of(actor, units)
    for row in ROW_ORDER:
        row_targets = [u for u in enemies if u.pos.row == row]
        if not row_targets:
            continue
        same_lane = [u for u in row_targets if u.pos.lane == actor.pos.lane]
        if same_lane:
            return [same_lane[0]]
        for lane in LANE_ORDER:
            lane_targets = [u for u in row_targets if u.pos.lane == lane]
            if lane_targets:
                return [lane_targets[0]]
    return []

def select_targets(actor: Unit, units: list[Unit], rule: str, include_self=True, current_atk_func: Callable[[Unit], float] | None = None, current_speed_func: Callable[[Unit], float] | None = None) -> list[Unit]:
    if rule == 'two_lowest_actual_hp_allies':
        return sorted(allies_of(actor,units,include_self=include_self), key=lambda u:(u.hp,ROW_RANK[u.pos.row],LANE_RANK[u.pos.lane]))[:2]
    enemies = enemies_of(actor, units)
    allies = allies_of(actor, units, include_self=include_self)
    if rule == 'default':
        return default_target(actor, units)
    if rule in ('highest_atk_enemy','two_highest_atk_enemies'):
        # Step 4 v0.5 rule: target the highest current Total ATK after active
        # stat calculations at target-selection time. The engine passes its
        # current_atk() resolver so buffs/debuffs are included. The fallback is
        # only for direct helper calls that do not have an engine context.
        atk_value = current_atk_func or (lambda u: u.base_atk)
        return sorted(enemies, key=lambda u: (-atk_value(u), ROW_RANK[u.pos.row], LANE_RANK[u.pos.lane]))[:2 if rule == 'two_highest_atk_enemies' else 1]
    if rule == 'highest_speed_enemy':
        # LOOP-003 read layer (L1): current Speed via the engine resolver;
        # falls back to base speed for direct helper calls.
        speed_value = current_speed_func or (lambda u: u.speed)
        return sorted(enemies, key=lambda u: (-speed_value(u), ROW_RANK[u.pos.row], LANE_RANK[u.pos.lane]))[:1]
    if rule == 'lowest_hp_enemy':
        return sorted(enemies, key=lambda u: (hp_pct(u), ROW_RANK[u.pos.row], LANE_RANK[u.pos.lane]))[:1]
    if rule == 'lowest_hp_ally':
        return sorted(allies, key=lambda u: (hp_pct(u), ROW_RANK[u.pos.row], LANE_RANK[u.pos.lane]))[:1]
    if rule == 'two_lowest_hp_allies':
        return sorted(allies, key=lambda u: (hp_pct(u), ROW_RANK[u.pos.row], LANE_RANK[u.pos.lane]))[:2]
    if rule in ('highest_atk_ally', 'two_highest_atk_allies', 'three_highest_atk_allies'):
        # Rank current attack, then formation.
        atk_value = current_atk_func or (lambda u: u.base_atk)
        return sorted(allies, key=lambda u: (-atk_value(u), ROW_RANK[u.pos.row], LANE_RANK[u.pos.lane]))[:1 if rule == 'highest_atk_ally' else 3 if rule == 'three_highest_atk_allies' else 2]
    if rule == 'all_allies':
        return allies
    if rule == 'all_enemies':
        return enemies
    if rule == 'self':
        return [actor]
    raise ValueError(f'Unknown target rule: {rule}')

def expand_damage_targets(actor: Unit, units: list[Unit], base_targets: list[Unit], damage_type: str) -> list[Unit]:
    if damage_type in ('none', None) or not base_targets:
        return []
    if damage_type == 'single':
        return base_targets[:1]
    if damage_type == 'full_aoe':
        return enemies_of(actor, units)
    if damage_type == 'partial_aoe':
        # Current generic partial AoE baseline: hit all enemies in the row of the selected/default target.
        row = base_targets[0].pos.row
        return [u for u in enemies_of(actor, units) if u.pos.row == row]
    raise ValueError(f'Unknown damage type: {damage_type}')
