# Directing AI-Executed Engineering: a Governance and Verification Case Study

*Portfolio case study — the process behind the simulator described in
`CASE_STUDY_SIM.md` (the master document; every claim below traces to it, to
`AGENTS.md`, or to the gate records and evidence folders they cite). Audience:
implementation, QA/test-automation, and AI-operations roles. Final —
approved by Cody, 2026-07-12.*

## The problem

I built a combat simulator and balance pipeline for my game — roughly 40,000
battles per run today, engineered toward a three-billion-battle target — with
the implementation executed by AI coding agents under my direction. That
division of labor only works if one question has a hard answer: **why should
anyone trust code and results produced by AI?** My answer was to design the
governance before scaling the work: written rules, mandatory verification
gates, and an evidence trail for every claim. I supplied the requirements,
the architecture calls, and every accept/reject decision; the agents supplied
the code; the system below is what made that trustworthy.

## The system, and what each part exists to catch

- **A written operating authority (`AGENTS.md`).** Every agent works under the
  same standing rules — branch discipline, staging bans, sensitive-file
  approval gates, output classification. Exists to catch process improvisation:
  an agent cannot invent its own workflow or quietly touch protected files.
- **Specification authority over implementation.** A rule checklist is the
  binding spec, with an explicit clause that correctness overrides parity with
  existing code: "Do not copy an implementation bug merely to achieve parity."
  Exists to catch the classic AI failure of matching old outputs instead of
  the requirement.
- **GREEN / YELLOW / RED gates.** Every task ends in a written verdict against
  defined criteria. RED blocks all further progress; YELLOW permits only
  narrow, explicitly approved follow-ups. Exists to catch momentum — nothing
  rides forward on an unresolved failure.
- **Evidence-gated claims.** Every retained result lives in a named evidence
  folder with required metadata (summary, commands run, file manifest,
  authority status), indexed by a living manifest that separates current
  authority from stale or superseded outputs. Exists to catch unsupported
  claims and stale-data reuse — in the rule's own words, "Folder names do not
  establish authority."
- **Byte-level regression proof.** The engine is deterministic, so equivalence
  is checked with exact parity and SHA-256 byte-identity rather than
  tolerances — ~16,000 legal matchups plus seeded fuzz at zero mismatches, and
  aggregation designed order-independent and proven byte-identical across
  every measured worker count. Exists to catch
  silent behavior change, which diff-reading alone routinely misses.
- **Approval-gated change control.** Explicit-path staging only, no commits
  without my ruling, and a synchronization rule that forces the living
  documentation to update in the same commit as the evidence it describes.
  Exists to catch unreviewed changes and doc/reality drift. I am the single
  approver; scope changes, guard changes, and commits are human decisions.
- **A reconstructable log (`AGENT_LOG.md`).** Every task entry records goal,
  commands, findings, verdict, and commit status — including corrections and
  retractions. Exists to catch history rewriting; the record is allowed to be
  unflattering.

## What the system caught — documented cases

**A specification divergence, halted mid-implementation.** While reimplementing
the engine, an agent's output disagreed with saved baselines on taunt behavior
when the taunting unit had died. Instead of "fixing" either side, the process
required a stop: the investigation record states the conflict "should not be
accepted silently" and instructs no further implementation "until Cody
chooses." I ruled the specification authoritative over the legacy behavior;
the decision was recorded in a formal approval file, 4,610 affected baseline
rows across every packet size were quarantined into corrected baselines, and
the new engine was then proven to zero mismatches against them
(`outputs/fast_simulator_v001_opcode_core_v001/dead_taunter_investigation.md`;
`outputs/fast_simulator_v001_corrected_v005_baselines/cody_v005_baseline_authority_approval.md`).

**Silent numerical corruption, exposed by byte-comparison.** The byte-identity
discipline revealed that the default 28-digit decimal precision had already
been silently rounding an aggregation sum — one cell in 26,460, an error no
spot-check would ever find. The earlier claim that the sums were exact was
retracted on the record, and the fix (a 50-digit context with a trap that
turns any future rounding into a loud error) was accepted at a measured 21%
serial-throughput cost. Correctness over performance, in writing.

**A failed architecture, refused at the gate.** A multiprocessing redesign
passed output parity but failed its own performance guards and timed out at
scale. It was declared RED and never committed; the write-up preserves the
root cause and a "What Must Not Be Repeated" list
(`outputs/compact_multiprocessing_failure_summary_v001.md`). Its incremental
successor later sustained the pipeline's largest run.

**A wrong number in outward-facing material.** Even portfolio charts pass
verification: an annotation that counted battles at the tick cap by tick
value (7,603) instead of by the runner's cap flag (7,582 — the value the
evidence supports) was caught and corrected before publication
(`AGENT_LOG.md`, 2026-07-06 entry;
`outputs/case_study_charts_5v5_winrate_tickdist_v001/summary.md`).

## Outcomes

Under this system, AI-executed work delivered: 129 automated tests across 8
suites, green; a measured ~52× engine speedup (same packet, both engines
serial), about 20× on total wall clock; ~151 million battles screened in
about 20 minutes on consumer laptop hardware; and a balance rework validated
with ~194,000-battle controlled A/B packets (66 → 36 → 27 problem teams),
recorded as a provisional YELLOW rather than oversold. Every number here is
rounded from values the master document states with full precision and
sources.

## What this demonstrates

Requirements definition, controlled change management, verification design,
documentation discipline, and systematic evaluation of AI output — measured
by what the record shows the process catching, not by what it claims.

Limitations, from the record's own rulings: the project's earliest findings
predate the repository and survive only outside it, which is why the written
record now starts on day one of any claim; several verdicts are deliberately
provisional (YELLOW) rather than final; the largest-scale run is throughput
evidence only, explicitly stamped not balance-valid; and one audit's RED
verdict was reclassified because the design target it measured against had
never been established as authority — the process polices its own thresholds
too.

## Portfolio blurb

I went into this knowing exactly how AI fails: randomly, confidently, on the
dumbest things. It skims, it summarizes, it hits a wall and quietly swaps in
something "better" than what you asked for — then hands you "exactly what you
wanted," full of changes you never approved. I know some C# and C++, but I'm
strongest in visual scripting — so I needed a way to check work I couldn't
fully read myself, without paying someone to do it for me. That's what this
system is: rules, gates, checklists, logs, and authority records that make
the AI present the data while I make the decisions. What surprised me is what
I could accomplish by orchestrating AI correctly — a process earned through
real experiments, trial and error, and filtering confident stupidity without
the training to spot it on sight. It's the bare minimum for executing huge
systems with AI, and I'm still building on it.
