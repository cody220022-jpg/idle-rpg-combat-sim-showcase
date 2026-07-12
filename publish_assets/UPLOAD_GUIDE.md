# Upload Guide — everything ready to paste (assembled 2026-07-12)

All text below is frozen to the committed CASE_STUDY_PORTFOLIO.md and
CASE_STUDY_SIM.md (master) — numbers and claims match the repo evidence.
Copy-paste as written.

---

## 1. ArtStation project

**Project title:**
```
Batch-Screening a Numba Combat Simulator for Idle-RPG Balance
```

**Upload these images, in this order** (from `publish_assets/boards/`):

| # | File | Caption (paste under each image) |
| --- | --- | --- |
| 1 | board_01_title.png | Systems-design case study: a headless deterministic combat engine + batch-screening balance pipeline. |
| 2 | board_02_problem_scale.png | The scale problem: ~40,000 team pairings today, just under 3 billion at the design target — playtesting can't answer it. |
| 3 | board_03_architecture.png | What was built: two proven-equal battle loops, coverage-checked multiprocessing, byte-identical aggregation, a kept trust-anchor engine. |
| 4 | board_04_dominance_heatmap.png | All 126 legal 5v5 teams in both roles. One module sat in 25/25 top risk teams. |
| 5 | board_05_fix_ab_results.png | The fix, verified with ~194,000-battle controlled A/B packets: 66 → 36 → 27 dominant teams. |
| 6 | board_06_stall_tick_distribution.png | Battle length measured and disclosed: 47.8% of 5v5 battles hit the tick cap — an open design risk, not a settled verdict. |
| 7 | board_07_speed_measured.png | Speed measured, not estimated: ≈52× warm speedup; 151M battles in ~20 minutes on a laptop. |
| 8 | board_08_process_honesty_ai.png | Process: written gates, 129 green tests, honest retractions — AI-executed implementation under human direction. |

**Cover image:** board_04_dominance_heatmap.png (the most visual board) or
board_01_title.png.

**Project description (paste as-is):**
```
Do equal-budget teams actually get fair fights? This project is a headless, deterministic combat simulator and batch-screening balance pipeline for an idle RPG — built to answer that question with data instead of intuition.

This simulation took shape from wanting a comprehensive way to collect and analyze data from the idle RPG's battles — which formulas worked, which stat weights worked, how stats affected battle outcomes, and how each hero's abilities shaped those outcomes and where they needed tuning. I wanted real, verifiable data to base balance and longevity decisions on. The build came with plenty of challenges I learned from and overcame — the biggest being how massive the data gets, and how quickly, which drove the need for different versions of the sim producing different amounts of data for different sizes of tests to narrow down results. The sim has already shown real merit, finding several problems in hero designs and formulas. It has been a genuinely valuable build.

Highlights:
• ~52× measured speedup after compiling the battle loop with Numba (~200 → ~10,400 battles/sec, same packet, both serial)
• 151 million battles screened in ~20 minutes on consumer laptop hardware
• A dominance problem found by screening (one module in 25/25 top risk teams) and fixed through controlled A/B packets: 66 → 36 → 27 dominant teams
• Every result gated by written GREEN/YELLOW/RED verdicts, 129 automated tests, and exact-parity proofs between the two battle loops

Implementation was executed by AI coding agents under my direction — I supplied the design, the architecture calls, and every accept/reject decision; the governance system that made that trustworthy (written operating rules, gate verdicts, logged approvals, evidence records) is my design.

Note: the current module pool is placeholder test kits, not shipped heroes — real hero kits and full stat interactions are future scope.
```

**Tags:**
```
systems design, game balance, game design, simulation, python, numba, data visualization, technical design, RPG, idle game, balancing, game development
```

---

## 2. LinkedIn post (PDF carousel)

