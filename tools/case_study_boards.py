"""Case-study publish boards generator (boards + PDF for ArtStation/LinkedIn).

Renders eight 1920x1080 boards into publish_assets/boards/board_0N_*.png and
the same pages into publish_assets/idle_rpg_combat_sim_case_study_boards.pdf.

CONTENT FREEZE: every number and claim on these boards is taken from the
committed CASE_STUDY_PORTFOLIO.md or CASE_STUDY_SIM.md (the master; e.g. the
47.8% / 500-tick cap figures are master E4 values, also printed on the
embedded chart itself) — this script restyles, it never restates. The two
chart PNGs are embedded byte-unchanged from
outputs/case_study_charts_5v5_winrate_tickdist_v001/.

Uses only matplotlib (already in the pinned venv) — no new dependencies.
"""

from __future__ import annotations

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.image as mpimg  # noqa: E402
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.backends.backend_pdf import PdfPages  # noqa: E402
from matplotlib.patches import FancyBboxPatch  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
CHARTS = ROOT / "outputs" / "case_study_charts_5v5_winrate_tickdist_v001"
OUT_DIR = ROOT / "publish_assets" / "boards"
PDF_PATH = ROOT / "publish_assets" / "idle_rpg_combat_sim_case_study_boards.pdf"

BG = "#14181f"
PANEL = "#1d232e"
TEXT = "#e8eaed"
MUTED = "#9aa3ad"
ORANGE = "#d95f0e"
BLUE = "#4d9fd6"
GREEN = "#3fb950"

W, H = 19.2, 10.8  # inches @ 100 dpi -> 1920x1080


def new_board():
    fig = plt.figure(figsize=(W, H), dpi=100)
    fig.patch.set_facecolor(BG)
    return fig


def kicker(fig, text, y=0.915):
    fig.text(0.07, y, text.upper(), color=ORANGE, fontsize=15,
             fontweight="bold", family="DejaVu Sans", ha="left")


def headline(fig, text, y=0.86, size=34):
    fig.text(0.07, y, text, color=TEXT, fontsize=size, fontweight="bold",
             ha="left", va="top", linespacing=1.25)


def body(fig, x, y, text, size=15.5, color=TEXT, ls=1.55, weight="normal"):
    fig.text(x, y, text, color=color, fontsize=size, ha="left", va="top",
             linespacing=ls, fontweight=weight)


def stat(fig, x, y, value, label, vsize=40, color=ORANGE, lsize=13.5):
    fig.text(x, y, value, color=color, fontsize=vsize, fontweight="bold",
             ha="left", va="top")
    fig.text(x, y - 0.075, label, color=MUTED, fontsize=lsize, ha="left",
             va="top", linespacing=1.35)


def footer(fig, n):
    fig.text(0.07, 0.045, "Idle RPG Combat Simulator — systems-design case study",
             color=MUTED, fontsize=11)
    fig.text(0.93, 0.045, f"{n} / 8", color=MUTED, fontsize=11, ha="right")
    fig.add_artist(plt.Line2D([0.07, 0.93], [0.075, 0.075], color="#2a313d",
                              lw=1, transform=fig.transFigure))


def image_card(fig, img_path, rect):
    """White rounded card with the chart PNG inside, byte-unchanged source."""
    x, y, w, h = rect
    card = FancyBboxPatch((x, y), w, h, boxstyle="round,pad=0.008",
                          transform=fig.transFigure, facecolor="white",
                          edgecolor="#39414f", linewidth=1.2, zorder=1)
    fig.add_artist(card)
    pad = 0.010
    ax = fig.add_axes([x + pad, y + pad, w - 2 * pad, h - 2 * pad], zorder=2)
    ax.imshow(mpimg.imread(str(img_path)))
    ax.axis("off")


def board_1():
    fig = new_board()
    fig.text(0.07, 0.60, "Batch-Screening a Numba\nCombat Simulator for\nIdle-RPG Balance",
             color=TEXT, fontsize=52, fontweight="bold", ha="left", va="center",
             linespacing=1.2)
    fig.add_artist(plt.Line2D([0.07, 0.33], [0.40, 0.40], color=ORANGE, lw=4,
                              transform=fig.transFigure))
    body(fig, 0.07, 0.34,
         "A systems-design portfolio case study: a headless, deterministic combat engine\n"
         "and a batch-screening balance pipeline — built to answer one blunt question:\n"
         "do equal-budget teams actually get fair fights?",
         size=18, color=MUTED, ls=1.6)
    body(fig, 0.07, 0.175, "Cody Flanagan", size=20, weight="bold")
    body(fig, 0.07, 0.14,
         "Systems design — implementation executed by AI coding agents under written\n"
         "governance, every decision and gate verdict human-approved.",
         size=13.5, color=MUTED)
    footer(fig, 1)
    return fig


