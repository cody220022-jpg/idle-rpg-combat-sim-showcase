# Idle Hero RPG Simulation & Agent Operating Instructions

## Scope: All Agents

This document is the single living operating authority for EVERY agent that
works in this repository — currently Codex and Claude (CC), plus any future
agent Cody adds. "Agent" means whichever AI is performing the current task.

All rules here apply to ALL agents, EXCEPT the per-agent carve-outs in the
"Agent-Specific Rules" section near the end of this file. Anywhere the legacy
text below says "Codex must" or "Codex may," read it as "the acting agent
must/may" — it binds every agent unless an Agent-Specific subsection overrides
it for one agent.

Branch model, commit prefixes, file ownership, and isolation differ per agent
and are defined in "Agent-Specific Rules." New agents can be added there with
their own AGENT_LOG tag, branch namespace, and carve-outs.

\# Idle Hero RPG Simulation Validation Instructions



\## Project Goal



This repository is for Idle Hero RPG Phase 6 simulation validation.



Current task family:

Rebuild and validate Elite Level 1 generic module simulations, then introduce remaining stat systems one at a time.



\## Source of Truth



Primary source document:

source\_docs/Idle\_Hero\_RPG\_Phase6\_Combat\_Frameworks\_Combat\_System\_and\_Hero\_Roster\_GROUPED.md



Secondary sequencing/context source:

source\_docs/Idle\_Hero\_RPG\_Core\_Roadmaps\_and\_Design\_Rules\_GROUPED.md



Additional grouped source docs are available in source\_docs/ for later context, but they are not primary authority for the first baseline recovery task unless directly relevant.



Use grouped Markdown source docs as source truth.



Do not use memory, old PDFs, old raw simulation outputs, prior chat summaries, or old generated reports as authority.



Old simulation outputs, if later added, are historical context only. They are not source truth and must not be treated as validated.



\## Old Results Handling



For the first baseline recovery task, old\_results\_optional/ should be empty.



If old results are later added, Codex must not inspect or compare them unless the active task explicitly instructs it to do so.



Old results may only be used to understand:

\- previous packet shapes

\- old report formatting

\- old flagged concerns

\- possible comparison targets after a clean current baseline exists



Old results must not be used to decide:

\- formulas

\- stat weights

\- module values

\- balance conclusions

\- source-of-truth status

\- whether the current baseline is correct



If old results conflict with current source docs or current regenerated results, current source docs and regenerated results take priority.



\## Hard Scope Limits



Do not implement:

\- level scaling beyond Elite Level 1

\- star raise scaling

\- ascension scaling

\- gear

\- accessories

\- passives

\- summons

\- revive

\- actual hero-specific kits ([hero names redacted])

\- final hero profiles

\- economy balancing

\- game-mode difficulty curves

\- monetization values



Do not create final hero profiles.



Step 4 uses generic module families, not actual hero balancing.



\## Current Active First-Pass Assumptions



\- Test rarity/level: Elite Level 1 unless explicitly told otherwise

\- Passives: off

\- Element: off unless explicitly running an Element layer

\- Crit: off until explicitly running a Crit layer

\- Accuracy/Evasion hit/miss: off until explicitly running an Accuracy/Evasion layer

\- Summons: off

\- Revive: later packet

\- Randomness: deterministic seeds required whenever Crit or hit/miss is active

\- Ally targeting includes self unless source docs change this

\- Accuracy/Evasion budget remains reserved even when hit/miss is inactive



\## Combat Rules To Preserve


[Section body removed for the public mirror: game-design specifics (combat formulas / stat-weight values). The placeholder test rig implementation remains fully visible in codebase/idle_hero_sim/.]

## Stat Weight Context


[Section body removed for the public mirror: game-design specifics (combat formulas / stat-weight values). The placeholder test rig implementation remains fully visible in codebase/idle_hero_sim/.]

## Validation Method



Before making changes:

