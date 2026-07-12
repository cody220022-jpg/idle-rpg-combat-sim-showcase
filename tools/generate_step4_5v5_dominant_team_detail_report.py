import csv
import json
from collections import Counter, defaultdict
from pathlib import Path
from statistics import median


ROOT = Path(__file__).resolve().parents[1]
OUT_DIR = ROOT / "outputs" / "step4_5v5_dominant_team_detail_report_v001"
PACKET_CSV = ROOT / "outputs" / "baseline_packet_5v5_v001" / "packet_5v5_battles.csv"
CONFIG_JSON = ROOT / "outputs" / "baseline_packet_5v5_v001" / "config_snapshot.json"
CONFIG_HASH = ROOT / "outputs" / "baseline_packet_5v5_v001" / "config_snapshot_hash.txt"
RISK_CSV = ROOT / "outputs" / "step4_5v5_counter_dominance_analysis_v001" / "oppressive_risk_ranking.csv"
TEAM_RECORDS_CSV = ROOT / "outputs" / "step4_5v5_red_cluster_row_inspection_v001" / "red_cluster_team_records.csv"
COUNTER_NARROWNESS_CSV = ROOT / "outputs" / "step4_5v5_red_cluster_row_inspection_v001" / "red_team_counter_narrowness.csv"
PACKAGE_COMPARISON_CSV = ROOT / "outputs" / "step4_5v5_red_cluster_row_inspection_v001" / "fast_taunt_package_comparison.csv"


DPS_MODULES = {"Basic DPS", "Single-Target Burst DPS", "DoT DPS", "Speed DPS"}
MODULE_ORDER = [
    "Basic Tank",
    "DEF Shield Taunt Tank",
    "HP Shield Tank",
    "Fast Taunt Tank",
    "Basic DPS",
    "Single-Target Burst DPS",
    "DoT DPS",
    "Speed DPS",
    "Basic Support",
    "High-ATK Healer",
    "Shield/HoT Support",
]


