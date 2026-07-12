# Compact Multiprocessing Next Architecture Plan v001

## Objective

Design the next production multiprocessing attempt without repeating the failed full-summary worker payload design.

This is a plan only. Do not implement it until Cody approves the HP-average semantics and benchmark gates.

## Non-Negotiables

- Legacy/default broad screening remains unchanged and remains the oracle.
- Multiprocessing remains opt-in.
- Combat formulas, legal team generation, mirrors, side-swap, full diagnostic mode, and real module data stay unchanged.
- Ordered all-vs-all battle coverage is preserved, including mirrors.
- Output generation remains in the parent process.
- Compact per-battle output stays off by default.
- No worker returns full `CompactScreeningSummary`.
- No worker returns dense N x N relationship matrices.
- No worker returns O(rows) ordered HP contribution arrays unless Cody explicitly approves that scale cost.

## 1. Lean Worker Payloads

Workers should return a small structured payload, not a production summary object.

Recommended payload shape:

- packet id and range metadata:
  - `start_battle_index_zero`
  - `end_battle_index_zero`
  - `rows_processed`
- fixed-size numeric team arrays:
  - total battles
  - attack battles
  - defense battles
  - attack wins
  - defense wins
  - tick-cap count
  - tick sum
  - max tick count
  - HP sums according to the approved HP policy
  - win HP sums according to the approved HP policy
  - loss-opponent HP sums according to the approved HP policy
  - win count
  - loss count
- global scalar totals:
  - tick-cap rows
  - attacker clears
  - defender holds
  - global tick sum
- sparse relationship/example records:
  - countering relationships
  - beaten relationships
  - lost-to relationships
  - counter example battle index
  - failed-counter example battle index
  - tick-cap example battle index
- bounded outlier top-K list.

The payload should be plain arrays/lists/tuples with stable schema, not class instances containing dense matrices and dictionaries.

## 2. Sparse Relationship Examples

Relationship examples can be sparse per chunk and merged in the parent.

Worker emits only relationships that actually occurred:

```text
(team_index, opponent_index, relationship_kind, min_battle_index)
```

Relationship kinds:

- `countering`
- `beaten`
- `lost_to`
- `counter_row`
- `failed_counter_row`
- `tick_cap_matchup`

Parent merge:

- OR bitsets or sets for relationship membership.
- For examples, keep the minimum non-zero battle index.
- Missing entries must never overwrite real examples.

This preserves existing relationship meaning without transferring dense N x N matrices per worker.

## 3. Outlier Top-K

Chunk-local bounded top-K can preserve global top-5,000 exactly if every worker keeps at least global K candidates by the same final ordering:

```text
severity descending, battle_index ascending
```

Reason:

The global top K must be contained in the union of each chunk's local top K. If a row is not in its chunk's top K, at least K rows in the same chunk outrank it globally, so it cannot be in the global top K.

Worker behavior:

- Maintain local top 5,000 by exact final sort key.
- Trim periodically.
- Return only those candidates.

Parent behavior:

- Concatenate worker top-K candidates.
- Sort by exact final key.
- Keep first 5,000.

This preserves current `matchup_outliers.csv` meaning without retaining all outliers.

## 4. HP Average Options

This is the main architecture decision.

### Option A: Exact Old Float-Order Parity

Workers return ordered HP contribution arrays or enough row-order detail to replay serial addition order.

Pros:

- Byte-for-byte parity with current legacy float averages.

Cons:

- O(rows) worker payload.
- The failed attempt showed this hurts pseudo-15 scale.
- This is likely incompatible with 50k-scale multiprocessing unless a different transport/storage strategy is introduced.

Affected output fields:

- `team_summary.csv`
  - `avg_hp_remaining`
  - `avg_win_hp_remaining`
  - `avg_loss_opponent_hp_remaining`
- Downstream fields are mostly unaffected because current flags and severity do not depend on HP averages.

### Option B: Deterministic Fixed-Point Integer Aggregation

Workers convert already-rounded HP values to integer micro-units, e.g. `round(hp * 1_000_000)`, and return integer sums.

Parent merges integer sums exactly and divides once for output.

Pros:

- Small payload.
- Deterministic across worker order.
- Scales much better than ordered arrays.
- Output is numerically stable and explainable.

Cons:

- May differ by 0.000001 from legacy Python float rowwise addition in rare cases.
- Requires Cody approval if byte-for-byte legacy HP average parity is mandatory.

Affected output fields:

- Same three HP average fields in `team_summary.csv`.
- `module_summary.csv`, flags, follow-up rows, relationships, and outliers should remain unchanged unless they currently depend indirectly on the changed HP average formatting. This must be proven.

### Option C: Approved Numeric Tolerance

