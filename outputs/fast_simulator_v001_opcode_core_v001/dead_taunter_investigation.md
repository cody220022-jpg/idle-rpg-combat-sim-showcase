# Dead Taunter Investigation

## Scope

This investigation stops opcode implementation and examines whether the dead-taunter parity conflict is a real checklist conflict, opcode bug, validation-test error, prior audit gap, or insufficient evidence.

No old/current simulator packet rows were regenerated. Evidence comes from `fast_simulator_rule_checklist_v005.md`, existing trust audit artifacts, saved proven-baseline CSVs, and opcode-only probes.

## Relevant v005 Checklist Text

Source: `fast_simulator_rule_checklist_v005.md`

Section: `LOOP-008 - Taunt Action Override`

Exact relevant text:

```text
Dead taunter rule:

If the taunter is no longer alive when the taunted unit would act, the Taunt effect is removed/ignored and the actor proceeds under normal action rules unless another active CC/Taunt prevents it.
```

Adjacent validation text:

```text
- Dead taunter cannot remain a valid forced target.
```

Other related v005 text:

```text
If a unit is both CC'd and Taunted, CC has priority.
```

## Audit Artifact Search

Files searched:

- `outputs/current_code_trust_audit_v001/combat_behavior_findings.md`
- `outputs/current_code_trust_audit_v001/data_trust_decision.md`
- `outputs/current_code_trust_audit_v001/trust_audit_summary.md`
- `outputs/current_code_trust_audit_v001/validation_run_log.md`
- `fast_simulator_rule_checklist_v005.md`

Relevant current audit text from `combat_behavior_findings.md`:

```text
Taunt decrements on affected unit turn and forces a basic attack against the taunter if alive.
```

Relevant validation log entries:

```text
test_08_taunt_owner_turn_duration_and_cooldown_freeze ... ok
test_10_skill_rotation_preserved_after_taunt ... ok
```

The prior audit evidence covers Taunt duration, cooldown freeze, CC priority generally, and skill rotation preservation. It does not quote or identify a direct test where the taunter is dead before the taunted unit acts.

Finding:

`prior audit did not directly cover this edge case.`

## Saved-Baseline Mismatch Rows From v005-Style Dead-Taunter Behavior

Method:

- Baseline-style opcode behavior: if actor is Taunted and the taunter is dead, the unit still consumes the Taunted action path, freezes cooldowns, decrements Taunt duration, does not attack, and returns.
- v005-style opcode behavior: if actor is Taunted and the taunter is dead, remove/ignore Taunt and continue into normal action flow.
- Packet checked: `2v2`
- Baseline authority: `outputs/fast_simulator_v001_full_replacement_gate/fast_packet_outputs/2v2/packet_2v2_battles.csv`
- Result: `28` mismatched rows.
- Diagnostic result: all `28` mismatched rows had exactly one detected dead-taunter event in the v005-style opcode run.
- No 2v2 mismatch row lacked a detected dead-taunter event.

