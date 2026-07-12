"""Case-study chart generator (CASE_STUDY_SIM.md items E3/E4).

Produces EXACTLY two PNGs into a classified evidence folder:

1. winrate_heatmap_5v5.png  - 126x126 attacker-vs-defender outcome heatmap
   from the E3 screening data (compact_battle_results.csv). Three states,
   matching the arena rules in the data: attacker clear (defender team
   eliminated), defender hold by elimination, defender hold because the
   battle hit the tick cap unresolved (tick_cap_unresolved resolves to the
   defender per the arena rule). Axes are sorted by each team's overall
   win_rate from the runner's own team_summary.csv.

2. tick_distribution_5v5.png - histogram of per-battle tick_count from the
   E4 diagnostic data (packet_5v5_battles.csv), annotated with the tick-cap
   spike measured in this packet and the recorded all-size cap-rate context
   cited in CASE_STUDY_SIM.md E4 (15,309 of 40,185 battles at cap, rate
   0.380963, max_ticks 500).

Read-only over its inputs; stdlib csv + numpy + matplotlib only (no pandas).
"""

from __future__ import annotations

import argparse
import csv
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
from matplotlib.colors import ListedColormap  # noqa: E402
from matplotlib.patches import Patch  # noqa: E402

DEFAULT_SCREENING_DIR = Path("outputs/case_study_screening_evidence_5v5_v001")
DEFAULT_PERBATTLE_DIR = Path("outputs/case_study_perbattle_evidence_5v5_v001")
DEFAULT_OUTPUT_DIR = Path("outputs/case_study_charts_5v5_winrate_tickdist_v001")

# Recorded all-size cap-rate context cited in CASE_STUDY_SIM.md E4
# (outputs/team_aggregate_worker_ladder_09_v001/benchmark_results.md;
#  outputs/exact_pseudo_multiprocessing_validation_v001/).
ALL_SIZE_CAP_ROWS = 15_309
ALL_SIZE_ROWS = 40_185
ALL_SIZE_CAP_RATE = 0.380963
MAX_TICKS = 500

# Heatmap cell states.
ATTACKER_CLEAR = 2
DEFENDER_HOLD_ELIM = 1
DEFENDER_HOLD_CAP = 0


def load_team_order(screening_dir: Path) -> list[str]:
    """Team ids sorted by the runner's own overall win_rate (desc), then id."""
    rows = list(csv.DictReader(open(screening_dir / "team_summary.csv", newline="")))
    rows.sort(key=lambda r: (-float(r["win_rate"]), r["team_id"]))
    return [r["team_id"] for r in rows]


def build_outcome_matrix(screening_dir: Path, order: list[str]) -> np.ndarray:
    index = {tid: i for i, tid in enumerate(order)}
    n = len(order)
    m = np.full((n, n), np.nan)
    with open(screening_dir / "compact_battle_results.csv", newline="") as fh:
        for row in csv.DictReader(fh):
            a = index[row["attacker_team_id"]]
            d = index[row["defender_team_id"]]
            if row["tick_cap_reached"] == "1":
                m[a, d] = DEFENDER_HOLD_CAP
            elif row["arena_outcome"] == "attacker_clear":
                m[a, d] = ATTACKER_CLEAR
            else:
                m[a, d] = DEFENDER_HOLD_ELIM
    return m


