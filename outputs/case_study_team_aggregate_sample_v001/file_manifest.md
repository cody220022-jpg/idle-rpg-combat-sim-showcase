# File Manifest — case_study_team_aggregate_sample_v001

Task: CASE_STUDY_SIM.md E13 (210-column sample). Date 2026-07-06. HEAD
`35dd52d`. v001. Raw sim data; classification in authority_status.md.

| Path | Role |
| --- | --- |
| summary.md / commands_run.md / file_manifest.md / authority_status.md | Required metadata |
| 1v1/ 2v2/ 3v3/ 4v4/ 5v5/ | Per-size packet_<size>_team_aggregate.csv (210 columns) + catalogs + run summaries + config snapshots |
| combined_run_summary.json | Combined stats (40,185 battles, 381 team rows, workers=4, 7,464.756264 battles/sec warm) |
| run_manifest.md | Runner standard metadata |

Nested per-size folders inherit this folder's authority per the AGENTS.md
nested-folder rule. Nothing deleted from this folder.
