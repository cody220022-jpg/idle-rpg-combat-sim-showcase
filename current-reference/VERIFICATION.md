# Verification of current generic simulator

Updated December 28, 2026. Source scope: accepted December 18 neutral-fixture rules and shared engine mechanics. The actual current generic object, indexed and opcode paths were isolated from game-specific dispatch; the current shared-rule changes were ported to the proven generic Numba architecture. The production source code and game-specific assets are not included. The private production checkout was not modified.

## Current rule and execution comparisons

The four candidate paths were independently compared with their matching accepted current private neutral execution paths. The object, indexed and compiled diagnostic runners also emitted individual unit metrics; the opcode runner does not offer unit-metric export.

| Packet | Battle rows per engine | Unit metric rows per supporting engine | Scope |
| --- | ---: | ---: | --- |
| 1v1 | 121 | 242 | Full |
| 2v2 | 3,025 | 12,100 | Full |
| 3v3 | 200 | 1,200 | Bounded |
| 4v4 | 200 | 1,600 | Bounded |
| 5v5 | 200 | 2,000 | Bounded |
| Total | 3,746 | 17,142 | Each execution path |

Each battle CSV matched its corresponding private reference byte-for-byte (100 fields). Each supported unit-metric CSV matched byte-for-byte (52 fields). These were separate current private vs generic candidate runs on the same neutral fixture configuration and 500-tick cap, not a comparison against older historical balances.

A separate seeded sample of 1,000 ordered canonical matchups (200 each size) was run through all four paths in each source. Every recorded row agreed within and between both sources. Canonical payload digest: `b4487568dfe4303e6c0d513b37e39f29beabbf2afe29b75d3d704c7971fcf236`.

The 49 public current checks include hand-derived calculations, control timing, shield/DoT/HoT, full fixture replay and deliberate mutation detection. A compiled/compact screening comparison also found zero observable mismatches across 1,000 seeded random fights and all 213,444 directed legal 5v5 fights (mirrors included). These compare outcome, elapsed ticks and exact per-side HP sums; screening does not expose per-unit HP.

## Aggregate and compact output

The compiled 2v2 team-aggregate output matched an independent fold of accepted private 2v2 diagnostic rows numerically across all 13,090 values (55 rows x 238 fields). Integer values may be rendered with a trailing .0 in one export; values are equal.

The compiled compact 2v2 screen emitted 3,025 rows. Its 16 shared observable fields matched accepted private diagnostic rows within each format's recorded precision (maximum HP output difference 0.004998 from six-vs-two-decimal recording and maximum HP fraction difference 0.000001; all categorical decisions and turn counts exact). Screening flag labels are not a diagnostic field and were not compared.

## Boundaries

The neutral fixture deliberately excludes the real roster and game-specific action/state hooks, including the private production-specific optimized screening kernels. The generic Numba kernel retains the generic optimized architecture with current shared-rule behavior, not the newer production-specific optimization or performance claim. Verification concerns deterministic fixture behavior and the tested scopes; it does not establish all final hero balance, all gated game progression, or every private production execution path. The 5v5 full-grid parity compares the public diagnostic and screening loops, not a full private four-path comparison. Earlier historical snapshot remains separately labeled.

Fixture SHA-256: Git-stored LF blob `8b6ae8c094ee9260662d8bf68a6f110eacd59182c1b0aa36459a1105c6d81e8e`; Windows CRLF generation `2bcbc713164b6a996192e58408a693e4a1fd5fc74d7d5ab27552fa99f7e51e49`. Receipt tests compare CSV line contents to tolerate line endings.