def plot_heatmap(matrix: np.ndarray, out_path: Path, source: Path) -> dict:
    counts = {
        "attacker_clear": int((matrix == ATTACKER_CLEAR).sum()),
        "defender_hold_elimination": int((matrix == DEFENDER_HOLD_ELIM).sum()),
        "defender_hold_tick_cap": int((matrix == DEFENDER_HOLD_CAP).sum()),
    }
    cmap = ListedColormap(["#4d4d4d", "#2c7fb8", "#d95f0e"])
    fig, ax = plt.subplots(figsize=(11, 10), dpi=150)
    ax.imshow(matrix, cmap=cmap, vmin=0, vmax=2, interpolation="nearest")
    ax.set_xlabel("defender team (sorted by overall win rate, best first)")
    ax.set_ylabel("attacker team (sorted by overall win rate, best first)")
    ax.set_title(
        "5v5 outcome heatmap - all 126 legal teams, both roles "
        f"({matrix.size:,} ordered matchups)\nsource: {source.as_posix()}"
    )
    step = 10
    ticks = np.arange(0, matrix.shape[0], step)
    ax.set_xticks(ticks)
    ax.set_yticks(ticks)
    ax.legend(
        handles=[
            Patch(color="#d95f0e", label=f"attacker clear ({counts['attacker_clear']:,})"),
            Patch(color="#2c7fb8", label=f"defender hold, elimination ({counts['defender_hold_elimination']:,})"),
            Patch(color="#4d4d4d", label=f"defender hold, unresolved at {MAX_TICKS}-tick cap ({counts['defender_hold_tick_cap']:,})"),
        ],
        loc="upper left",
        bbox_to_anchor=(1.01, 1.0),
        frameon=False,
    )
    fig.tight_layout()
    fig.savefig(out_path, bbox_inches="tight")
    plt.close(fig)
    return counts


def plot_tick_distribution(perbattle_dir: Path, out_path: Path) -> dict:
    src = perbattle_dir / "packet_5v5_battles.csv"
    tick_values: list[int] = []
    capped = 0
    with open(src, newline="") as fh:
        for r in csv.DictReader(fh):
            tick_values.append(int(r["tick_count"]))
            # A battle can resolve by elimination exactly on the final tick,
            # so "at cap" must use the runner's flag, not tick_count == cap.
            if r["tick_cap_reached"] == "1":
                capped += 1
    ticks = np.array(tick_values)
    total = int(ticks.size)
    fig, ax = plt.subplots(figsize=(11, 6), dpi=150)
    ax.hist(ticks, bins=50, range=(0, MAX_TICKS), color="#2c7fb8", edgecolor="white")
    ax.axvline(MAX_TICKS, color="#d95f0e", linestyle="--", linewidth=1.5)
    ax.set_xlabel("battle length (ticks)")
    ax.set_ylabel("battles")
    ax.set_title(
        f"5v5 battle-length distribution - {total:,} battles, max_ticks {MAX_TICKS}\n"
        f"source: {src.as_posix()}"
    )
    ax.annotate(
        (
            f"at cap in this 5v5 packet: {capped:,} of {total:,} "
            f"({capped / total:.1%})\n"
            f"recorded all-size context (1v1-5v5): {ALL_SIZE_CAP_ROWS:,} of "
            f"{ALL_SIZE_ROWS:,} at cap (rate {ALL_SIZE_CAP_RATE})"
        ),
        xy=(MAX_TICKS, 0),
        xycoords=("data", "axes fraction"),
        xytext=(-12, 0.55),
        textcoords=("offset points", "axes fraction"),
        ha="right",
        fontsize=9,
        bbox=dict(boxstyle="round,pad=0.4", facecolor="#fff7e6", edgecolor="#d95f0e"),
    )
    fig.tight_layout()
    fig.savefig(out_path, bbox_inches="tight")
    plt.close(fig)
    return {"battles": total, "at_cap": capped}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--screening-dir", type=Path, default=DEFAULT_SCREENING_DIR)
    parser.add_argument("--perbattle-dir", type=Path, default=DEFAULT_PERBATTLE_DIR)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    args = parser.parse_args()

    args.output_dir.mkdir(parents=True, exist_ok=True)
    order = load_team_order(args.screening_dir)
    matrix = build_outcome_matrix(args.screening_dir, order)
    if np.isnan(matrix).any():
        raise SystemExit("incomplete matchup coverage in compact_battle_results.csv")

    heat_path = args.output_dir / "winrate_heatmap_5v5.png"
    hist_path = args.output_dir / "tick_distribution_5v5.png"
    heat_counts = plot_heatmap(matrix, heat_path, args.screening_dir / "compact_battle_results.csv")
    hist_counts = plot_tick_distribution(args.perbattle_dir, hist_path)

    print(f"wrote {heat_path} cells={matrix.size} {heat_counts}")
    print(f"wrote {hist_path} {hist_counts}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