1\. Inspect existing code.

2\. Run existing tests.

3\. Rerun clean baseline packets.

4\. Record all outputs in organized files.



For each new stat layer:

1\. Make the smallest possible code change.

2\. Add or adjust tests.

3\. Run mechanic probes.

4\. Rerun the same packets.

5\. Compare against previous layer and original baseline.

6\. Produce a human-readable report.

7\. Stop for review.



Do not combine multiple new stat layers in one task.



\## Output Requirements



Every run must produce:

\- Markdown summary

\- CSV result tables

\- changed-matchups-only CSV when applicable

\- raw logs or replay records when feasible

\- seed list when randomness is active

\- config snapshot

\- code diff summary

\- recommendation: GREEN / YELLOW / RED



Do not bury important results in raw logs only.



\## Decision Rules



GREEN:

\- tests pass

\- formulas match docs

\- result changes are explainable

\- no unexplained matchup flips



YELLOW:

\- possible variance issue

\- suspicious flips

\- noisy results

\- tick-cap changes need review

\- needs review before proceeding



RED:

\- formula mismatch

\- impossible crit/miss behavior

\- equal Accuracy/Evasion produces misses

\- shields/heals crit incorrectly

\- skill rotation or cooldown corruption

\- old conclusions invalidated by a bug

\- source docs are ignored or contradicted



\## Required End-of-Task Response



At the end of every task, report:



1\. exact files changed

2\. exact commands run

3\. tests passed/failed

4\. outputs generated

5\. unresolved assumptions

6\. whether AGENTS.md was followed

7\. what should be reviewed before the next task

8\. GREEN / YELLOW / RED recommendation



\## Do Not



\- Do not update source docs.

\- Do not silently change formulas.

\- Do not add broad future systems.

\- Do not optimize for speed over verification.

\- Do not summarize away raw evidence.

\- Do not continue into the next validation layer without explicit approval.



# Repository Operating Rules (All Agents)

## Sensitive-file approval gate

Before editing any sensitive source-truth or validation-protection file, Codex must stop and ask Cody for explicit approval.

Sensitive files include:

- `source_docs/**`
- PDFs or generated project documents
- grouped Markdown source-truth docs
- handoff/source-truth tracking docs
- validation tests that guard source docs or project source truth
- historical outputs/config snapshots
- any file outside `codebase/idle_hero_sim/` unless the current prompt explicitly names that file as editable

Codex may inspect these files freely.

Codex may propose exact edits.

Codex must not apply edits to these files until Cody approves the proposed change.

For `source_docs/**` changes, Codex must first print:
1. the exact file path,
2. the exact old text or section to replace,
3. the exact new text,
4. why the change is needed.

For validation guard changes, Codex must first print:
1. why the guard must change,
2. the exact proposed validation diff,
3. why the new guard is not broader than necessary.

Codex must wait for Cody approval before applying those edits.

## Commit rule

Do not commit unless Cody explicitly says to commit.

## Historical output rule

Do not edit historical outputs or config snapshots to make old tests appear current. Historical packet outputs must remain historically accurate.

## Source-truth rule

When updating project source truth, distinguish:
- current active source docs,
- historical outputs,
- generated reports,
- code implementation,
- validation tests.

Do not treat historical outputs as living source docs.

## Simulator Validation Checklist Authority

`fast_simulator_rule_checklist_v005.md` is the active fast-simulator implementation and validation checklist authority.

Codex must consult `fast_simulator_rule_checklist_v005.md` before:

- simulator code changes
- validation guard changes
- benchmark contract changes
- output schema changes
- proof-chain replacement
- simulator performance claims
- staging or committing simulator code

Checklist/source-rule failures override parity with buggy, stale, superseded, or otherwise non-authoritative implementations. Do not copy an implementation bug merely to achieve parity.

Current validation evidence must be mapped to all of:

- the checklist/source authority
- the actual validation script and command
- the evidence output folder

