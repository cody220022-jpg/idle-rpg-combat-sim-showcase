# Cross-Engine Row Comparison: Legacy `packet_runner` vs `fast_numba_runner`, 3v3 (E2 side-finding)

Date 2026-07-06, HEAD `35dd52d`. Same 7,056-row 3v3 packet, tick cap 1000,
serial both sides. Field-by-field comparison of all 7,056 row pairs of
`packet_3v3_battles.csv` (identical 83-column headers, identical row order by
`battle_index`).

## What agrees

- Rows: 7,056 = 7,056. `tick_cap_rows`: 841 = 841.
- Total simulated ticks: 2,729,464 (legacy) vs 2,727,829 (numba), −0.0599%.
- `packet_3v3_team_summary.csv` and `packet_3v3_module_summary.csv`
  byte-identical (SHA-256 match) — these are packet-definition catalogs
  (team modules/roles/formations; module stat splits), proving both engines
  ran the identical packet. They contain no battle results.

## What differs

- `config_hash`: all 7,056 rows (engine-identity fingerprint; same known
  category as the worker-dependent config_hash in prior evidence).
- `raw_outcome` + `raw_winner_side`: **13 rows (0.184%)** — table below.
- `tick_count`: 337 rows (mostly a few ticks apart; two rows ~70 ticks apart).
- Metric-accounting columns (actions, basics, skill casts, DoT/buff/taunt/CC
  counters, target events): differ on all or most rows — the two engines
  count these differently. HP/shield economy columns differ on subsets
  (e.g. `team_a_hp_remaining` 3,327 rows; shield lifecycle columns ~1,000–4,800 rows).

## The 13 outcome disagreements (all near-tie fights, opposite winners)

| battle_index | A | B | legacy outcome/winner (ticks) | numba outcome/winner (ticks) |
| ---: | --- | --- | --- | --- |
| 1141 | 3v3_T0014 | 3v3_T0049 | team_a_eliminated/B (334) | team_b_eliminated/A (337) |
| 1969 | 3v3_T0024 | 3v3_T0037 | team_a_eliminated/B (212) | team_b_eliminated/A (210) |
| 2362 | 3v3_T0029 | 3v3_T0010 | team_b_eliminated/A (296) | team_a_eliminated/B (290) |
| 2408 | 3v3_T0029 | 3v3_T0056 | team_b_eliminated/A (387) | team_a_eliminated/B (382) |
| 3048 | 3v3_T0037 | 3v3_T0024 | team_b_eliminated/A (210) | team_a_eliminated/B (207) |
| 3247 | 3v3_T0039 | 3v3_T0055 | team_b_eliminated/A (234) | team_a_eliminated/B (230) |
| 3340 | 3v3_T0040 | 3v3_T0064 | team_b_eliminated/A (506) | team_a_eliminated/B (435) |
| 3375 | 3v3_T0041 | 3v3_T0015 | team_b_eliminated/A (154) | team_a_eliminated/B (152) |
| 3559 | 3v3_T0043 | 3v3_T0031 | team_b_eliminated/A (514) | team_a_eliminated/B (486) |
| 4575 | 3v3_T0055 | 3v3_T0039 | team_a_eliminated/B (234) | team_b_eliminated/A (230) |
| 5332 | 3v3_T0064 | 3v3_T0040 | team_a_eliminated/B (506) | team_b_eliminated/A (435) |
| 5757 | 3v3_T0069 | 3v3_T0045 | team_a_eliminated/B (136) | team_b_eliminated/A (135) |
| 6672 | 3v3_T0080 | 3v3_T0036 | team_a_eliminated/B (180) | team_b_eliminated/A (182) |

Three of these are mirror pairs flipping consistently in both orientations
(1969/3048, 3247/4575, 3340/5332), i.e. the engines disagree about the
matchup, not about side ordering.

## Authority context (why this is reported, not "fixed")

- The legacy engine is the retained pure-Python REFERENCE, not current
  correctness authority. Current per-battle correctness is anchored by the
  validation suites plus the corrected v005 baselines
  (`outputs/fast_simulator_v001_corrected_v005_baselines/`, "Corrected v005
  baseline reference support" in `outputs/CURRENT_OUTPUTS_README.md`).
- `AGENTS.md` (Simulator Validation Checklist Authority): "Checklist/
  source-rule failures override parity with buggy, stale, superseded, or
  otherwise non-authoritative implementations. Do not copy an implementation
  bug merely to achieve parity."
- Consequence for the case study: E2's speedup claim stands (equivalent
  workload proven above), but no claim of row-exact output equivalence
  between legacy and Numba engines may be made. The current engine's
  behavior is unchanged by this task (no code was touched); this document
  quantifies pre-existing legacy-reference drift at 3v3: 13/7,056 outcome
  flips (0.184%), all near-tie battles.

## ADDENDUM 2026-07-10 — root cause resolved (records trace, no runs)

A Cody-directed records-only trace identified the single responsible change
and its full approval chain. The sections above are left as originally
written (2026-07-06); this addendum resolves their "reported, not fixed"
framing.

- **Root cause:** the v005 dead-taunter correction (checklist LOOP-008,
  `fast_simulator_rule_checklist_v005.md` ~lines 730-733): when the taunter
  is dead, the Taunt is removed/ignored and the taunted unit proceeds under
  normal action rules. Legacy `engine.py` (`actor_action_phase`, ~lines
  150-160) instead leaves the unit taunted — duration ticks down, cooldowns
  stay frozen, no action — until natural expiry. In near-tie battles the
  extra effective actions under the corrected rule flip the winner.
- **Row-level proof:** all 13 flip battle_indexes appear with exactly
  matching old/corrected tick counts (e.g. 1141: 334→337; 3340: 506→435) in
  `outputs/fast_simulator_v001_corrected_v005_baselines/v005_dead_taunter_corrected_rows.csv`;
  the 13 are a subset of the 450 dead-taunter-corrected 3v3 rows (6.38%,
  status `V005_DEAD_TAUNTER_CORRECTIONS_ONLY`, 0 unexplained). Composition
  corroborates: 13/13 flip battles contain DEF Shield Taunt Tank (the only
  active taunting module), 14/26 team slots vs 33.3% baseline.
- **Chain of custody:** divergence caught during opcode implementation and
  HALTED pending a decision
  (`outputs/fast_simulator_v001_opcode_core_v001/dead_taunter_investigation.md`:
  "Do not continue opcode implementation until Cody chooses") → recorded
  Cody decision ("v005 is authoritative for dead-taunter behavior; saved
  baseline is not absolute for proven affected rows",
  `accepted_v005_dead_taunter_mismatches.csv`, committed `ce03001`
  2026-05-20) → formal approval commit `6b2d72c`
  (`cody_v005_baseline_authority_approval.md`, decision
  APPROVED_AS_PROVISIONAL_WORKING_V005_BASELINE_AUTHORITY, Status:
  APPROVED_BY_CODY) → Numba core proved 0-mismatch parity against the
  corrected baselines (`outputs/fast_simulator_v001_numba_core_v001/`,
  commit `270f8c3`).
- **Verdict:** no unapproved change is responsible for any of the 13 flips.
  The legacy engine predates the approved correction; the correctness ruling
  in the section above stands, now with its cause named.
