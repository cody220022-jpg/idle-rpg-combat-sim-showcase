# Corrected v005 Baseline Summary

## Purpose

This folder contains corrected v005 opcode packet baselines for 1v1 through 5v5. These are technical baseline-recovery outputs, not balance analysis.

## v005 Dead-Taunter Rule

```text
If the taunter is no longer alive when the taunted unit would act, the Taunt effect is removed/ignored and the actor proceeds under normal action rules unless another active CC/Taunt prevents it.
```

## Why Old Baselines Are Partially Contaminated

The old saved baselines remain useful for broad comparison, but they preserve old/current dead-taunter behavior on affected rows. Cody accepted this as a prior audit gap and instructed that v005 is authoritative for the dead-taunter edge case.

## Corrected Packet Counts

- 1v1: 81 rows, 18 tick-cap rows
- 2v2: 1296 rows, 170 tick-cap rows
- 3v3: 7056 rows, 841 tick-cap rows
- 4v4: 15876 rows, 2135 tick-cap rows
- 5v5: 15876 rows, 2915 tick-cap rows

## Differences vs Old Saved Baselines

- 1v1: 0 affected rows (0.000000%), 0 unexplained
- 2v2: 28 affected rows (2.160494%), 0 unexplained
- 3v3: 450 affected rows (6.377551%), 0 unexplained
- 4v4: 1687 affected rows (10.626102%), 0 unexplained
- 5v5: 2445 affected rows (15.400605%), 0 unexplained

Unexplained difference count: 0.

## Validation and Determinism

Opcode validation: PASS.

Output schema matches `BATTLE_FIELDS`: YES.

Active/inactive module scan: PASS.

Deterministic repeat checks:

- 1v1 full: PASS
- 3v3 full: PASS
- 5v5 first 1000 rows: PASS

## Performance

Overall corrected baseline generation rows/sec: 526.927116.

5v5 rows/sec: 445.247623.

- 1v1: 208.323582 rows/sec over 81 rows
- 2v2: 860.494689 rows/sec over 1296 rows
- 3v3: 844.690546 rows/sec over 7056 rows
- 4v4: 522.958099 rows/sec over 15876 rows
- 5v5: 445.247623 rows/sec over 15876 rows

## Replacement Decision

These corrected baselines are technically ready to replace the old saved baselines as the next v005 authority after Cody review. Balance analysis can resume only after Cody approves this corrected baseline recovery.

Status: GREEN_CORRECTED_BASELINES_READY.
