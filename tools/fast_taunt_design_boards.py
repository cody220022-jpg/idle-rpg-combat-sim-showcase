"""Fast Taunt rework design-judgment boards (companion portfolio piece).

Six 1920x1080 boards into publish_assets/fast_taunt_boards/ plus a LinkedIn
PDF. Palette is Cody's brand: black / bright blood red / white / bright blue
(red = the problem/before, blue = the fix/after). No orange anywhere.

CONTENT: numbers and kit specs are frozen to the repo record —
outputs/step4_5v5_counter_dominance_analysis_v001/ (66 dominant, 25/25),
outputs/step4_5v5_fast_taunt_1turn_control_analysis_v001/ (36),
outputs/step4_5v5_fast_taunt_rework_control_analysis_v001/ (27; rate trail),
outputs/step4_fast_taunt_rework_source_update_v001/update_report.md and
commit 32f55bb (kit before/after). Design INTENT quotes are Cody's own
words (2026-07-12), lightly cleaned for print.
"""

from __future__ import annotations

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.backends.backend_pdf import PdfPages  # noqa: E402
from matplotlib.patches import FancyBboxPatch  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = ROOT / "publish_assets" / "fast_taunt_boards"
PDF_PATH = ROOT / "publish_assets" / "fast_taunt_design_boards.pdf"

BLACK = "#0a0a0c"
RED = "#d40000"
WHITE = "#f2f2f2"
BLUE = "#1e90ff"
MUTED = "#8f9499"
CARD = "#141418"

W, H = 19.2, 10.8


def new_board():
    fig = plt.figure(figsize=(W, H), dpi=100)
    fig.patch.set_facecolor(BLACK)
    return fig


def tag(fig, text, y=0.90):
    """Red block tag header - business-card style, not a hairline."""
    fig.text(0.062, y, f"  {text.upper()}  ", color=WHITE, fontsize=14,
             fontweight="bold", ha="left", va="center",
             bbox=dict(boxstyle="square,pad=0.55", facecolor=RED, edgecolor="none"))


def headline(fig, text, y=0.82, size=34, color=WHITE):
    fig.text(0.062, y, text, color=color, fontsize=size, fontweight="bold",
             ha="left", va="top", linespacing=1.25)


def body(fig, x, y, text, size=15.5, color=WHITE, ls=1.55, weight="normal"):
    fig.text(x, y, text, color=color, fontsize=size, ha="left", va="top",
             linespacing=ls, fontweight=weight)


def quote(fig, x, y, text, size=17, bar_h=0.16):
    fig.add_artist(plt.Rectangle((x - 0.014, y - (bar_h - 0.005)), 0.006, bar_h,
                                 color=RED, transform=fig.transFigure))
    fig.text(x, y, text, color=WHITE, fontsize=size, ha="left", va="top",
             linespacing=1.6, style="italic")


def stat(fig, x, y, value, label, vsize=40, color=RED, lsize=13.5):
    fig.text(x, y, value, color=color, fontsize=vsize, fontweight="bold",
             ha="left", va="top")
    fig.text(x, y - 0.078, label, color=MUTED, fontsize=lsize, ha="left",
             va="top", linespacing=1.35)


def skill_card(fig, x, y, w, h, name, lines, accent):
    box = FancyBboxPatch((x, y), w, h, boxstyle="round,pad=0.006",
                         transform=fig.transFigure, facecolor=CARD,
                         edgecolor=accent, linewidth=2.0)
    fig.add_artist(box)
    fig.text(x + 0.014, y + h - 0.035, name, color=accent, fontsize=14.5,
             fontweight="bold", ha="left", va="top")
    fig.text(x + 0.014, y + h - 0.085, lines, color=WHITE, fontsize=12.5,
             ha="left", va="top", linespacing=1.45)


def footer(fig, n):
    fig.text(0.062, 0.045, "Fast Taunt Rework — a balance design case study · Cody Flanagan",
             color=MUTED, fontsize=11)
    fig.text(0.938, 0.045, f"{n} / 6", color=MUTED, fontsize=11, ha="right")


def board_1():
    fig = new_board()
    fig.text(0.062, 0.62, "Designing the\nFast Taunt Rework",
             color=WHITE, fontsize=58, fontweight="bold", ha="left",
             va="center", linespacing=1.15)
    fig.add_artist(plt.Rectangle((0.065, 0.40), 0.22, 0.018, color=RED,
                                 transform=fig.transFigure))
    body(fig, 0.062, 0.34, "Counterplay by the numbers.", size=24, color=BLUE,
         weight="bold")
    body(fig, 0.062, 0.25,
         "One placeholder tank kit sat in every top dominance-risk team my\n"
         "simulator found. This is how — and why — I rebuilt it.",
         size=16, color=MUTED)
    body(fig, 0.062, 0.14, "Cody Flanagan — systems design", size=15, weight="bold")
    footer(fig, 1)
    return fig


def board_2():
    fig = new_board()
    tag(fig, "The problem")
    headline(fig, "66 dominant teams. One common denominator.")
    stat(fig, 0.062, 0.66, "25 / 25", "top dominance-risk teams contained\nFast Taunt Tank", vsize=42)
    stat(fig, 0.35, 0.66, "66", "teams rated dominant or oppressive\nin 5v5 screening", vsize=42)
    body(fig, 0.62, 0.66,
         "\"Dominant\" was a measured bar, not a feeling:\n"
         "hold rate ≥ 90%, counters ≤ 10%, own\n"
         "clear rate ≥ 75% — across every legal 5v5\n"
         "matchup, both roles.",
         size=14.5, color=MUTED)
    quote(fig, 0.075, 0.36,
          "Other teams were locked out — they barely got to act. The only 'counter'\n"
          "was running Fast Taunt yourself. A mirror isn't a counter.")
    footer(fig, 2)
    return fig