| battle_index | team_a_id | team_b_id | team_a_modules | team_b_modules | first_mismatch_field | baseline_value | v005_style_value | dead_taunter_event |
|---:|---|---|---|---|---|---:|---:|---|
| 189 | 2v2_T0006 | 2v2_T0009 | Basic Tank\|Basic Support | DEF Shield Taunt Tank\|HP Shield Tank | tick_count | 879 | 877 | tick 502 actor 1 taunter 2 duration 2 |
| 229 | 2v2_T0007 | 2v2_T0013 | Basic Tank\|High-ATK Healer | DEF Shield Taunt Tank\|Basic Support | tick_count | 635 | 641 | tick 449 actor 1 taunter 2 duration 1 |
| 294 | 2v2_T0009 | 2v2_T0006 | DEF Shield Taunt Tank\|HP Shield Tank | Basic Tank\|Basic Support | tick_count | 879 | 878 | tick 502 actor 3 taunter 0 duration 2 |
| 308 | 2v2_T0009 | 2v2_T0020 | DEF Shield Taunt Tank\|HP Shield Tank | HP Shield Tank\|High-ATK Healer | tick_count | 821 | 838 | tick 457 actor 3 taunter 0 duration 1 |
| 350 | 2v2_T0010 | 2v2_T0026 | DEF Shield Taunt Tank\|Basic DPS | Basic DPS\|Shield/HoT Support | tick_count | 116 | 113 | tick 105 actor 2 taunter 0 duration 1 |
| 360 | 2v2_T0010 | 2v2_T0036 | DEF Shield Taunt Tank\|Basic DPS | High-ATK Healer\|Shield/HoT Support | team_b_hp_remaining | 1125.599548 | 1188.176407 | tick 203 actor 2 taunter 0 duration 1 |
| 386 | 2v2_T0011 | 2v2_T0026 | DEF Shield Taunt Tank\|Single-Target Burst DPS | Basic DPS\|Shield/HoT Support | tick_count | 108 | 105 | tick 98 actor 2 taunter 0 duration 1 |
| 420 | 2v2_T0012 | 2v2_T0024 | DEF Shield Taunt Tank\|Speed DPS | Basic DPS\|Basic Support | team_a_hp_remaining | 99.068366 | 27.348955 | tick 96 actor 2 taunter 0 duration 1 |
| 422 | 2v2_T0012 | 2v2_T0026 | DEF Shield Taunt Tank\|Speed DPS | Basic DPS\|Shield/HoT Support | tick_count | 127 | 124 | tick 115 actor 2 taunter 0 duration 1 |
| 435 | 2v2_T0013 | 2v2_T0003 | DEF Shield Taunt Tank\|Basic Support | Basic Tank\|Basic DPS | tick_count | 194 | 190 | tick 137 actor 3 taunter 0 duration 1 |
| 456 | 2v2_T0013 | 2v2_T0024 | DEF Shield Taunt Tank\|Basic Support | Basic DPS\|Basic Support | tick_count | 190 | 187 | tick 137 actor 2 taunter 0 duration 1 |
| 461 | 2v2_T0013 | 2v2_T0029 | DEF Shield Taunt Tank\|Basic Support | Single-Target Burst DPS\|High-ATK Healer | tick_count | 182 | 179 | tick 132 actor 2 taunter 0 duration 1 |
| 466 | 2v2_T0013 | 2v2_T0034 | DEF Shield Taunt Tank\|Basic Support | Basic Support\|High-ATK Healer | tick_count | 695 | 701 | tick 501 actor 3 taunter 0 duration 1 |
| 481 | 2v2_T0014 | 2v2_T0013 | DEF Shield Taunt Tank\|High-ATK Healer | DEF Shield Taunt Tank\|Basic Support | tick_count | 729 | 727 | tick 553 actor 1 taunter 2 duration 1 |
| 486 | 2v2_T0014 | 2v2_T0018 | DEF Shield Taunt Tank\|High-ATK Healer | HP Shield Tank\|Speed DPS | tick_count | 242 | 239 | tick 188 actor 3 taunter 0 duration 1 |
| 502 | 2v2_T0014 | 2v2_T0034 | DEF Shield Taunt Tank\|High-ATK Healer | Basic Support\|High-ATK Healer | team_a_hp_remaining | 336.333125 | 317.543016 | tick 912 actor 3 taunter 0 duration 1 |
| 514 | 2v2_T0015 | 2v2_T0010 | DEF Shield Taunt Tank\|Shield/HoT Support | DEF Shield Taunt Tank\|Basic DPS | tick_count | 320 | 318 | tick 232 actor 3 taunter 0 duration 1 |
| 532 | 2v2_T0015 | 2v2_T0028 | DEF Shield Taunt Tank\|Shield/HoT Support | Single-Target Burst DPS\|Basic Support | tick_count | 348 | 328 | tick 239 actor 2 taunter 0 duration 1 |
| 626 | 2v2_T0018 | 2v2_T0014 | HP Shield Tank\|Speed DPS | DEF Shield Taunt Tank\|High-ATK Healer | tick_count | 242 | 239 | tick 188 actor 1 taunter 2 duration 1 |
| 693 | 2v2_T0020 | 2v2_T0009 | HP Shield Tank\|High-ATK Healer | DEF Shield Taunt Tank\|HP Shield Tank | tick_count | 839 | 872 | tick 457 actor 1 taunter 2 duration 1 |
| 837 | 2v2_T0024 | 2v2_T0009 | Basic DPS\|Basic Support | DEF Shield Taunt Tank\|HP Shield Tank | tick_count | 244 | 231 | tick 149 actor 0 taunter 2 duration 1 |
| 840 | 2v2_T0024 | 2v2_T0012 | Basic DPS\|Basic Support | DEF Shield Taunt Tank\|Speed DPS | team_b_hp_remaining | 99.068366 | 27.348955 | tick 96 actor 0 taunter 2 duration 1 |
| 910 | 2v2_T0026 | 2v2_T0010 | Basic DPS\|Shield/HoT Support | DEF Shield Taunt Tank\|Basic DPS | tick_count | 116 | 113 | tick 105 actor 0 taunter 2 duration 1 |
| 911 | 2v2_T0026 | 2v2_T0011 | Basic DPS\|Shield/HoT Support | DEF Shield Taunt Tank\|Single-Target Burst DPS | tick_count | 108 | 105 | tick 98 actor 0 taunter 2 duration 1 |
| 912 | 2v2_T0026 | 2v2_T0012 | Basic DPS\|Shield/HoT Support | DEF Shield Taunt Tank\|Speed DPS | tick_count | 127 | 124 | tick 115 actor 0 taunter 2 duration 1 |
| 987 | 2v2_T0028 | 2v2_T0015 | Single-Target Burst DPS\|Basic Support | DEF Shield Taunt Tank\|Shield/HoT Support | tick_count | 348 | 328 | tick 239 actor 0 taunter 2 duration 1 |
| 1021 | 2v2_T0029 | 2v2_T0013 | Single-Target Burst DPS\|High-ATK Healer | DEF Shield Taunt Tank\|Basic Support | tick_count | 182 | 177 | tick 132 actor 0 taunter 2 duration 1 |
| 1270 | 2v2_T0036 | 2v2_T0010 | High-ATK Healer\|Shield/HoT Support | DEF Shield Taunt Tank\|Basic DPS | tick_count | 332 | 341 | tick 220 actor 1 taunter 2 duration 1 |

