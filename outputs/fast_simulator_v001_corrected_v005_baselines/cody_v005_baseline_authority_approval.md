# Cody Approval — Corrected v005 Baseline Authority

Decision: APPROVED_AS_PROVISIONAL_WORKING_V005_BASELINE_AUTHORITY

Date: 2026-05-20

Cody approved `ce03001 Add corrected v005 opcode simulator baselines` as the working v005 baseline authority for the next downstream work.

Scope of approval:
- Corrected v005 opcode baselines may replace old saved baselines as the current working simulator baseline authority.
- Old saved baselines remain historical comparison artifacts only.
- Old baselines are quarantined for dead-taunter affected rows.
- Downstream balance analysis may resume from corrected v005 baselines after this approval checkpoint.
- Further simulator optimization may continue, but all future optimization must validate against corrected v005 behavior, not old saved baseline behavior.

Required validation rule for future optimization:
- Any optimized simulator path must preserve corrected v005 behavior.
- Dead-taunter behavior must match v005:
  If the taunter is no longer alive when the taunted unit would act, the Taunt effect is removed/ignored and the actor proceeds under normal action rules unless another active CC/Taunt prevents it.
- Optimization target: at least 1500 rows/sec if practically achievable without breaking parity/validation.
- Performance does not override correctness.

Status: APPROVED_BY_CODY