def board_3():
    fig = new_board()
    tag(fig, "The kit, before")
    headline(fig, "The Ultimate was the lockout engine", size=30)
    skill_card(fig, 0.062, 0.42, 0.26, 0.30, "S1 — TAUNT STRIKE",
               "120% single-target damage\nTargets highest-ATK enemy\nApplies taunt, 2 turns", RED)
    skill_card(fig, 0.345, 0.42, 0.26, 0.30, "S2 — PARTIAL AOE + DEF DEBUFF",
               "120% partial-AoE damage\nDefault targeting\nDEF debuff — no taunt at all", RED)
    skill_card(fig, 0.628, 0.42, 0.30, 0.30, "ULT — TEAM TAUNT  ⚠",
               "Zero damage\nTaunts EVERY enemy\n2 turns, cooldowns frozen\n= the whole enemy team locked out", RED)
    body(fig, 0.062, 0.30,
         "A taunted unit attacks the taunter and its cooldowns freeze. One button put the entire\n"
         "enemy team in that state for two of their turns — while the Fast Taunt package's damage\n"
         "dealers worked uncontested.",
         size=15.5)
    footer(fig, 3)
    return fig


def board_4():
    fig = new_board()
    tag(fig, "The cheap knob first")
    headline(fig, "1-turn taunts: better numbers, worse game", size=30)
    stat(fig, 0.062, 0.64, "66 → 36", "dominant teams after cutting ALL taunt\ndurations from 2 turns to 1", vsize=40, color=BLUE)
    stat(fig, 0.35, 0.64, "31% → 38%", "counter availability — real progress,\nmeasured on ~194,000-battle A/B packets", vsize=40, color=BLUE)
    quote(fig, 0.075, 0.40,
          "It made taunt too cheap. The team-wide taunt was still great — but single\n"
          "taunts became meh. I wanted taunt to matter. Even single taunts.")
    body(fig, 0.062, 0.175,
         "The duration test nerfed the lockout AND the kit's identity in the same stroke. The measurable\n"
         "fix isn't automatically the right fix — the numbers improved, the design got worse.",
         size=15.5, color=MUTED)
    footer(fig, 4)
    return fig


def board_5():
    fig = new_board()
    tag(fig, "The rework — a trade")
    headline(fig, "Kill the lockout. Keep taunt brutal.", size=30)
    skill_card(fig, 0.062, 0.42, 0.26, 0.30, "S1 — TAUNT STRIKE (kept)",
               "120% single-target damage\nHighest-ATK enemy\nTaunt, 2 turns — still brutal", BLUE)
    skill_card(fig, 0.345, 0.42, 0.26, 0.30, "S2 — FASTEST-ENEMY TAUNT",
               "120% single-target damage\nTargets highest-SPEED enemy\nTaunt, 2 turns — new taunt", BLUE)
    skill_card(fig, 0.628, 0.42, 0.30, 0.30, "ULT — FULL AOE + DEF DEBUFF",
               "120% full-AoE damage\nDEF debuff, 5 ticks\nNO taunt — the lockout is gone\nStill hits like an ultimate", BLUE)
    body(fig, 0.062, 0.30,
         "Something had to give: the 2-turn duration stayed — singles kept their punch — and the\n"
         "team-wide taunt died instead. S2 gained a second single taunt aimed at speed, so taunts can\n"
         "drag ANY role into the fight, not just the biggest attacker. The Ultimate got damage and a\n"
         "debuff back, because it still had to feel like an ultimate.",
         size=15.5)
    footer(fig, 5)
    return fig


def board_6():
    fig = new_board()
    tag(fig, "The verdict")
    fig.text(0.5, 0.62, "66  →  36  →  27", color=RED, fontsize=72,
             fontweight="bold", ha="center", va="center")
    fig.text(0.5, 0.50,
             "dominant teams:  original kit  →  1-turn test  →  accepted rework  ·  ~194,000-battle controlled A/B packets each",
             color=MUTED, fontsize=14.5, ha="center")
    stat(fig, 0.10, 0.38, "31% → 40%", "counter availability against\nFast-Taunt teams", vsize=34, color=BLUE)
    stat(fig, 0.40, 0.38, "69% → 60%", "average defender hold rate\nfor Fast-Taunt teams", vsize=34, color=BLUE)
    stat(fig, 0.70, 0.38, "YELLOW", "the recorded verdict — provisional on\npurpose; 27 packages still on watch", vsize=34, color=RED)
    quote(fig, 0.075, 0.19,
          "Counterplay surfaced, period. Taunt still matters.", bar_h=0.055)
    footer(fig, 6)
    return fig


def main() -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    boards = [
        (board_1, "ft_board_01_title"),
        (board_2, "ft_board_02_problem"),
        (board_3, "ft_board_03_kit_before"),
        (board_4, "ft_board_04_one_turn_test"),
        (board_5, "ft_board_05_rework"),
        (board_6, "ft_board_06_verdict"),
    ]
    with PdfPages(str(PDF_PATH)) as pdf:
        for build, name in boards:
            fig = build()
            fig.savefig(OUT_DIR / f"{name}.png", dpi=100, facecolor=fig.get_facecolor())
            pdf.savefig(fig, facecolor=fig.get_facecolor())
            plt.close(fig)
            print(f"wrote {name}.png")
    print(f"wrote {PDF_PATH.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
