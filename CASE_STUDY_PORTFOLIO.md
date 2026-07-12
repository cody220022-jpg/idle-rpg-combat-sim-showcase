# Batch-Screening a Numba Combat Simulator for Idle-RPG Balance

*Portfolio case study — condensed from `CASE_STUDY_SIM.md` (the master
document; every figure below traces to it and its cited evidence). Rounded
numbers by design; full precision lives in the master. Final — approved by
Cody 2026-07-12.*

## The problem: three billion battles nobody can playtest

An idle RPG resolves its combat automatically — no player input once the
fight starts. Hero kits are priced by a stat-weight budget, and the balance
question is blunt: **do equal-budget teams actually get fair fights, and
which compositions dominate, get dominated, or stall the game out?**

The scale kills playtesting immediately. The current 9-module test pool
already produces about 40,000 ordered team pairings across 1v1–5v5. The
design-target 25-module pool projects to just under **3 billion battles**.
The project's own operating rule converts that scope into engineering
targets: any balancing packet must finish within 6 hours, which means the
team-level diagnostic's recommended scope needs roughly 82,000 battles per
second and full-pool screening about 138,000. Those numbers, not preference,
drove the architecture.

## What was built

A headless, fully deterministic tick-based combat engine compiled with Numba,
carrying two battle loops: a full-diagnostics loop (per-unit HP, 26 per-unit
metrics) and a stripped screening loop that returns only ticks, alive counts,
and side HP totals. A parity harness locks them together — roughly 16,000 legal
matchups plus seeded random fuzz, compared with exact equality, zero
mismatches.

On top of that sit the pipeline layers: a broad-screening runner that splits
the battle space into contiguous ranges across worker processes and refuses
to merge incomplete coverage; per-battle diagnostics with CSV and binary
output; a 210-column team-aggregate report built on an exact-decimal fold
that is byte-identical at any worker count; and an opt-in flags layer that
marks stall-suspect teams as diagnostic signals, not verdicts. One unified
CLI (`ihbsim`) provides the repeat-and-variance benchmarking harness behind
the pipeline's worker-selection benchmarks. The original pure-Python engine
was never deleted — it stays in the repo as a slow trust anchor.

## Finding and fixing a dominance problem

![5v5 outcome heatmap](outputs/case_study_charts_5v5_winrate_tickdist_v001/winrate_heatmap_5v5.png)

The heatmap shows all 126 legal 5v5 teams playing both roles: orange where
the attacker clears, blue where the defender holds by elimination, gray
where the fight hits the tick cap unresolved. Two things are visible at a
glance: a real strength ordering, and a large gray mass — the stall problem
the flags layer exists to chase.

Screening plus a dominance analysis found one module, Fast Taunt Tank, in
all 25 of the top 25 risk teams, with 66 teams rated dominant or oppressive.
(Fast Taunt Tank — like the whole current pool — is a placeholder test
module, not a shipped hero; real hero kits and full stat interactions are
future scope.)
The kit was reworked and the fix verified with controlled A/B control
packets of about 194,000 battles each: **66 dominant teams with the original
kit, 36 with a 1-turn test variant, 27 with the accepted rework**, while
counter availability rose from 31% to 40%. The verdict was recorded as
YELLOW-provisional — an improvement, deliberately not oversold as final
balance.

## Speed: measured, not estimated

The speedup claim was measured, not remembered: same 7,056-battle 3v3
packet, same tick cap, both engines serial on the same laptop. The legacy
pure-Python engine ran at about 200 battles per second; the Numba engine at
about 10,400 warm — **roughly a 52× speedup** (about 20× on total wall
clock for the full commands, JIT warmup included). One disclosure came
with it: 13 of the ~7,000 battles flip winners between the old reference and
the current engine — all near-ties. Tracing them turned the disclosure into
a strength of the record: all 13 are the same documented rule correction (a
dead taunter no longer freezes the unit it taunted), caught during
reimplementation, halted for a decision, and formally approved before the
new engine was proven against the corrected baselines. The legacy engine
simply predates the approved rule.

At the top end, the screening pipeline has executed a **~151 million battle
packet in about 20 minutes** at roughly 125,000 battles per second on
consumer laptop hardware with 24 worker processes.

## Process, honesty, and directing AI

Every task in the repo ends in a written GREEN/YELLOW/RED verdict under
standing rules: RED blocks all simulator and balance progress, and
correctness explicitly overrides matching old outputs. Results live in named evidence folders with
required metadata, indexed by a living authority manifest; the validation
state is 129 tests across 8 suites, green.

The discipline is best seen where it hurt. A byte-comparison run while
proving a new precision guard revealed that Python's default 28-digit
decimal precision had already been silently rounding the team-aggregate
fold — one cell in 26,460, at a relative error near the 28th decimal place.
The fix (a 50-digit context with a trap that turns any future rounding into
a loud error) cost 21% of that mode's serial throughput and was accepted
anyway, with the earlier "sums are still exact" claim retracted on the
record.

The implementation itself was executed by AI coding agents under Cody's
direction: he supplied the design, the architecture calls, and every
accept/reject decision; the agents supplied the code. The governance system
that made that division of labor trustworthy is his design — a written
operating authority (`AGENTS.md`), the gate verdicts, logged approvals for
every change, and the evidence-folder record. Directing and verifying AI
execution at that standard is part of the demonstrated skillset, and the
repo's own log carries the claim.

## Limitations, from the project's own record

- **Combat length is an open design risk, not a settled verdict.** Standard
  mirror matches average about 289 ticks against a 200-tick design target —
  and the project's own audit ruling notes that the target itself is
  established nowhere as authority.
- **The Fast Taunt fix is provisional.** Its YELLOW-pass verdict was earned
  in the stripped generic-module environment — in the record's own words,
  "Not final locked balance."
- **Randomness layers are deferred.** Crit and accuracy/evasion are off by
  scope rule, so every balance conclusion so far covers the deterministic
  layers only.
- **The 151-million-battle run proves throughput, not balance.** It used
  performance-only pseudo packets, explicitly stamped not balance-valid.

## Portfolio blurb

This simulation took shape from wanting a comprehensive way to collect and analyze
data from the idle RPG's battles — which formulas worked, which stat weights worked,
how stats affected battle outcomes, and how each hero's abilities shaped those
outcomes and where they needed tuning. I wanted real, verifiable data to base balance
and longevity decisions on. The build came with plenty of challenges I learned from
and overcame — the biggest being how massive the data gets, and how quickly, which
drove the need for different versions of the sim producing different amounts of data
for different sizes of tests to narrow down results. The sim has already shown real
merit, finding several problems in hero designs and formulas. It has been a
genuinely valuable build.
