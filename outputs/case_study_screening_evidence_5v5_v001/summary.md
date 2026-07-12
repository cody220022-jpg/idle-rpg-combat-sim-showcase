# Case-Study Screening Evidence 5v5 (E3 data)

- Date: 2026-07-06. HEAD `35dd52d`. Version v001. Output type: raw sim data.
- Task goal: CASE_STUDY_SIM.md evidence item E3 — real 9-module 5v5 broad
  screening with opt-in per-matchup compact battle results, as the data
  source for the case-study win-rate heatmap (tools/case_study_charts.py).
- Command: see commands_run.md. Run: serial workers=1, max_ticks 500,
  15,876 rows (126x126 ordered incl. mirrors), tick_cap_rows 7,582,
  10,935.321253 rows/sec warm, total_warm_elapsed 1.451809 s.
- Key files: compact_battle_results.csv (15,876 per-matchup rows: defender/
  attacker team ids, raw and arena outcomes, tick_count, tick_cap_reached,
  HP-remaining pcts) — the heatmap source; team_summary.csv (lean 9-column
  per-team win rates); packet_5v5_team_catalog.csv (team definitions).
- Classification: RAW_SIM_DATA (see authority_status.md).