Diagnostic runner validation must include the diagnostic unit-metrics contract from `fast_simulator_rule_checklist_v005.md`:

- default diagnostic/packet output must not emit `packet_<packet>_unit_metrics.csv` unless explicitly requested
- explicit CSV unit-metric output must emit `packet_<packet>_unit_metrics.csv`
- explicit binary battle output must emit `packet_<packet>_battles_binary/manifest.json` plus binary shard files preserving every current `BATTLE_FIELDS` field, including team IDs, matchup context, outcome fields, and team-wide side totals
- explicit binary unit-metric output must emit `packet_<packet>_unit_metrics_binary/manifest.json` plus binary shard files
- binary unit-metric manifests must preserve every current `UNIT_METRIC_FIELDS` field, storage type, active/generated module list, shard path, row count, and enough dictionary metadata to decode every row
- binary import/export tooling must support exact filtering by any manifest field, battle-index ranges, module-specific export, team-ID export, selected-column export, and generated command references for every field/module/team present where applicable
- unit-metric rows must preserve one row per unit per battle
- unit-metric schema must match the current `UNIT_METRIC_FIELDS`
- serial and multiprocessing/sharded modes must produce equivalent unit-metric rows
- unit-metric totals must reconcile with battle-row side totals where applicable

A runner that only passes battle-row parity but drops optional diagnostic unit metrics is not fully validated for diagnostic use.

Required validation categories include:

- full diagnostic Numba validation
- screening Numba validation
- opcode validation
- legal-team parity
- random parity
- saved-baseline parity
- output-contract validation
- full/diagnostic real serial benchmark comparison
- real screening serial benchmark comparison
- exact pseudo benchmark evidence
- worker-ladder benchmark evidence
- pseudo benchmark limitation checks

RED validation blocks simulator progress and balance progress.

YELLOW validation allows only narrow review, documentation, or explicitly approved follow-up checks. YELLOW does not allow treating the simulator as final or broadly trusted.

Pseudo benchmark evidence is performance-only unless explicitly validated for balance. Current pseudo benchmark evidence is not balance-valid.

Checklist/code drift must be reported before trusting new outputs. Do not silently resolve or automatically fix drift.

Current worker-selection authority:

- `codebase/idle_hero_sim/fast_numba_runner.py` is the full diagnostic runner, supports optional multiprocessing, and retains serial workers=1 as its default.
- Diagnostic worker count is an execution setting only. Different worker counts must preserve canonical row order and combat results.
- New diagnostic worker-selection ladders skip workers=2 and begin at workers=4, then continue through workers=8, 12, 16, 20, and 24 under the normal accept-faster / repeat-first-failure / stop-second-failure rule. This does not change the serial workers=1 runner default or supersede preserved packet-specific recommendations.
- Current packet-specific diagnostic worker recommendations are recorded in `outputs/CURRENT_OUTPUTS_README.md`.
- Screening/exact-pseudo worker recommendations are packet-size-specific and recorded in `outputs/CURRENT_OUTPUTS_README.md`.
- There is no authoritative global default worker count.
- Worker count affects performance only and must not affect combat results.

Temperature-monitoring authority:

- Cody independently handles system-temperature monitoring.
- Missing or unavailable temperature telemetry is not a simulator-validation, benchmark-authority, or balancing gate.
- Do not assign YELLOW or RED solely because temperature telemetry was unavailable.

`codebase/README.md` may be stale or incomplete for the current validation gate. Do not rely on it alone for validation authority.

The living command/evidence map must be maintained in `outputs/CURRENT_OUTPUTS_README.md`.

## Output Classification and Authority

Every generated output must be classified so future Codex sessions can distinguish current authority from supporting or historical evidence.

Allowed authority-status labels:

