"""Independent rule failure and exact current neutral fixture reproducibility."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from idle_hero_sim.engine import BattleEngine
from idle_hero_sim.packet_runner import run_packet
from idle_hero_sim.fast_packet_runner import run_packet as run_indexed
from idle_hero_sim.fast_opcode_runner import run_packet as run_opcode
from idle_hero_sim.fast_numba_runner import run_packet as run_native
from tests import test_current_rules


class PublicReceipts(unittest.TestCase):
    def test_current_packet_matches_retained_private_neutral_reference(self):
        expected = Path(__file__).resolve().parent / "fixtures" / "packet_1v1_ticks500.csv"
        with TemporaryDirectory() as work:
            for name,run in (("object",run_packet),("indexed",run_indexed),("opcode",run_opcode),("numba",run_native)):
                with self.subTest(engine=name):
                    dest=Path(work)/name
                    run(dest,"1v1",workers=1,max_ticks=500,progress_every=0)
                    actual=dest/"packet_1v1_battles.csv"
                    self.assertEqual(actual.read_bytes().splitlines(),expected.read_bytes().splitlines())

    def test_independent_damage_rule_failure_detected(self):
        case=test_current_rules.CurrentRules("test_01_damage_formula")
        case.test_01_damage_formula()
        with patch.object(BattleEngine,"effective_atk",lambda *args:0.0):
            with self.assertRaises(AssertionError):
                case.test_01_damage_formula()
        case.test_01_damage_formula()


if __name__=="__main__":
    unittest.main()
