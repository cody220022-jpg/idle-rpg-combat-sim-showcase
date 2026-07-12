# File Manifest — case_study_perbattle_evidence_5v5_v001

Task: CASE_STUDY_SIM.md E4 (tick-histogram data source). Date 2026-07-06.
HEAD `35dd52d`. v001. Raw sim data; classification in authority_status.md.

| Path | Role |
| --- | --- |
| summary.md / commands_run.md / file_manifest.md / authority_status.md | Required metadata |
| packet_5v5_battles.csv | 15,876 x 83-column per-battle rows (14,388,793 bytes) — histogram chart source (RETAINED deliberately) |
| packet_5v5_team_summary.csv / packet_5v5_module_summary.csv | Packet catalogs |
| packet_5v5_run_summary.json | Runner stats (7,140.301895 rows/sec warm; tick_cap_rows 7,582) |
| config_snapshot.json / config_snapshot_hash.txt | Config provenance |
| run_manifest.md | Runner standard metadata |

Deleted after hashing (regenerable via commands_run.md):
packet_5v5_flagged_replays.jsonl, 22,716,247 bytes, SHA-256
5d5fc905bc1e32de2b9171a4a8714dd74c302dc0f20d53f384415fb4689ca9b1.