- `CURRENT_AUTHORITY`
- `CURRENT_VALIDATION_EVIDENCE`
- `CURRENT_BENCHMARK_EVIDENCE`
- `AUDIT_EVIDENCE`
- `HISTORICAL_EVIDENCE`
- `RAW_SIM_DATA`
- `SCRATCH_RETAINED`
- `ARCHIVED_HISTORICAL_ONLY`
- `SUPERSEDED_DO_NOT_USE_AS_CURRENT_AUTHORITY`

Audit outputs are kept as audit evidence. Audit outputs include Codex regrounding reports, code-change checks, investigation reports, failure forensics, validation audits, review reports, and checks of whether an agent performed the requested work correctly. They must explain what was checked, what was found, why a decision was made, and what risk remains.

Benchmark outputs are kept as benchmark evidence. Benchmark outputs include serial benchmarks, multiprocessing benchmarks, pseudo benchmark reports, performance audits, worker ladders, bottleneck diagnostics, and benchmark comparisons. They must explain what was benchmarked, the settings used, the measured result, and the limitation/classification.

Codex must not treat an old output as current merely because its folder name sounds important. Folder names do not establish authority.

## Current Output Authority Manifest

The living current-output authority manifest is:

- `outputs/CURRENT_OUTPUTS_README.md`

Codex must read this manifest before using existing outputs as current validation, parity, benchmark, baseline, or proof-chain evidence.

Any task that changes output authority, validates a new baseline, replaces a benchmark, archives raw outputs, or creates a new output type must update `outputs/CURRENT_OUTPUTS_README.md`.

If a workflow or authority rule changes, update `AGENTS.md` and/or `outputs/CURRENT_OUTPUTS_README.md` before continuing simulator work.

## Raw Output Data Retention and Archive Policy

Raw simulation/result data should not remain active unless it is needed for current opcode/Numba parity validation, current diagnostic Numba validation, or current fast-screening Numba validation/baseline authority.

Raw data includes:

- giant battle CSVs
- raw packet dumps
- replay JSONL
- raw scratch packet outputs
- temporary packet folders
- historical full simulation result folders

Raw output data that is no longer current authority should be archived in-repo after Cody approves the move.

Archive folder pattern:

`archive/retired_outputs_not_current_authority_v###/<archive_group>/<original_folder_name>/`

Archived outputs are historical evidence only. They must not be treated as current validation, parity, benchmark, balance, or source-of-truth authority unless an active task prompt explicitly references them.

Do not move, archive, delete, or rewrite output evidence without explicit task approval.

## Audit and Benchmark Output Retention

Keep audit and benchmark reports that explain decisions, findings, limitations, and remaining risks.

Keeping an audit or benchmark report does not automatically make it current authority. Its authority status must be declared in its `authority_status.md` file and reflected in `outputs/CURRENT_OUTPUTS_README.md` when it affects the current proof chain.

Performance-only pseudo benchmark evidence must remain clearly marked as performance-only and not balance-valid.

## Required Output Naming Scheme

Use lower_snake_case for generated output folders and files.

Output folder pattern:

`outputs/<domain>_<action>_<scope>_v###/`

Scratch folder pattern:

`outputs/_scratch_<domain>_<action>_<scope>_v###/`

Archive folder pattern:

`archive/retired_outputs_not_current_authority_v###/<archive_group>/<original_folder_name>/`

Required naming tokens:

- `domain`: simulator area or workflow area, such as `screening_mode`, `exact_pseudo_packet`, `repo_bloat`, `output_archive`, or `instruction_update`
- `action`: work performed, such as `validation`, `benchmark`, `audit`, `cleanup_plan`, `reorganization_plan`, `code_validation`, or `serial_baseline`
- `scope`: concrete scope, such as `real_serial`, `9module`, `1v1_to_5v5`, or `agents_output_authority`
- `version`: `v001`, `v002`, `v003`, and so on

Examples:

