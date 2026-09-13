from __future__ import annotations

import csv
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path

from .config import BUFF_PCT, COOLDOWN, DOT_MULT, SKILLSETS, make_template
from .fast_engine import FastBattleEngine, FastEffect, fast_unit_spec
from .fast_packet_runner import (
    DEFAULT_MAX_TICKS,
    DEFAULT_WORKERS,
    FAST_SIM_VERSION,
    PARITY_MAX_TICKS,
    battle_row as fast_battle_row,
    config_snapshot,
    run_battle as run_fast_battle,
    run_packet as run_fast_packet,
    snapshot_hash,
)
from .models import Position, Skill, UnitTemplate
from .packet_runner import (
    ACTIVE_MODULES,
    BATTLE_FIELDS,
    count_rows,
    legal_teams,
)

TOL = 1e-6


def close(a: float, b: float, tol: float = TOL) -> bool:
    return abs(a - b) <= tol


def custom_template(module="Test", role="DPS", hp=1000, atk=100, defense=20, speed=50, skills=None):
    if skills is None:
        skills = [Skill("s1", "s1", damage_mult=1.0, damage_type="single")]
    return UnitTemplate(module, role, hp, atk, defense, speed, skills)


def fast_engine_pair(src_template=None, tgt_template=None):
    src_template = src_template or custom_template(module="Src")
    tgt_template = tgt_template or custom_template(module="Tgt", defense=20)
    return FastBattleEngine(
        [
            fast_unit_spec("Src", src_template, "A"),
            fast_unit_spec("Tgt", tgt_template, "B"),
        ]
    )


def comparable_row(row: dict) -> dict:
    ignored = {"config_hash"}
    return {key: row[key] for key in BATTLE_FIELDS if key in row and key not in ignored}


def repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def saved_baseline_path(packet: str) -> Path:
    """Current, retained public regression fixture."""
    return Path(__file__).resolve().parents[2] / "tests" / "fixtures" / f"packet_{packet}_ticks1000.csv"


def load_baseline_rows(packet: str) -> list[dict[str, str]]:
    path = saved_baseline_path(packet)
    if not path.exists():
        raise FileNotFoundError(f"Missing saved proven baseline CSV: {path}")
    with path.open(newline="") as handle:
        return list(csv.DictReader(handle))


