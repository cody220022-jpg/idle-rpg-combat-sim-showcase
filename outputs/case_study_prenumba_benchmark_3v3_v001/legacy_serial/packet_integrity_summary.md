# Packet Integrity Summary

- Active module count: 9
- Active modules: Basic Tank, DEF Shield Taunt Tank, HP Shield Tank, Basic DPS, Single-Target Burst DPS, Speed DPS, Basic Support, High-ATK Healer, Shield/HoT Support
- Inactive preserved definitions: Fast Taunt Tank, DoT DPS.
- Smoke rows are wiring checks only and are not balance evidence.
- Unit metrics are exported from existing Metrics counters; no new combat behavior was added.
- run-packet unit metrics are opt-in with --emit-unit-metrics to avoid unexpectedly large CSVs on full packets.
- Power Level tiebreaking is not active because the formula is deferred in source docs.
- Role-aware formation assignment is a packet-runner policy because the source docs require fixed occupied positions but do not define this exact role priority ordering.
- Full packet execution, rollups, changed-matchups-only comparisons, and dominance/oppression follow-ups require separate approval.
- JSONL output is intentionally limited to flagged/sample replay summaries, not one file per battle.
