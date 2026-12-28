# Current generic reference combat engine

The reference engine here is a neutral-module-only extraction of the accepted December 18, 2026 simulator rules. It includes the original eleven synthetic test modules, current caster-turn and death cleanup, grouped hit resolution, and generic selection, damage and shield rules. It does not include the private game-specific roster or the latest optimized/native paths. It is deliberately a reference implementation, not a speed benchmark or entire game release.

Use a separate Python 3.9-3.12 virtual environment from the historical simulator in the parent folder, because both expose `idle_hero_sim` modules.

Windows PowerShell:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e .
.\.venv\Scripts\python.exe -m unittest tests.test_current_rules tests.test_public_receipts -v
.\.venv\Scripts\python.exe -m idle_hero_sim.packet_runner --mode run-packet --packet 1v1 --workers 1 --max-ticks 500 --output-dir ../reference-run
```

macOS/Linux:

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -e .
.venv/bin/python -m unittest tests.test_current_rules tests.test_public_receipts -v
.venv/bin/python -m idle_hero_sim.packet_runner --mode run-packet --packet 1v1 --workers 1 --max-ticks 500 --output-dir ../reference-run
```

All 22 included checks passed on Windows using the pinned dependencies and a fresh local wheel installation: 20 current rule-derived tests, an exact retained 1v1 fixture replay, and an intentional in-memory damage-formula fault that must be caught. The current reference extraction and installed wheel output were compared to the separate accepted current private neutral reference. The full 1v1 and 2v2 packets and 200 bounded rows each of 3v3, 4v4 and 5v5 returned 3,746 identical battle rows across all 100 recorded fields and 17,142 identical unit-metric rows across 52 fields. All tested CSV bytes matched. The newer rules are materially different from the historical September sample. The public fixture contains only neutral synthetic modules. These results qualify the tested reference path and output scopes, not the entire production simulator or every possible team pairing. See [verification](VERIFICATION.md).
