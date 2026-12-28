"""Generic checks for independently reusable current simulator components."""
import hashlib
import json
import struct
import unittest
from types import SimpleNamespace

import numpy as np
from numba import njit

from idle_hero_sim.native_local_buffers import local_int10
from idle_hero_sim.screening_seed_stream import row_seeds
from idle_hero_sim.seeded_random import GENERATOR, battle_seed, make_crit, next_u32, random_index
from idle_hero_sim.targeting import select_targets


class CurrentComponents(unittest.TestCase):
    def test_seed_partition_exact_independent_reference(self):
        factory = row_seeds(GENERATOR, "portfolio", "dummy-identity", "5v5", 2)
        a = factory(0, 40)
        b = np.concatenate([factory(0, 11), factory(11, 27), factory(27, 40)])
        independent = []
        for i in range(1, 41):
            payload = [GENERATOR, "portfolio", "dummy-identity", "5v5", i, 2]
            key = hashlib.sha256(json.dumps(payload, separators=(",", ":")).encode()).hexdigest()
            self.assertEqual(key, battle_seed("dummy-identity", "5v5", i, 2, "portfolio"))
            digest = hashlib.sha256((GENERATOR + "\0" + key).encode()).digest()
            expected = list(struct.unpack("<4I", digest[:16]))
            independent.append(expected if any(expected) else [1, 0, 0, 0])
            actual_state, _, _ = make_crit(key)
            np.testing.assert_array_equal(actual_state, independent[-1])
        np.testing.assert_array_equal(a, np.asarray(independent, dtype=np.int64))
        np.testing.assert_array_equal(a, b)

    def test_python_compiled_random_stream(self):
        @njit
        def draw(state):
            output = np.empty(256, dtype=np.int64)
            for i in range(len(output)):
                output[i] = next_u32(state)
            return output

        state = np.asarray([1, 2, 3, 4], dtype=np.int64)
        reference_state = state.copy()
        reference = [next_u32(reference_state) for _ in range(256)]
        self.assertEqual(reference[0], 11520)  # known xoshiro128** first output
        np.testing.assert_array_equal(draw(state), reference)
        np.testing.assert_array_equal(state, reference_state)

    def test_random_index_valid_domain_and_replay(self):
        first = make_crit("portfolio-example")
        second = make_crit("portfolio-example")
        values = [random_index(first, 7) for _ in range(300)]
        self.assertEqual(values, [random_index(second, 7) for _ in range(300)])
        self.assertEqual(set(values), set(range(7)))
        self.assertEqual(int(first[2].sum()), 0)  # selection is not a critical-event draw

    def test_targeting_independent_generic_fixtures(self):
        def unit(name, team, row, lane, hp, max_hp, atk, alive=True):
            return SimpleNamespace(id=name, team=team, pos=SimpleNamespace(row=row, lane=lane),
                                   hp=hp, max_hp=max_hp, base_atk=atk, alive=alive)
        actor = unit("actor", "A", "front", "middle", 100, 1000, 100)
        a = unit("a", "A", "front", "top", 60, 100, 10)
        b = unit("b", "A", "middle", "bottom", 70, 2000, 20)
        c = unit("c", "A", "back", "bottom", 80, 1000, 30)
        enemy1 = unit("e1", "B", "front", "top", 120, 120, 70)
        enemy2 = unit("e2", "B", "middle", "middle", 120, 120, 40)
        enemy3 = unit("e3", "B", "back", "middle", 120, 120, 60)
        dead = unit("dead", "B", "front", "bottom", 0, 100, 999, False)
        units = [actor, a, b, c, enemy1, enemy2, enemy3, dead]
        self.assertEqual(select_targets(actor, units, "two_lowest_actual_hp_allies", False), [a, b])
        self.assertEqual(select_targets(actor, units, "two_lowest_hp_allies", False), [b, c])
        atk = {"e1": 10, "e2": 50, "e3": 50}
        self.assertEqual(select_targets(actor, units, "two_highest_atk_enemies",
                                        current_atk_func=lambda u: atk[u.id]), [enemy2, enemy3])
        self.assertEqual(select_targets(actor, units, "three_highest_atk_allies", False), [c, b, a])

    def test_native_non_escaping_buffer_is_zeroed_each_call(self):
        @njit
        def compute(value):
            local = local_int10()
            old = local[4]
            local[4] = value
            return old, local.sum()

        self.assertEqual(compute(123), (0, 123))
        self.assertEqual(compute(7), (0, 7))


if __name__ == "__main__":
    unittest.main()