**Attach:** `publish_assets/idle_rpg_combat_sim_case_study_boards.pdf`
(Post → add a document → upload the PDF; LinkedIn renders it as a swipeable
carousel. Document title when prompted: "Batch-Screening a Numba Combat
Simulator for Idle-RPG Balance".)

**Post text (paste as-is):**
```
Can you balance a game mode with 3 billion possible battles? Not by playtesting.

I built a headless combat simulator and batch-screening pipeline for an idle RPG to answer the core balance question with data: do equal-budget teams actually get fair fights?

A few results from the record:
• ~52× measured speedup after compiling the battle loop with Numba
• 151 million battles screened in ~20 minutes on a laptop
• A dominance problem found by screening and verified fixed with controlled A/B packets: 66 → 36 → 27 dominant teams
• Every claim gated by written verdicts, 129 automated tests, and exact-parity proofs

The implementation was executed by AI coding agents under my direction — the governance system that made that trustworthy is part of the design work.

Full case study in the carousel below. Feedback welcome.

#gamedesign #systemsdesign #gamedev #gamebalance #simulation #python
```

---

## 3. Alt text (accessibility, both platforms)

| Board | Alt text |
| --- | --- |
| 1 | Title card: Batch-Screening a Numba Combat Simulator for Idle-RPG Balance, by Cody Flanagan. |
| 2 | Scale problem: about 40,000 team pairings today, about 3 billion at design target; 6-hour budget implies 82K–138K battles per second. |
| 3 | Architecture summary: deterministic Numba engine, dual proven-equal battle loops, coverage-checked multiprocessing, byte-identical aggregation. |
| 4 | Heatmap of all 126 legal 5v5 teams in both roles, colored by attacker clear, defender hold, or tick-cap stall; 66 dominant teams found. |
| 5 | A/B results: dominant teams fell 66 to 36 to 27 across the original kit, a 1-turn test variant, and the accepted rework. |
| 6 | Histogram of 5v5 battle lengths; 47.8% of battles hit the 500-tick cap; combat length flagged as an open design risk. |
| 7 | Measured speedup of about 52 times warm, 20 times total wall; peak run 151 million battles in about 20 minutes. |
| 8 | Process summary: GREEN/YELLOW/RED gates, 129 tests green, honest retractions, AI-executed implementation under human direction. |

---

## 4. Files in this package

- `boards/board_01..08_*.png` — ArtStation upload set (1920×1080)
- `idle_rpg_combat_sim_case_study_boards.pdf` — LinkedIn carousel (same 8 pages)
- `idle_rpg_combat_sim_case_study.md` / `.txt` — full-text case study (optional: paste .txt as an ArtStation text block or LinkedIn article)
- `idle_rpg_5v5_winrate_heatmap.png` / `idle_rpg_5v5_tick_distribution.png` — standalone charts if wanted separately
- Generator: `tools/case_study_boards.py` (reproducible; content frozen to CASE_STUDY_PORTFOLIO.md)

---

## 5. Companion piece: "Designing the Fast Taunt Rework" (added 2026-07-12)

**ArtStation project title:**
```
Designing the Fast Taunt Rework — Counterplay by the Numbers
```

**Upload** the six PNGs from `publish_assets/fast_taunt_boards/` in numbered
order (ft_board_01..06). Same flow as the first piece.

**Captions:**

| # | Caption |
| --- | --- |
| 1 | A balance design case study: how one placeholder tank kit got rebuilt, and why. |
| 2 | The problem: 66 dominant teams, and Fast Taunt Tank in 25/25 of the top risk teams. A mirror isn't a counter. |
| 3 | The kit before: a zero-damage Ultimate that taunted the entire enemy team for 2 turns — the lockout engine. |
| 4 | The cheap knob first: 1-turn taunts cut dominant teams to 36 — but made taunt too cheap. Better numbers, worse game. |
| 5 | The trade: kill the team-wide taunt, keep single taunts brutal at 2 turns, aim the new one at speed, pay the Ultimate back with damage. |
| 6 | The verdict: 66 → 36 → 27, counter availability 31% → 40%, recorded YELLOW on purpose. |

**Description (paste as-is):**
```
My simulator found the problem; this piece is about how I decided what to do with it.

Screening every legal 5v5 matchup flagged 66 dominant teams — and one placeholder module, Fast Taunt Tank, sat in all 25 of the top 25 risk teams. Its Ultimate taunted the entire enemy team for 2 turns with cooldowns frozen: other teams were locked out, and the only "counter" was running the same module yourself. A mirror isn't a counter.

I tested the cheap knob first: cutting all taunt durations to 1 turn dropped dominant teams from 66 to 36. Real progress — and the wrong fix. It made taunt too cheap everywhere. The team-wide taunt was still great; single taunts became meh. I wanted taunt to matter, even single taunts.

So the rework was a trade. The team-wide taunt died. Single taunts kept their full 2-turn punch, and S2 became a second single taunt aimed at the fastest enemy, so taunts can drag any role into the fight — not just the biggest attacker. The Ultimate got 120% full-AoE damage and a DEF debuff back, because it still had to feel like an ultimate.

Verified with ~194,000-battle controlled A/B packets per variant: 66 → 36 → 27 dominant teams, counter availability up from 31% to 40%, defender hold down from 69% to 60%. Recorded as YELLOW — provisional on purpose, with the remaining 27 packages on a watchlist. Counterplay surfaced. Taunt still matters.

(Fast Taunt Tank is a placeholder test module, not a shipped hero. The measurement pipeline behind these numbers is its own case study on my profile.)
```

**Tags:**
```
game balance, combat design, game design, systems design, balancing, RPG, taunt, data-driven design, idle game, game development
```

**Cross-link after publishing:** add to the SIM piece's description: "Companion piece — the design reasoning behind the Fast Taunt fix: [link]" and this piece links back via the last line.