def board_2():
    fig = new_board()
    kicker(fig, "The problem")
    headline(fig, "Three billion battles nobody can playtest")
    stat(fig, 0.07, 0.66, "~40,000", "ordered team pairings today\n(9 placeholder test modules, 1v1–5v5)")
    stat(fig, 0.37, 0.66, "~3,000,000,000", "battles at the 25-module design target\n— playtesting is dead on arrival", color=BLUE)
    stat(fig, 0.07, 0.42, "6 hours", "the project's own hard budget:\nany balancing packet must finish inside it")
    stat(fig, 0.37, 0.42, "82K / 138K", "battles-per-second targets that budget implies\n(team diagnostic's recommended scope / full-pool screening)", color=BLUE)
    body(fig, 0.07, 0.185,
         "Those numbers, not preference, drove the architecture.",
         size=21, weight="bold", color=ORANGE)
    footer(fig, 2)
    return fig


def board_3():
    fig = new_board()
    kicker(fig, "What was built")
    headline(fig, "A deterministic engine wrapped in proof")
    left = ("•  Headless tick-based combat engine, fully deterministic,\n"
            "    compiled with Numba\n\n"
            "•  Two battle loops: full per-unit diagnostics, and a stripped\n"
            "    screening loop for raw throughput\n\n"
            "•  A parity harness locks them together — ~16,000 legal\n"
            "    matchups plus seeded fuzz, exact equality, zero mismatches\n\n"
            "•  The original pure-Python engine was never deleted:\n"
            "    it stays in the repo as a slow trust anchor")
    right = ("•  Broad screening splits the battle space into contiguous\n"
             "    ranges across workers — and refuses incomplete coverage\n\n"
             "•  210-column team-aggregate report on an exact-decimal fold,\n"
             "    byte-identical at any worker count\n\n"
             "•  Per-battle diagnostics in CSV or binary; opt-in flags layer\n"
             "    marks stall suspects as diagnostic signals, not verdicts\n\n"
             "•  One CLI provides the repeat-and-variance benchmarking\n"
             "    harness behind the worker-selection numbers")
    body(fig, 0.07, 0.72, left, size=15)
    body(fig, 0.53, 0.72, right, size=15)
    footer(fig, 3)
    return fig


def board_4():
    fig = new_board()
    kicker(fig, "Finding a dominance problem")
    headline(fig, "All 126 legal 5v5 teams, both roles, one picture", size=30)
    image_card(fig, CHARTS / "winrate_heatmap_5v5.png", (0.06, 0.13, 0.52, 0.64))
    body(fig, 0.63, 0.74,
         "Orange — attacker clears.\nBlue — defender holds by elimination.\n"
         "Gray — battle hits the tick cap unresolved:\nthe stall mass the flags layer exists to chase.",
         size=15.5, ls=1.7)
    stat(fig, 0.63, 0.48, "25 / 25", "top dominance-risk teams contained the same\nmodule: Fast Taunt Tank", vsize=34)
    stat(fig, 0.63, 0.31, "66 teams", "rated dominant or oppressive at baseline", vsize=34, color=BLUE)
    body(fig, 0.63, 0.155,
         "(A placeholder test module, not a shipped hero —\nreal hero kits are future scope.)",
         size=12.5, color=MUTED)
    footer(fig, 4)
    return fig


def board_5():
    fig = new_board()
    kicker(fig, "Verifying the fix")
    headline(fig, "Controlled A/B packets, ~194,000 battles each")
    fig.text(0.5, 0.55, "66  →  36  →  27", color=ORANGE, fontsize=76,
             fontweight="bold", ha="center", va="center")
    fig.text(0.5, 0.43,
             "dominant teams:  original kit  →  1-turn test variant  →  accepted rework",
             color=MUTED, fontsize=16, ha="center")
    stat(fig, 0.18, 0.30, "31% → 40%", "counter availability, measured in the\nFast-Taunt control packets", vsize=30, color=BLUE)
    stat(fig, 0.58, 0.30, "YELLOW", "the recorded verdict — provisional,\ndeliberately not oversold as final balance", vsize=30, color=GREEN)
    footer(fig, 5)
    return fig