class FastValidationTests(unittest.TestCase):
    def test_19_loop003_current_speed_layer_returns_base_until_speed_buffs(self):
        """LOOP-003 read layer (ruled L1): single Speed read point; returns
        base Speed exactly while no Speed buffs exist."""
        e = FastBattleEngine([
            fast_unit_spec(f"U{i}", make_template(m), "A")
            for i, m in enumerate(list(SKILLSETS.keys())[:5])
        ])
        for idx in range(5):
            self.assertEqual(e.current_speed_idx(idx), e.base_speed[idx])

    def test_18_dmg008_different_skills_shields_coexist_same_skill_overwrites(self):
        """DMG-008 (ruled 3a/16a, 2026-07-16), hand-derived: different
        modules' ult shields coexist; same skill re-cast overwrites its own."""
        e = FastBattleEngine([
            fast_unit_spec("TANK", make_template("HP Shield Tank"), "A"),
            fast_unit_spec("SUP", make_template("Shield/HoT Support"), "A", row="middle", lane="top"),
            fast_unit_spec("ALLY", make_template("Basic Tank"), "A", row="middle", lane="bottom"),
        ])
        e.apply_shield(0, 2, "ult", 100.0, None)
        e.apply_shield(1, 2, "ult", 50.0, None)
        self.assertEqual(len([s for s in e.shields if s.target == 2]), 2)
        self.assertEqual(sum(e.metrics.shield_overwritten.values()), 0)
        e.apply_shield(0, 2, "ult", 80.0, None)
        shields = [s for s in e.shields if s.target == 2]
        self.assertEqual(len(shields), 2)
        # D6: overwrite credits the overwritten shield's caster (the tank).
        self.assertEqual(e.metrics.shield_overwritten["TANK"], 100.0)
        self.assertEqual(sorted(s.remaining for s in shields), [50.0, 80.0])

    def test_17_eff013_hot_recalculates_from_current_caster_atk(self):
        """EFF-013 (ruled D15, 2026-07-16), hand-derived: caster ATK 100,
        mult 0.5 -> tick 1 heals 50; after +15% ATK buff -> tick 2 heals
        57.5 exactly."""
        e = FastBattleEngine([
            fast_unit_spec("CASTER", custom_template(atk=100), "A"),
            fast_unit_spec("ALLY", custom_template(hp=1000), "A", row="middle", lane="top"),
        ])
        e.hp[1] = 500.0
        e.add_effect(FastEffect("hot", "s2", 0, 1, 3, 0, value_per_tick=0.5))
        e.tick = 1
        e.global_timer_phase()
        self.assertEqual(e.hp[1], 550.0)
        e.add_effect(FastEffect("buff", "bs", 0, 0, 5, 1, stat="ATK", pct=0.15))
        e.tick = 2
        e.global_timer_phase()
        self.assertEqual(e.hp[1], 550.0 + 57.5)

    def test_16_loop011_effects_persist_after_caster_death(self):
        """LOOP-011 (ruled 4a, 2026-07-16), hand-derived: dead caster's
        HoT (+30), linked HoT (+10), and DoT keep ticking; target-alive is
        the only gate."""
        e = FastBattleEngine([
            fast_unit_spec("CASTER", make_template("Basic Support"), "A", row="middle", lane="top"),
            fast_unit_spec("ALLY", make_template("Basic Tank"), "A"),
            fast_unit_spec("ENEMY", make_template("Basic DPS"), "B"),
        ])
        e.hp[1] = 100.0
        e.hp[2] = 500.0
        e.add_effect(FastEffect("hot", "s2", 0, 1, 3, 0, value_per_tick=0.5))
        e.add_effect(FastEffect("dot", "s1", 0, 2, 3, 0))
        e.tick = 5
        e.apply_shield(0, 1, "ult", 50.0, None, linked_hot=0.2)
        e.alive[0] = False
        e.alive_team_counts["A"] -= 1
        e.tick = 6
        e.global_timer_phase()
        atk = make_template("Basic Support").atk
        self.assertEqual(e.hp[1], (100.0 + atk * 0.5) + atk * 0.2)
        self.assertLess(e.hp[2], 500.0)

    def test_15_loop008_dead_taunter_taunt_removed_actor_acts_normally(self):
        """LOOP-008 dead-taunter rule (ported per ruling 14a, 2026-07-16),
        hand-derived: dead taunter at action time -> taunt removed, cooldowns
        tick, next available skill casts, no freeze, no wasted action."""
        e = FastBattleEngine([
            fast_unit_spec("DEAD_TAUNTER", make_template("DEF Shield Taunt Tank"), "B", row="back", lane="top"),
            fast_unit_spec("ACTOR", make_template("Basic DPS"), "A"),
            fast_unit_spec("BYSTANDER", make_template("Basic Tank"), "B", row="middle", lane="top"),
        ])
        e.alive[0] = False
        e.alive_team_counts["B"] -= 1
        e.add_effect(FastEffect("taunt", "s1", 0, 1, 2, e.tick, taunter=0))
        e.cooldowns[1]["s1"] = 2
        e.actor_action_phase(1)
        self.assertFalse([x for x in e.effects if x.kind == "taunt"])
        self.assertEqual(e.cooldowns[1]["s1"], 1)
        self.assertEqual(e.metrics.cooldown_freezes.get("ACTOR", 0), 0)
        self.assertEqual(e.metrics.skill_casts["ACTOR"]["s2"], 1)

    def test_14_loop004_formation_order_breaks_same_team_full_tie(self):
        """LOOP-004 ladder final level (ruled 2026-07-16), hand-derived:
        same-team full tie resolves by formation order, not list order."""
        fast = FastBattleEngine([
            fast_unit_spec("A1_DPS", make_template("Basic DPS"), "A", row="back", lane="top"),
            fast_unit_spec("A2_SUP", make_template("Basic Support"), "A", row="middle", lane="top"),
            fast_unit_spec("B1_TANK", make_template("DEF Shield Taunt Tank"), "B"),
        ])
        self.assertEqual(fast.choose_actor(), 1)


    def test_01_static_registry_and_defaults(self):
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
        self.assertEqual(DEFAULT_MAX_TICKS, 500)
        self.assertEqual(PARITY_MAX_TICKS, 1000)
        # L6 (ruled 2026-07-16, item 12c): workers default 1 everywhere.
        self.assertEqual(DEFAULT_WORKERS, 1)
        self.assertIn("Fast Taunt Tank", SKILLSETS)
        self.assertIn("DoT DPS", SKILLSETS)
        self.assertEqual(COOLDOWN, 5)
        self.assertTrue(close(BUFF_PCT, 0.15))
        self.assertTrue(close(DOT_MULT, 0.20))

    def test_02_formula_damage_shield_heal_dot_hot(self):
        e = fast_engine_pair(custom_template(atk=100, defense=5), custom_template(defense=40))
        self.assertTrue(close(e.effective_atk_idx(0, 1), 80.0))
        e_floor = fast_engine_pair(custom_template(atk=100), custom_template(defense=1000))
        self.assertTrue(close(e_floor.effective_atk_idx(0, 1), 10.0))

        e.apply_shield(1, 1, "shield", 80, 5)
        e.apply_damage_multiplier(0, 1, 2.0, "test")
        # D6: caster-credited absorption (self-shield -> Tgt cast it).
        self.assertTrue(close(e.metrics.damage_absorbed_by_shield["Tgt"], 80.0))
        self.assertTrue(close(e.metrics.hp_damage_dealt["Src"], 96.0))

        healer_template = custom_template(module="Heal", atk=50)
        ally_template = custom_template(module="Ally", hp=1000)
        heal_engine = FastBattleEngine([
            fast_unit_spec("Heal", healer_template, "A"),
            fast_unit_spec("Ally", ally_template, "A"),
        ])
        heal_engine.hp[1] = 800
        heal_engine.apply_heal(0, 1, heal_engine.current_atk_idx(0) * 1.8)
        self.assertTrue(close(heal_engine.hp[1], 890.0))

        dot_engine = fast_engine_pair(custom_template(atk=100), custom_template(hp=1000, defense=20))
        dot_engine.add_effect(FastEffect("dot", "dot", 0, 1, 3, 0))
        damages = []
        for tick in (1, 2, 3):
            before = dot_engine.hp[1]
            dot_engine.tick = tick
            dot_engine.global_timer_phase()
            damages.append(before - dot_engine.hp[1])
        self.assertEqual(damages, [18.0, 18.0, 18.0])

    def test_03_dedicated_dot_vs_shield_raw_overflow(self):
        e = fast_engine_pair(custom_template(atk=100), custom_template(hp=1000, defense=60))
        e.apply_shield(1, 1, "shield", 10, 5)
        e.add_effect(FastEffect("dot", "dot", 0, 1, 1, 0))
        e.tick = 1
        e.global_timer_phase()
        self.assertTrue(close(e.metrics.damage_absorbed_by_shield["Tgt"], 10.0))
        self.assertTrue(close(e.metrics.hp_damage_dealt["Src"], 7.0))
        self.assertTrue(close(e.hp[1], 993.0))

    def test_04_turn_order_tie_and_tick_cap(self):
        fast = FastBattleEngine([
            fast_unit_spec("A1", custom_template(speed=50), "A"),
            fast_unit_spec("B1", custom_template(speed=50), "B"),
        ])
        self.assertEqual(fast.choose_actor(), 0)
        fast_cap = fast_engine_pair(custom_template(atk=0), custom_template(atk=0))
        fast_cap.run(max_ticks=3)
        self.assertEqual(fast_cap.tick, 3)
        self.assertTrue(fast_cap.alive[0] and fast_cap.alive[1])

    def test_05_new_effects_do_not_tick_immediately_and_actor_dot_death_loses_action(self):
        e = fast_engine_pair(custom_template(atk=500), custom_template(hp=50, defense=0, speed=100))
        e.tick = 1
        e.add_effect(FastEffect("dot", "dot", 0, 1, 1, 1))
        e.global_timer_phase()
        self.assertTrue(e.alive[1])
        e.tick = 2
        e.global_timer_phase()
        self.assertFalse(e.alive[1])

    def test_06_cooldown_rotation_taunt_cc(self):
        taunter = make_template("DEF Shield Taunt Tank")
        dps = make_template("Basic DPS")
        e = FastBattleEngine([
            fast_unit_spec("Taunter", taunter, "A"),
            fast_unit_spec("DPS", dps, "B"),
        ])
        e.actor_action_phase(1)
        self.assertEqual(e.metrics.skill_casts["DPS"]["s1"], 1)
        e.add_effect(FastEffect("taunt", "taunt", 0, 1, 1, e.tick, taunter=0))
        e.cooldowns[1]["s1"] = 4
        e.actor_action_phase(1)
        self.assertEqual(e.cooldowns[1]["s1"], 4)
        self.assertEqual(e.metrics.forced_basics["DPS"], 1)
        e.actor_action_phase(1)
        self.assertEqual(e.metrics.skill_casts["DPS"]["s2"], 1)

        e.add_effect(FastEffect("cc", "cc", 0, 1, 1, e.tick))
        e.cooldowns[1]["s2"] = 4
        e.actor_action_phase(1)
        self.assertEqual(e.cooldowns[1]["s2"], 4)
        self.assertEqual(e.metrics.lost_actions_cc["DPS"], 1)

    def test_07_buffs_debuffs_stacking_expiration_and_linked_hot(self):
        e = FastBattleEngine([fast_unit_spec("A", custom_template(atk=100, defense=100), "A")])
        e.add_effect(FastEffect("buff", "b1", 0, 0, 5, 0, stat="ATK", pct=0.15))
        e.add_effect(FastEffect("buff", "b2", 0, 0, 5, 0, stat="ATK", pct=0.15))
        self.assertTrue(close(e.current_atk_idx(0), 130.0))
        for tick in range(1, 6):
            e.tick = tick
            e.global_timer_phase()
        self.assertTrue(close(e.current_atk_idx(0), 100.0))

        hot = FastBattleEngine([
            fast_unit_spec("Caster", custom_template(atk=100), "A"),
            fast_unit_spec("Target", custom_template(hp=1000), "A"),
            fast_unit_spec("Enemy", custom_template(atk=500), "B"),
        ])
        hot.hp[1] = 900
        hot.apply_shield(0, 1, "ult", 100, None, linked_hot=0.2)  # D15: mult; caster ATK 100 -> 20/tick
        hot.tick = 1
        hot.global_timer_phase()
        self.assertTrue(close(hot.hp[1], 920))
        hot.apply_raw_damage(2, 1, 200, "break")
        before = hot.hp[1]
        hot.tick = 2
        hot.global_timer_phase()
        self.assertTrue(close(hot.hp[1], before))

    def test_08_targeting_rules(self):
        e = FastBattleEngine([
            fast_unit_spec("Actor", custom_template(), "A", row="back", lane="bottom"),
            fast_unit_spec("FrontTop", custom_template(), "B", row="front", lane="top"),
            fast_unit_spec("FrontBottom", custom_template(), "B", row="front", lane="bottom"),
            fast_unit_spec("FastBack", custom_template(speed=90), "B", row="back", lane="top"),
        ])
        self.assertEqual(e.ids[e.default_target(0)[0]], "FrontBottom")
        e.alive[2] = False
        self.assertEqual(e.ids[e.default_target(0)[0]], "FrontTop")
        self.assertEqual(e.ids[e.select_targets(0, "highest_speed_enemy")[0]], "FastBack")
        self.assertEqual(len(e.select_targets(0, "all_enemies")), 2)

    def test_09_packet_counts_and_output_schema(self):
        rows = {row["packet_name"]: row for row in count_rows()}
        self.assertEqual(rows["1v1_all_vs_all"]["expected_rows"], 121)
        self.assertEqual(rows["2v2_all_vs_all"]["expected_rows"], 3025)
        self.assertEqual(rows["3v3_all_vs_all"]["expected_rows"], 27225)
        self.assertEqual(rows["4v4_all_vs_all"]["expected_rows"], 108900)
        self.assertEqual(rows["5v5_all_vs_all"]["expected_rows"], 213444)
        self.assertEqual(rows["pure_duplicate_control_vs_legal_field"]["expected_rows"], 924)
        row = fast_battle_row("schema", 1, legal_teams(1)[0], legal_teams(1)[1], "hash")
        for field in BATTLE_FIELDS:
            self.assertIn(field, row)

    def test_10_fast_determinism_serial_parallel_and_resume_hash_guard(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            serial = root / "serial"
            parallel = root / "parallel"
            s = run_fast_packet(serial, "1v1", max_ticks=PARITY_MAX_TICKS, workers=1, batch_size=7, progress_every=0)
            p = run_fast_packet(parallel, "1v1", max_ticks=PARITY_MAX_TICKS, workers=2, batch_size=7, progress_every=0)
            self.assertEqual(s["rows_written"], 121)
            self.assertEqual(p["rows_written"], 121)
            with (serial / "packet_1v1_battles.csv").open(newline="") as handle:
                serial_rows = list(csv.DictReader(handle))
            with (parallel / "packet_1v1_battles.csv").open(newline="") as handle:
                parallel_rows = list(csv.DictReader(handle))
            serial_no_hash = [{key: value for key, value in row.items() if key != "config_hash"} for row in serial_rows]
            parallel_no_hash = [{key: value for key, value in row.items() if key != "config_hash"} for row in parallel_rows]
            self.assertEqual(serial_no_hash, parallel_no_hash)
            with self.assertRaises(ValueError):
                run_fast_packet(serial, "1v1", max_ticks=DEFAULT_MAX_TICKS, resume=True, workers=1, progress_every=0)

    def test_11_saved_baseline_focused_1v1_mechanics(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = run_fast_packet(Path(tmp), "1v1", max_ticks=PARITY_MAX_TICKS, workers=1, batch_size=121, progress_every=0)
            self.assertEqual(result["rows_written"], 121)
            with (Path(tmp) / "packet_1v1_battles.csv").open(newline="") as handle:
                current_rows = list(csv.DictReader(handle))
        baseline_by_matchup = {
            (row["team_a_modules"], row["team_b_modules"]): row
            for row in load_baseline_rows("1v1")
        }
        current_by_matchup = {
            (row["team_a_modules"], row["team_b_modules"]): row
            for row in current_rows
        }
        scenarios = [
            ("Basic DPS", "Basic Tank"),
            ("DEF Shield Taunt Tank", "Basic DPS"),
            ("HP Shield Tank", "Basic DPS"),
            ("High-ATK Healer", "Basic DPS"),
            ("Shield/HoT Support", "Basic DPS"),
            ("Speed DPS", "Basic DPS"),
        ]
        ignored = {"config_hash"}
        for matchup in scenarios:
            baseline = {key: value for key, value in baseline_by_matchup[matchup].items() if key not in ignored}
            current = {key: value for key, value in current_by_matchup[matchup].items() if key in baseline}
            self.assertEqual(current, baseline, matchup)

    def test_12_saved_baseline_1v1_full_active_matrix(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = run_fast_packet(Path(tmp), "1v1", max_ticks=PARITY_MAX_TICKS, workers=1, batch_size=121, progress_every=0)
            self.assertEqual(result["rows_written"], 121)
            with (Path(tmp) / "packet_1v1_battles.csv").open(newline="") as handle:
                current_rows = list(csv.DictReader(handle))
        baseline_rows = load_baseline_rows("1v1")
        ignored = {"config_hash"}
        mismatches = []
        for baseline, current in zip(baseline_rows, current_rows):
            baseline_cmp = {key: value for key, value in baseline.items() if key not in ignored}
            current_cmp = {key: value for key, value in current.items() if key in baseline_cmp}
            if baseline_cmp != current_cmp:
                mismatches.append(current.get("battle_index"))
        self.assertEqual(mismatches, [])

    def test_13_direct_dot_and_cc_expected_values(self):
        dot_skill = SKILLSETS["DoT DPS"][0]
        fast = FastBattleEngine([
            fast_unit_spec("Src", make_template("DoT DPS"), "A"),
            fast_unit_spec("Tgt", custom_template(module="Target", hp=1000, defense=20), "B"),
        ])
        fast.tick = 1
        fast.cast_skill(0, dot_skill)
        for tick in range(2, 5):
            fast.tick = tick
            fast.global_timer_phase()
        raw_atk = fast.current_atk_idx(0)
        direct = max(raw_atk - fast.current_def_idx(1) * 0.5, raw_atk * 0.10) * dot_skill.damage_mult
        dot_tick = max(raw_atk - fast.current_def_idx(1) * 0.5, raw_atk * 0.10) * DOT_MULT
        self.assertTrue(close(fast.hp[1], 1000 - direct - dot_tick * 3))
        self.assertTrue(close(fast.metrics.dot_damage["Src"], dot_tick * 3))


def run_validation_report(output_dir: str | Path):
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(FastValidationTests)
    started = time.perf_counter()
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    elapsed = time.perf_counter() - started
    total = result.testsRun
    failures = [{"test": str(test), "traceback": tb} for test, tb in result.failures + result.errors]
    report = {
        "simulator_core": FAST_SIM_VERSION,
        "tests_run": total,
        "passed": total - len(failures),
        "failures": len(failures),
        "success": result.wasSuccessful(),
        "elapsed_seconds": round(elapsed, 6),
        "default_max_ticks": DEFAULT_MAX_TICKS,
        "parity_max_ticks": PARITY_MAX_TICKS,
        "config_hash_example": snapshot_hash(config_snapshot()),
        "failure_details": failures,
    }
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "fast_validation_report.json").write_text(json.dumps(report, indent=2))
    lines = [
        "# Fast Simulator Validation Report",
        "",
        f"Simulator core: {FAST_SIM_VERSION}",
        f"Tests run: {total}",
        f"Passed: {total - len(failures)}",
        f"Failures/errors: {len(failures)}",
        f"Success: {result.wasSuccessful()}",
        f"Elapsed seconds: {elapsed:.6f}",
        f"Default max_ticks: {DEFAULT_MAX_TICKS}",
        f"Parity max_ticks: {PARITY_MAX_TICKS}",
    ]
    if failures:
        lines.append("")
        lines.append("## Failures")
        for failure in failures:
            lines.append(f"- {failure['test']}")
    else:
        lines.append("")
        lines.append("All fast simulator validation and parity tests passed.")
    (output_dir / "fast_validation_report.md").write_text("\n".join(lines) + "\n")
    return report


if __name__ == "__main__":
    validation = run_validation_report(Path(__file__).resolve().parents[1] / "fast_validation_outputs")
    sys.exit(0 if validation["success"] else 1)
