# Idle Hero RPG Step 4 Simulator v0.6 PASS3 Corrected

Reusable Python simulator codebase for Phase 6 Step 4 generic module interaction validation.

Active spec source: `source_docs/Idle_Hero_RPG_Phase6_Combat_Frameworks_Combat_System_and_Hero_Roster_GROUPED.md`, section `Phase_6_Step_4_Generic_Module_Family_Interaction_Test_Spec_v0_6_PASS3_CORRECTED.md`.

Current accepted simulator rules in this codebase:

- Shield damage resolution uses the raw-shield-first model: shields absorb raw unmitigated incoming damage first; only raw overflow that reaches HP is reduced through Effective ATK.
- DEF shields use 300% caster DEF for the active Step 4 modules.
- HP shields use 10% caster max HP for the active Step 4 modules.
- Highest ATK targeting uses current Total ATK after active buffs/debuffs are applied at target-selection time, not base ATK.
- Skill 1, Skill 2, and Ultimate use 5-turn cooldowns in the active Step 4 packet.

## Structure

- `idle_hero_sim/config.py` - version constant, constants, stat profiles, and module skill configs.
- `idle_hero_sim/models.py` - dataclasses for units, skills, effects, shields, and metrics.
- `idle_hero_sim/targeting.py` - default and conditional targeting.
- `idle_hero_sim/engine.py` - reusable battle engine.
- `idle_hero_sim/validation.py` - deterministic validation tests.

## Run validation

From this folder:

```bash
python -m idle_hero_sim.validation
```

Validation outputs are written to `validation_outputs/`.
