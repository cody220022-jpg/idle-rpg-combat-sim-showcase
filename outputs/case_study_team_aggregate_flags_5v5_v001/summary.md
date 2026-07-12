# Case-Study Team-Aggregate Flags Demo 5v5 (E7)

- Date: 2026-07-06. HEAD `35dd52d`. Version v001. Output type: raw sim data.
- Task goal: CASE_STUDY_SIM.md evidence item E7 — STALL/aggregate-flags demo:
  team-aggregate mode on the real 9-module 5v5 packet with the opt-in Layer-3
  flag CSVs enabled.
- Command: ihbsim team-aggregate --packet 5v5 --flags (see commands_run.md).
- Run: workers omitted -> runner default serial; 15,876 battles, 126 team
  rows, 4,525.673964 battles/sec warm. Flags: 541 flag rows
  (packet_5v5_team_aggregate_flags.csv) + 541 followup rows
  (packet_5v5_team_diagnostic_followups.csv).
- Thresholds in code (codebase/idle_hero_sim/team_aggregate_flags.py):
  STALL_TICK_CAP_CAP = 0.20, MIN_ROWS_FOR_ROBUST = 12, ROBUST_Z_CUT = 3.0,
  ROBUST_Z_SAT = 6.0. Framing per the flags layer's design record: these are
  diagnostic signals, not final balance verdicts.
- Classification: RAW_SIM_DATA (see authority_status.md).