def board_6():
    fig = new_board()
    kicker(fig, "The stall reality")
    headline(fig, "Battle length, measured — and disclosed", size=30)
    image_card(fig, CHARTS / "tick_distribution_5v5.png", (0.06, 0.13, 0.55, 0.64))
    stat(fig, 0.66, 0.74, "47.8%", "of 5v5 battles hit the 500-tick cap\nunresolved", vsize=38)
    stat(fig, 0.66, 0.50, "~289", "average ticks for standard mirror matches\nvs a 200-tick design target", vsize=38, color=BLUE)
    body(fig, 0.66, 0.26,
         "The project's own audit ruling: that target\nis established nowhere as authority.\n"
         "Combat length is an open design risk,\nnot a settled verdict.",
         size=14.5, color=MUTED, ls=1.6)
    footer(fig, 6)
    return fig


def board_7():
    fig = new_board()
    kicker(fig, "Speed — measured, not estimated")
    headline(fig, "Same packet, same tick cap, both engines serial")
    stat(fig, 0.07, 0.66, "~200 → ~10,400", "battles per second:\nlegacy pure-Python vs Numba engine", vsize=36)
    stat(fig, 0.55, 0.66, "≈52×", "warm speedup\n(≈20× on total wall clock)", vsize=36, color=BLUE)
    fig.add_artist(plt.Line2D([0.07, 0.93], [0.44, 0.44], color="#2a313d", lw=1,
                              transform=fig.transFigure))
    stat(fig, 0.07, 0.38, "151M battles / ~20 min", "peak screening run: ~125,000 battles/sec,\n24 workers, consumer laptop hardware", vsize=30, color=ORANGE)
    body(fig, 0.55, 0.38,
         "Disclosed, not smoothed over: 13 of ~7,000\nbattles flip winners between old and new\n"
         "engines — all one documented, formally\napproved rule correction the legacy\nengine predates.",
         size=14.5, color=MUTED, ls=1.55)
    footer(fig, 7)
    return fig


def board_8():
    fig = new_board()
    kicker(fig, "Process, honesty & directing AI")
    headline(fig, "Every claim traces to a gate, a log, or a file", size=30)
    left = ("•  Every task ends in a written GREEN / YELLOW / RED verdict;\n"
            "    RED blocks all simulator and balance progress\n\n"
            "•  Correctness explicitly overrides matching old outputs\n\n"
            "•  129 tests across 8 validation suites, green\n\n"
            "•  A silent precision bug (one cell in 26,460) was found,\n"
            "    fixed at a 21% serial-throughput cost — and the earlier\n"
            "    exactness claim retracted on the record")
    right = ("The implementation was executed by AI coding\n"
             "agents under my direction: I supplied the design,\n"
             "the architecture calls, and every accept/reject\n"
             "decision; the agents supplied the code.\n\n"
             "The governance that made that trustworthy is my\n"
             "design — a written operating authority, gate\n"
             "verdicts, logged approvals, and an evidence-folder\n"
             "record.\n\n"
             "Directing and verifying AI execution at that\n"
             "standard is part of what I'm demonstrating here.")
    body(fig, 0.07, 0.70, left, size=14.5)
    body(fig, 0.54, 0.70, right, size=14.5)
    fig.text(0.54, 0.70 + 0.012, "", fontsize=1)  # spacer no-op
    body(fig, 0.07, 0.175,
         "Limitations, from the project's own record: combat length unsettled · the Fast Taunt fix is provisional ·\n"
         "randomness layers deferred · the 151M-battle run proves throughput, not balance.",
         size=13, color=MUTED)
    footer(fig, 8)
    return fig


def main() -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    boards = [
        (board_1, "board_01_title"),
        (board_2, "board_02_problem_scale"),
        (board_3, "board_03_architecture"),
        (board_4, "board_04_dominance_heatmap"),
        (board_5, "board_05_fix_ab_results"),
        (board_6, "board_06_stall_tick_distribution"),
        (board_7, "board_07_speed_measured"),
        (board_8, "board_08_process_honesty_ai"),
    ]
    with PdfPages(str(PDF_PATH)) as pdf:
        for build, name in boards:
            fig = build()
            png = OUT_DIR / f"{name}.png"
            fig.savefig(png, dpi=100, facecolor=fig.get_facecolor())
            pdf.savefig(fig, facecolor=fig.get_facecolor())
            plt.close(fig)
            print(f"wrote {png.relative_to(ROOT)}")
    print(f"wrote {PDF_PATH.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
