# Idle-RPG Combat Simulator

**Cody Flanagan · Python, simulation and systems design**

A combat simulator for comparing team compositions, investigating battle outcomes and testing balance changes. I designed the combat framework and led development, implementation review and balance decisions, using AI coding assistance.

## Start here

- [Run a small comparison](RUNNING.md)
- [Reference combat loop](codebase/idle_hero_sim/engine.py)
- [Numba execution path](codebase/idle_hero_sim/fast_numba_runner.py)
- [Streaming team aggregation](codebase/idle_hero_sim/team_aggregate.py)
- [Regression and comparison tests](tests/)

The package supports broad screening, per-battle diagnostics, unit metrics and team aggregates. Four engines share the same deterministic combat framework. Worker-local aggregation keeps team-summary runs from retaining every battle row.

## Current code

This export follows the September 8, 2026 deterministic baseline: eleven generic modules, the ATK pacing adjustment and the updated Fast Taunt damage. Crit and later combat layers remain future work.

The public tests cover mechanics, engine comparisons, streaming aggregation and output contracts. Three small regression fixtures are included under `tests/fixtures/`. Full private rule documents, internal work logs and presentation files are outside this source repository.

## Rights

Portfolio showcase only. **All rights reserved.** No license is granted for reuse of the code, documents or data. You are welcome to read, clone and run it to inspect the work.