- `outputs/screening_mode_validation_and_real_serial_baseline_v001/`
- `outputs/step02_exact_pseudo_code_validation_v001/`
- `outputs/full_repo_bloat_audit_cleanup_plan_v001/`
- `outputs/output_archive_reorganization_plan_v001/`
- `outputs/instruction_update_agents_output_authority_v001/`

Do not create ambiguous folders or files named only `output`, `outputs_new`, `test`, `results`, `final`, `latest`, `temp`, `misc`, `run`, `new_folder`, `stuff`, or similar vague names.

Standard report filenames, when applicable:

- `summary.md`
- `commands_run.md`
- `repo_state_start.md`
- `repo_state_final.md`
- `source_diff_audit.md`
- `validation_results.md`
- `parity_results.md`
- `benchmark_results.md`
- `benchmark_results.csv`
- `system_monitor_summary.md`
- `system_monitor_samples.csv`
- `risk_review.md`
- `recommendation.md`
- `file_manifest.md`
- `authority_status.md`

If a new output type needs a new filename, the filename must clearly describe its contents and the output folder summary must explain the naming scheme.

## Required Generated Output Folder Contents

Every retained top-level task/evidence output folder must include the required metadata files, unless the task explicitly classifies the folder as scratch/local/transient and excludes it from preservation:

- `summary.md`
- `commands_run.md` if commands were run
- `file_manifest.md`
- `authority_status.md`

Every retained top-level task/evidence output folder must contain enough metadata to connect it to the task:

- task goal
- prompt/action summary
- date if practical
- version number
- classification
- commands run
- files inspected
- files changed
- outputs created
- output type: audit, benchmark, validation, raw sim data, scratch, or archive

`authority_status.md` must clearly declare one of the allowed authority-status labels.

Nested runner-generated folders, run folders, shard folders, raw-result folders, or per-attempt folders may inherit authority from the nearest retained top-level parent folder if they are listed or described in that parent folder's `file_manifest.md`.

A nested folder needs its own `authority_status.md` and `file_manifest.md` only if it is promoted to independent evidence authority or committed/preserved separately from its parent.

## Evidence Preservation Decision Gate

Before advancing to the next benchmark packet, worker ladder, module count, simulation phase, or source-truth decision, every newly created evidence/output folder from the current task must have one explicit preservation decision:

1. committed/preserved with explicit paths,
2. labeled in `outputs/CURRENT_OUTPUTS_README.md` as untracked local evidence/support and unavailable in fresh checkout,
3. classified as scratch/transient/excluded,
4. classified as historical/superseded,
5. or marked unclear and blocked for separate review.

If a task creates current benchmark evidence, validation evidence, or source-truth audit evidence, Codex must stop and report the required preservation decision before continuing to the next module, packet, or workflow step.

## AGENT_LOG.md Verbose Logging Schema

Repository work must end with a concise but reconstructable `AGENT_LOG.md` entry unless the active prompt explicitly forbids editing the log.

Each new entry must include:

- date
- AI/tool name, such as `[codex]`, `[chatgpt]`, or `[claude]`
- branch
- HEAD
- prompt/task goal
- files inspected
- commands run
- what was found
- what changed
- why it changed
- outputs created
- validation/parity/benchmark result, including `not run` when prohibited or unnecessary
- current authority impact
- classification: GREEN, YELLOW, or RED
- whether anything was staged or committed
- next recommended step

Keep entries concise enough to scan, but verbose enough to reconstruct the task without relying on chat history.

## AGENT_LOG.md Staging Safety

`AGENT_LOG.md` must not be staged whole-file if it contains unrelated entries from prior tasks, other agents, or mixed history.

When `AGENT_LOG.md` has mixed unrelated changes, use one of these options:

1. leave `AGENT_LOG.md` unstaged and explicitly report that it remains dirty,
2. patch-stage only the task-relevant entry after Cody approval,
3. or stage the whole file only if Cody explicitly approves whole-file staging after a no-edit diff review.

Never include `AGENT_LOG.md` in benchmark, evidence, or source commits by default.

