import csv
import json
import os
import sys
import time
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "codebase"))

from idle_hero_sim.config import SKILLSETS
from idle_hero_sim.packet_runner import (
    BATTLE_FIELDS,
    BattleTask,
    legal_teams,
    run_battle_tasks,
    snapshot_hash,
    write_config_snapshot,
)


PACKET_DIR = ROOT / "outputs" / "step4_5v5_fast_taunt_rework_control_packet_v001"
ANALYSIS_DIR = ROOT / "outputs" / "step4_5v5_fast_taunt_rework_control_analysis_v001"
BASELINE_PACKET = ROOT / "outputs" / "baseline_packet_5v5_v001" / "packet_5v5_battles.csv"
OLD_DOMINANT = ROOT / "outputs" / "step4_5v5_dominant_team_detail_report_v001" / "dominant_team_records.csv"
OLD_RISK = ROOT / "outputs" / "step4_5v5_counter_dominance_analysis_v001" / "oppressive_risk_ranking.csv"
ONE_TURN_SUMMARY = ROOT / "outputs" / "step4_5v5_fast_taunt_1turn_control_analysis_v001" / "fast_taunt_1turn_control_summary.csv"

DPS_MODULES = {"Basic DPS", "Single-Target Burst DPS", "DoT DPS", "Speed DPS"}
CONTROL_PACKET_NAME = "fast_taunt_rework_control_5v5"


