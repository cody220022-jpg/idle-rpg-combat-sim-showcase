# Commands Run (charts, 2026-07-06, HEAD 35dd52d)

```powershell
.\.venv\Scripts\python.exe -m pip install matplotlib   # -> matplotlib 3.9.4; pins verified unchanged
# all 8 validation suites re-run: 129 tests OK (gate for accepting the install)
.\.venv\Scripts\python.exe tools\case_study_charts.py
```

tools/case_study_charts.py defaults point at the two case-study data folders;
--screening-dir / --perbattle-dir / --output-dir override them.
