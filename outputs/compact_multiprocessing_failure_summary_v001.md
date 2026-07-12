# Compact Multiprocessing Failure Summary v001

## Context

HEAD was `db0f927 Add compact deterministic screening aggregation`. The attempted Stage 3 implementation added an opt-in production multiprocessing path on top of compact mergeable aggregation in `codebase/idle_hero_sim/fast_screening_runner.py`.

The implementation was not committed and is RED.

## What Was Attempted

- Added explicit `execution_mode="serial"|"multiprocessing"` with default serial.
- Kept `aggregation_mode="legacy"` as the default oracle path.
- Required multiprocessing to use `aggregation_mode="compact"`.
- Split ordered all-vs-all battle indexes into deterministic worker ranges.
- Returned full `CompactScreeningSummary` objects from workers.
- Merged worker summaries in the parent and generated output files in the parent.
- Rejected compact per-battle CSV output for multiprocessing.
- Added CLI options for explicit opt-in multiprocessing.

## What Passed

- Exact output parity eventually passed for 1v1, 2v2, 3v3, 4v4, and 5v5:
  - legacy/default vs compact single-process: PASS.
  - legacy/default vs compact multiprocessing: PASS.
- Worker-count parity for 5v5 passed for workers `1`, `2`, `4`, `8`, and `12`.
- Chunk-size parity for 5v5 passed for chunk sizes `100`, `1,000`, `10,000`, and `50,000`.
- Determinism passed for repeated 5v5 compact multiprocessing runs.
- Relationship parity had no failures for countering teams, beaten teams, lost-to teams, examples, follow-up rows, and outlier rows.
- Validation passed:
  - `py_compile`: PASS.
  - `fast_numba_validation`: PASS, 7 tests.
  - `fast_validation`: PASS outside sandbox, 13 tests.
  - `fast_opcode_validation`: PASS outside sandbox, 5 tests.
- The sandbox failures in `fast_validation` and `fast_opcode_validation` were Windows multiprocessing pipe `PermissionError: [WinError 5] Access is denied`, not simulator assertion failures.

## What Failed

The implementation failed the absolute performance guard and the pseudo-15 production feasibility check.

### Dirty Legacy Regression

Best current-packet benchmark rows/sec:

- 5v5 clean legacy/default: `10164.009572`.
- 5v5 dirty legacy/default: `8647.967896`.
- 5v5 clean compact single-process: `8708.358840`.
- 5v5 dirty compact single-process: `6718.319354`.
- 5v5 dirty compact multiprocessing best: `10525.087576` at 4 workers.
- 1v1-5v5 clean legacy/default: `5750.601212`.
- 1v1-5v5 dirty legacy/default: `3970.866282`.
- 1v1-5v5 clean compact single-process: `4956.442265`.
- 1v1-5v5 dirty compact single-process: `4296.487006`.
- 1v1-5v5 dirty compact multiprocessing best: `7496.746932` at 2 workers.

A focused legacy regression probe also showed 5v5 dirty legacy below clean legacy. This violates the absolute rule that dirty default must not materially regress versus the clean committed baseline.

### Pseudo-15 Sample Results

- 100k compact single-process: `15.266041` seconds, `6550.486625` rows/sec.
- 100k compact multiprocessing with 2 workers: timed out at about `304` seconds before producing a result.
- 500k compact single-process: `151.109406` seconds, `3308.860870` rows/sec.
- Best completed sampled pseudo-15 rate: `6550.486625` rows/sec.
- Projected full 9,018,009 pseudo-15 ordered battles at best completed rate: about `22.94` minutes.

The production compact multiprocessing path did not approach the 50k rows/sec target and did not make full pseudo-15 feasible under the 3-minute target.

## Architecture Diagnosis

Returning full `CompactScreeningSummary` objects from workers is not viable for broad pseudo-15 scale.

The full summary payload includes:

- dense team-level numeric arrays,
- dense relationship/example matrices,
- retained top-K outlier dictionaries,
- and, after the parity fix, ordered HP contribution arrays.

This made the design IPC/summary-transfer/merge limited. The 100k pseudo-15 two-worker timeout is consistent with worker payload size and parent merge overhead dominating useful compute.

The implementation likely regressed dirty legacy/default because the production file accumulated additional bookkeeping and output/timing structure even though legacy remained the default. Regardless of exact cause, the acceptance guard failed and the patch should not be committed.

## HP Parity Lesson

Initial parity found a one-row 4v4 `team_summary.csv` mismatch in the sixth decimal of `avg_loss_opponent_hp_remaining`. The cause was floating-point addition order: worker-local summaries summed HP values inside chunks, then parent merge summed chunk totals. That is not byte-for-byte identical to serial rowwise addition.

Ordered HP contribution arrays fixed exact six-decimal parity because parent merge could reconstruct serial addition order. That fix hurt scale because it adds O(processed battle role appearances) floating-point payload to worker summaries.

Exact byte-for-byte legacy HP average parity and 50k-scale multiprocessing are in tension if the only method is returning ordered HP arrays from workers.

## What Must Not Be Repeated

- Do not return full `CompactScreeningSummary` objects from workers.
- Do not return dense N x N relationship/example matrices per worker.
- Do not return O(rows) ordered HP arrays from every worker unless Cody explicitly accepts the scale cost.
- Do not accept dirty-vs-dirty wins when dirty default regresses versus clean baseline.
- Do not treat current-packet multiprocessing speedups as proof of pseudo-15 production feasibility.
- Do not hide HP average semantics behind normalization.

## Diagnostic-Only Evidence

Everything under `outputs/compact_multiprocessing_v001/` is failed-attempt diagnostic evidence only. It proves:

- the output semantics can be preserved with enough payload,
- the current full-summary worker payload is too heavy,
- the dirty default regression guard can catch unsafe production changes,
- and pseudo-15 production multiprocessing needs a leaner worker-local design.

It should not be used as a committed production implementation result.
