# Case-Study Per-Battle Evidence 5v5 (E4 data)

- Date: 2026-07-06. HEAD `35dd52d`. Version v001. Output type: raw sim data.
- Task goal: CASE_STUDY_SIM.md evidence item E4 — diagnostic per-battle 5v5
  run (default max_ticks 500), as the data source for the case-study
  tick-count distribution histogram (tools/case_study_charts.py).
- Run: serial workers=1, 15,876 rows, tick_cap_rows 7,582 (rate 0.4776 at
  the 500 cap on this 5v5 packet), 7,140.301895 rows/sec warm.
- Key file: packet_5v5_battles.csv (83-column per-battle rows; tick_count
  column is the histogram source) — RETAINED deliberately.
- packet_5v5_flagged_replays.jsonl (22,716,247 bytes) deleted after hashing
  (not needed for charts; regenerable): SHA-256
  5d5fc905bc1e32de2b9171a4a8714dd74c302dc0f20d53f384415fb4689ca9b1.
- Classification: RAW_SIM_DATA (see authority_status.md).
