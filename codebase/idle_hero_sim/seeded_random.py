"""Opt-in seeded stochastic utilities shared by Python and compiled paths.

Generator: xoshiro128** 1.1, Blackman/Vigna, public-domain reference:
https://prng.di.unimi.it/xoshiro128starstar.c . Arithmetic is explicitly
masked to 32 bits in signed int64 containers for Python/Numba identity.
"""
from __future__ import annotations

import hashlib
import json
import math
import struct

import numpy as np
from numba.extending import register_jitable

GENERATOR = "xoshiro128starstar_1.1_sha256_seed_v1"
MASK = 0xFFFFFFFF
COUNTER_FIELDS = ("damage_rolls", "damage_crits", "heal_rolls", "heal_crits")


@register_jitable
def next_u32(state):
    x = (state[1] * 5) & MASK
    result = (((x << 7) | (x >> 25)) * 9) & MASK
    t = (state[1] << 9) & MASK
    state[2] ^= state[0]
    state[3] ^= state[1]
    state[1] ^= state[2]
    state[0] ^= state[3]
    state[2] ^= t
    state[3] = ((state[3] << 11) | (state[3] >> 21)) & MASK
    return result


@register_jitable
def crit_factor(crit, actor, healing, bonus=0.0, damage_bonus=0.0):
    # Callers gate valid targets before consuming a roll.
    if crit is None:
        return 1.0
    state, rates, counters = crit
    value = next_u32(state)
    offset = 2 if healing else 0
    counters[actor, offset] += 1
    if value / 4294967296.0 < min(1.0, max(0.0, rates[actor] + bonus)):
        counters[actor, offset + 1] += 1
        # Additive critical damage, using the same draw.
        return 1.5 + damage_bonus
    return 1.0


@register_jitable
def proc_chance(crit, probability):
    # One independent probability draw, not counted as a critical event.
    if crit is None: raise ValueError('A recorded seeded context is required for proc chances')
    return next_u32(crit[0]) / 4294967296.0 < probability


@register_jitable
def random_index(crit, count):
    # Unbiased eligible-target selection, not a critical event.
    if count <= 1:
        return 0
    if crit is None:
        raise ValueError('Target selection requires a recorded seeded context')
    limit = 4294967296 - (4294967296 % count)
    value = next_u32(crit[0])
    while value >= limit:
        value = next_u32(crit[0])
    return value % count


def make_crit(seed: str, rate=0.15, unit_count=10):
    """Fresh per-battle mutable state; never share across simulations."""
    rates = np.full(10, rate, dtype=np.float64) if np.isscalar(rate) else np.asarray(rate, dtype=np.float64).copy()
    if rates.shape != (10,) or not np.isfinite(rates).all() or np.any((rates < 0) | (rates > 1)):
        raise ValueError("Crit rates must be ten finite probabilities in [0,1]")
    if not isinstance(unit_count, int) or not 1 <= unit_count <= 10:
        raise ValueError("unit_count must be in [1,10]")
    if not isinstance(seed, str) or not seed:
        raise ValueError("a nonempty recorded battle seed is required")
    digest = hashlib.sha256((GENERATOR + "\0" + seed).encode()).digest()
    state = np.array(struct.unpack("<4I", digest[:16]), dtype=np.int64)
    if not state.any():
        state[0] = 1
    return state, rates, np.zeros((10, 4), dtype=np.int64)


def battle_seed(combat_hash, packet, battle_index, replicate, campaign="screen_v1"):
    """No execution/output setting participates in this key."""
    if battle_index < 0 or replicate < 0:
        raise ValueError("indices must be nonnegative")
    payload = [GENERATOR, campaign, combat_hash, packet, int(battle_index), int(replicate)]
    return hashlib.sha256(json.dumps(payload, separators=(",", ":")).encode()).hexdigest()


def wilson(successes, trials, z=1.959963984540054):
    """Two-sided 95% Wilson interval; a zero count still has positive upper bound."""
    if not 0 <= successes <= trials or trials < 1:
        raise ValueError("require 0 <= successes <= trials and trials > 0")
    p = successes / trials
    denominator = 1 + z * z / trials
    centre = (p + z * z / (2 * trials)) / denominator
    radius = z * math.sqrt(p * (1 - p) / trials + z * z / (4 * trials * trials)) / denominator
    return max(0.0, centre - radius), min(1.0, centre + radius)
