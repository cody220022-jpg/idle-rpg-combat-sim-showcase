from __future__ import annotations

import csv
import json
import math
import sys
import tempfile
import time
import unittest
from pathlib import Path

from .config import BUFF_PCT, COOLDOWN, DOT_MULT, SKILLSETS
from .fast_opcode_core import (
    E_BUFF,
    E_CC,
    E_DOT,
    E_HOT,
    E_TAUNT,
    STAT_ATK,
    M_COOLDOWN_FREEZES,
    M_DOT_DAMAGE,
    M_FORCED_BASICS,
    M_HP_DAMAGE_DEALT,
    M_LOST_CC,
    M_DAMAGE_ABSORBED_BY_SHIELD,
    M_SHIELD_OVERWRITTEN,
    OpcodeBattle,
    compile_team,
)
from .fast_opcode_runner import DEFAULT_MAX_TICKS, DEFAULT_WORKERS, OPCODE_SIM_VERSION, PARITY_MAX_TICKS, run_packet
from .packet_runner import ACTIVE_MODULES, BATTLE_FIELDS, TeamSpec, count_rows, legal_teams

TOL = 1e-6


def close(a: float, b: float, tol: float = TOL) -> bool:
    return abs(a - b) <= tol


def repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def saved_baseline_path(packet: str) -> Path:
    """Current, retained public regression fixture."""
    return Path(__file__).resolve().parents[2] / "tests" / "fixtures" / f"packet_{packet}_ticks1000.csv"


def load_rows(path: Path) -> list[dict[str, str]]:
    with path.open(newline="") as handle:
        return list(csv.DictReader(handle))


def single_team(module: str):
    if module not in ACTIVE_MODULES:
        return compile_team(TeamSpec(f"direct_{module}", (module,), 1))
    return compile_team(legal_teams(1)[ACTIVE_MODULES.index(module)])