## Committed-vs-Working-Tree Authority Verification

Before any task relies on repo instruction/authority rules, Codex must verify whether the relevant rules/files are committed in HEAD or only present in the working tree.

For authority-sensitive tasks, check at minimum:

- `AGENTS.md`
- `outputs/CURRENT_OUTPUTS_README.md`
- `fast_simulator_rule_checklist_v005.md`
- any task-specific authority/checklist file

If an authority rule exists only in the working tree, Codex must report that explicitly and treat it as an authority-preservation risk. Do not treat working-tree-only rules as stable repo authority unless Cody explicitly approves using them for the current task.

## Exact Pseudo Worker-Ladder Authority

Old capped-row, range-limited, recovered, or superseded pseudo worker-ladder outputs must not be used as current exact-packet worker-selection authority.

Current exact pseudo worker selections must come only from the current exact all-size packet evidence named in `outputs/CURRENT_OUTPUTS_README.md` or from a newly approved exact all-size ladder task.

## Authority-Stability Gate Before Advancing

Do not start module 12, later pseudo packets, worker ladders, or new benchmark/simulation phases while repo authority is RED or while required current benchmark evidence/instruction authority is unpreserved.

Before advancing, verify:

- no staged files,
- source/result files are clean unless intentionally targeted,
- the current output authority manifest is tracked and clean or intentionally being updated,
- required benchmark evidence from the prior step is committed or explicitly classified,
- `AGENTS.md` instruction authority is committed or explicitly approved as working-tree-only for the task,
- `AGENT_LOG.md` staging status is reviewed and excluded, patch-staged, or approved.

## Pre-Task / Post-Task State Checks

Before any repo task, run and record:

- `git branch --show-current`
- `git rev-parse --short HEAD`
- `git status --short`
- `git diff --stat`
- `git diff --name-status`
- `git diff --cached --name-status`

Run `git log --oneline -8` when task history or current authority matters.

Stop and report if staged files exist, unexpected tracked source files are dirty, `source_docs/**` changed unexpectedly, or the branch does not match the active prompt.

At the end of every repo task, rerun and record the same branch, HEAD, status, diff, and cached-diff checks. Verify that no forbidden or out-of-scope files changed.

## Pre-Stage Review Rules

Do not stage unless Cody explicitly instructs staging in the active prompt.

Before any approved staging action:

1. Run `git status --short`.
2. Run `git diff --name-status`.
3. Run `git diff --cached --name-status`.
4. Review the exact intended paths and confirm no unrelated, historical, Claude-specific, generated raw, or source-truth files are included.
5. Stage only explicit approved paths.
6. Rerun `git diff --cached --name-status` and review the staged diff before any commit.

The existing bans on broad staging and cleanup commands remain mandatory.

Do not stage these unless Cody explicitly approves them by exact path:

- `AGENT_LOG.md` whole-file
- `.claude/`
- `CLAUDE.md`
- `CLAUDE*`
- `claude*`
- scratch folders
- `outputs/_scratch*/`
- caches
- `__pycache__/`
- `.pytest_cache/`
- validation-output folders under `codebase/`
- ZIP files
- raw historical outputs
- obsolete/superseded outputs
- old capped/range-limited pseudo worker-ladder outputs
- unrelated output folders
- instruction/authority report folders unless the task is specifically preserving those reports

Never use `git add .`.

Never use broad `git add outputs/`.

Always use explicit approved paths.

## Instruction Maintenance Rules

Treat `AGENTS.md` as the living repo-wide Codex operating authority and `outputs/CURRENT_OUTPUTS_README.md` as the living current-output authority manifest.

When a task changes workflow, output classification, proof-chain authority, archive policy, naming rules, logging requirements, validation gates, staging procedures, or preservation/cleanup behavior, update the relevant living instruction file before continuing simulator work.

Do not leave active workflow rules only in chat prompts, generated reports, or historical outputs.