Keep float sums but compare HP averages with an explicit tolerance, e.g. `<= 0.000001`.

Pros:

- Small payload.
- Simple.

Cons:

- Weakens byte-for-byte output parity.
- Must not be used without Cody approval because the current task family has required exact output preservation.

Affected output fields:

- Same three HP average fields in `team_summary.csv`.

## 5. Required Cody Approval

Cody should approve one HP policy before implementation:

1. Preserve exact byte-for-byte HP averages and accept O(rows) payload or a separate spill/replay strategy.
2. Switch compact multiprocessing only to deterministic fixed-point HP aggregation and accept tiny HP-average CSV differences where legacy float addition differs.
3. Define an explicit numeric tolerance for HP average parity while requiring exact parity for all gameplay/result, relationship, follow-up, outlier, and count fields.

Recommendation: choose Option B for multiprocessing only, with exact proof that only the three HP average fields can differ by at most one micro-unit, and that no decision fields change.

## 6. New A/B/C Benchmark Gates

Benchmark acceptance must compare:

- A1: clean committed `db0f927` legacy/default.
- A2: clean committed `db0f927` compact single-process.
- B1: dirty legacy/default after changes.
- B2: dirty compact single-process after changes.
- C1: dirty compact multiprocessing with lean payload.

Identical settings:

- same packets/team counts,
- `max_ticks=500`,
- compact battle output off,
- collect timing off for headline throughput,
- same warmup protocol,
- at least 3 repeats.

Required groups:

- current 5v5 only,
- current 1v1-5v5 aggregate,
- pseudo-15 100k stratified,
- pseudo-15 500k stratified if 100k is safe,
- pseudo-15 1M stratified only if 500k is safe and useful.

Stop condition:

- If B1 dirty legacy/default materially regresses against A1 clean legacy/default, stop before evaluating C1.

## 7. New Parity Gates

For current 1v1-5v5:

- legacy/default oracle vs compact single-process,
- legacy/default oracle vs compact multiprocessing,
- compact single-process vs compact multiprocessing.

Compare exactly:

- row counts,
- battle indexes,
- team/module/problem/follow-up/outlier rows,
- relationships and examples,
- run summary gameplay/result fields,
- packet integrity fields,
- final recommendation meaning.

HP fields follow the Cody-approved HP policy:

- exact byte-for-byte if Option A,
- fixed-point deterministic exactness if Option B,
- explicit tolerance only if approved under Option C.

Worker-count parity:

- 5v5 workers `1`, `2`, `4`, `8`, `12`.

Chunk-size parity:

- chunk sizes `100`, `1,000`, `10,000`, `50,000`.

Determinism:

- repeat same worker count and chunk size multiple times.

Relationship stress:

- overlapping sparse examples from multiple chunks must keep minimum non-zero battle index.

Outlier stress:

- more than 10,000 candidates must still produce exact global top 5,000 by severity descending and battle index ascending.

## 8. Pseudo-15 Proof Before Full Run

Do not run full pseudo-15 until sampled evidence passes.

Required sampled tests:

- 100k stratified:
  - compact single-process lean payload,
  - compact multiprocessing workers `1`, `2`, `4`, `8`.
- 500k stratified only if 100k is safe:
  - best two worker counts from 100k,
  - memory and merge overhead recorded.
- 1M stratified only if 500k is safe and useful:
  - best worker count,
  - projected full runtime,
  - memory/IPC risk recorded.

Measurements:

- rows/sec,
- elapsed seconds,
- worker startup overhead if practical,
- merge time,
- payload bytes or approximate payload object size,
- sparse relationship entry count,
- outlier retention count,
- HP policy result.

Full pseudo-15 remains a separate decision gate.

## 9. Next Implementation Prompt

The next prompt should ask for:

1. Leave `db0f927` production defaults unchanged.
2. Implement opt-in compact multiprocessing with lean worker payloads.
3. Use sparse relationship payloads, local top-K outliers, and parent-only output generation.
4. Use the Cody-approved HP policy.
5. Prove exact parity for all non-HP fields and the approved HP parity policy.
6. Run validation guards.
7. Run A/B/C benchmark gates with clean `db0f927`, dirty default, dirty compact serial, and dirty compact multiprocessing.
8. Run pseudo-15 sampled benchmarks only, no full pseudo-15 without a separate decision.
9. Do not commit automatically.

## Direct Architecture Conclusion

Exact byte-for-byte legacy HP average parity is likely incompatible with 50k-scale multiprocessing if it requires returning ordered HP arrays from workers. A scalable implementation needs either deterministic fixed-point HP aggregation with Cody-approved semantics, or a separate spill/replay mechanism that preserves order without sending O(rows) data through multiprocessing IPC.