## Minimal Reproduction

Setup:

- Team A: one Basic DPS at unit index `0`.
- Team B: one DEF Shield Taunt Tank at unit index `1`.
- Unit `1` is manually marked dead before unit `0` acts.
- Unit `0` has a Taunt effect whose taunter is unit `1`.

Baseline-style opcode behavior:

```text
effects after action: Taunt remains with duration 1
skill_casts: [0, 0, 0]
cooldowns: [0, 0, 0]
actions: 1
cooldown_freezes: 1
basics: 0
forced_basics: 0
```

v005-style opcode behavior:

```text
effects after action: []
skill_casts: [1, 0, 0]
cooldowns: [5, 0, 0]
actions: 1
cooldown_freezes: 0
basics: 0
forced_basics: 0
```

Exact turn/action difference:

- Baseline-style: actor enters Taunt branch, duration ticks, cooldowns freeze, no basic attack happens because the taunter is dead, and action ends.
- v005-style: actor ignores/removes invalid Taunt, proceeds into normal action flow, and casts Skill 1.

## Opcode Implementation Verification

Current opcode implementation status:

- Taunt effect storage: `add_effect()` stores `[kind, key, source, target, duration, created_tick, stat, pct, value, taunter]`; Taunt uses `source=actor`, `target=affected enemy`, `taunter=actor`.
- Duration timing: current baseline-style opcode ticks Taunt duration only inside the affected actor's `actor_action()` branch.
- CC priority: `actor_action()` checks CC before Taunt.
- Forced Basic: Taunt forces Basic only if `target >= 0 and alive[target]`.
- Rotation/cooldown under Taunt: current baseline-style branch returns before normal cooldown decrement and skill selection.
- Death cleanup: `remove_effects_for_target(target)` removes effects whose target is the dead unit; it does not remove effects on other units that point to the dead unit as taunter/source.

The opcode implementation appears internally consistent with the saved-baseline behavior. The issue is not proven to be an opcode storage bug.

## Classification

Conclusion: `PRIOR_AUDIT_GAP`

Reason:

- v005 explicitly contains a dead-taunter rule.
- The prior trust audit covered Taunt generally but did not directly test or report this exact dead-taunter edge case.
- A v005-style implementation causes saved-baseline mismatches.
- Every observed 2v2 mismatch caused by the v005-style implementation has a detected dead-taunter event.
- The conflict is not yet an approved v005 correction and should not be accepted silently.

This may become a real checklist-vs-baseline conflict after Cody decides the intended rule, but the immediate proven issue is that the prior audit missed direct coverage of this edge case.

## Required Cody Decision Before Continuing

Do not continue opcode implementation until Cody chooses one of these:

1. Preserve saved-baseline/current behavior for this edge case and update/direct validation accordingly.
2. Enforce v005 dead-taunter behavior and explicitly accept that saved broad baseline parity will differ on affected rows.
3. Run a focused old/current simulator probe for this edge case if Cody explicitly approves it.

