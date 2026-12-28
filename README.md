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

## Public code and current project status

Two separately scoped runnable examples are included: the original September 8, 2026 generic multi-path snapshot, refreshed with independently reusable December components, and a [current December 18 generic reference engine](current-reference/README.md). The reference engine includes current shared combat rules and synthetic modules, not the newer private optimized execution paths. It is not the current private production source, nor a claim that the game is released or universally balanced. The newer implementation incorporates additional mechanics and actual project-specific content that is not distributed here.

On December 28, 2026, the public snapshot was rechecked: 161 included tests passed, 1,000 seeded comparisons produced no mismatches, and a fresh 121-battle run matched the retained fixture across all 100 recorded fields. A separate team-aggregate run produced 11 team summaries with 238 fields. See [verification and recent development evidence](VERIFICATION.md) for scope, reproduction commands, and the distinction between independently runnable public checks and later internal project results.

The public tests cover mechanics, engine comparisons, streaming aggregation and output contracts. Three small regression fixtures are included under `tests/fixtures/`. Full private production source, rule documents, logs and presentation files are outside this repository.

## Current reference-engine example

The [current-reference](current-reference/README.md) package contains the neutral-module-only December reference engine. It passed 22 current checks and matched the separate accepted private neutral reference across 3,746 battle rows and 17,142 unit metric rows in the recorded comparison. Its own environment and [verification](current-reference/VERIFICATION.md) instructions are independent of the older optimized demo. This is the current reference path, not a release of the current full optimized simulator.

## Current reusable components

The December 18 accepted simulator includes general mechanisms for partition-independent [screening seeds](codebase/idle_hero_sim/screening_seed_stream.py), [recorded random streams](codebase/idle_hero_sim/seeded_random.py), [generic target selectors](codebase/idle_hero_sim/targeting.py), and [compiled call-local buffers](codebase/idle_hero_sim/native_local_buffers.py). These routines are included as current standalone components with [new generic tests](tests/test_current_components.py). The complete public combat example does not implement the newer private combat mechanics.

## Rights

Portfolio showcase only. **All rights reserved.** No license is granted for reuse of the code, documents or data. You are welcome to read, clone and run it to inspect the work.