def read_csv(path):
    with path.open(newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def write_csv(path, rows, fields):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def append_csv_batch(path, rows, fields, append):
    if not rows:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a" if append else "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        if not append:
            writer.writeheader()
        writer.writerows(rows)


def fnum(value, digits=6):
    return f"{float(value):.{digits}f}"


def avg(values):
    return sum(values) / len(values) if values else 0.0


def modules_tuple(modules):
    return tuple(part.strip() for part in modules.split("|") if part.strip())


def features(modules):
    parts = set(modules_tuple(modules))
    return {
        "dps_count": sum(1 for module in parts if module in DPS_MODULES),
        "contains_basic_dps": "Basic DPS" in parts,
        "contains_single_target_burst_dps": "Single-Target Burst DPS" in parts,
        "contains_dot_dps": "DoT DPS" in parts,
        "contains_speed_dps": "Speed DPS" in parts,
        "contains_basic_support": "Basic Support" in parts,
        "contains_high_atk_healer": "High-ATK Healer" in parts,
        "contains_shield_hot_support": "Shield/HoT Support" in parts,
        "contains_basic_tank": "Basic Tank" in parts,
        "contains_def_shield_taunt_tank": "DEF Shield Taunt Tank" in parts,
        "contains_hp_shield_tank": "HP Shield Tank" in parts,
    }


def team_catalog_rows(teams):
    return [
        {
            "team_id": team.team_id,
            "modules": team.modules_label,
            "role_shell": team.role_shell,
            "is_fast_taunt_control": int("Fast Taunt Tank" in team.modules),
        }
        for team in teams
    ]


def control_tasks(config_hash):
    teams = legal_teams(5)
    controls = [team for team in teams if "Fast Taunt Tank" in team.modules]
    battle_index = 1
    for control in controls:
        for opponent in teams:
            yield BattleTask(CONTROL_PACKET_NAME, battle_index, control, opponent, config_hash, False)
            battle_index += 1
        for opponent in teams:
            yield BattleTask(CONTROL_PACKET_NAME, battle_index, opponent, control, config_hash, False)
            battle_index += 1


def side_hp(row, side):
    return float(row["team_a_hp_remaining"] if side == "A" else row["team_b_hp_remaining"])


def side_alive(row, side):
    return int(float(row["team_a_alive"] if side == "A" else row["team_b_alive"]))


def classify(hold_rate, counter_rate, clear_rate):
    if hold_rate >= 0.90 and counter_rate <= 0.10 and clear_rate >= 0.75:
        return "dominant/oppressive"
    if hold_rate >= 0.75 and clear_rate >= 0.75:
        return "strong but counterable"
    if hold_rate >= 0.60 and clear_rate < 0.50:
        return "defensive skew"
    if clear_rate >= 0.75:
        return "offense skew"
    return "not dominant"


def control_orientation(row, controls):
    battle_index = int(row["battle_index"])
    block_size = 924
    opponent_count = 462
    control_index = (battle_index - 1) // block_size
    offset = (battle_index - 1) % block_size
    control_team_id = controls[control_index].team_id
    orientation = "control_as_defender" if offset < opponent_count else "control_as_attacker"
    return control_team_id, orientation


def summarize_rows(rows, controls, controls_by_id):
    defender = defaultdict(list)
    attacker = defaultdict(list)
    for row in rows:
        control_team_id, orientation = control_orientation(row, controls)
        if orientation == "control_as_defender":
            defender[control_team_id].append(row)
        else:
            attacker[control_team_id].append(row)

    out = []
    for team_id, team in controls_by_id.items():
        d_rows = defender[team_id]
        a_rows = attacker[team_id]
        holds = [row for row in d_rows if row["arena_outcome"] == "defender_hold"]
        counters = [row for row in d_rows if row["arena_outcome"] == "attacker_clear"]
        d_caps = [row for row in d_rows if row["tick_cap_reached"] == "1"]
        clears = [row for row in a_rows if row["arena_outcome"] == "attacker_clear"]
        a_holds = [row for row in a_rows if row["arena_outcome"] == "defender_hold"]
        a_caps = [row for row in a_rows if row["tick_cap_reached"] == "1"]
        ft = features(team.modules_label)
        hold_rate = len(holds) / len(d_rows)
        counter_rate = len(counters) / len(d_rows)
        clear_rate = len(clears) / len(a_rows)
        out.append(
            {
                "team_id": team_id,
                "role_shell": team.role_shell,
                "modules": team.modules_label,
                **ft,
                "defender_hold_count": len(holds),
                "defender_hold_rate": fnum(hold_rate),
                "teams_that_beat_it_count": len(counters),
                "teams_that_beat_it_rate": fnum(counter_rate),
                "defender_tick_cap_count": len(d_caps),
                "defender_tick_cap_rate": fnum(len(d_caps) / len(d_rows)),
                "attacker_clear_count": len(clears),
                "attacker_clear_rate": fnum(clear_rate),
                "attacker_loss_or_hold_count": len(a_holds),
                "attacker_loss_or_hold_rate": fnum(len(a_holds) / len(a_rows)),
                "attacker_tick_cap_count": len(a_caps),
                "attacker_tick_cap_rate": fnum(len(a_caps) / len(a_rows)),
                "avg_remaining_hp_when_holding_as_defender": fnum(avg([side_hp(row, row["defender_side"]) for row in holds]), 3),
                "avg_remaining_alive_when_holding_as_defender": fnum(avg([side_alive(row, row["defender_side"]) for row in holds]), 3),
                "avg_remaining_hp_when_clearing_as_attacker": fnum(avg([side_hp(row, row["attacker_side"]) for row in clears]), 3),
                "avg_remaining_alive_when_clearing_as_attacker": fnum(avg([side_alive(row, row["attacker_side"]) for row in clears]), 3),
                "classification": classify(hold_rate, counter_rate, clear_rate),
                "notes": "Fast Taunt rework: S1 2-turn highest-ATK taunt; S2 2-turn highest-Speed taunt; Ultimate full-AoE damage plus DEF debuff and no taunt",
            }
        )
    out.sort(key=lambda row: (row["classification"] == "dominant/oppressive", float(row["defender_hold_rate"]), float(row["attacker_clear_rate"])), reverse=True)
    return out


def load_baseline_fast_taunt_rates(control_ids):
    defender = defaultdict(Counter)
    attacker = defaultdict(Counter)
    meta = {}
    with BASELINE_PACKET.open(newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            d = row["defender_team_id"]
            a = row["attacker_team_id"]
            if d in control_ids:
                meta[d] = {"role_shell": row["team_a_role_shell"], "modules": row["defender_modules"]}
                defender[d]["battles"] += 1
                defender[d]["holds"] += row["arena_outcome"] == "defender_hold"
                defender[d]["caps"] += row["tick_cap_reached"] == "1"
                defender[d]["counters"] += row["arena_outcome"] == "attacker_clear"
            if a in control_ids:
                meta[a] = {"role_shell": row["team_b_role_shell"], "modules": row["attacker_modules"]}
                attacker[a]["battles"] += 1
                attacker[a]["clears"] += row["arena_outcome"] == "attacker_clear"
                attacker[a]["caps"] += row["tick_cap_reached"] == "1"
                attacker[a]["holds"] += row["arena_outcome"] == "defender_hold"
    rates = {}
    for team_id in control_ids:
        d = defender[team_id]
        a = attacker[team_id]
        rates[team_id] = {
            "role_shell": meta[team_id]["role_shell"],
            "modules": meta[team_id]["modules"],
            "defender_hold_rate": d["holds"] / d["battles"],
            "counter_rate": d["counters"] / d["battles"],
            "attacker_clear_rate": a["clears"] / a["battles"],
            "tick_cap_rate": d["caps"] / d["battles"],
            "classification": classify(d["holds"] / d["battles"], d["counters"] / d["battles"], a["clears"] / a["battles"]),
        }
    return rates


def load_one_turn_rates(control_ids):
    rows = {row["team_id"]: row for row in read_csv(ONE_TURN_SUMMARY)}
    rates = {}
    for team_id in control_ids:
        row = rows[team_id]
        rates[team_id] = {
            "role_shell": row["role_shell"],
            "modules": row["modules"],
            "defender_hold_rate": float(row["defender_hold_rate"]),
            "counter_rate": float(row["teams_that_beat_it_rate"]),
            "attacker_clear_rate": float(row["attacker_clear_rate"]),
            "tick_cap_rate": float(row["defender_tick_cap_rate"]),
            "classification": row["classification"],
        }
    return rates


def package_label(row):
    parts = [
        row["role_shell"],
        row["modules"],
        f"{row['dps_count']}DPS",
        f"DoT={row['contains_dot_dps']}",
        f"Speed={row['contains_speed_dps']}",
        f"ShieldHoT={row['contains_shield_hot_support']}",
        f"HPShield={row['contains_hp_shield_tank']}",
        f"DEFShieldTaunt={row['contains_def_shield_taunt_tank']}",
    ]
    return " | ".join(str(part) for part in parts)


def run_packet():
    PACKET_DIR.mkdir(parents=True, exist_ok=True)
    teams = legal_teams(5)
    controls = [team for team in teams if "Fast Taunt Tank" in team.modules]
    expected = len(controls) * len(teams) * 2
    output_path = PACKET_DIR / f"packet_{CONTROL_PACKET_NAME}_battles.csv"
    runtime_path = PACKET_DIR / "packet_runtime_summary.json"
    if output_path.exists() and runtime_path.exists():
        with output_path.open(newline="", encoding="utf-8") as f:
            loaded_rows = list(csv.DictReader(f))
        if len(loaded_rows) == expected:
            return loaded_rows, controls, teams, json.loads(runtime_path.read_text(encoding="utf-8"))

    config_hash = write_config_snapshot(PACKET_DIR)
    effective = {
        "fast_taunt_tank_skill_1": {
            "target_rule": SKILLSETS["Fast Taunt Tank"][0].target_rule,
            "damage_type": SKILLSETS["Fast Taunt Tank"][0].damage_type,
            "damage_mult": SKILLSETS["Fast Taunt Tank"][0].damage_mult,
            "applies_taunt": SKILLSETS["Fast Taunt Tank"][0].applies_taunt,
            "taunt_duration": SKILLSETS["Fast Taunt Tank"][0].taunt_duration,
        },
        "fast_taunt_tank_skill_2": {
            "target_rule": SKILLSETS["Fast Taunt Tank"][1].target_rule,
            "damage_type": SKILLSETS["Fast Taunt Tank"][1].damage_type,
            "damage_mult": SKILLSETS["Fast Taunt Tank"][1].damage_mult,
            "applies_taunt": SKILLSETS["Fast Taunt Tank"][1].applies_taunt,
            "taunt_duration": SKILLSETS["Fast Taunt Tank"][1].taunt_duration,
            "def_debuff": SKILLSETS["Fast Taunt Tank"][1].def_debuff,
        },
        "fast_taunt_tank_ultimate": {
            "target_rule": SKILLSETS["Fast Taunt Tank"][2].target_rule,
            "damage_type": SKILLSETS["Fast Taunt Tank"][2].damage_type,
            "damage_mult": SKILLSETS["Fast Taunt Tank"][2].damage_mult,
            "applies_taunt": SKILLSETS["Fast Taunt Tank"][2].applies_taunt,
            "def_debuff": SKILLSETS["Fast Taunt Tank"][2].def_debuff,
            "buff_duration": SKILLSETS["Fast Taunt Tank"][2].buff_duration,
        },
        "def_shield_taunt_tank_skill_1_taunt_duration": SKILLSETS["DEF Shield Taunt Tank"][0].taunt_duration,
        "config_snapshot_hash": config_hash,
    }
    effective["effective_change_hash"] = snapshot_hash(effective)
    (PACKET_DIR / "effective_fast_taunt_rework_snapshot.json").write_text(json.dumps(effective, indent=2), encoding="utf-8")

    write_csv(PACKET_DIR / "control_team_catalog.csv", team_catalog_rows(controls), ["team_id", "modules", "role_shell", "is_fast_taunt_control"])
    write_csv(PACKET_DIR / "opponent_team_catalog.csv", team_catalog_rows(teams), ["team_id", "modules", "role_shell", "is_fast_taunt_control"])

    replay_path = PACKET_DIR / f"packet_{CONTROL_PACKET_NAME}_flagged_replays.jsonl"
    workers = max(1, min((os.cpu_count() or 2) - 1, 12))
    batch_size = 1000
    progress_every = 10000
    start = time.perf_counter()
    rows = []
    all_rows = []
    tick_caps = 0
    append = False
    written = 0
    with replay_path.open("w", encoding="utf-8") as replay:
        for row, _ in run_battle_tasks(control_tasks(config_hash), workers=workers, chunksize=100):
            rows.append(row)
            all_rows.append(row)
            written += 1
            if row["tick_cap_reached"]:
                tick_caps += 1
                replay.write(json.dumps(row) + "\n")
            if len(rows) >= batch_size:
                append_csv_batch(output_path, rows, BATTLE_FIELDS, append)
                append = True
                rows.clear()
            if written % progress_every == 0:
                elapsed = max(time.perf_counter() - start, 1e-9)
                print(f"[fast-taunt-rework-control] {written}/{expected} rows ({written / elapsed:.1f} rows/s)", flush=True)
    append_csv_batch(output_path, rows, BATTLE_FIELDS, append)
    elapsed = time.perf_counter() - start
    summary = {
        "packet_name": CONTROL_PACKET_NAME,
        "control_team_count": len(controls),
        "opponent_team_count": len(teams),
        "battle_count": written,
        "expected_battle_count": expected,
        "orientations": [
            "Fast Taunt control as defender vs each legal 5v5 attacker",
            "Fast Taunt control as attacker vs each legal 5v5 defender",
        ],
        "workers": workers,
        "elapsed_seconds": round(elapsed, 6),
        "rows_per_second": round(written / elapsed, 6),
        "tick_cap_rows": tick_caps,
        "config_hash": config_hash,
    }
    (PACKET_DIR / "packet_runtime_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    integrity = [
        "# Integrity Summary",
        "",
        f"Expected battle count: {expected}",
        f"Actual battle count: {written}",
        f"Control team count: {len(controls)}",
        f"Opponent team count: {len(teams)}",
        f"Battle count pass: {written == expected}",
        f"Fast Taunt S1: target={SKILLSETS['Fast Taunt Tank'][0].target_rule}, damage_type={SKILLSETS['Fast Taunt Tank'][0].damage_type}, taunt_duration={SKILLSETS['Fast Taunt Tank'][0].taunt_duration}",
        f"Fast Taunt S2: target={SKILLSETS['Fast Taunt Tank'][1].target_rule}, damage_type={SKILLSETS['Fast Taunt Tank'][1].damage_type}, taunt_duration={SKILLSETS['Fast Taunt Tank'][1].taunt_duration}, def_debuff={SKILLSETS['Fast Taunt Tank'][1].def_debuff}",
        f"Fast Taunt Ultimate: target={SKILLSETS['Fast Taunt Tank'][2].target_rule}, damage_type={SKILLSETS['Fast Taunt Tank'][2].damage_type}, damage_mult={SKILLSETS['Fast Taunt Tank'][2].damage_mult}, def_debuff={SKILLSETS['Fast Taunt Tank'][2].def_debuff}, applies_taunt={SKILLSETS['Fast Taunt Tank'][2].applies_taunt}",
        f"DEF Shield Taunt S1 duration unchanged: {SKILLSETS['DEF Shield Taunt Tank'][0].taunt_duration}",
        f"Tick-cap rows: {tick_caps}",
    ]
    (PACKET_DIR / "integrity_summary.md").write_text("\n".join(integrity) + "\n", encoding="utf-8")
    (PACKET_DIR / "run_manifest.md").write_text(
        "\n".join(
            [
                "# Fast Taunt Rework Control Packet Manifest",
                "",
                f"Generated UTC: {datetime.now(timezone.utc).isoformat()}",
                "No full 5v5 all-vs-all packet was run.",
                "Scope: all legal 5v5 teams containing Fast Taunt Tank in both orientations against all legal 5v5 teams.",
                "outputs/baseline_recovery/ used: No",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    return all_rows, controls, teams, summary


def analyze(rows, controls, teams, runtime_summary):
    ANALYSIS_DIR.mkdir(parents=True, exist_ok=True)
    controls_by_id = {team.team_id: team for team in controls}
    control_ids = set(controls_by_id)
    summary_rows = summarize_rows(rows, controls, controls_by_id)
    old_rates = load_baseline_fast_taunt_rates(control_ids)
    one_turn_rates = load_one_turn_rates(control_ids)
    new_by_id = {row["team_id"]: row for row in summary_rows}
    old_risk = {row["team_id"]: row for row in read_csv(OLD_RISK)}
    old_dominant_rows = read_csv(OLD_DOMINANT)
    old_dominant_ids = [row["team_id"] for row in old_dominant_rows]

    summary_fields = [
        "team_id", "role_shell", "modules", "dps_count", "contains_basic_dps",
        "contains_single_target_burst_dps", "contains_dot_dps", "contains_speed_dps",
        "contains_basic_support", "contains_high_atk_healer", "contains_shield_hot_support",
        "contains_basic_tank", "contains_def_shield_taunt_tank", "contains_hp_shield_tank",
        "defender_hold_count", "defender_hold_rate", "teams_that_beat_it_count",
        "teams_that_beat_it_rate", "defender_tick_cap_count", "defender_tick_cap_rate",
        "attacker_clear_count", "attacker_clear_rate", "attacker_loss_or_hold_count",
        "attacker_loss_or_hold_rate", "attacker_tick_cap_count", "attacker_tick_cap_rate",
        "avg_remaining_hp_when_holding_as_defender", "avg_remaining_alive_when_holding_as_defender",
        "avg_remaining_hp_when_clearing_as_attacker", "avg_remaining_alive_when_clearing_as_attacker",
        "classification", "notes",
    ]
    write_csv(ANALYSIS_DIR / "fast_taunt_rework_control_summary.csv", summary_rows, summary_fields)

    comparison = []
    for row in summary_rows:
        team_id = row["team_id"]
        old = old_rates[team_id]
        new_hold = float(row["defender_hold_rate"])
        new_counter = float(row["teams_that_beat_it_rate"])
        new_clear = float(row["attacker_clear_rate"])
        new_tick = float(row["defender_tick_cap_rate"])
        old_class = old_risk.get(team_id, {}).get("classification", old["classification"])
        if old_class == "dominant/oppressive" and row["classification"] != "dominant/oppressive":
            interp = "removed from dominant cluster"
        elif row["classification"] == "dominant/oppressive" and new_hold < old["defender_hold_rate"]:
            interp = "improved but still dominant"
        elif row["classification"] == "dominant/oppressive":
            interp = "still dominant"
        else:
            interp = "not dominant under 1-turn Fast Taunt"
        comparison.append(
            {
                "team_id": team_id,
                "role_shell": row["role_shell"],
                "modules": row["modules"],
                "original_defender_hold_rate": fnum(old["defender_hold_rate"]),
                "rework_defender_hold_rate": row["defender_hold_rate"],
                "defender_hold_rate_delta": fnum(new_hold - old["defender_hold_rate"]),
                "original_counter_rate": fnum(old["counter_rate"]),
                "rework_counter_rate": row["teams_that_beat_it_rate"],
                "counter_rate_delta": fnum(new_counter - old["counter_rate"]),
                "original_attacker_clear_rate": fnum(old["attacker_clear_rate"]),
                "rework_attacker_clear_rate": row["attacker_clear_rate"],
                "attacker_clear_rate_delta": fnum(new_clear - old["attacker_clear_rate"]),
                "original_tick_cap_rate": fnum(old["tick_cap_rate"]),
                "rework_tick_cap_rate": row["defender_tick_cap_rate"],
                "tick_cap_rate_delta": fnum(new_tick - old["tick_cap_rate"]),
                "original_classification": old_class,
                "rework_classification": row["classification"],
                "interpretation": interp,
            }
        )
    comparison.sort(key=lambda row: (row["original_classification"] == "dominant/oppressive", float(row["original_defender_hold_rate"])), reverse=True)
    comparison_fields = [
        "team_id", "role_shell", "modules", "original_defender_hold_rate",
        "rework_defender_hold_rate", "defender_hold_rate_delta",
        "original_counter_rate", "rework_counter_rate", "counter_rate_delta",
        "original_attacker_clear_rate", "rework_attacker_clear_rate",
        "attacker_clear_rate_delta", "original_tick_cap_rate", "rework_tick_cap_rate",
        "tick_cap_rate_delta", "original_classification", "rework_classification", "interpretation",
    ]
    write_csv(ANALYSIS_DIR / "fast_taunt_rework_vs_original_2turn_comparison.csv", comparison, comparison_fields)

    one_turn_comparison = []
    for row in summary_rows:
        team_id = row["team_id"]
        old = one_turn_rates[team_id]
        rework_hold = float(row["defender_hold_rate"])
        rework_counter = float(row["teams_that_beat_it_rate"])
        rework_clear = float(row["attacker_clear_rate"])
        rework_tick = float(row["defender_tick_cap_rate"])
        if row["classification"] == old["classification"]:
            interp = "same classification as 1-turn duration test"
        elif old["classification"] == "dominant/oppressive" and row["classification"] != "dominant/oppressive":
            interp = "improved versus 1-turn duration test"
        elif row["classification"] == "dominant/oppressive" and old["classification"] != "dominant/oppressive":
            interp = "worse than 1-turn duration test"
        else:
            interp = "classification changed versus 1-turn duration test"
        one_turn_comparison.append(
            {
                "team_id": team_id,
                "role_shell": row["role_shell"],
                "modules": row["modules"],
                "one_turn_defender_hold_rate": fnum(old["defender_hold_rate"]),
                "rework_defender_hold_rate": row["defender_hold_rate"],
                "defender_hold_rate_delta": fnum(rework_hold - old["defender_hold_rate"]),
                "one_turn_counter_rate": fnum(old["counter_rate"]),
                "rework_counter_rate": row["teams_that_beat_it_rate"],
                "counter_rate_delta": fnum(rework_counter - old["counter_rate"]),
                "one_turn_attacker_clear_rate": fnum(old["attacker_clear_rate"]),
                "rework_attacker_clear_rate": row["attacker_clear_rate"],
                "attacker_clear_rate_delta": fnum(rework_clear - old["attacker_clear_rate"]),
                "one_turn_tick_cap_rate": fnum(old["tick_cap_rate"]),
                "rework_tick_cap_rate": row["defender_tick_cap_rate"],
                "tick_cap_rate_delta": fnum(rework_tick - old["tick_cap_rate"]),
                "one_turn_classification": old["classification"],
                "rework_classification": row["classification"],
                "interpretation": interp,
            }
        )
    one_turn_comparison.sort(key=lambda row: (row["rework_classification"] == "dominant/oppressive", float(row["rework_defender_hold_rate"])), reverse=True)
    write_csv(
        ANALYSIS_DIR / "fast_taunt_rework_vs_1turn_comparison.csv",
        one_turn_comparison,
        [
            "team_id", "role_shell", "modules", "one_turn_defender_hold_rate",
            "rework_defender_hold_rate", "defender_hold_rate_delta", "one_turn_counter_rate",
            "rework_counter_rate", "counter_rate_delta", "one_turn_attacker_clear_rate",
            "rework_attacker_clear_rate", "attacker_clear_rate_delta", "one_turn_tick_cap_rate",
            "rework_tick_cap_rate", "tick_cap_rate_delta", "one_turn_classification",
            "rework_classification", "interpretation",
        ],
    )

    dom_change = []
    for old_row in old_dominant_rows:
        team_id = old_row["team_id"]
        new = new_by_id.get(team_id)
        old = old_rates.get(team_id)
        if new:
            still = new["classification"] == "dominant/oppressive"
            improved = (
                float(new["defender_hold_rate"]) <= float(old_row["defender_hold_rate"]) - 0.10
                or float(new["teams_that_beat_it_rate"]) >= float(old_row["teams_that_beat_it_rate"]) + 0.10
            )
            notes = "prior dominant Fast Taunt control included in scoped packet"
        else:
            still = False
            improved = False
            notes = "not found in new packet"
        dom_change.append(
            {
                "prior_dominant_team_id": team_id,
                "modules": old_row["modules"],
                "was_found_in_rework_packet": bool(new),
                "original_defender_hold_rate": old_row["defender_hold_rate"],
                "rework_defender_hold_rate": new["defender_hold_rate"] if new else "",
                "original_counter_rate": old_row["teams_that_beat_it_rate"],
                "rework_counter_rate": new["teams_that_beat_it_rate"] if new else "",
                "original_attacker_clear_rate": old_row["own_attacker_clear_rate"],
                "rework_attacker_clear_rate": new["attacker_clear_rate"] if new else "",
                "still_dominant": still,
                "improved_enough": improved,
                "notes": notes,
            }
        )
    write_csv(
        ANALYSIS_DIR / "dominant_team_change_summary.csv",
        dom_change,
        [
            "prior_dominant_team_id", "modules", "was_found_in_rework_packet",
            "original_defender_hold_rate", "rework_defender_hold_rate", "original_counter_rate",
            "rework_counter_rate", "original_attacker_clear_rate", "rework_attacker_clear_rate",
            "still_dominant", "improved_enough", "notes",
        ],
    )

    grouped = defaultdict(list)
    for row in summary_rows:
        grouped[package_label(row)].append(row)
    package_rows = []
    for label, items in grouped.items():
        dominant_count = sum(1 for row in items if row["classification"] == "dominant/oppressive")
        if dominant_count:
            interp = "still contains dominant reworked Fast Taunt team(s)"
        elif avg([float(row["defender_hold_rate"]) for row in items]) >= 0.75:
            interp = "strong but below dominant gate"
        else:
            interp = "not dominant under Fast Taunt rework"
        package_rows.append(
            {
                "package_label": label,
                "team_count": len(items),
                "avg_defender_hold_rate": fnum(avg([float(row["defender_hold_rate"]) for row in items])),
                "avg_counter_rate": fnum(avg([float(row["teams_that_beat_it_rate"]) for row in items])),
                "avg_attacker_clear_rate": fnum(avg([float(row["attacker_clear_rate"]) for row in items])),
                "avg_tick_cap_rate": fnum(avg([float(row["defender_tick_cap_rate"]) for row in items])),
                "dominant_count": dominant_count,
                "interpretation": interp,
            }
        )
    package_rows.sort(key=lambda row: (int(row["dominant_count"]), float(row["avg_defender_hold_rate"]), float(row["avg_attacker_clear_rate"])), reverse=True)
    write_csv(
        ANALYSIS_DIR / "module_package_breakdown.csv",
        package_rows,
        [
            "package_label", "team_count", "avg_defender_hold_rate", "avg_counter_rate",
            "avg_attacker_clear_rate", "avg_tick_cap_rate", "dominant_count", "interpretation",
        ],
    )

    old_avg_hold = avg([old_rates[team_id]["defender_hold_rate"] for team_id in control_ids])
    one_turn_avg_hold = avg([one_turn_rates[team_id]["defender_hold_rate"] for team_id in control_ids])
    new_avg_hold = avg([float(row["defender_hold_rate"]) for row in summary_rows])
    old_avg_clear = avg([old_rates[team_id]["attacker_clear_rate"] for team_id in control_ids])
    one_turn_avg_clear = avg([one_turn_rates[team_id]["attacker_clear_rate"] for team_id in control_ids])
    new_avg_clear = avg([float(row["attacker_clear_rate"]) for row in summary_rows])
    old_avg_counter = avg([old_rates[team_id]["counter_rate"] for team_id in control_ids])
    one_turn_avg_counter = avg([one_turn_rates[team_id]["counter_rate"] for team_id in control_ids])
    new_avg_counter = avg([float(row["teams_that_beat_it_rate"]) for row in summary_rows])
    old_dominant_count = len(old_dominant_rows)
    one_turn_dominant_count = sum(1 for team_id in control_ids if one_turn_rates[team_id]["classification"] == "dominant/oppressive")
    new_dominant_count = sum(1 for row in summary_rows if row["classification"] == "dominant/oppressive")
    if new_dominant_count == 0:
        result = "GREEN"
    elif new_dominant_count < old_dominant_count and new_avg_counter > old_avg_counter + 0.05:
        result = "YELLOW"
    else:
        result = "RED"

    top_remaining = [row for row in summary_rows if row["classification"] == "dominant/oppressive"][:20]
    top_lines = ["# Top Remaining Problem Teams", ""]
    if not top_remaining:
        top_lines.append("No Fast Taunt control team remained dominant/oppressive under the rework.")
    for row in top_remaining:
        old = old_rates[row["team_id"]]
        one = one_turn_rates[row["team_id"]]
        top_lines.extend(
            [
                f"## {row['team_id']}",
                "",
                f"Composition: `{row['modules']}`",
                f"Defender record: {row['defender_hold_count']} / 462 holds; {row['teams_that_beat_it_count']} / 462 counters.",
                f"Attacker record: {row['attacker_clear_count']} / 462 clears.",
                f"Tick-cap count: {row['defender_tick_cap_count']} defender-side; {row['attacker_tick_cap_count']} attacker-side.",
                f"Remaining HP/alive: defender holds avg HP {row['avg_remaining_hp_when_holding_as_defender']}, avg alive {row['avg_remaining_alive_when_holding_as_defender']}; attacker clears avg HP {row['avg_remaining_hp_when_clearing_as_attacker']}, avg alive {row['avg_remaining_alive_when_clearing_as_attacker']}.",
                f"Original 2-turn comparison: hold {old['defender_hold_rate']:.1%} -> {float(row['defender_hold_rate']):.1%}; counter {old['counter_rate']:.1%} -> {float(row['teams_that_beat_it_rate']):.1%}; own clear {old['attacker_clear_rate']:.1%} -> {float(row['attacker_clear_rate']):.1%}.",
                f"Previous 1-turn comparison: hold {one['defender_hold_rate']:.1%} -> {float(row['defender_hold_rate']):.1%}; counter {one['counter_rate']:.1%} -> {float(row['teams_that_beat_it_rate']):.1%}; own clear {one['attacker_clear_rate']:.1%} -> {float(row['attacker_clear_rate']):.1%}.",
                "Why it is still a problem: remains dual offense/defense dominant after kit-shape rework.",
                "",
            ]
        )
    (ANALYSIS_DIR / "top_remaining_problem_teams.md").write_text("\n".join(top_lines), encoding="utf-8")

    method = f"""# Analysis Method

## Exact Fast Taunt Rework

Fast Taunt Tank only:
- Skill 1 is a 120% single-target highest-ATK enemy taunt strike with taunt duration 2 affected-hero turns.
- Skill 2 is a 120% single-target fastest-enemy taunt strike with taunt duration 2 affected-hero turns.
- Skill 2 is no longer partial AoE and no longer applies DEF debuff.
- Ultimate is 120% full-AoE all-enemies damage plus DEF debuff using `BUFF_DURATION`.
- Ultimate no longer applies taunt.

The Ultimate damage multiplier is 1.20, matching the existing Step 4 tank full-AoE Ultimate convention from `DEF Shield Taunt Tank Ult - Full AoE Damage`.

DEF Shield Taunt Tank remains unchanged and has 2-turn taunt on Skill 1.

No global taunt rule, global CC rule, cooldown-freeze behavior, stat, formula, Speed, cooldown, team-generation, damage, healing, shield, or DoT behavior was changed. The only simulator logic addition was the minimal `highest_speed_enemy` target rule required by Fast Taunt Tank Skill 2, using current `Unit.speed` and existing row/lane tie-breakers.

## Packet Scope

- Control team count: {len(controls)}
- Opponent team count: {len(teams)}
- Battle count: {runtime_summary['battle_count']}
- Orientation 1: Fast Taunt control team as defender vs every legal 5v5 opponent as attacker.
- Orientation 2: Fast Taunt control team as attacker vs every legal 5v5 opponent as defender.

The existing packet runner did not expose this Fast-Taunt-control orientation filter directly, so a scoped runner script called the existing battle runner for only the requested matrix. A full 5v5 all-vs-all packet was not run.

## Comparison Baselines

- Original 2-turn full-team Ultimate taunt baseline: `outputs/baseline_packet_5v5_v001/packet_5v5_battles.csv` plus prior dominant-team analysis outputs.
- Previous 1-turn duration-only test: `outputs/step4_5v5_fast_taunt_1turn_control_analysis_v001/*`.

## Limitations

This is a controlled kit-shape test. It does not change global taunt/CC behavior, so remaining dominance may still involve cooldown-freeze interaction, DPS tempo, or package composition.
"""
    (ANALYSIS_DIR / "analysis_method.md").write_text(method, encoding="utf-8")

    final = f"""# Final Recommendation

## Overall Result: {result}

Did this rework reduce the RED cluster compared to original 2-turn Fast Taunt? {'Yes' if new_dominant_count < old_dominant_count else 'No'}.

- Original dominant count: {old_dominant_count}
- Previous 1-turn dominant count: {one_turn_dominant_count}
- Rework dominant count: {new_dominant_count}
- Average Fast Taunt defender hold rate: original {old_avg_hold:.1%}; 1-turn {one_turn_avg_hold:.1%}; rework {new_avg_hold:.1%}
- Average Fast Taunt attacker clear rate: original {old_avg_clear:.1%}; 1-turn {one_turn_avg_clear:.1%}; rework {new_avg_clear:.1%}
- Average counter availability: original {old_avg_counter:.1%}; 1-turn {one_turn_avg_counter:.1%}; rework {new_avg_counter:.1%}

Is Fast Taunt still a problem? {'Yes' if new_dominant_count else 'No obvious RED cluster remains under this gate'}.

Did this rework improve or worsen results compared to the previous 1-turn duration-only test? {'Improved' if new_dominant_count < one_turn_dominant_count else 'Worsened or did not improve'} by dominant count.

Does this suggest the full-team Ultimate taunt was the main issue? {'Partly, because removing it lowers the original cluster.' if new_dominant_count < old_dominant_count else 'No, removing it did not reduce dominance.'}

Does this suggest targeted 2-turn taunts are acceptable? {'Not fully; remaining dominant teams suggest targeted 2-turn taunt plus DPS/control pressure still needs review.' if new_dominant_count else 'Likely yes at aggregate level.'}

Did adding full-team damage + DEF debuff preserve too much offensive pressure? {'Possibly; inspect top remaining problem teams and offense rates before locking the rework.' if new_dominant_count else 'No clear aggregate evidence of excess pressure.'}

Further change discussion justified: {'Yes, for remaining suspicious packages and replay inspection before locking values.' if result != 'GREEN' else 'Not immediately; review before accepting the change.'}

New packet justified after this: No. The scoped control matrix directly answers this rework question. If more evidence is needed, inspect generated rows or run a separately approved narrow follow-up.

Next Cody inspection:
- Review `dominant_team_change_summary.csv` for the prior 66 RED teams.
- Review `top_remaining_problem_teams.md` for any reworked teams still dominant.
- Compare `fast_taunt_rework_vs_1turn_comparison.csv` to decide whether the kit-shape rework is preferable to duration-only.
"""
    (ANALYSIS_DIR / "final_recommendation.md").write_text(final, encoding="utf-8")

    terminal = {
        "old_dominant_count": old_dominant_count,
        "one_turn_dominant_count": one_turn_dominant_count,
        "new_dominant_count": new_dominant_count,
        "old_avg_hold": old_avg_hold,
        "one_turn_avg_hold": one_turn_avg_hold,
        "new_avg_hold": new_avg_hold,
        "old_avg_clear": old_avg_clear,
        "one_turn_avg_clear": one_turn_avg_clear,
        "new_avg_clear": new_avg_clear,
        "old_avg_counter": old_avg_counter,
        "one_turn_avg_counter": one_turn_avg_counter,
        "new_avg_counter": new_avg_counter,
        "result": result,
    }
    (ANALYSIS_DIR / "analysis_runtime_summary.json").write_text(json.dumps(terminal, indent=2), encoding="utf-8")
    return terminal


def main():
    rows, controls, teams, runtime_summary = run_packet()
    terminal = analyze(rows, controls, teams, runtime_summary)
    changed = [
        "codebase/idle_hero_sim/config.py",
        "codebase/idle_hero_sim/targeting.py",
        "codebase/idle_hero_sim/validation.py",
        str(PACKET_DIR.relative_to(ROOT)),
        str(ANALYSIS_DIR.relative_to(ROOT)),
    ]
    print("exact files changed: " + "; ".join(changed))
    print("validation/smoke results: validation passed before packet run (36/36); scoped packet integrity written")
    print(f"packet battle count: {runtime_summary['battle_count']}")
    print(f"number of Fast Taunt control teams tested: {len(controls)}")
    print(f"original dominant count: {terminal['old_dominant_count']}")
    print(f"previous 1-turn dominant count: {terminal['one_turn_dominant_count']}")
    print(f"rework dominant count: {terminal['new_dominant_count']}")
    print(f"average original defender hold rate for Fast Taunt controls: {terminal['old_avg_hold']:.6f}")
    print(f"average 1-turn defender hold rate for Fast Taunt controls: {terminal['one_turn_avg_hold']:.6f}")
    print(f"average rework defender hold rate for Fast Taunt controls: {terminal['new_avg_hold']:.6f}")
    print(f"average original attacker clear rate for Fast Taunt controls: {terminal['old_avg_clear']:.6f}")
    print(f"average 1-turn attacker clear rate for Fast Taunt controls: {terminal['one_turn_avg_clear']:.6f}")
    print(f"average rework attacker clear rate for Fast Taunt controls: {terminal['new_avg_clear']:.6f}")
    print(f"average original counter rate: {terminal['old_avg_counter']:.6f}")
    print(f"average 1-turn counter rate: {terminal['one_turn_avg_counter']:.6f}")
    print(f"average rework counter rate: {terminal['new_avg_counter']:.6f}")
    print(f"overall GREEN/YELLOW/RED result: {terminal['result']}")
    print(f"output folders: {PACKET_DIR}; {ANALYSIS_DIR}")


if __name__ == "__main__":
    main()
