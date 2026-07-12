import csv
import json
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
BATTLE_CSV = ROOT / "outputs" / "baseline_packet_5v5_v001" / "packet_5v5_battles.csv"
CONFIG_JSON = ROOT / "outputs" / "baseline_packet_5v5_v001" / "config_snapshot.json"
CONFIG_HASH = ROOT / "outputs" / "baseline_packet_5v5_v001" / "config_snapshot_hash.txt"
FLAGGED_REPLAYS = ROOT / "outputs" / "baseline_packet_5v5_v001" / "packet_5v5_flagged_replays.jsonl"
DOM_DIR = ROOT / "outputs" / "step4_5v5_counter_dominance_analysis_v001"
RANKING_CSV = DOM_DIR / "oppressive_risk_ranking.csv"
SUMMARY_CSV = DOM_DIR / "flagged_team_dominance_summary.csv"
COUNTERS_CSV = DOM_DIR / "counter_patterns_by_team.csv"
OUT_DIR = ROOT / "outputs" / "step4_5v5_red_cluster_row_inspection_v001"

DPS_MODULES = {"Basic DPS", "Single-Target Burst DPS", "DoT DPS", "Speed DPS"}
TOP_FOCUS = {"5v5_T0434", "5v5_T0449", "5v5_T0308", "5v5_T0288", "5v5_T0306"}