def read_csv(path):
    with path.open(newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def write_csv(path, rows, fields):
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def fnum(value, digits=6):
    if value == "" or value is None:
        return ""
    return f"{float(value):.{digits}f}"


def avg(values):
    return sum(values) / len(values) if values else 0.0


def med(values):
    return median(values) if values else 0.0


def modules_tuple(modules):
    return tuple(part.strip() for part in modules.split("|") if part.strip())


def module_features(modules):
    parts = set(modules_tuple(modules))
    return {
        "contains_fast_taunt": "Fast Taunt Tank" in parts,
        "dps_count": sum(1 for part in parts if part in DPS_MODULES),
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


def module_pattern(modules):
    features = module_features(modules)
    tags = []
    if features["contains_fast_taunt"]:
        tags.append("Fast Taunt")
    if features["contains_basic_dps"]:
        tags.append("Basic DPS")
    if features["contains_single_target_burst_dps"]:
        tags.append("Burst")
    if features["contains_dot_dps"]:
        tags.append("DoT")
    if features["contains_speed_dps"]:
        tags.append("Speed")
    if features["contains_shield_hot_support"]:
        tags.append("Shield/HoT")
    if features["contains_high_atk_healer"]:
        tags.append("High-ATK Healer")
    if features["contains_hp_shield_tank"]:
        tags.append("HP Shield")
    if features["contains_def_shield_taunt_tank"]:
        tags.append("DEF Shield Taunt")
    if features["contains_basic_support"]:
        tags.append("Basic Support")
    if features["contains_basic_tank"]:
        tags.append("Basic Tank")
    tags.append(f"{features['dps_count']} DPS")
    return " + ".join(tags)


def side_value(row, side, field):
    return float(row[f"team_{side.lower()}_{field}"])


def side_int(row, side, field):
    return int(float(row[f"team_{side.lower()}_{field}"]))


def defender_hp(row):
    return side_value(row, row["defender_side"], "hp_remaining")


def attacker_hp(row):
    return side_value(row, row["attacker_side"], "hp_remaining")


def defender_alive(row):
    return side_int(row, row["defender_side"], "alive")


def attacker_alive(row):
    return side_int(row, row["attacker_side"], "alive")


def top_counts(counter, limit=8):
    return "; ".join(f"{key}:{count}" for key, count in counter.most_common(limit))


def load_inputs():
    ranking = read_csv(RISK_CSV)
    dominant_rank_rows = [row for row in ranking if row["classification"] == "dominant/oppressive"]
    dominant_ids = [row["team_id"] for row in dominant_rank_rows]
    rank_by_team = {row["team_id"]: int(row["rank"]) for row in dominant_rank_rows}
    risk_by_team = {row["team_id"]: row for row in dominant_rank_rows}
    red_records = {row["team_id"]: row for row in read_csv(TEAM_RECORDS_CSV)}
    narrowness = {row["defender_team_id"]: row for row in read_csv(COUNTER_NARROWNESS_CSV)}
    package_rows = read_csv(PACKAGE_COMPARISON_CSV)
    return dominant_ids, rank_by_team, risk_by_team, red_records, narrowness, package_rows


def collect_packet(dominant_set):
    team_defs = {}
    defender_rows = defaultdict(list)
    attacker_rows = defaultdict(list)
    all_defender_rows = defaultdict(list)
    schema = []
    with PACKET_CSV.open(newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        schema = reader.fieldnames or []
        for row in reader:
            d_id = row["defender_team_id"]
            a_id = row["attacker_team_id"]
            d_shell = row["team_a_role_shell"] if row["defender_side"] == "A" else row["team_b_role_shell"]
            a_shell = row["team_a_role_shell"] if row["attacker_side"] == "A" else row["team_b_role_shell"]
            team_defs[d_id] = {"modules": row["defender_modules"], "role_shell": d_shell}
            team_defs[a_id] = {"modules": row["attacker_modules"], "role_shell": a_shell}
            all_defender_rows[d_id].append(row)
            if d_id in dominant_set:
                defender_rows[d_id].append(row)
            if a_id in dominant_set:
                attacker_rows[a_id].append(row)
    return schema, team_defs, defender_rows, attacker_rows, all_defender_rows


def build_records(dominant_ids, rank_by_team, red_records, narrowness, team_defs, defender_rows, attacker_rows):
    rows = []
    for team_id in dominant_ids:
        d_rows = defender_rows[team_id]
        a_rows = attacker_rows[team_id]
        holds = [row for row in d_rows if row["arena_outcome"] == "defender_hold"]
        counters = [row for row in d_rows if row["arena_outcome"] == "attacker_clear"]
        clears = [row for row in a_rows if row["arena_outcome"] == "attacker_clear"]
        attack_holds = [row for row in a_rows if row["arena_outcome"] == "defender_hold"]
        caps_def = [row for row in d_rows if row["tick_cap_reached"] == "1"]
        caps_att = [row for row in a_rows if row["tick_cap_reached"] == "1"]
        features = module_features(team_defs[team_id]["modules"])
        record = red_records.get(team_id, {})
        narrow = narrowness.get(team_id, {})
        avg_hold_hp = avg([defender_hp(row) for row in holds])
        avg_counter_hp = avg([attacker_hp(row) for row in counters])
        avg_clear_hp = avg([attacker_hp(row) for row in clears])
        rows.append(
            {
                "rank": rank_by_team[team_id],
                "team_id": team_id,
                "role_shell": team_defs[team_id]["role_shell"],
                "modules": team_defs[team_id]["modules"],
                "contains_fast_taunt": features["contains_fast_taunt"],
                "dps_count": features["dps_count"],
                "contains_basic_dps": features["contains_basic_dps"],
                "contains_single_target_burst_dps": features["contains_single_target_burst_dps"],
                "contains_dot_dps": features["contains_dot_dps"],
                "contains_speed_dps": features["contains_speed_dps"],
                "contains_basic_support": features["contains_basic_support"],
                "contains_high_atk_healer": features["contains_high_atk_healer"],
                "contains_shield_hot_support": features["contains_shield_hot_support"],
                "contains_basic_tank": features["contains_basic_tank"],
                "contains_def_shield_taunt_tank": features["contains_def_shield_taunt_tank"],
                "contains_hp_shield_tank": features["contains_hp_shield_tank"],
                "defender_hold_count": len(holds),
                "defender_hold_rate": fnum(len(holds) / len(d_rows)),
                "defender_tick_cap_count": len(caps_def),
                "defender_tick_cap_rate": fnum(len(caps_def) / len(d_rows)),
                "teams_that_beat_it_count": len(counters),
                "teams_that_beat_it_rate": fnum(len(counters) / len(d_rows)),
                "own_attacker_clear_count": len(clears),
                "own_attacker_clear_rate": fnum(len(clears) / len(a_rows)),
                "own_attack_loss_or_hold_count": len(attack_holds),
                "own_attack_loss_or_hold_rate": fnum(len(attack_holds) / len(a_rows)),
                "own_attack_tick_cap_count": len(caps_att),
                "own_attack_tick_cap_rate": fnum(len(caps_att) / len(a_rows)),
                "avg_remaining_hp_when_holding_as_defender": fnum(avg_hold_hp, 3),
                "avg_remaining_hp_pct_when_holding_as_defender_if_calculable": "",
                "avg_remaining_alive_count_when_holding_as_defender": fnum(avg([defender_alive(row) for row in holds]), 3),
                "avg_enemy_remaining_hp_when_it_loses_as_defender": fnum(avg_counter_hp, 3),
                "avg_enemy_remaining_hp_pct_when_it_loses_as_defender_if_calculable": "",
                "avg_remaining_hp_when_clearing_as_attacker": fnum(avg_clear_hp, 3),
                "avg_remaining_hp_pct_when_clearing_as_attacker_if_calculable": "",
                "avg_remaining_alive_count_when_clearing_as_attacker": fnum(avg([attacker_alive(row) for row in clears]), 3),
                "top_counter_shells": narrow.get("top_counter_role_shells", record.get("top_counter_shells", "")),
                "top_counter_modules": narrow.get("top_counter_module_patterns", record.get("top_counter_modules", "")),
                "likely_cause": record.get("likely_cause_category", "Fast Taunt + DPS/control package likely overpowered"),
                "notes": record.get("notes", ""),
            }
        )
    rows.sort(key=lambda row: int(row["rank"]))
    return rows


def build_matchup_details(dominant_ids, team_defs, defender_rows):
    rows = []
    for team_id in dominant_ids:
        for row in defender_rows[team_id]:
            attacker_modules = row["attacker_modules"]
            defender_modules = row["defender_modules"]
            did_counter = row["arena_outcome"] == "attacker_clear"
            attacker_features = module_features(attacker_modules)
            defender_set = set(modules_tuple(defender_modules))
            attacker_set = set(modules_tuple(attacker_modules))
            overlap = len(defender_set & attacker_set)
            same_role_shell = team_defs[row["attacker_team_id"]]["role_shell"] == team_defs[row["defender_team_id"]]["role_shell"]
            if not did_counter:
                counter_label = "not_counter"
            elif same_role_shell and overlap >= 4:
                counter_label = "mirror_or_near_mirror_counter"
            elif same_role_shell:
                counter_label = "counter"
            elif overlap >= 4:
                counter_label = "near_mirror_counter"
            elif attacker_features["contains_fast_taunt"] and attacker_features["dps_count"] >= 2:
                counter_label = "fast_taunt_dps_pressure_counter"
            elif attacker_features["dps_count"] >= 2:
                counter_label = "dps_pressure_counter"
            else:
                counter_label = "other_counter"
            rows.append(
                {
                    "defender_team_id": row["defender_team_id"],
                    "defender_modules": defender_modules,
                    "defender_role_shell": team_defs[row["defender_team_id"]]["role_shell"],
                    "attacker_team_id": row["attacker_team_id"],
                    "attacker_modules": attacker_modules,
                    "attacker_role_shell": team_defs[row["attacker_team_id"]]["role_shell"],
                    "raw_outcome": row["raw_outcome"],
                    "arena_outcome": row["arena_outcome"],
                    "tick_cap_reached": row["tick_cap_reached"],
                    "tick_count": row["tick_count"],
                    "defender_remaining_hp_or_side_hp": fnum(defender_hp(row), 3),
                    "attacker_remaining_hp_or_side_hp": fnum(attacker_hp(row), 3),
                    "defender_remaining_hp_pct_if_calculable": "",
                    "attacker_remaining_hp_pct_if_calculable": "",
                    "defender_alive_count": defender_alive(row),
                    "attacker_alive_count": attacker_alive(row),
                    "did_attacker_beat_dominant_team": did_counter,
                    "counter_type_label": counter_label,
                    "taunt_forced_basics": row.get("defender_taunt_forced_basics_caused", ""),
                    "attacker_cooldown_freezes": row.get("attacker_cooldown_freezes", ""),
                    "attacker_lost_actions_cc": row.get("attacker_lost_actions_cc", ""),
                    "defender_damage_done": row.get("defender_damage_dealt", ""),
                    "attacker_damage_done": row.get("attacker_damage_dealt", ""),
                    "defender_healing_done": row.get("defender_healing_done", ""),
                    "attacker_healing_done": row.get("attacker_healing_done", ""),
                    "defender_shielding_done": row.get("defender_shield_created", ""),
                    "attacker_shielding_done": row.get("attacker_shield_created", ""),
                }
            )
    return rows


def build_counter_summary(dominant_ids, team_defs, defender_rows):
    rows = []
    for team_id in dominant_ids:
        counters = [row for row in defender_rows[team_id] if row["arena_outcome"] == "attacker_clear"]
        shell_counts = Counter(team_defs[row["attacker_team_id"]]["role_shell"] for row in counters)
        pattern_counts = Counter(module_pattern(row["attacker_modules"]) for row in counters)
        fast = [row for row in counters if "Fast Taunt Tank" in row["attacker_modules"]]
        non_fast = [row for row in counters if "Fast Taunt Tank" not in row["attacker_modules"]]
        pressure = [row for row in counters if module_features(row["attacker_modules"])["dps_count"] >= 2]
        defender_set = set(modules_tuple(team_defs[team_id]["modules"]))
        mirror = [
            row for row in counters
            if team_defs[row["attacker_team_id"]]["role_shell"] == team_defs[team_id]["role_shell"]
            or len(defender_set & set(modules_tuple(row["attacker_modules"]))) >= 4
        ]
        fastest = min(counters, key=lambda row: int(row["tick_count"])) if counters else None
        total = len(counters)
        if total <= 10:
            interp = "very narrow counter set"
        elif total <= 40:
            interp = "narrow counter set"
        elif len(shell_counts) <= 4:
            interp = "moderate count but shell-concentrated"
        else:
            interp = "broader than top offenders but still within RED cluster"
        rows.append(
            {
                "defender_team_id": team_id,
                "counter_count": total,
                "counter_rate": fnum(total / 462),
                "unique_counter_role_shell_count": len(shell_counts),
                "top_counter_role_shells": top_counts(shell_counts),
                "top_counter_module_patterns": top_counts(pattern_counts),
                "fast_taunt_counter_count": len(fast),
                "fast_taunt_counter_rate": fnum(len(fast) / total if total else 0),
                "non_fast_taunt_counter_count": len(non_fast),
                "non_fast_taunt_counter_rate": fnum(len(non_fast) / total if total else 0),
                "dps_pressure_counter_count": len(pressure),
                "dps_pressure_counter_rate": fnum(len(pressure) / total if total else 0),
                "mirror_or_near_mirror_counter_count": len(mirror),
                "mirror_or_near_mirror_counter_rate": fnum(len(mirror) / total if total else 0),
                "fastest_counter_team": fastest["attacker_team_id"] if fastest else "",
                "fastest_counter_modules": fastest["attacker_modules"] if fastest else "",
                "fastest_counter_tick_count": fastest["tick_count"] if fastest else "",
                "avg_counter_remaining_hp": fnum(avg([attacker_hp(row) for row in counters]), 3),
                "avg_counter_remaining_hp_pct_if_calculable": "",
                "interpretation": interp,
            }
        )
    return rows


def build_health_summary(dominant_ids, team_defs, defender_rows, attacker_rows):
    rows = []
    for team_id in dominant_ids:
        holds = [row for row in defender_rows[team_id] if row["arena_outcome"] == "defender_hold"]
        clears = [row for row in attacker_rows[team_id] if row["arena_outcome"] == "attacker_clear"]
        counters = [row for row in defender_rows[team_id] if row["arena_outcome"] == "attacker_clear"]
        hold_hp = [defender_hp(row) for row in holds]
        clear_hp = [attacker_hp(row) for row in clears]
        counter_hp = [attacker_hp(row) for row in counters]
        rows.append(
            {
                "team_id": team_id,
                "modules": team_defs[team_id]["modules"],
                "defender_holds": len(holds),
                "avg_defender_remaining_hp_on_holds": fnum(avg(hold_hp), 3),
                "median_defender_remaining_hp_on_holds": fnum(med(hold_hp), 3),
                "min_defender_remaining_hp_on_holds": fnum(min(hold_hp) if hold_hp else 0, 3),
                "max_defender_remaining_hp_on_holds": fnum(max(hold_hp) if hold_hp else 0, 3),
                "avg_defender_alive_count_on_holds": fnum(avg([defender_alive(row) for row in holds]), 3),
                "attacker_clears": len(clears),
                "avg_attacker_remaining_hp_on_clears": fnum(avg(clear_hp), 3),
                "median_attacker_remaining_hp_on_clears": fnum(med(clear_hp), 3),
                "min_attacker_remaining_hp_on_clears": fnum(min(clear_hp) if clear_hp else 0, 3),
                "max_attacker_remaining_hp_on_clears": fnum(max(clear_hp) if clear_hp else 0, 3),
                "avg_attacker_alive_count_on_clears": fnum(avg([attacker_alive(row) for row in clears]), 3),
                "losses_as_defender": len(counters),
                "avg_counter_remaining_hp_when_beaten": fnum(avg(counter_hp), 3),
                "avg_counter_alive_count_when_beaten": fnum(avg([attacker_alive(row) for row in counters]), 3),
            }
        )
    return rows


def build_package_breakdown(record_rows):
    grouped = defaultdict(list)
    for row in record_rows:
        grouped[(row["role_shell"], row["modules"])].append(row)
    rows = []
    for (shell, modules), items in grouped.items():
        count = len(items)
        avg_hold_hp = avg([float(row["avg_remaining_hp_when_holding_as_defender"]) for row in items])
        avg_clear_hp = avg([float(row["avg_remaining_hp_when_clearing_as_attacker"]) for row in items])
        if count > 1:
            interp = "duplicate package among dominant teams"
        elif "Fast Taunt Tank" in modules and ("DoT DPS" in modules or "Speed DPS" in modules):
            interp = "Fast Taunt plus DPS/control dominant package"
        else:
            interp = "dominant package variant"
        rows.append(
            {
                "role_shell": shell,
                "modules": modules,
                "team_count": count,
                "avg_defender_hold_rate": fnum(avg([float(row["defender_hold_rate"]) for row in items])),
                "avg_counter_rate": fnum(avg([float(row["teams_that_beat_it_rate"]) for row in items])),
                "avg_own_attacker_clear_rate": fnum(avg([float(row["own_attacker_clear_rate"]) for row in items])),
                "avg_tick_cap_rate": fnum(avg([float(row["defender_tick_cap_rate"]) for row in items])),
                "avg_remaining_hp_when_holding_as_defender": fnum(avg_hold_hp, 3),
                "avg_remaining_hp_when_clearing_as_attacker": fnum(avg_clear_hp, 3),
                "interpretation": interp,
            }
        )
    rows.sort(key=lambda row: (int(row["team_count"]), float(row["avg_defender_hold_rate"])), reverse=True)
    return rows


def write_markdown(record_rows, counter_rows, health_rows, package_rows, package_comparison_rows, schema):
    total = len(record_rows)
    module_counts = Counter()
    shell_counts = Counter(row["role_shell"] for row in record_rows)
    for row in record_rows:
        module_counts.update(modules_tuple(row["modules"]))
    top10 = record_rows[:10]
    top10_lines = "\n".join(
        f"- {row['rank']}. `{row['team_id']}` `{row['role_shell']}`: hold {int(row['defender_hold_count'])}/462, "
        f"counters {int(row['teams_that_beat_it_count'])}/462, own clears {int(row['own_attacker_clear_count'])}/462, `{row['modules']}`"
        for row in top10
    )
    module_lines = "\n".join(f"- {module}: {count}/66" for module, count in module_counts.most_common())
    shell_lines = "\n".join(f"- `{shell}`: {count}/66" for shell, count in shell_counts.most_common())
    package_summary = Counter()
    for row in record_rows:
        features = module_features(row["modules"])
        label = f"{'Fast Taunt' if features['contains_fast_taunt'] else 'No Fast Taunt'} + {features['dps_count']} DPS"
        if features["contains_dot_dps"]:
            label += " + DoT"
        if features["contains_speed_dps"]:
            label += " + Speed"
        if features["contains_shield_hot_support"]:
            label += " + Shield/HoT"
        package_summary[label] += 1
    package_lines = "\n".join(f"- {label}: {count}" for label, count in package_summary.most_common(12))
    overview = f"""# Step 4 5v5 Dominant Team Detail Report

## Executive Summary

Total dominant/oppressive teams: **{total}**.

The dominant cluster is not pure sustain stall. Every dominant team contains **Fast Taunt Tank**, but the worst records pair it with DPS/control pressure, especially DoT DPS and Speed DPS, often with Shield/HoT Support or a shield tank. This looks like **Fast Taunt + DPS/control**, with the Taunt/CC cooldown-freeze model still needing replay inspection before changing mechanics.

New packet justified: **No**. The existing all-vs-all packet already contains all legal 5v5 team matchups.

Replay inspection still needed: **Yes**, but only existing replay/action inspection. The CSV gives row-level aggregate evidence, not exact per-turn causality.

## Dominant Package Summary

{package_lines}

## Most Common Modules

{module_lines}

## Most Common Role Shells

{shell_lines}

## Top 10 Worst Offenders

{top10_lines}

## HP Evidence Limitation

The packet exposes raw side HP remaining and alive-unit counts, so this report includes raw remaining HP and alive counts. Remaining HP percentage was **not calculable safely** because the packet/config inputs used here do not expose explicit team max HP totals per generated team.
"""
    (OUT_DIR / "dominant_team_overview.md").write_text(overview, encoding="utf-8")

    counter_by_team = {row["defender_team_id"]: row for row in counter_rows}
    health_by_team = {row["team_id"]: row for row in health_rows}
    card_parts = ["# Top 10 Dominant Team Cards\n"]
    for row in top10:
        cid = row["team_id"]
        counter = counter_by_team[cid]
        health = health_by_team[cid]
        card_parts.append(
            f"""## {row['rank']}. {cid}

Composition: `{row['modules']}`  
Role shell: `{row['role_shell']}`

Defender record: {row['defender_hold_count']} / 462 holds; {row['teams_that_beat_it_count']} / 462 counters.  
Attacker record: {row['own_attacker_clear_count']} / 462 clears.

Remaining HP summary:
- Holds as defender: avg {health['avg_defender_remaining_hp_on_holds']} raw side HP, median {health['median_defender_remaining_hp_on_holds']}, avg alive {health['avg_defender_alive_count_on_holds']}.
- Clears as attacker: avg {health['avg_attacker_remaining_hp_on_clears']} raw side HP, median {health['median_attacker_remaining_hp_on_clears']}, avg alive {health['avg_attacker_alive_count_on_clears']}.
- When beaten as defender: avg counter remaining HP {health['avg_counter_remaining_hp_when_beaten']}, avg counter alive {health['avg_counter_alive_count_when_beaten']}.

Best counters: {counter['top_counter_role_shells']}  
Counter packages: {counter['top_counter_module_patterns']}  
Fastest counter: `{counter['fastest_counter_team']}` in {counter['fastest_counter_tick_count']} ticks, `{counter['fastest_counter_modules']}`.

What this suggests: {row['likely_cause']}.  
Why it is dangerous: it combines near-total defender hold coverage with very high own attacker clear rate and very narrow counters.
"""
        )
    (OUT_DIR / "top_10_dominant_team_cards.md").write_text("\n".join(card_parts), encoding="utf-8")

    hp_fields = [field for field in schema if "hp" in field.lower()]
    alive_fields = [field for field in schema if "alive" in field.lower()]
    hp_doc = f"""# HP Field Mapping

## Available HP fields found

{chr(10).join(f"- `{field}`" for field in hp_fields)}

## Available alive-count fields found

{chr(10).join(f"- `{field}`" for field in alive_fields)}

## Fields used

- Defender remaining HP: `team_a_hp_remaining` when `defender_side == A`, otherwise `team_b_hp_remaining`.
- Attacker remaining HP: `team_b_hp_remaining` when `attacker_side == B`, otherwise `team_a_hp_remaining`.
- Defender alive count: `team_a_alive` or `team_b_alive` using `defender_side`.
- Attacker alive count: `team_a_alive` or `team_b_alive` using `attacker_side`.

## Percentage availability

Remaining HP percentage was not calculable safely. The battle CSV gives remaining side HP, but it does not include explicit defender/attacker max HP totals. `config_snapshot.json` also does not expose generated team max HP totals in the fields inspected for this report.

The percentage columns are intentionally blank rather than inferred from formulas or reconstructed team definitions.

## Limitations

Raw side HP is useful for comparing how close wins/losses were, but it is not normalized across compositions. Alive counts are included where available to make the raw HP values easier to interpret.
"""
    (OUT_DIR / "hp_field_mapping.md").write_text(hp_doc, encoding="utf-8")


def main():
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    dominant_ids, rank_by_team, risk_by_team, red_records, narrowness, package_comparison_rows = load_inputs()
    dominant_set = set(dominant_ids)
    schema, team_defs, defender_rows, attacker_rows, all_defender_rows = collect_packet(dominant_set)
    record_rows = build_records(dominant_ids, rank_by_team, red_records, narrowness, team_defs, defender_rows, attacker_rows)
    matchup_rows = build_matchup_details(dominant_ids, team_defs, defender_rows)
    counter_rows = build_counter_summary(dominant_ids, team_defs, defender_rows)
    health_rows = build_health_summary(dominant_ids, team_defs, defender_rows, attacker_rows)
    package_rows = build_package_breakdown(record_rows)

    record_fields = [
        "rank", "team_id", "role_shell", "modules", "contains_fast_taunt", "dps_count",
        "contains_basic_dps", "contains_single_target_burst_dps", "contains_dot_dps",
        "contains_speed_dps", "contains_basic_support", "contains_high_atk_healer",
        "contains_shield_hot_support", "contains_basic_tank", "contains_def_shield_taunt_tank",
        "contains_hp_shield_tank", "defender_hold_count", "defender_hold_rate",
        "defender_tick_cap_count", "defender_tick_cap_rate", "teams_that_beat_it_count",
        "teams_that_beat_it_rate", "own_attacker_clear_count", "own_attacker_clear_rate",
        "own_attack_loss_or_hold_count", "own_attack_loss_or_hold_rate",
        "own_attack_tick_cap_count", "own_attack_tick_cap_rate",
        "avg_remaining_hp_when_holding_as_defender",
        "avg_remaining_hp_pct_when_holding_as_defender_if_calculable",
        "avg_remaining_alive_count_when_holding_as_defender",
        "avg_enemy_remaining_hp_when_it_loses_as_defender",
        "avg_enemy_remaining_hp_pct_when_it_loses_as_defender_if_calculable",
        "avg_remaining_hp_when_clearing_as_attacker",
        "avg_remaining_hp_pct_when_clearing_as_attacker_if_calculable",
        "avg_remaining_alive_count_when_clearing_as_attacker",
        "top_counter_shells", "top_counter_modules", "likely_cause", "notes",
    ]
    matchup_fields = [
        "defender_team_id", "defender_modules", "defender_role_shell", "attacker_team_id",
        "attacker_modules", "attacker_role_shell", "raw_outcome", "arena_outcome",
        "tick_cap_reached", "tick_count", "defender_remaining_hp_or_side_hp",
        "attacker_remaining_hp_or_side_hp", "defender_remaining_hp_pct_if_calculable",
        "attacker_remaining_hp_pct_if_calculable", "defender_alive_count", "attacker_alive_count",
        "did_attacker_beat_dominant_team", "counter_type_label", "taunt_forced_basics",
        "attacker_cooldown_freezes", "attacker_lost_actions_cc", "defender_damage_done",
        "attacker_damage_done", "defender_healing_done", "attacker_healing_done",
        "defender_shielding_done", "attacker_shielding_done",
    ]
    counter_fields = [
        "defender_team_id", "counter_count", "counter_rate", "unique_counter_role_shell_count",
        "top_counter_role_shells", "top_counter_module_patterns", "fast_taunt_counter_count",
        "fast_taunt_counter_rate", "non_fast_taunt_counter_count", "non_fast_taunt_counter_rate",
        "dps_pressure_counter_count", "dps_pressure_counter_rate",
        "mirror_or_near_mirror_counter_count", "mirror_or_near_mirror_counter_rate",
        "fastest_counter_team", "fastest_counter_modules", "fastest_counter_tick_count",
        "avg_counter_remaining_hp", "avg_counter_remaining_hp_pct_if_calculable", "interpretation",
    ]
    health_fields = [
        "team_id", "modules", "defender_holds", "avg_defender_remaining_hp_on_holds",
        "median_defender_remaining_hp_on_holds", "min_defender_remaining_hp_on_holds",
        "max_defender_remaining_hp_on_holds", "avg_defender_alive_count_on_holds",
        "attacker_clears", "avg_attacker_remaining_hp_on_clears",
        "median_attacker_remaining_hp_on_clears", "min_attacker_remaining_hp_on_clears",
        "max_attacker_remaining_hp_on_clears", "avg_attacker_alive_count_on_clears",
        "losses_as_defender", "avg_counter_remaining_hp_when_beaten",
        "avg_counter_alive_count_when_beaten",
    ]
    package_fields = [
        "role_shell", "modules", "team_count", "avg_defender_hold_rate", "avg_counter_rate",
        "avg_own_attacker_clear_rate", "avg_tick_cap_rate",
        "avg_remaining_hp_when_holding_as_defender",
        "avg_remaining_hp_when_clearing_as_attacker", "interpretation",
    ]

    write_csv(OUT_DIR / "dominant_team_records.csv", record_rows, record_fields)
    write_csv(OUT_DIR / "dominant_team_matchup_details.csv", matchup_rows, matchup_fields)
    write_csv(OUT_DIR / "dominant_team_counter_summary.csv", counter_rows, counter_fields)
    write_csv(OUT_DIR / "dominant_team_health_summary.csv", health_rows, health_fields)
    write_csv(OUT_DIR / "dominant_package_breakdown.csv", package_rows, package_fields)
    write_markdown(record_rows, counter_rows, health_rows, package_rows, package_comparison_rows, schema)

    module_counts = Counter()
    for row in record_rows:
        module_counts.update(modules_tuple(row["modules"]))
    top10_ids = [row["team_id"] for row in record_rows[:10]]
    avg_def_beaten = avg([float(row["defender_hold_count"]) for row in record_rows])
    avg_counters = avg([float(row["teams_that_beat_it_count"]) for row in record_rows])
    avg_own_clears = avg([float(row["own_attacker_clear_count"]) for row in record_rows])

    print(f"dominant team count: {len(record_rows)}")
    print(f"top 10 dominant team IDs: {', '.join(top10_ids)}")
    print("most common dominant modules: " + "; ".join(f"{m}:{c}" for m, c in module_counts.most_common(8)))
    print(f"average teams beaten as defender: {avg_def_beaten:.2f}")
    print(f"average teams that beat dominant teams: {avg_counters:.2f}")
    print(f"average own attacker clears: {avg_own_clears:.2f}")
    print("remaining HP percent calculable: No")
    print(f"output folder path: {OUT_DIR}")


if __name__ == "__main__":
    main()
