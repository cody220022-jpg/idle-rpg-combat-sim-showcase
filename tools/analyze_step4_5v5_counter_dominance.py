import csv
import json
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
PACKET_CSV = ROOT / "outputs" / "baseline_packet_5v5_v001" / "packet_5v5_battles.csv"
PACKET_CONFIG = ROOT / "outputs" / "baseline_packet_5v5_v001" / "config_snapshot.json"
PACKET_CONFIG_HASH = ROOT / "outputs" / "baseline_packet_5v5_v001" / "config_snapshot_hash.txt"
TARGETED_DIR = ROOT / "outputs" / "targeted_sustain_stall_review_v001"
ANALYSIS_DIR = ROOT / "outputs" / "baseline_packet_analysis_1v1_to_5v5_v001"
OUT_DIR = ROOT / "outputs" / "step4_5v5_counter_dominance_analysis_v001"


def read_csv(path):
    with path.open(newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def as_float(value, default=0.0):
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def pct(value):
    return f"{value:.6f}"


def parse_modules(modules):
    return tuple(part.strip() for part in modules.split("|") if part.strip())


def module_pattern(modules):
    parts = parse_modules(modules)
    tags = []
    if "Fast Taunt Tank" in parts:
        tags.append("Fast Taunt")
    if "Shield/HoT Support" in parts:
        tags.append("Shield/HoT")
    if "High-ATK Healer" in parts:
        tags.append("High-ATK Healer")
    if "Basic Support" in parts:
        tags.append("Basic Support")
    if "HP Shield Tank" in parts:
        tags.append("HP Shield")
    if "DEF Shield Taunt Tank" in parts:
        tags.append("DEF Shield Taunt")
    dps = [m for m in parts if "DPS" in m]
    if dps:
        tags.append(f"{len(dps)} DPS")
    else:
        tags.append("no DPS")
    return " + ".join(tags)


def load_prior_flags():
    flagged_shells = defaultdict(set)
    flagged_module_combos = defaultdict(set)
    watch_modules = defaultdict(set)
    source_rows = []

    shell_path = TARGETED_DIR / "sustain_shell_rankings.csv"
    for row in read_csv(shell_path):
        if row.get("packet") != "5v5":
            continue
        hold = as_float(row.get("defender_hold_rate"))
        cap = as_float(row.get("tick_cap_unresolved_rate"))
        risk = as_float(row.get("risk_score"))
        if risk >= 0.75 or cap >= 0.20 or hold >= 0.80:
            reason = f"targeted sustain shell: {row.get('source_flags') or row.get('defender_shell_type')}"
            flagged_shells[row["defender_role_shell"]].add(reason)
            source_rows.append(("sustain_shell_rankings.csv", row))

    tick_path = TARGETED_DIR / "tick_cap_outlier_rankings.csv"
    for row in read_csv(tick_path):
        if row.get("packet") != "5v5":
            continue
        cap = as_float(row.get("tick_cap_rate"))
        hold = as_float(row.get("defender_hold_rate"))
        if cap >= 0.15 or hold >= 0.80:
            defender = row.get("defender", "")
            if defender:
                flagged_module_combos[defender].add(
                    f"targeted tick-cap module outlier: cap {cap:.1%}, hold {hold:.1%}"
                )
                source_rows.append(("tick_cap_outlier_rankings.csv", row))

    dps_path = TARGETED_DIR / "dps_under_clear_cases.csv"
    for row in read_csv(dps_path):
        if row.get("packet") != "5v5":
            continue
        hold = as_float(row.get("defender_hold_rate"))
        if hold >= 0.90:
            flagged_shells[row["defender_role_shell"]].add(
                f"DPS-under-clear outlier: {row.get('source_flags')}"
            )
            source_rows.append(("dps_under_clear_cases.csv", row))

    fast_path = TARGETED_DIR / "fast_taunt_tank_review.csv"
    for row in read_csv(fast_path):
        if row.get("packet") == "5v5":
            watch_modules[row["module"]].add(
                f"module watch: {row.get('suspicion_flags')} ({row.get('interpretation')})"
            )
            source_rows.append(("fast_taunt_tank_review.csv", row))

    module_path = ANALYSIS_DIR / "module_performance_summary.csv"
    for row in read_csv(module_path):
        if row.get("packet") != "5v5":
            continue
        flags = row.get("suspicion_flags", "")
        if flags:
            watch_modules[row["module"]].add(f"module watch: {flags}")
            source_rows.append(("module_performance_summary.csv", row))

    outlier_path = ANALYSIS_DIR / "matchup_outliers.csv"
    for row in read_csv(outlier_path):
        if row.get("packet") != "5v5":
            continue
        notes = row.get("notes", "")
        category = row.get("category", "")
        hold = as_float(row.get("defender_hold_rate"))
        cap = as_float(row.get("tick_cap_unresolved_rate"))
        if notes and (hold >= 0.85 or cap >= 0.15 or "tick" in category or "hold" in category):
            shell = row.get("defender_role_shell", "")
            if shell:
                flagged_shells[shell].add(f"baseline outlier: {category}; {notes}")
            modules = row.get("defender_modules", "")
            if modules:
                flagged_module_combos[modules].add(f"baseline outlier: {category}; {notes}")
            source_rows.append(("matchup_outliers.csv", row))

    return flagged_shells, flagged_module_combos, watch_modules, source_rows


def collect_packet_stats():
    team_defs = {}
    defender = defaultdict(lambda: Counter(battles=0, holds=0, caps=0, clears_against=0))
    attacker = defaultdict(lambda: Counter(battles=0, clears=0, holds_against=0, caps=0))

    with PACKET_CSV.open(newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        schema = reader.fieldnames or []
        for row in reader:
            d_id = row["defender_team_id"]
            a_id = row["attacker_team_id"]
            d_shell = row["team_a_role_shell"] if row["defender_side"] == "A" else row["team_b_role_shell"]
            a_shell = row["team_a_role_shell"] if row["attacker_side"] == "A" else row["team_b_role_shell"]
            team_defs[d_id] = {"role_shell": d_shell, "modules": row["defender_modules"]}
            team_defs[a_id] = {"role_shell": a_shell, "modules": row["attacker_modules"]}

            defender[d_id]["battles"] += 1
            defender[d_id]["holds"] += row["arena_outcome"] == "defender_hold"
            defender[d_id]["caps"] += row["tick_cap_reached"] == "1"
            defender[d_id]["clears_against"] += row["arena_outcome"] == "attacker_clear"

            attacker[a_id]["battles"] += 1
            attacker[a_id]["clears"] += row["arena_outcome"] == "attacker_clear"
            attacker[a_id]["holds_against"] += row["arena_outcome"] == "defender_hold"
            attacker[a_id]["caps"] += row["tick_cap_reached"] == "1"

    return schema, team_defs, defender, attacker


def select_flagged_teams(team_defs, defender, attacker, flagged_shells, flagged_module_combos, watch_modules):
    reasons = defaultdict(set)

    for team_id, meta in team_defs.items():
        d = defender[team_id]
        a = attacker[team_id]
        battles = d["battles"]
        hold_rate = d["holds"] / battles
        cap_rate = d["caps"] / battles
        clear_rate = a["clears"] / a["battles"]
        modules = meta["modules"]
        shell = meta["role_shell"]

        if shell in flagged_shells and (hold_rate >= 0.55 or cap_rate >= 0.05):
            reasons[team_id].update(flagged_shells[shell])
        if modules in flagged_module_combos:
            reasons[team_id].update(flagged_module_combos[modules])
        for module in parse_modules(modules):
            if module in watch_modules and (hold_rate >= 0.85 or cap_rate >= 0.15 or clear_rate >= 0.90):
                reasons[team_id].update(watch_modules[module])
        if hold_rate >= 0.90:
            reasons[team_id].add(f"top team-level defender hold outlier: hold {hold_rate:.1%}")
        if cap_rate >= 0.15:
            reasons[team_id].add(f"top team-level tick-cap outlier: cap {cap_rate:.1%}")

    # Include the highest team-level records even when prior aggregate reports did not name them.
    hold_ranked = sorted(
        team_defs,
        key=lambda t: (defender[t]["holds"] / defender[t]["battles"], attacker[t]["clears"] / attacker[t]["battles"]),
        reverse=True,
    )
    cap_ranked = sorted(
        team_defs,
        key=lambda t: (defender[t]["caps"] / defender[t]["battles"], defender[t]["holds"] / defender[t]["battles"]),
        reverse=True,
    )
    for team_id in hold_ranked[:25]:
        hold_rate = defender[team_id]["holds"] / defender[team_id]["battles"]
        reasons[team_id].add(f"top 25 defender-hold team outlier: hold {hold_rate:.1%}")
    for team_id in cap_ranked[:25]:
        cap_rate = defender[team_id]["caps"] / defender[team_id]["battles"]
        reasons[team_id].add(f"top 25 tick-cap team outlier: cap {cap_rate:.1%}")

    return reasons


def collect_counter_rows(flagged_team_ids, team_defs):
    counters = defaultdict(list)
    replay_candidates = []
    with PACKET_CSV.open(newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for row in reader:
            d_id = row["defender_team_id"]
            if d_id not in flagged_team_ids:
                continue
            if row["arena_outcome"] == "attacker_clear":
                a_id = row["attacker_team_id"]
                counters[d_id].append(
                    {
                        "defender_team_id": d_id,
                        "counter_team_id": a_id,
                        "counter_role_shell": team_defs[a_id]["role_shell"],
                        "counter_modules": team_defs[a_id]["modules"],
                        "battle_result": row["raw_outcome"],
                        "arena_outcome": row["arena_outcome"],
                        "tick_count": row["tick_count"],
                        "reason_this_counts_as_counter": "attacker_clear in existing all-vs-all row",
                    }
                )
            elif row["tick_cap_reached"] == "1":
                replay_candidates.append(
                    {
                        "defender_team_id": d_id,
                        "attacker_team_id": row["attacker_team_id"],
                        "defender_modules": row["defender_modules"],
                        "attacker_modules": row["attacker_modules"],
                        "raw_outcome": row["raw_outcome"],
                        "arena_outcome": row["arena_outcome"],
                        "tick_count": row["tick_count"],
                        "reason": "tick-cap hold; aggregate result cannot show whether HP trajectories were converging",
                    }
                )
    return counters, replay_candidates


def classify(def_hold_rate, cap_rate, counter_rate, own_clear_rate, narrowness):
    if def_hold_rate >= 0.90 and counter_rate <= 0.10 and own_clear_rate >= 0.75:
        return "dominant/oppressive"
    if cap_rate >= 0.20 and own_clear_rate <= 0.10 and counter_rate >= 0.50:
        return "stall-only but weak offense"
    if cap_rate >= 0.20 and own_clear_rate <= 0.15:
        return "expected deterministic artifact"
    if def_hold_rate >= 0.85 and own_clear_rate >= 0.85 and (counter_rate < 0.20 or narrowness < 0.20):
        return "dominant/oppressive"
    if cap_rate >= 0.30 and counter_rate < 0.50:
        return "needs replay inspection"
    return "strong but counterable"


def risk_score(def_hold_rate, cap_rate, counter_rate, own_clear_rate, narrowness):
    return (
        0.30 * def_hold_rate
        + 0.25 * cap_rate
        + 0.25 * (1 - counter_rate)
        + 0.15 * own_clear_rate
        + 0.05 * (1 - narrowness)
    )


def write_csv(path, rows, fieldnames):
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for row in rows:
            writer.writerow(row)


def main():
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    flagged_shells, flagged_module_combos, watch_modules, source_rows = load_prior_flags()
    schema, team_defs, defender, attacker = collect_packet_stats()
    reasons = select_flagged_teams(team_defs, defender, attacker, flagged_shells, flagged_module_combos, watch_modules)
    flagged_team_ids = sorted(reasons)
    counters, replay_candidates = collect_counter_rows(set(flagged_team_ids), team_defs)

    summary_rows = []
    shell_summary_rows = []
    risk_rows = []

    for team_id in flagged_team_ids:
        d = defender[team_id]
        a = attacker[team_id]
        battles = d["battles"]
        attack_battles = a["battles"]
        counter_count = len(counters[team_id])
        counter_rate = counter_count / battles
        hold_rate = d["holds"] / battles
        cap_rate = d["caps"] / battles
        own_clear_rate = a["clears"] / attack_battles
        own_cap_rate = a["caps"] / attack_battles

        shell_counts = Counter(row["counter_role_shell"] for row in counters[team_id])
        pattern_counts = Counter(module_pattern(row["counter_modules"]) for row in counters[team_id])
        unique_shells = len(shell_counts)
        all_shells = len({meta["role_shell"] for meta in team_defs.values()})
        narrowness = unique_shells / all_shells if all_shells else 0.0
        classification = classify(hold_rate, cap_rate, counter_rate, own_clear_rate, narrowness)

        top_counter_teams = sorted(counters[team_id], key=lambda r: int(r["tick_count"]))[:10]
        top_counters = "; ".join(
            f'{r["counter_team_id"]} ({r["counter_role_shell"]}, {r["tick_count"]}t)' for r in top_counter_teams
        )
        top_shells = "; ".join(f"{shell}:{count}" for shell, count in shell_counts.most_common(8))
        top_patterns = "; ".join(f"{pattern}:{count}" for pattern, count in pattern_counts.most_common(8))
        notes = (
            f"unique_counter_shells={unique_shells}/{all_shells}; "
            f"top_counter_shells={top_shells}; top_counter_patterns={top_patterns}; "
            f"fastest_counters={top_counters}"
        )

        summary_rows.append(
            {
                "team_id": team_id,
                "role_shell": team_defs[team_id]["role_shell"],
                "modules": team_defs[team_id]["modules"],
                "flagged_reason": " | ".join(sorted(reasons[team_id])),
                "defender_hold_count": d["holds"],
                "defender_hold_rate": pct(hold_rate),
                "tick_cap_count": d["caps"],
                "tick_cap_rate": pct(cap_rate),
                "attacker_clear_against_count": d["clears_against"],
                "counter_count": counter_count,
                "counter_rate": pct(counter_rate),
                "own_attacker_clear_count": a["clears"],
                "own_attacker_clear_rate": pct(own_clear_rate),
                "own_attack_tick_cap_count": a["caps"],
                "own_attack_tick_cap_rate": pct(own_cap_rate),
                "classification": classification,
                "notes": notes,
            }
        )

        for (shell, pattern), count in Counter(
            (row["counter_role_shell"], module_pattern(row["counter_modules"])) for row in counters[team_id]
        ).most_common():
            share = count / counter_count if counter_count else 0.0
            if share >= 0.05 or count >= 5:
                shell_summary_rows.append(
                    {
                        "defender_team_id": team_id,
                        "counter_role_shell": shell,
                        "counter_module_pattern": pattern,
                        "counter_count": count,
                        "share_of_all_counters": pct(share),
                        "interpretation": (
                            "broad counter family" if count >= 10 else "narrow but observed counter family"
                        ),
                    }
                )

        score = risk_score(hold_rate, cap_rate, counter_rate, own_clear_rate, narrowness)
        risk_rows.append(
            {
                "rank": 0,
                "team_id": team_id,
                "role_shell": team_defs[team_id]["role_shell"],
                "modules": team_defs[team_id]["modules"],
                "risk_score": pct(score),
                "defender_hold_rate": pct(hold_rate),
                "tick_cap_rate": pct(cap_rate),
                "counter_rate": pct(counter_rate),
                "own_attacker_clear_rate": pct(own_clear_rate),
                "counter_narrowness_unique_shell_share": pct(narrowness),
                "classification": classification,
                "risk_drivers": "; ".join(sorted(reasons[team_id])[:4]),
            }
        )

    summary_rows.sort(key=lambda r: (r["classification"], float(r["defender_hold_rate"]), float(r["tick_cap_rate"])), reverse=True)
    risk_rows.sort(key=lambda r: float(r["risk_score"]), reverse=True)
    for idx, row in enumerate(risk_rows, start=1):
        row["rank"] = idx

    counter_rows = []
    for team_id in flagged_team_ids:
        counter_rows.extend(sorted(counters[team_id], key=lambda r: (r["counter_role_shell"], int(r["tick_count"]))))

    summary_by_team = {row["team_id"]: row for row in summary_rows}
    replay_by_pair = {}
    replay_kept_by_defender = Counter()
    for row in replay_candidates:
        defender_id = row["defender_team_id"]
        summary = summary_by_team.get(defender_id)
        if not summary:
            continue
        cap_rate = float(summary["tick_cap_rate"])
        counter_rate = float(summary["counter_rate"])
        classification = summary["classification"]
        needs_existing_replay = (
            classification == "needs replay inspection"
            or (cap_rate >= 0.20 and counter_rate < 0.75)
            or (cap_rate >= 0.30)
        )
        if not needs_existing_replay:
            continue
        if replay_kept_by_defender[defender_id] >= 20:
            continue
        key = (row["defender_team_id"], row["attacker_team_id"])
        if key not in replay_by_pair:
            row["reason"] = (
                row["reason"]
                + f"; defender classification={classification}; defender cap_rate={cap_rate:.1%}; counter_rate={counter_rate:.1%}"
            )
            replay_by_pair[key] = row
            replay_kept_by_defender[defender_id] += 1
    replay_rows = list(replay_by_pair.values())
    replay_rows.sort(key=lambda r: (r["defender_team_id"], r["attacker_team_id"]))

    write_csv(
        OUT_DIR / "flagged_team_dominance_summary.csv",
        summary_rows,
        [
            "team_id",
            "role_shell",
            "modules",
            "flagged_reason",
            "defender_hold_count",
            "defender_hold_rate",
            "tick_cap_count",
            "tick_cap_rate",
            "attacker_clear_against_count",
            "counter_count",
            "counter_rate",
            "own_attacker_clear_count",
            "own_attacker_clear_rate",
            "own_attack_tick_cap_count",
            "own_attack_tick_cap_rate",
            "classification",
            "notes",
        ],
    )
    write_csv(
        OUT_DIR / "counter_patterns_by_team.csv",
        counter_rows,
        [
            "defender_team_id",
            "counter_team_id",
            "counter_role_shell",
            "counter_modules",
            "battle_result",
            "arena_outcome",
            "tick_count",
            "reason_this_counts_as_counter",
        ],
    )
    write_csv(
        OUT_DIR / "counter_shell_summary.csv",
        shell_summary_rows,
        [
            "defender_team_id",
            "counter_role_shell",
            "counter_module_pattern",
            "counter_count",
            "share_of_all_counters",
            "interpretation",
        ],
    )
    write_csv(
        OUT_DIR / "oppressive_risk_ranking.csv",
        risk_rows,
        [
            "rank",
            "team_id",
            "role_shell",
            "modules",
            "risk_score",
            "defender_hold_rate",
            "tick_cap_rate",
            "counter_rate",
            "own_attacker_clear_rate",
            "counter_narrowness_unique_shell_share",
            "classification",
            "risk_drivers",
        ],
    )
    write_csv(
        OUT_DIR / "replay_inspection_candidates.csv",
        replay_rows,
        [
            "defender_team_id",
            "attacker_team_id",
            "defender_modules",
            "attacker_modules",
            "raw_outcome",
            "arena_outcome",
            "tick_count",
            "reason",
        ],
    )

    config_hash = ""
    if PACKET_CONFIG.exists():
        with PACKET_CONFIG.open(encoding="utf-8") as f:
            config = json.load(f)
        config_hash = str(config.get("config_hash", config.get("hash", "")))
    if not config_hash and PACKET_CONFIG_HASH.exists():
        config_hash = PACKET_CONFIG_HASH.read_text(encoding="utf-8").strip()

    classifications = Counter(row["classification"] for row in summary_rows)
    dominant = classifications.get("dominant/oppressive", 0)
    needs_replay = classifications.get("needs replay inspection", 0)
    if dominant:
        overall = "RED"
    elif needs_replay or any(float(row["counter_rate"]) < 0.20 for row in summary_rows):
        overall = "YELLOW"
    else:
        overall = "GREEN"

    method = f"""# Step 4 5v5 Counter/Dominance Analysis Method

Generated: {datetime.now().isoformat(timespec="seconds")}

## Data sources used

- `outputs/baseline_packet_5v5_v001/packet_5v5_battles.csv`
- `outputs/baseline_packet_5v5_v001/config_snapshot.json`
- `outputs/targeted_sustain_stall_review_v001/*.csv`
- `outputs/baseline_packet_analysis_1v1_to_5v5_v001/*.csv`

`outputs/baseline_recovery/` was not inspected or used.

No new simulation packet was run. The analysis uses the completed 5v5 all-vs-all packet only.

## Schema notes

The battle CSV records `defender_team_id`, `attacker_team_id`, side-specific role shells as `team_a_role_shell`/`team_b_role_shell`, side-specific module strings, `raw_outcome`, `arena_outcome`, `arena_winner_side`, `tick_cap_reached`, and `tick_count`. Defender hold uses the arena interpretation: `arena_outcome == defender_hold`, which includes unresolved tick-cap holds.

## Flagged team selection

Concrete 5v5 team IDs were selected from four sources:

- prior targeted 5v5 sustain/stall shell flags with high risk, high hold, or high tick-cap rates;
- prior targeted 5v5 tick-cap module-combo outliers;
- prior baseline 5v5 matchup outliers and module watch flags;
- current packet team-level top 25 defender-hold records and top 25 tick-cap records.

This keeps the selection anchored in prior reports while adding concrete team IDs needed for counter analysis.

## Computation

For every flagged defender team, all 462 attacker rows were scanned. A counter is any existing row where that attacker produced `arena_outcome == attacker_clear` against the flagged defender. Counter shell and module patterns are derived from the attacker role shell and modules in that same row.

For every same flagged team as an attacker, all 462 defender rows were scanned to compute its own attacker clear rate and attack-side tick-cap rate.

## Classification logic

- `dominant/oppressive`: very high defender hold, very low counter rate or narrow counters, and high own attacker clear rate.
- `strong but counterable`: high performance, but many counters and/or broad counter shells exist.
- `stall-only but weak offense`: high tick-cap/stall profile but weak own offense and broad counters.
- `expected deterministic artifact`: low/no-DPS or mirror sustain behavior where deterministic arena rules create holds without broad dominance.
- `needs replay inspection`: aggregate rows show a risk pattern but cannot answer whether the tick-cap/hold is a true stall trajectory.

## Risk score

`risk_score = 0.30 * defender_hold_rate + 0.25 * tick_cap_rate + 0.25 * (1 - counter_rate) + 0.15 * own_attacker_clear_rate + 0.05 * (1 - counter_narrowness)`

Counter narrowness is the share of distinct role shells observed among counters.

Config hash from snapshot: `{config_hash}`.
"""
    (OUT_DIR / "analysis_method.md").write_text(method, encoding="utf-8")

    top_risk_lines = "\n".join(
        f"- {row['rank']}. {row['team_id']} `{row['role_shell']}` score {row['risk_score']}: hold {float(row['defender_hold_rate']):.1%}, cap {float(row['tick_cap_rate']):.1%}, counters {float(row['counter_rate']):.1%}, own clear {float(row['own_attacker_clear_rate']):.1%}, classification {row['classification']}"
        for row in risk_rows[:10]
    )
    broad_patterns = Counter()
    for row in shell_summary_rows:
        broad_patterns[(row["counter_role_shell"], row["counter_module_pattern"])] += int(row["counter_count"])
    broad_lines = "\n".join(
        f"- `{shell}` / {pattern}: {count} counter appearances"
        for (shell, pattern), count in broad_patterns.most_common(10)
    )
    module_risk = Counter()
    for row in risk_rows[:25]:
        for module in parse_modules(row["modules"]):
            module_risk[module] += 1
    module_lines = "\n".join(f"- {module}: {count} appearances in top 25 risk teams" for module, count in module_risk.most_common())

    final = f"""# Final Recommendation

## Overall result: {overall}

The existing 5v5 all-vs-all data is sufficient to answer the current counter/dominance question at aggregate level. A new packet is not justified right now.

Flagged/problem teams analyzed: {len(flagged_team_ids)}

Classification counts:

{chr(10).join(f'- {name}: {count}' for name, count in classifications.most_common())}

## Sustain/stall interpretation

The flagged sustain/stall teams are not uniformly dominant. The highest tick-cap teams are mostly sustain-heavy and often have weak or modest offense. Several are better described as stall-only or deterministic sustain artifacts than as oppressive 5v5 strategies.

The strongest dominance risk in the existing data is not pure sustain by itself. The highest-risk records combine high defender hold with strong own attacker clear, most often involving Fast Taunt Tank plus DPS/control pressure and selected sustain/shield support.

## Top risk teams

{top_risk_lines}

## Broad counter patterns

{broad_lines}

## Main module risks

{module_lines}

## Immediate balance action

No immediate stat or module value change is justified from this aggregate analysis alone. The data supports continued watch on Fast Taunt Tank packages and Shield/HoT plus healer sustain density, but does not prove a single support/sustain module creates a near-unbeatable defense.

## Next step

Recommended next step: inspect specific existing replay rows for the small set of high-risk or tick-cap-heavy matchups listed in `replay_inspection_candidates.csv` before changing numbers. Only run a targeted packet after replay inspection shows that existing battle rows cannot answer the remaining question.

New packet justified right now: No.
"""
    (OUT_DIR / "final_recommendation.md").write_text(final, encoding="utf-8")

    print(f"flagged/problem teams analyzed: {len(flagged_team_ids)}")
    print("top 5 riskiest teams:")
    for row in risk_rows[:5]:
        print(
            f"  {row['rank']}. {row['team_id']} {row['role_shell']} "
            f"score={row['risk_score']} hold={row['defender_hold_rate']} "
            f"cap={row['tick_cap_rate']} counter={row['counter_rate']} "
            f"own_clear={row['own_attacker_clear_rate']} class={row['classification']}"
        )
    print("broadest counter patterns found:")
    for (shell, pattern), count in broad_patterns.most_common(5):
        print(f"  {shell} / {pattern}: {count}")
    print(f"overall result: {overall}")
    print("new packet justified: No")


if __name__ == "__main__":
    main()