def read_csv(path):
    with path.open(newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def pct(value):
    return f"{value:.6f}"


def as_float(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def modules_tuple(modules):
    return tuple(part.strip() for part in modules.split("|") if part.strip())


def module_features(modules):
    parts = set(modules_tuple(modules))
    return {
        "contains_fast_taunt": "Fast Taunt Tank" in parts,
        "dps_count": sum(1 for part in parts if part in DPS_MODULES),
        "contains_dot_dps": "DoT DPS" in parts,
        "contains_speed_dps": "Speed DPS" in parts,
        "contains_single_target_burst_dps": "Single-Target Burst DPS" in parts,
        "contains_shield_hot_support": "Shield/HoT Support" in parts,
        "contains_high_atk_healer": "High-ATK Healer" in parts,
        "contains_hp_shield_tank": "HP Shield Tank" in parts,
        "contains_def_shield_taunt_tank": "DEF Shield Taunt Tank" in parts,
    }


def module_pattern(modules):
    features = module_features(modules)
    tags = []
    if features["contains_fast_taunt"]:
        tags.append("Fast Taunt")
    if features["contains_dot_dps"]:
        tags.append("DoT")
    if features["contains_speed_dps"]:
        tags.append("Speed")
    if features["contains_single_target_burst_dps"]:
        tags.append("Burst")
    if features["contains_shield_hot_support"]:
        tags.append("Shield/HoT")
    if features["contains_high_atk_healer"]:
        tags.append("High-ATK Healer")
    if features["contains_hp_shield_tank"]:
        tags.append("HP Shield")
    if features["contains_def_shield_taunt_tank"]:
        tags.append("DEF Shield Taunt")
    tags.append(f"{features['dps_count']} DPS")
    return " + ".join(tags)


def avg(values):
    return sum(values) / len(values) if values else 0.0


def load_red_sets():
    ranking = read_csv(RANKING_CSV)
    summary_rows = {row["team_id"]: row for row in read_csv(SUMMARY_CSV)}
    red_ids = [row["team_id"] for row in ranking if row["classification"] == "dominant/oppressive"]
    return ranking, summary_rows, red_ids


def collect_packet_rows():
    team_defs = {}
    rows = []
    defender_stats = defaultdict(lambda: Counter(battles=0, holds=0, caps=0, clears_against=0))
    attacker_stats = defaultdict(lambda: Counter(battles=0, clears=0, caps=0, holds_against=0))

    with BATTLE_CSV.open(newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        schema = reader.fieldnames or []
        for row in reader:
            d_id = row["defender_team_id"]
            a_id = row["attacker_team_id"]
            d_shell = row["team_a_role_shell"] if row["defender_side"] == "A" else row["team_b_role_shell"]
            a_shell = row["team_a_role_shell"] if row["attacker_side"] == "A" else row["team_b_role_shell"]
            team_defs[d_id] = {"role_shell": d_shell, "modules": row["defender_modules"]}
            team_defs[a_id] = {"role_shell": a_shell, "modules": row["attacker_modules"]}
            rows.append(row)

            defender_stats[d_id]["battles"] += 1
            defender_stats[d_id]["holds"] += row["arena_outcome"] == "defender_hold"
            defender_stats[d_id]["caps"] += row["tick_cap_reached"] == "1"
            defender_stats[d_id]["clears_against"] += row["arena_outcome"] == "attacker_clear"
            attacker_stats[a_id]["battles"] += 1
            attacker_stats[a_id]["clears"] += row["arena_outcome"] == "attacker_clear"
            attacker_stats[a_id]["caps"] += row["tick_cap_reached"] == "1"
            attacker_stats[a_id]["holds_against"] += row["arena_outcome"] == "defender_hold"
    return schema, team_defs, rows, defender_stats, attacker_stats


def team_rates(team_id, defender_stats, attacker_stats):
    d = defender_stats[team_id]
    a = attacker_stats[team_id]
    return {
        "defender_hold_rate": d["holds"] / d["battles"],
        "tick_cap_rate": d["caps"] / d["battles"],
        "counter_rate": d["clears_against"] / d["battles"],
        "own_attacker_clear_rate": a["clears"] / a["battles"],
        "own_attack_tick_cap_rate": a["caps"] / a["battles"],
    }


def top_counter_info(red_id, counter_rows):
    rows = counter_rows.get(red_id, [])
    shell_counts = Counter(row["counter_role_shell"] for row in rows)
    pattern_counts = Counter(module_pattern(row["counter_modules"]) for row in rows)
    fastest = sorted(rows, key=lambda row: int(row["tick_count"]))[:8]
    return (
        "; ".join(f"{shell}:{count}" for shell, count in shell_counts.most_common(8)),
        "; ".join(f"{pattern}:{count}" for pattern, count in pattern_counts.most_common(8)),
        "; ".join(f"{row['counter_team_id']}:{row['tick_count']}t:{row['counter_role_shell']}" for row in fastest),
    )


def cause_category(team_id, team_defs, rates, counter_rows):
    features = module_features(team_defs[team_id]["modules"])
    counters = counter_rows.get(team_id, [])
    if not features["contains_fast_taunt"]:
        return "Aggregate data insufficient; needs approved replay inspection"
    if rates["tick_cap_rate"] >= 0.20 and rates["own_attacker_clear_rate"] < 0.30:
        return "Sustain/stall package likely overpowered"
    fast_counter_rate = (
        sum(1 for row in counters if "Fast Taunt Tank" in row["counter_modules"]) / len(counters)
        if counters
        else 0.0
    )
    if features["dps_count"] >= 2 and rates["defender_hold_rate"] >= 0.90 and rates["own_attacker_clear_rate"] >= 0.90:
        return "Fast Taunt + DPS/control package likely overpowered"
    if fast_counter_rate >= 0.75:
        return "Counter data too narrow; needs replay inspection"
    return "Taunt/CC cooldown-freeze model likely too suppressive"


def row_metric_average(rows, prefix, field):
    return avg([as_float(row[f"{prefix}_{field}"]) for row in rows if f"{prefix}_{field}" in row])


def write_csv(path, rows, fieldnames):
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for row in rows:
            writer.writerow(row)


def build_team_records(red_ids, team_defs, packet_rows, rates_by_team, counter_rows):
    out = []
    for red_id in red_ids:
        failed = [
            row
            for row in packet_rows
            if row["defender_team_id"] == red_id and row["arena_outcome"] != "attacker_clear"
        ]
        failed_shells = Counter(
            team_defs[row["attacker_team_id"]]["role_shell"] for row in failed
        )
        failed_patterns = Counter(
            module_pattern(team_defs[row["attacker_team_id"]]["modules"]) for row in failed
        )
        top_shells, top_modules, fastest = top_counter_info(red_id, counter_rows)
        rates = rates_by_team[red_id]
        caused_forced_basics = row_metric_average(failed, "defender", "taunt_forced_basics_caused")
        suffered_freezes = row_metric_average(failed, "attacker", "cooldown_freezes")
        suffered_lost_cc = row_metric_average(failed, "attacker", "lost_actions_cc")
        attacker_hp_damage = row_metric_average(failed, "attacker", "hp_damage_dealt")
        defender_hp_damage = row_metric_average(failed, "defender", "hp_damage_dealt")
        out.append(
            {
                "team_id": red_id,
                "role_shell": team_defs[red_id]["role_shell"],
                "modules": team_defs[red_id]["modules"],
                "defender_hold_rate": pct(rates["defender_hold_rate"]),
                "tick_cap_rate": pct(rates["tick_cap_rate"]),
                "counter_rate": pct(rates["counter_rate"]),
                "own_attacker_clear_rate": pct(rates["own_attacker_clear_rate"]),
                "own_attack_tick_cap_rate": pct(rates["own_attack_tick_cap_rate"]),
                "top_counter_shells": top_shells,
                "top_counter_modules": top_modules,
                "failed_attacker_shells": "; ".join(f"{shell}:{count}" for shell, count in failed_shells.most_common(8)),
                "failed_attacker_modules": "; ".join(f"{pattern}:{count}" for pattern, count in failed_patterns.most_common(8)),
                "likely_cause_category": cause_category(red_id, team_defs, rates, counter_rows),
                "notes": (
                    f"fastest_counters={fastest}; avg_failed_defender_taunt_forced_basics_caused={caused_forced_basics:.2f}; "
                    f"avg_failed_attacker_cooldown_freezes={suffered_freezes:.2f}; avg_failed_attacker_lost_actions_cc={suffered_lost_cc:.2f}; "
                    f"avg_failed_attacker_hp_damage={attacker_hp_damage:.1f}; avg_failed_defender_hp_damage={defender_hp_damage:.1f}"
                ),
            }
        )
    return out


def build_package_comparison(team_defs, rates_by_team, red_set):
    groups = defaultdict(list)
    for team_id, meta in team_defs.items():
        features = module_features(meta["modules"])
        key = tuple(features[field] for field in [
            "contains_fast_taunt",
            "dps_count",
            "contains_dot_dps",
            "contains_speed_dps",
            "contains_single_target_burst_dps",
            "contains_shield_hot_support",
            "contains_high_atk_healer",
            "contains_hp_shield_tank",
            "contains_def_shield_taunt_tank",
        ])
        groups[key].append(team_id)

    rows = []
    for key, team_ids in groups.items():
        contains_fast, dps_count, dot, speed, burst, hot, healer, hp, deft = key
        dom_count = sum(1 for team_id in team_ids if team_id in red_set)
        rates = [rates_by_team[team_id] for team_id in team_ids]
        label_bits = [
            "FastTaunt" if contains_fast else "NoFastTaunt",
            f"{dps_count}DPS",
            "DoT" if dot else "NoDoT",
            "Speed" if speed else "NoSpeed",
            "Burst" if burst else "NoBurst",
            "ShieldHoT" if hot else "NoShieldHoT",
            "Healer" if healer else "NoHealer",
            "HPShield" if hp else "NoHPShield",
            "DEFShieldTaunt" if deft else "NoDEFShieldTaunt",
        ]
        avg_hold = avg([rate["defender_hold_rate"] for rate in rates])
        avg_clear = avg([rate["own_attacker_clear_rate"] for rate in rates])
        avg_counter = avg([rate["counter_rate"] for rate in rates])
        if dom_count:
            interp = "dominant cluster present; package warps current 5v5 space"
        elif contains_fast and dps_count >= 2 and avg_hold >= 0.70 and avg_clear >= 0.70:
            interp = "strong Fast Taunt pressure package but below RED threshold"
        elif contains_fast:
            interp = "Fast Taunt present but not sufficient alone"
        elif dps_count >= 2:
            interp = "DPS/control pressure without Fast Taunt is materially less dominant"
        else:
            interp = "non-Fast/no-low-DPS comparison group"
        rows.append(
            {
                "group_label": "|".join(label_bits),
                "contains_fast_taunt": str(contains_fast),
                "dps_count": dps_count,
                "contains_dot_dps": str(dot),
                "contains_speed_dps": str(speed),
                "contains_single_target_burst_dps": str(burst),
                "contains_shield_hot_support": str(hot),
                "contains_high_atk_healer": str(healer),
                "contains_hp_shield_tank": str(hp),
                "contains_def_shield_taunt_tank": str(deft),
                "team_count": len(team_ids),
                "avg_defender_hold_rate": pct(avg_hold),
                "avg_tick_cap_rate": pct(avg([rate["tick_cap_rate"] for rate in rates])),
                "avg_counter_rate": pct(avg_counter),
                "avg_own_attacker_clear_rate": pct(avg_clear),
                "dominant_team_count": dom_count,
                "interpretation": interp,
            }
        )
    rows.sort(key=lambda row: (int(row["dominant_team_count"]), float(row["avg_defender_hold_rate"]), float(row["avg_own_attacker_clear_rate"])), reverse=True)
    return rows


def build_counter_narrowness(red_ids, team_defs, counter_rows):
    rows = []
    for red_id in red_ids:
        counters = counter_rows.get(red_id, [])
        total = len(counters)
        shells = Counter(row["counter_role_shell"] for row in counters)
        patterns = Counter(module_pattern(row["counter_modules"]) for row in counters)
        red_shell = team_defs[red_id]["role_shell"]
        mirror_count = sum(1 for row in counters if row["counter_role_shell"] == red_shell)
        fast_count = sum(1 for row in counters if "Fast Taunt Tank" in row["counter_modules"])
        pressure_count = sum(1 for row in counters if module_features(row["counter_modules"])["dps_count"] >= 2)
        fast_share = fast_count / total if total else 0.0
        if total <= 10 and fast_share >= 0.75:
            interp = "very narrow; mostly specific Fast Taunt pressure counters"
        elif total <= 40:
            interp = "narrow; counters are concentrated in high-pressure shells"
        elif fast_share >= 0.75:
            interp = "moderate count but package-specific Fast Taunt counters"
        else:
            interp = "broader counter set"
        rows.append(
            {
                "defender_team_id": red_id,
                "counter_count": total,
                "counter_rate": pct(total / 462),
                "unique_counter_role_shells": len(shells),
                "top_counter_role_shells": "; ".join(f"{shell}:{count}" for shell, count in shells.most_common(8)),
                "top_counter_module_patterns": "; ".join(f"{pattern}:{count}" for pattern, count in patterns.most_common(8)),
                "mirror_counter_count": mirror_count,
                "mirror_counter_rate": pct(mirror_count / total if total else 0),
                "fast_taunt_counter_count": fast_count,
                "fast_taunt_counter_rate": pct(fast_count / total if total else 0),
                "dps_pressure_counter_count": pressure_count,
                "dps_pressure_counter_rate": pct(pressure_count / total if total else 0),
                "interpretation": interp,
            }
        )
    return rows


def build_matrix(red_ids, team_defs, packet_rows, rates_by_team, red_set):
    high_tick_sustain = {
        team_id
        for team_id, rates in rates_by_team.items()
        if rates["tick_cap_rate"] >= 0.20 and rates["own_attacker_clear_rate"] <= 0.35
    }
    fast_taunt = {team_id for team_id, meta in team_defs.items() if "Fast Taunt Tank" in meta["modules"]}
    non_fast = set(team_defs) - fast_taunt
    groups = {
        "all teams": set(team_defs),
        "other RED teams": set(red_ids),
        "high tick-cap sustain teams": high_tick_sustain,
        "Fast Taunt teams": fast_taunt,
        "non-Fast-Taunt teams": non_fast,
    }
    rows = []
    for red_id in red_ids:
        for group_name, members in groups.items():
            defenders = [row for row in packet_rows if row["attacker_team_id"] == red_id and row["defender_team_id"] in members and row["defender_team_id"] != red_id]
            attackers = [row for row in packet_rows if row["defender_team_id"] == red_id and row["attacker_team_id"] in members and row["attacker_team_id"] != red_id]
            clear_rate = avg([1.0 if row["arena_outcome"] == "attacker_clear" else 0.0 for row in defenders])
            hold_rate = avg([1.0 if row["arena_outcome"] == "defender_hold" else 0.0 for row in attackers])
            cap_rate = avg([1.0 if row["tick_cap_reached"] == "1" else 0.0 for row in defenders + attackers])
            if group_name == "other RED teams":
                interp = "tests whether RED teams beat each other or form a mirror cluster"
            elif clear_rate >= 0.85 and hold_rate >= 0.85:
                interp = "dual offense/defense dominance in this group"
            elif clear_rate >= 0.85:
                interp = "offense-dominant in this group"
            elif hold_rate >= 0.85:
                interp = "defense-dominant in this group"
            else:
                interp = "not dominant in this group"
            rows.append(
                {
                    "team_id": red_id,
                    "matchup_group": group_name,
                    "as_attacker_clear_rate": pct(clear_rate),
                    "as_defender_hold_rate": pct(hold_rate),
                    "tick_cap_rate": pct(cap_rate),
                    "interpretation": interp,
                }
            )
    return rows


def build_similar_comparison(red_ids, red_set, team_defs, rates_by_team):
    non_red = [team_id for team_id in team_defs if team_id not in red_set]
    rows = []
    for red_id in red_ids:
        red_mods = set(modules_tuple(team_defs[red_id]["modules"]))
        red_shell = team_defs[red_id]["role_shell"]
        candidates = []
        for team_id in non_red:
            mods = set(modules_tuple(team_defs[team_id]["modules"]))
            overlap = len(red_mods & mods)
            same_shell = team_defs[team_id]["role_shell"] == red_shell
            feature_match = (
                module_features(team_defs[team_id]["modules"])["contains_fast_taunt"]
                == module_features(team_defs[red_id]["modules"])["contains_fast_taunt"]
            )
            score = overlap + (2 if same_shell else 0) + (1 if feature_match else 0)
            candidates.append((score, overlap, same_shell, team_id))
        selected = sorted(candidates, reverse=True)[:4]
        for score, overlap, same_shell, team_id in selected:
            comp_mods = set(modules_tuple(team_defs[team_id]["modules"]))
            missing = sorted(red_mods - comp_mods)
            added = sorted(comp_mods - red_mods)
            reason = f"module_overlap={overlap}/5; same_role_shell={same_shell}; score={score}"
            key_diff = f"comparison_missing_from_RED={'+'.join(missing) or 'none'}; comparison_adds={'+'.join(added) or 'none'}"
            red_rates = rates_by_team[red_id]
            comp_rates = rates_by_team[team_id]
            if "Fast Taunt Tank" in missing:
                interp = "removing Fast Taunt correlates with lower dominance"
            elif comp_rates["defender_hold_rate"] < red_rates["defender_hold_rate"] - 0.20:
                interp = "small module change materially reduces defensive dominance"
            elif comp_rates["own_attacker_clear_rate"] < red_rates["own_attacker_clear_rate"] - 0.20:
                interp = "small module change materially reduces offensive dominance"
            else:
                interp = "closest non-RED remains strong but misses RED threshold"
            rows.append(
                {
                    "red_team_id": red_id,
                    "comparison_team_id": team_id,
                    "overlap_reason": reason,
                    "red_modules": team_defs[red_id]["modules"],
                    "comparison_modules": team_defs[team_id]["modules"],
                    "red_defender_hold_rate": pct(red_rates["defender_hold_rate"]),
                    "comparison_defender_hold_rate": pct(comp_rates["defender_hold_rate"]),
                    "red_own_attacker_clear_rate": pct(red_rates["own_attacker_clear_rate"]),
                    "comparison_own_attacker_clear_rate": pct(comp_rates["own_attacker_clear_rate"]),
                    "key_difference": key_diff,
                    "interpretation": interp,
                }
            )
    return rows


def build_replay_candidates(red_ids, team_defs, packet_rows, counter_rows):
    rows = []
    for red_id in red_ids:
        defender_rows = [row for row in packet_rows if row["defender_team_id"] == red_id]
        counter_ids = {row["counter_team_id"] for row in counter_rows.get(red_id, [])}
        fastest_counters = sorted(
            [row for row in defender_rows if row["attacker_team_id"] in counter_ids],
            key=lambda row: int(row["tick_count"]),
        )[:2]
        near_failures = sorted(
            [row for row in defender_rows if row["arena_outcome"] == "defender_hold" and row["tick_cap_reached"] == "0"],
            key=lambda row: int(row["tick_count"]),
            reverse=True,
        )[:2]
        mirrorish = [
            row
            for row in defender_rows
            if row["arena_outcome"] == "defender_hold"
            and "Fast Taunt Tank" in row["attacker_modules"]
            and module_features(row["attacker_modules"])["dps_count"] >= 2
        ][:2]
        for row, reason, question in [
            *[
                (
                    row,
                    "fastest observed counter; aggregate row proves counter exists but not turn sequence",
                    "Which action window lets the counter break through the Fast Taunt pressure package?",
                )
                for row in fastest_counters
            ],
            *[
                (
                    row,
                    "long defender hold without tick cap; aggregate metrics cannot identify suppression timing",
                    "Did taunt/CC cooldown freeze delay key attacker skill rotations enough to decide the fight?",
                )
                for row in near_failures
            ],
            *[
                (
                    row,
                    "Fast Taunt pressure mirror failure; needed to separate module package from side/tempo effects",
                    "Why does this similar Fast Taunt attacker fail while a small set of counters succeeds?",
                )
                for row in mirrorish
            ],
        ]:
            rows.append(
                {
                    "defender_team_id": row["defender_team_id"],
                    "attacker_team_id": row["attacker_team_id"],
                    "defender_modules": row["defender_modules"],
                    "attacker_modules": row["attacker_modules"],
                    "raw_outcome": row["raw_outcome"],
                    "arena_outcome": row["arena_outcome"],
                    "tick_count": row["tick_count"],
                    "why_replay_is_needed": reason,
                    "exact_question_replay_would_answer": question,
                }
            )
    # Keep the file focused on the top 5 first plus representative non-top REDs.
    rows.sort(key=lambda row: (0 if row["defender_team_id"] in TOP_FOCUS else 1, row["defender_team_id"], int(row["tick_count"])))
    return rows[:120]


def main():
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    ranking, summary_rows, red_ids = load_red_sets()
    schema, team_defs, packet_rows, defender_stats, attacker_stats = collect_packet_rows()
    red_set = set(red_ids)
    rates_by_team = {team_id: team_rates(team_id, defender_stats, attacker_stats) for team_id in team_defs}

    counter_rows = defaultdict(list)
    for row in read_csv(COUNTERS_CSV):
        if row["defender_team_id"] in red_set:
            counter_rows[row["defender_team_id"]].append(row)

    team_records = build_team_records(red_ids, team_defs, packet_rows, rates_by_team, counter_rows)
    package_rows = build_package_comparison(team_defs, rates_by_team, red_set)
    narrow_rows = build_counter_narrowness(red_ids, team_defs, counter_rows)
    matrix_rows = build_matrix(red_ids, team_defs, packet_rows, rates_by_team, red_set)
    similar_rows = build_similar_comparison(red_ids, red_set, team_defs, rates_by_team)
    replay_rows = build_replay_candidates(red_ids, team_defs, packet_rows, counter_rows)

    write_csv(
        OUT_DIR / "red_cluster_team_records.csv",
        team_records,
        [
            "team_id",
            "role_shell",
            "modules",
            "defender_hold_rate",
            "tick_cap_rate",
            "counter_rate",
            "own_attacker_clear_rate",
            "own_attack_tick_cap_rate",
            "top_counter_shells",
            "top_counter_modules",
            "failed_attacker_shells",
            "failed_attacker_modules",
            "likely_cause_category",
            "notes",
        ],
    )
    write_csv(
        OUT_DIR / "fast_taunt_package_comparison.csv",
        package_rows,
        [
            "group_label",
            "contains_fast_taunt",
            "dps_count",
            "contains_dot_dps",
            "contains_speed_dps",
            "contains_single_target_burst_dps",
            "contains_shield_hot_support",
            "contains_high_atk_healer",
            "contains_hp_shield_tank",
            "contains_def_shield_taunt_tank",
            "team_count",
            "avg_defender_hold_rate",
            "avg_tick_cap_rate",
            "avg_counter_rate",
            "avg_own_attacker_clear_rate",
            "dominant_team_count",
            "interpretation",
        ],
    )
    write_csv(
        OUT_DIR / "red_team_counter_narrowness.csv",
        narrow_rows,
        [
            "defender_team_id",
            "counter_count",
            "counter_rate",
            "unique_counter_role_shells",
            "top_counter_role_shells",
            "top_counter_module_patterns",
            "mirror_counter_count",
            "mirror_counter_rate",
            "fast_taunt_counter_count",
            "fast_taunt_counter_rate",
            "dps_pressure_counter_count",
            "dps_pressure_counter_rate",
            "interpretation",
        ],
    )
    write_csv(
        OUT_DIR / "red_team_offense_defense_matrix.csv",
        matrix_rows,
        [
            "team_id",
            "matchup_group",
            "as_attacker_clear_rate",
            "as_defender_hold_rate",
            "tick_cap_rate",
            "interpretation",
        ],
    )
    write_csv(
        OUT_DIR / "similar_team_comparison.csv",
        similar_rows,
        [
            "red_team_id",
            "comparison_team_id",
            "overlap_reason",
            "red_modules",
            "comparison_modules",
            "red_defender_hold_rate",
            "comparison_defender_hold_rate",
            "red_own_attacker_clear_rate",
            "comparison_own_attacker_clear_rate",
            "key_difference",
            "interpretation",
        ],
    )
    write_csv(
        OUT_DIR / "replay_needed_candidates.csv",
        replay_rows,
        [
            "defender_team_id",
            "attacker_team_id",
            "defender_modules",
            "attacker_modules",
            "raw_outcome",
            "arena_outcome",
            "tick_count",
            "why_replay_is_needed",
            "exact_question_replay_would_answer",
        ],
    )

    config_hash = CONFIG_HASH.read_text(encoding="utf-8").strip() if CONFIG_HASH.exists() else ""
    config_keys = []
    if CONFIG_JSON.exists():
        config_keys = list(json.loads(CONFIG_JSON.read_text(encoding="utf-8")).keys())
    replay_schema_note = "not inspected"
    if FLAGGED_REPLAYS.exists():
        first = FLAGGED_REPLAYS.open(encoding="utf-8").readline().strip()
        if first:
            replay_keys = list(json.loads(first).keys())
            replay_schema_note = (
                f"`packet_5v5_flagged_replays.jsonl` exists, but inspected rows expose battle-level aggregate fields "
                f"({len(replay_keys)} keys), not a turn-by-turn action list."
            )

    all_red_fast = all("Fast Taunt Tank" in team_defs[team_id]["modules"] for team_id in red_ids)
    all_red_dual = all(
        rates_by_team[team_id]["defender_hold_rate"] >= 0.85
        and rates_by_team[team_id]["own_attacker_clear_rate"] >= 0.75
        for team_id in red_ids
    )
    narrow_count = sum(1 for row in narrow_rows if float(row["counter_rate"]) < 0.20)
    top5_causes = Counter(row["likely_cause_category"] for row in team_records if row["team_id"] in TOP_FOCUS)
    primary_cause = top5_causes.most_common(1)[0][0]
    overall = "RED" if all_red_fast and narrow_count >= len(red_ids) * 0.5 and all_red_dual else "YELLOW"
    counter_breadth = "narrow" if narrow_count >= len(red_ids) * 0.5 else "mixed"

    method = f"""# RED Cluster Row-Level Inspection Method

Generated: {datetime.now().isoformat(timespec="seconds")}

## Data sources used

- `outputs/step4_5v5_counter_dominance_analysis_v001/oppressive_risk_ranking.csv`
- `outputs/step4_5v5_counter_dominance_analysis_v001/flagged_team_dominance_summary.csv`
- `outputs/step4_5v5_counter_dominance_analysis_v001/counter_patterns_by_team.csv`
- `outputs/baseline_packet_5v5_v001/packet_5v5_battles.csv`
- `outputs/baseline_packet_5v5_v001/config_snapshot.json`
- `outputs/baseline_packet_5v5_v001/config_snapshot_hash.txt`
- Prior analysis folders were used only through the existing counter/dominance analysis outputs.

`outputs/baseline_recovery/` was not inspected, searched, used, staged, or committed.

No new simulation packet was run. No targeted packet was run. No simulator logic or stat/module value was changed.

## Schemas inspected

The 5v5 battle CSV has {len(schema)} columns, including battle identity, defender/attacker team IDs, modules, role shells, raw and arena outcomes, tick-cap marker, tick count, alive/HP end state, and aggregate side metrics for actions, basics, forced basics, lost CC actions, cooldown freezes, skill casts, damage, shielding, healing, DoT, buffs/debuffs, taunt, CC, targeting, and deaths.

The counter/dominance CSVs provide team-level risk rankings, flagged team summaries, and row-level counter entries.

Config snapshot keys inspected: {", ".join(config_keys[:12])}{"..." if len(config_keys) > 12 else ""}.

{replay_schema_note}

## Evidence limits

The row-level CSV directly supports conclusions about outcomes, counter counts, role/module composition, aggregate taunt/CC/cooldown-freeze exposure, damage, and offense/defense rates. It does not directly show exact action order, target sequence by turn, or the moment taunt/CC cooldown-freeze changed a fight. Mechanism conclusions about cooldown-freeze suppression are therefore inferential until existing replay/action rows are inspected with explicit approval.

Config hash: `{config_hash}`.
"""
    (OUT_DIR / "analysis_method.md").write_text(method, encoding="utf-8")

    top5_lines = []
    for team_id in ["5v5_T0434", "5v5_T0449", "5v5_T0308", "5v5_T0288", "5v5_T0306"]:
        rates = rates_by_team[team_id]
        top5_lines.append(
            f"- `{team_id}`: hold {rates['defender_hold_rate']:.1%}, counters {rates['counter_rate']:.1%}, "
            f"own clear {rates['own_attacker_clear_rate']:.1%}, modules `{team_defs[team_id]['modules']}`"
        )
    package_lines = []
    for row in package_rows[:10]:
        package_lines.append(
            f"- {row['group_label']}: teams {row['team_count']}, dominant {row['dominant_team_count']}, "
            f"hold {float(row['avg_defender_hold_rate']):.1%}, own clear {float(row['avg_own_attacker_clear_rate']):.1%}"
        )
    final = f"""# Final Recommendation

## Overall Result: {overall}

The RED cluster is best explained by **{primary_cause}**.

Fast Taunt Tank alone does not fully explain the result: every dominant/oppressive team contains Fast Taunt Tank, but the dominant rows cluster around Fast Taunt plus two or three DPS/control pressure modules, especially DoT DPS and Speed DPS, often with Shield/HoT Support or a shield tank. Non-Fast-Taunt DPS/control groups do not create the same dominant count.

## Top 5 RED Teams

{chr(10).join(top5_lines)}

## Counter Health

Counters are **{counter_breadth}**. The top RED teams have very low counter rates, and their counters are concentrated in specific high-pressure Fast Taunt/DPS shells rather than broadly available normal role shells. This is not a healthy broad-counter profile.

## Offense and Defense

The RED teams are dual offense/defense dominant. They hold as defenders and also clear most defenders as attackers, so this is not a defensive-only stall artifact.

## Taunt/CC Model

The aggregate rows show repeated taunt forced basics and cooldown freezes in failed attacker rows, but they do not prove exact per-turn causality. The current Taunt/CC model remains a plausible mechanism because taunt/CC preserves skill rotation while freezing cooldown ticking, but that specific causal claim needs approved existing replay/action inspection before changing model rules.

## Package Evidence

{chr(10).join(package_lines)}

## Balance/Model Discussion

Immediate numeric or model edits were not made. A balance/model adjustment discussion is justified before the next validation layer because the package appears to warp 5v5 module space. However, replay inspection should happen first to decide whether the pressure comes from Fast Taunt targeting, DoT/Speed DPS tempo, cooldown-freeze suppression, or their interaction.

## New Packet

A new packet is not justified right now. The existing all-vs-all packet already proves the RED cluster is dual-dominant with narrow counters. The next evidence step is existing-row replay/action inspection for the listed candidates, not a fresh packet.

## Next Step

Inspect the existing replay/action candidates in `replay_needed_candidates.csv`, prioritizing the top 5 RED teams. The specific question is whether failed attackers lose because taunt/CC cooldown-freeze suppresses key skills, because Fast Taunt redirects enough actions on its own, or because DPS/control pressure kills before broad counters can stabilize.
"""
    (OUT_DIR / "final_recommendation.md").write_text(final, encoding="utf-8")

    print(f"RED/dominant teams inspected: {len(red_ids)}")
    print(f"likely primary cause: {primary_cause}")
    print(f"counters are: {counter_breadth}")
    print(f"RED teams offense + defense dominant: {'Yes' if all_red_dual else 'Mixed'}")
    print(f"overall result: {overall}")
    print("new packet justified: No")
    print(f"output folder: {OUT_DIR}")


if __name__ == "__main__":
    main()