## Commit Synchronization Rule

When Codex stages or commits any output folder, evidence folder, benchmark folder, audit folder, validation folder, instruction/workflow report, or authority-related file, Codex must update all living authority and manifest files required to keep the repo internally consistent before committing.

At minimum, before any such commit Codex must check whether the commit requires updates to:

- `outputs/CURRENT_OUTPUTS_README.md`
- `AGENTS.md`
- `AGENT_LOG.md`
- any task-specific authority/checklist file

If a committed folder changes from untracked/local/scratch/superseded status to preserved tracked evidence, `outputs/CURRENT_OUTPUTS_README.md` must be updated in the same commit unless Cody explicitly instructs otherwise.

Codex must not commit preserved evidence while leaving the living manifest saying that evidence is still untracked, local-only, scratch, superseded, or unavailable in fresh checkout.

## Milestone Backup Rule

After any commit Cody designates a milestone, the acting agent creates a full-history bundle (`git bundle create C:\IdleHeroRPG_Backups\idleherorpg_full_backup_<date>.bundle --all`), verifies it (`git bundle verify`), records the result in AGENT_LOG.md, and reports the bundle path to Cody for upload to the private backup repository. Agents never upload; the credential boundary stays with Cody. (Added 2026-07-12 with Cody's explicit approval of this exact text.)

## No Leftover Task Output Rule

After every task that creates outputs, scratch folders, benchmark runs, validation runs, raw logs, report folders, ZIPs, caches, or temporary files, Codex must resolve every newly created path before ending the task.

Each new path must be one of:

1. preserved and staged/committed when Cody approves committing,
2. preserved but intentionally left untracked with an explicit manifest/log note,
3. moved to an approved archive location,
4. deleted after required summary evidence has been preserved,
5. classified as scratch/transient and deleted before final response,
6. or explicitly blocked for Cody review with exact paths listed.

Codex must not leave new untracked task folders behind silently.

If raw runner output is only needed to compute summaries, parity checks, benchmark tables, or reports, Codex must preserve the summarized evidence and delete the raw scratch output before final response, unless Cody explicitly asks to retain the raw data.

If raw output is needed as current validation, parity, benchmark, or proof-chain evidence, it must be placed in a properly named retained output folder with required metadata files and reflected in `outputs/CURRENT_OUTPUTS_README.md`.

This rule does not authorize deleting pre-existing untracked folders without Cody approval. Pre-existing untracked folders must be classified separately.

## Output Naming And Organization Enforcement

Generated retained output folders must use the repo naming scheme:

`outputs/<domain>_<action>_<scope>_v###/`

Scratch folders must use:

`outputs/_scratch_<domain>_<action>_<scope>_v###/`

Archive folders must use:

`archive/retired_outputs_not_current_authority_v###/<archive_group>/<original_folder_name>/`

Names must be specific enough to identify the workflow, packet/module count, scope, and version. Avoid vague names such as `output`, `results`, `run`, `test`, `new`, `temp`, `final`, or `latest`.

Before final response, Codex must check for newly created vague or nonconforming output names and either rename them with approval if needed, delete them if scratch, or report them as blocked for Cody review.


============================================================
AGENT-SPECIFIC RULES
============================================================

The rules above this section apply to ALL agents. The rules in this section are
per-agent carve-outs (branch model, commit prefix, file ownership, isolation).
Where an agent-specific rule conflicts with a shared rule above, the
agent-specific rule wins for that agent only. Cody may add a new agent by
creating a new "<Agent> specific" subsection with that agent's AGENT_LOG tag,
branch namespace, owned paths, and carve-outs.

## All Agents (shared)

- Each agent records its work in AGENT_LOG.md under its own tag ([codex],
  [claude]/[CC], or a future agent's tag) per the AGENT_LOG schema above.
- Each agent stays on its own approved branch and does not switch to, merge,
  rebase onto, pull from, or commit on another agent's branch unless Cody
  explicitly instructs it in the current prompt.
- Each agent ignores other agents' agent-specific files by default (do not read,
  edit, delete, stage, commit, or use them as evidence). The shared AGENT_LOG.md
  is the explicit exception every agent reads and updates.
- No agent commits unless Cody explicitly says to commit. All staging uses
  explicit paths; the bans on `git add .`, `git add -A`, broad `git add
  outputs/`, `git clean -fd`, and `git clean -fdx` apply to every agent.
- An agent must not treat another agent's untracked metadata or work artifacts
  as production-source dirtiness.

## Claude (CC) specific

- Branch model: Claude does its work on a `claude/<feature>` branch it creates
  (not directly on master/main). When the work is finished, Cody has Codex
  review it; if it passes review it is committed and merged to master, so master
  ends up containing the completed work. Master holding Claude's reviewed work is
  the intended end state, not a branch-isolation violation.
- Commit prefix: `[CC]` on the subject line, plus a
  `Co-Authored-By: Claude <noreply@anthropic.com>` trailer.
- Codex-authored files: before editing a file Codex authored or last modified,
  Claude checks `git log` for ownership and flags it to Cody. Structural changes
  to Codex-authored simulator files need Cody approval first. Claude never
  deletes or rewrites Codex-authored files without explicit Cody approval by
  exact path.
- Plan before code: for structural, multiprocessing, schema, or
  validation-affecting changes, Claude presents a plan and waits for explicit
  Cody approval before writing code. Claude does not proceed unilaterally
  between approved steps and flags gaps instead of fabricating them.
- Claude owns `.claude/`, `CLAUDE.md`, `CLAUDE*`, and `claude*`; other agents
  leave them alone per the All-Agents rule.

## Codex specific

Claude Code may have its own repo files and its own Git branch.

Codex must stay on the approved Codex/current production branch unless Cody explicitly instructs otherwise in the current prompt.

Codex must not switch to, merge, rebase onto, pull from, or use Claude's branch unless Cody explicitly instructs it.

Codex must ignore Claude-specific files/folders by default.

Claude-specific paths include, but are not limited to:
- .claude/
- CLAUDE.md
- CLAUDE*
- claude*
- any clearly Claude-specific local metadata, branch artifact, or work artifact

IMPORTANT EXCEPTION:
Codex may read and edit the shared AI activity log file, currently referred to as AGENT_LOG.md / agents log md, even if it is inside a Claude-related folder.

The shared AI activity log exists to track what each AI does in the repo and may contain instructions for how Codex should update it. Codex must follow that log rule anytime Codex performs repo work.

For all other Claude-specific files:
- do not read them
- do not edit them
- do not delete them
- do not stage them
- do not commit them
- do not use them as evidence
- do not treat their untracked presence as production-source dirtiness

Before any Codex repo task, Codex must run:
- git branch --show-current
- git status --short
- git diff --stat
- git rev-parse --short HEAD

Codex must stop and report if:
- it is on a Claude branch
- Claude-specific files other than the shared AI activity log are staged
- production source is dirty outside the task scope
- source_docs changed unexpectedly
- branch state does not match the prompt's expected Codex branch

Codex may continue if:
- production tracked source is clean except intended task files
- no files are staged
- source files are clean unless the task explicitly targets source
- benchmark result JSON/CSV/TXT files are clean unless the task explicitly targets them
- every pre-existing dirty file is identified and explicitly included in or excluded from the exact task scope
- the only unexpected untracked paths are Claude/tool metadata, the shared AI activity log, and approved output evidence folders

A dirty working tree is not automatically a blocker if the dirtiness is pre-existing, classified, and excluded from the task. Unclassified dirtiness or unexpected staged files are blockers.

Codex must never use broad staging or cleanup commands:
- no git add .
- no git add -A
- no git clean -fd
- no git clean -fdx

All staging must use explicit paths.

============================================================


