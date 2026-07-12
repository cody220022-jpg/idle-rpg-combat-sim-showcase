# Case-Study Parity Console Capture (E8)

- Date: 2026-07-06. HEAD `35dd52d`. Version v001. Output type: audit.
- Task goal: CASE_STUDY_SIM.md evidence item E8 — run both parity modes and
  preserve the console output as a portfolio-citable text artifact.
- Results (parity_console_output.txt, verbatim):
  - legal-5v5: 15,876 battles (126 x 126 ordered incl. mirrors), max ticks
    500, mismatching battles 0 — PASS.
  - random fuzz: 1,000 battles, seed 12345, max ticks 500, mismatching
    battles 0 — PASS.
- Scope note carried from the tool itself: HP compared as per-SIDE sums with
  exact float equality (screening exposes no per-unit HP); the test proves
  the two Numba loops agree with each other.
- Classification: AUDIT_EVIDENCE (see authority_status.md).