class FastOpcodeValidationTests(unittest.TestCase):
    def test_09_dmg008_different_skills_shields_coexist_same_skill_overwrites(self):
        """DMG-008 (ruled 3a/16a, 2026-07-16), hand-derived: different
        modules' ult shields coexist; same skill re-cast overwrites its own.
        Identity keys are module_id*3 + slot."""
        defender = TeamSpec("coex_d", ("HP Shield Tank", "Shield/HoT Support"), 2)
        attacker = TeamSpec("coex_a", ("Basic DPS", "Speed DPS"), 2)
        b = OpcodeBattle(compile_team(defender), compile_team(attacker))
        sid_tank = b.module_id[0] * 3 + 2
        sid_sup = b.module_id[1] * 3 + 2
        b.apply_shield(0, 1, sid_tank, 100.0, -1, 0.0, 0.0)
        b.apply_shield(1, 1, sid_sup, 50.0, -1, 0.0, 0.0)
        self.assertEqual(len([s for s in b.shields if s[2] == 1]), 2)
        self.assertEqual(sum(row[M_SHIELD_OVERWRITTEN] for row in b.metrics), 0)
        b.apply_shield(0, 1, sid_tank, 80.0, -1, 0.0, 0.0)
        shields = [s for s in b.shields if s[2] == 1]
        self.assertEqual(len(shields), 2)
        # D6: overwrite credits the overwritten shield's caster (idx 0).
        self.assertEqual(b.metrics[0][M_SHIELD_OVERWRITTEN], 100.0)
        self.assertEqual(sorted(s[3] for s in shields), [50.0, 80.0])

    def test_08_eff013_hot_recalculates_from_current_caster_atk(self):
        """EFF-013 (ruled D15, 2026-07-16), hand-derived: HoT per-tick heal
        follows the caster's CURRENT ATK - a +15% ATK buff raises the next
        tick by exactly 15%."""
        defender = TeamSpec("recalc_d", ("Basic Support", "Basic Tank"), 2)
        attacker = TeamSpec("recalc_a", ("Basic DPS", "Single-Target Burst DPS"), 2)
        b = OpcodeBattle(compile_team(defender), compile_team(attacker))
        b.hp[1] = 100.0
        b.add_effect(E_HOT, 1, 0, 1, 3, value=0.5)
        b.tick = 1
        b.global_timer_phase()
        atk = b.atk[0]
        h1 = atk * 0.5
        self.assertEqual(b.hp[1], 100.0 + h1)
        b.add_effect(E_BUFF, 1, 0, 0, 5, stat=STAT_ATK, pct=0.15)
        b.tick = 2
        b.global_timer_phase()
        h2 = (atk * (1.0 + 0.15)) * 0.5
        self.assertEqual(b.hp[1], (100.0 + h1) + h2)

    def test_07_loop011_effects_persist_after_caster_death(self):
        """LOOP-011 (ruled 4a, 2026-07-16), hand-derived: dead caster's
        HoT (+30), linked HoT (+10), and DoT keep ticking; target-alive is
        the only gate."""
        defender = TeamSpec("own_d", ("Basic Support", "Basic Tank"), 2)
        attacker = TeamSpec("own_a", ("Basic DPS", "Single-Target Burst DPS"), 2)
        b = OpcodeBattle(compile_team(defender), compile_team(attacker))
        b.hp[1] = 100.0
        b.hp[2] = 500.0
        b.add_effect(E_HOT, 1, 0, 1, 3, value=0.5)
        b.add_effect(E_DOT, 0, 0, 2, 3)
        b.shields.append([2, 0, 1, 50.0, 50.0, 0, -1, 0.2, 0.0])
        b.alive[0] = 0
        b.alive_counts[0] -= 1
        b.tick = 6
        b.global_timer_phase()
        atk = b.atk[0]  # dead caster: base ATK, no buffs
        self.assertEqual(b.hp[1], (100.0 + atk * 0.5) + atk * 0.2)
        self.assertLess(b.hp[2], 500.0)

    def test_06_loop004_formation_order_breaks_same_team_full_tie(self):
        """LOOP-004 ladder final level (ruled 2026-07-16), hand-derived:
        defender team (Basic DPS, Basic Support) puts the DPS at back-top
        (rank 6, index 0) and the Support at middle-top (rank 3, index 1);
        both share Speed 25. The Support must act first."""
        defender = TeamSpec("tie_d", ("Basic DPS", "Basic Support"), 2)
        attacker = TeamSpec("tie_a", ("DEF Shield Taunt Tank", "HP Shield Tank"), 2)
        battle = OpcodeBattle(compile_team(defender), compile_team(attacker))
        self.assertEqual(battle.choose_actor(), 1)


    def test_01_static_registry_defaults_and_packet_counts(self):
        self.assertEqual(ACTIVE_MODULES, [
            "Basic Tank",
            "DEF Shield Taunt Tank",
            "HP Shield Tank",
            "Basic DPS",
            "Single-Target Burst DPS",
            "Speed DPS",
            "Basic Support",
            "High-ATK Healer",
            "Shield/HoT Support",
            "Fast Taunt Tank",
            "DoT DPS",
        ])
        self.assertIn("Fast Taunt Tank", SKILLSETS)
        self.assertIn("DoT DPS", SKILLSETS)
        self.assertEqual(DEFAULT_MAX_TICKS, 500)
        self.assertEqual(PARITY_MAX_TICKS, 1000)
        # L6 (ruled 2026-07-16, item 12c): workers default 1 everywhere.
        self.assertEqual(DEFAULT_WORKERS, 1)
        self.assertEqual(COOLDOWN, 5)
        self.assertTrue(close(BUFF_PCT, 0.15))
        self.assertTrue(close(DOT_MULT, 0.20))
        rows = {row["packet_name"]: row for row in count_rows()}
        self.assertEqual(rows["1v1_all_vs_all"]["expected_rows"], 121)
        self.assertEqual(rows["2v2_all_vs_all"]["expected_rows"], 3025)
        self.assertEqual(rows["3v3_all_vs_all"]["expected_rows"], 27225)
        self.assertEqual(rows["4v4_all_vs_all"]["expected_rows"], 108900)
        self.assertEqual(rows["5v5_all_vs_all"]["expected_rows"], 213444)
        self.assertEqual(rows["pure_duplicate_control_vs_legal_field"]["expected_rows"], 924)

    def test_02_formula_shield_heal_hot_dot(self):
        battle = OpcodeBattle(single_team("Basic DPS"), single_team("Basic Tank"))
        atk = battle.current_atk(0)
        defense = battle.current_def(1)
        expected_eff = max(atk - defense * 0.5, atk * 0.10)
        battle.apply_damage_mult(0, 1, 1.0)
        self.assertTrue(close(battle.metrics[0][M_HP_DAMAGE_DEALT], expected_eff))

        shield = OpcodeBattle(single_team("Basic DPS"), single_team("Basic Tank"))
        shield.apply_shield(1, 1, 1, 80, 5, 0, 0)
        shield.apply_damage_mult(0, 1, 2.0)
        self.assertTrue(close(shield.metrics[1][M_DAMAGE_ABSORBED_BY_SHIELD], 80.0))
        self.assertGreater(shield.metrics[0][M_HP_DAMAGE_DEALT], 0)

        healer = OpcodeBattle(single_team("High-ATK Healer"), single_team("Basic DPS"))
        healer.hp[0] -= 200
        amount = healer.current_atk(0) * 1.50
        healer.apply_heal(0, 0, amount, False)
        self.assertTrue(close(healer.hp[0], min(healer.max_hp[0], healer.max_hp[0] - 200 + amount)))

        dot = OpcodeBattle(single_team("DoT DPS"), single_team("Basic Tank"))
        dot.add_effect(E_DOT, 0, 0, 1, 1)
        dot.tick = 1
        before = dot.hp[1]
        dot.global_timer_phase()
        self.assertLess(dot.hp[1], before)
        self.assertGreater(dot.metrics[0][M_DOT_DAMAGE], 0)

    def test_03_accumulator_cooldown_taunt_cc_and_dead_taunter_checklist(self):
        battle = OpcodeBattle(single_team("Basic DPS"), single_team("Basic DPS"))
        self.assertEqual(battle.choose_actor(), 0)
        battle.actor_action(0)
        self.assertEqual(battle.skill_casts[0][0], 1)
        battle.add_effect(E_TAUNT, 0, 1, 0, 1, taunter=1)
        battle.cooldowns[0][0] = 4
        battle.actor_action(0)
        self.assertEqual(battle.cooldowns[0][0], 4)
        self.assertEqual(battle.metrics[0][M_FORCED_BASICS], 1)

        cc = OpcodeBattle(single_team("Basic DPS"), single_team("Basic DPS"))
        cc.add_effect(E_CC, 0, 1, 0, 1)
        cc.cooldowns[0][0] = 4
        cc.actor_action(0)
        self.assertEqual(cc.cooldowns[0][0], 4)
        self.assertEqual(cc.metrics[0][M_LOST_CC], 1)
        self.assertEqual(cc.metrics[0][M_COOLDOWN_FREEZES], 1)

        dead_taunter = OpcodeBattle(single_team("Basic DPS"), single_team("Basic DPS"))
        dead_taunter.alive[1] = 0
        dead_taunter.alive_counts[1] = 0
        dead_taunter.add_effect(E_TAUNT, 0, 1, 0, 1, taunter=1)
        dead_taunter.actor_action(0)
        self.assertEqual(dead_taunter.metrics[0][M_FORCED_BASICS], 0)
        self.assertEqual(dead_taunter.skill_casts[0][0], 1)

    def test_04_targeting_and_output_schema_1v1_saved_baseline(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            summary = run_packet(out, "1v1", max_ticks=PARITY_MAX_TICKS, workers=1, batch_size=1000, progress_every=0)
            self.assertEqual(summary["rows_written"], 121)
            rows = load_rows(out / "packet_1v1_battles.csv")
        baseline = load_rows(saved_baseline_path("1v1"))
        self.assertEqual(len(rows), len(baseline))
        for field in BATTLE_FIELDS:
            self.assertIn(field, rows[0])
        self.assertEqual(list(baseline[0].keys()), BATTLE_FIELDS)
        ignored = {"config_hash"}
        mismatches = []
        for base, row in zip(baseline, rows):
            for field in BATTLE_FIELDS:
                if field in ignored:
                    continue
                a = base[field]
                b = row[field]
                try:
                    ok = math.isclose(float(a), float(b), rel_tol=0.0, abs_tol=TOL)
                except ValueError:
                    ok = a == b
                if not ok:
                    mismatches.append((base["battle_index"], field, a, b))
                    break
        self.assertEqual(mismatches, [])

    def test_05_determinism_workers_and_batch(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            a = root / "a"
            b = root / "b"
            run_packet(a, "1v1", max_ticks=PARITY_MAX_TICKS, workers=1, batch_size=7, progress_every=0)
            run_packet(b, "1v1", max_ticks=PARITY_MAX_TICKS, workers=2, batch_size=11, progress_every=0)
            rows_a = load_rows(a / "packet_1v1_battles.csv")
            rows_b = load_rows(b / "packet_1v1_battles.csv")
        strip = lambda rows: [{k: v for k, v in row.items() if k != "config_hash"} for row in rows]
        self.assertEqual(strip(rows_a), strip(rows_b))


def run_validation_report(output_dir: str | Path):
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(FastOpcodeValidationTests)
    started = time.perf_counter()
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    elapsed = time.perf_counter() - started
    failures = [{"test": str(test), "traceback": tb} for test, tb in result.failures + result.errors]
    report = {
        "simulator_core": OPCODE_SIM_VERSION,
        "tests_run": result.testsRun,
        "passed": result.testsRun - len(failures),
        "failures": len(failures),
        "success": result.wasSuccessful(),
        "elapsed_seconds": round(elapsed, 6),
        "default_max_ticks": DEFAULT_MAX_TICKS,
        "parity_max_ticks": PARITY_MAX_TICKS,
        "failure_details": failures,
    }
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "fast_opcode_validation_report.json").write_text(json.dumps(report, indent=2))
    (output_dir / "fast_opcode_validation_report.md").write_text(
        "\n".join([
            "# Fast Opcode Validation Report",
            "",
            f"Simulator core: {OPCODE_SIM_VERSION}",
            f"Tests run: {result.testsRun}",
            f"Passed: {result.testsRun - len(failures)}",
            f"Failures/errors: {len(failures)}",
            f"Success: {result.wasSuccessful()}",
            f"Elapsed seconds: {elapsed:.6f}",
        ]) + "\n"
    )
    return report


if __name__ == "__main__":
    validation = run_validation_report(Path(__file__).resolve().parents[1] / "fast_opcode_validation_outputs")
    sys.exit(0 if validation["success"] else 1)
