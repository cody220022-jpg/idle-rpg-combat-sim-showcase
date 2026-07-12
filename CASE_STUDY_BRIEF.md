# CASE STUDY BRIEF — Sim Engine (Claude Code session)

Task: produce a portfolio case-study skeleton for "Batch-screening a Numba combat simulator for idle-RPG balance." Audience: hiring managers screening junior systems-design candidates. This document is the full assignment — no outside chat context exists in this session.

## Context
Cody Flanagan, AS in Game Design (Full Sail, complete), bachelor's in systems design underway, applying to junior systems/QA design roles. This artifact is his portfolio differentiator: a solo-built headless combat simulator with a batch-screening balance pipeline. Hardware context if needed for constraints: i9-14900HX, RTX 4070 laptop GPU, 32GB RAM.

## Rules
- Use ONLY what exists in this repo: code, audit folders, retained_changes docs, the screening packet (simulate_numba_screening_packet), configs, logged results, GREEN/YELLOW/RED gate records.
- Verify architecture claims against the actual code — describe what IS implemented, not what docs say was planned.
- If a claim needs a number that is not recorded (e.g., speedup vs. the pre-Numba baseline), either measure it by running the benchmark or mark it [TO MEASURE]. Never estimate, never invent.
- Cody's data, Cody's decisions. Structure and frame; do not fabricate content or conclusions the evidence doesn't support.
- Scope discipline: read only the paths needed. Ask Cody to name the relevant directories before crawling anything.

## Deliverable — write CASE_STUDY_SIM.md in the repo root
1. Problem statement — the balance question the simulator exists to answer, in plain terms.
2. Constraints — solo developer, hardware, timeline, mobile-idle design context.
3. Approach / architecture — as actually implemented, verified against code: headless battle loop, Numba compilation, batch screening design, gate criteria workflow.
4. Evidence list — the exact graphs, tables, and screenshots to produce, each with the script or command that generates it. Cody produces or approves every artifact.
5. Results — framed around what a hiring systems designer should conclude about the candidate (systems thinking, tooling judgment, data-driven balancing, process discipline).
6. Blurb slot — a marked section for a ~150-word portfolio/ArtStation blurb, drafted only from Cody's own words once he supplies them.

## Done means
CASE_STUDY_SIM.md exists in repo root, every number in it is measured or marked [TO MEASURE], and the evidence list is executable as written.
