<!--
SPDX-FileCopyrightText: 2026 Sjors Robroek

SPDX-License-Identifier: MPL-2.0
-->

# Analyze: Flow engine and gate policy

**Date**: 2026-11-28
**Spec**: [spec.md](spec.md) | **Plan**: [plan.md](plan.md) | **Tasks**: implement step `bhn-mol-g7o`, graph in
[tasks.graph.json](tasks.graph.json)
**Inputs**: [critique.md](critique.md) (C1 to C8), [security-review.md](security-review.md) (S1 to S5),
[checklists/](checklists/), [task-review.md](task-review.md) (T1 to T13), the cross-spec ledger's 001 section and
lead decisions, and the spec 011 conformance checklist.

**Verdict**: ready for the lead's review after fix pass 2 (see [Analyze check, fix pass 2](#analyze-check-fix-pass-2)).
Every finding is fixed or deferred with its phase or ruling, every checklist item passes, and every active FR has a
task. Seven owner questions remain, all on behaviour a user sees or on a phase move.

## Findings

Dispositions: 55 fixed, 2 deferred, 1 lead-approved exception, 0 rejected.

Severity: the two lows, C8 and T13, are fixed in the text. Under the owner's rule for lows, they are also tracked in
bead `bhn-oqqy`, "001 low review findings" (P3, `review-low`), with one acceptance line each and `related` links to
the tasks that carry them. Every high and medium is fixed here, or deferred below with its phase.

### Plan critique

| Source | Disposition |
| --- | --- |
| C1, release approval | Fixed: spec FR-057, FR-046, US7 scenario 5, SC-008; data-model, `StageCheckActivation.gates`; tasks `bhn-9fbb` (the step), `bhn-ixp` (the check), `bhn-cqv` (the condition) |
| C2, build dependencies | Fixed: plan, Build order B3 and B8; B3 publishes fragment names and `bhn-51k4` checks the files; `bhn-ixp` builds on 011's declared signature; `bhn-ibwg` waits on `bhn-ixp` |
| C3, Phase 3 binding | Fixed: spec FR-052 (binding paragraph); plan B11; tasks `bhn-3ki5`, `bhn-gxp0`, with spec 009 and spec 24 downstream |
| C4, SC-005 | Fixed: spec SC-005, US5 scenario 4; task `bhn-4hxg` |
| C5, loader aggregation | Fixed: spec FR-004, FR-042, SC-003, US2 scenario 4; task `bhn-5xx` |
| C6, VOID timing | Fixed: spec FR-017, US3 scenarios 4 and 5; research R10; data-model, staged gate; tasks `bhn-bq8`, `bhn-pfx`, `bhn-qgpq` |
| C7, Phase 2 evidence inputs | Fixed: spec FR-060, SC-006; research R2; data-model, `RecordFacts` and `FactReader`; tasks `bhn-bmzl`, `bhn-lnu`, `bhn-fl87` (final SC-006 run on the real adapter) |
| C7, real producers of the late facts | Deferred: Phase 4. Check orchestration, the critique verdicts and IR-172's handoff aren't filed. Swap `bhn-e3aj`, gate `bhn-atn9` |
| C8, block coverage | Fixed: FR-037 and FR-055 map to `bhn-3ki5`'s chain and audit-absent cases; FR-033 is marked met on `main` (spec FR-033), with a regression case in `bhn-et3` |

### Security review

| Source | Disposition |
| --- | --- |
| S1, writes across files | Fixed: spec FR-061, SC-012; research R17; tasks `bhn-sbmn` (boundary: `test_boundary_conflict`, `test_boundary_failure_between_writes`), `bhn-v4jn` (consumers: `test_*_failure_then_retry`, `test_overlapping_policy_set_and_transition`) |
| S2, file boundary | Fixed: spec FR-062; task `bhn-sbmn` (`test_read_escapes_project_root`, `test_read_escapes_provider_package`, `test_read_through_symlinked_parent`, `test_read_non_regular_file`, `test_write_to_symlink_target`) |
| S3, resource bounds | Superseded by security cut S23 (bead `bhn-5wqf.23`): FR-063 caps files at a fixed 4 MiB and 64 levels, and activation lists have no bound, so `test_activation_list_over_bound` is gone. History: fixed in spec FR-063; research R18; task `bhn-jg26` (`test_flow_file_over_size_bound`, `test_flow_file_over_depth_bound`, `test_policy_file_over_size_bound`, `test_diagnostics_cap`, `test_activation_list_over_bound`, `test_shipped_flow_within_bounds`) |
| S3, CEL cost budget | Deferred with spec 002, which leaves cost budgets out of scope (002, Assumptions), with no phase set. Superseded by security cut S23 (bead `bhn-5wqf.23`): activation lists have no bound, so nothing caps a comprehension's work until 002 sets a budget. History: the activation-list bound of FR-063 capped a comprehension's work meanwhile |
| S4, diagnostic disclosure | Fixed: spec FR-064; tasks `bhn-zmw6` (`test_finding_paths_not_host_paths`, `test_excerpt_bounds`, `test_excerpt_omits_sensitive_value`, `test_logs_hold_no_source`), `bhn-8y9r` (reruns them on 008's finding) |
| S5, evidence consistency | Fixed: spec FR-065; research R16; task `bhn-u6w` (`test_freeze_bytes_changed`, `test_freeze_manifest_changed`) |

### Checklist items that failed

| Source | Disposition |
| --- | --- |
| api CHK002 | Fixed: FR-050, FR-052, FR-053, FR-056 |
| api CHK005 | Fixed: FR-054 |
| api CHK007 | Fixed: FR-004, FR-042, SC-003 |
| api CHK009 | Fixed: FR-052 |
| flow CHK004 | Fixed: SC-005 |
| flow CHK005 | Fixed: FR-017 |
| flow CHK008 | Fixed: FR-004, FR-060 |
| flow CHK009 | Fixed: FR-058, FR-059 |
| security CHK003 | Fixed: FR-062 |
| security CHK004 | Fixed: FR-064 |
| security CHK005 | Fixed: FR-063 |
| security CHK007 | Fixed: FR-047 |
| security CHK008 | Fixed: FR-061, SC-012 |
| security CHK009 | Fixed: FR-057 |

### Task review

| Source | Disposition |
| --- | --- |
| T1, swaps outside the gates | Fixed: `bhn-ur0w` waits on every Phase 2 task, all eight Phase 2 swaps included. `bhn-1mgn` waits on `bhn-ur0w`, and the new final gate `bhn-atn9` waits on all 42 other tasks. `bhn-3ki5` waits on `bhn-bnny` and `bhn-6en6`, and `bhn-gxp0` on `bhn-6en6`. Smoke commands: `uv run python -m flow_run --record-copy <copy>`, with `--through-chain` at Phase 3 and `--facts producers` at Phase 4. Deferred past Phase 2: `bhn-e3aj` only |
| T2, loader and end-to-end order | Fixed: `bhn-5xx` waits on `bhn-sock` and `bhn-occu`; `bhn-lnu` reaches `bhn-9fbb` through `bhn-ixp` and `bhn-qgpq` |
| T3, interpreter scope | Fixed: `bhn-fcc` is the transition core; new `bhn-qgpq` wires next actions, obligations and the merge into the public transition. No edge reversed |
| T4, S1 recovery | Fixed: `bhn-sbmn` holds the writer and boundary; new `bhn-v4jn` tests failure, fresh read and retry on policy, transition and freeze, and the overlapping CLI and agent calls |
| T5, C7 interfaces | Fixed: `bhn-lnu` names each source; gated advances write a decision and plain edges none; `bhn-fl87` reruns the end-to-end test on the real adapter |
| T6, approval baseline | Fixed: `bhn-ixp` holds the whole stage-check acceptance and waits on `bhn-9fbb`; `test_release_unapproved`, `test_sealed_bundle_writer_is_none`. FR-044, FR-046 and SC-008 reconciled |
| T6, `bhn-ibwg` blocks on `bhn-ixp` | Lead-approved exception: the single authorized 011 edge, kept |
| T7, edges and producers | Fixed: the edge to `bhn-eua` is removed, and `bhn-sock` has its `external_dependency`. Swap texts say `related`, never blocks. Live producers linked: `bhn-635k`, `bhn-4wby`, `bhn-hzwe`, `bhn-vmhn`, `bhn-jyf5`. `bhn-58gb` and `bhn-e3aj` keep a note, because their producers aren't filed |
| T8, frozen-marker reader | Fixed: spec FR-047; `bhn-u6w` adds `frozen()` and `test_frozen_reader`; related to 003's `bhn-psgd`, `bhn-csex`, `bhn-h9md` |
| T9, S2, S4, S5 cases | Fixed: `bhn-sbmn`, `bhn-zmw6`, `bhn-8y9r` (waits on `bhn-zmw6`), `bhn-u6w` |
| T10, binding acceptance | Fixed: `bhn-3ki5`, `bhn-gxp0` (argument budget, outbound commit, audit and provenance, audit-absent, unchanged state on reads); the job `ResultFinaliser` is marked not applicable |
| T11, partial acceptance | Fixed, one case per task: hand-edited stage, `bhn-fcc` (`test_hand_edited_stage`). Approved user VOID, `bhn-bq8`. Omitted obligations, `bhn-5yn`. CONCEPT, `bhn-ice`. "First", `bhn-pfx`. `benchhand policy get`, linked to 009's `bhn-xooa` |
| T12, profile placement | Fixed: spec FR-059; `bhn-cqv`, new `bhn-3srt` (`test_profile_findings_block_from_specify`) |
| T13, implicit tests | Fixed: `bhn-jg26`, `bhn-8y9r`, `bhn-1mgn` and `bhn-ur0w` name their tests and commands |

### Cross-spec ledger, 001 section

| Source | Disposition |
| --- | --- |
| 001-Q1 | Fixed: plan, Build order B4 and B5, Questions; swaps `bhn-6en6`, `bhn-bnny` |
| 001-Q2 | Fixed: spec FR-052, FR-053, Assumptions; plan, Contracts; data-model, guide section |
| 001-Q3 | Fixed: spec FR-030, FR-050, FR-052; data-model, descriptors |
| 001-Q4, 007-M6 | Fixed: spec FR-020; research R12; swap `bhn-bwew` on 007's `bhn-vmhn` |
| 001-Q5, 007-M3 | Fixed: spec FR-058; tasks `bhn-occu`, `bhn-cqv` |
| 001-Q6 | Fixed: plan, Build order B10; swap `bhn-58gb` |
| 001-M4 | Fixed: spec FR-004 |
| 001-M10 | Fixed: spec FR-054; task `bhn-3ki5` |
| 003-M1 | Fixed: spec FR-047; task `bhn-u6w`. Read against 003's plan M1: this spec names the reader, and 003's baselines read it |
| 003-M2 | Fixed: spec FR-044, worded as 003's plan M2 proposes; `test_sealed_bundle_writer_is_none` |
| 005-M10, 001-M12 | Fixed: spec FR-059; IR-166 stays with spec 008 |
| 002-M1 | Fixed: spec Assumptions; plan B3; task `bhn-cqv` names the lists 002's B8 writes |
| 002-M2 | Fixed: research R6; data-model `FlowCel`; task `bhn-5xx` |
| 002-M3 | Fixed: spec FR-060; research R2; tasks `bhn-sock`, `bhn-cqv` |
| 002-M4 | Fixed: spec FR-007 |

### Analyze check, fix pass 2

Source: [analyze-check.md](analyze-check.md) (GPT-6.2-sol, verdict blocked). Three highs and seven mediums: 9
fixed, 1 deferred by a lead ruling, 1 sent to the owner. The check raised no lows, so `bhn-oqqy` is unchanged.

| Source | Disposition |
| --- | --- |
| S1 / T4, commit boundary (high) | Fixed. Text: spec FR-061 (commit point, completion, pending and effective, failure and retry), SC-012 and Key Entities; research R8, R10 and R17; data-model, `WriteBoundary` and `DecisionWriter`; plan B4. The boundary adopts spec 003's write primitive at analyze commit `a4aa0eda`. That is the no-replace rename of 003 FR-008 and research R2 (bead `bhn-q6ve`) and the no-follow folder handles of 003 FR-063 and research R16 (`bhn-kumu`), both `related` to `bhn-sbmn`. Tests in `bhn-sbmn`: `test_boundary_commit_one_winner`, a failure at each of four points with a fresh read, and `test_boundary_done_survives_edit`. Tests in `bhn-v4jn`: `test_fresh_gate_read_after_failure` and the overlap race for one id. 003's FR-049 is now cited for its real scope. The needs on 003 and spec 16 are under For other specs |
| S2 / T9, write through a linked parent (high) | Fixed: spec FR-062, and `bhn-sbmn`'s `test_write_through_symlinked_parent`, which checks that the project file and the link's target both stay unchanged |
| C1, terminal call arguments (high) | Fixed in spec FR-057 and US7 scenario 5, research R14, and the data-model's single human gate. Tests: `bhn-9fbb`'s `test_release_step_arguments`, and `bhn-ixp`'s `test_release_unapproved`, which replays the returned arguments with a valid approval |
| C6, pending VOID (medium) | Fixed in spec FR-017, US3 scenarios 4 and 6 and Key Entities, research R10 and R14, and the data-model's staged gate. Tests: `bhn-bq8`'s `test_pending_void_then_invalid_request` and `bhn-ixp`'s `test_stage_check_pending_void`. Owner question 3 |
| C5, diagnostics cap (medium) | Fixed: spec FR-004 and SC-003 state the cap of FR-063; `bhn-jg26` `test_diagnostics_cap` already covers it |
| S3, CEL cost budget (medium) | Deferred by the lead's ruling on spec 002's evaluation cost. It goes to the spec that first lets a less-trusted party supply a rule list or an activation, which no phase of the design plan holds yet, under the open question `cel-evaluation-cost` (spec FR-063; research R18). Line for 002 under For other specs |
| S4 / T9, literals in CEL findings (medium) | Fixed: spec FR-064 elides string and bytes literals in excerpts and CEL messages; research R18; `bhn-zmw6` `test_cel_excerpt_elides_literal` |
| S5, freeze commit boundary (medium) | Fixed: spec FR-065; research R16; data-model, frozen marker; `bhn-u6w` `test_freeze_snapshot_digest`, `test_freeze_bytes_changed_after_publish` |
| T10 / 001-M10, provenance (medium) | Fixed: spec FR-054 names the packaged flow and bundles and the shared builder; `bhn-3ki5` `test_transition_provenance_shared_builder`; `bhn-gxp0` `test_policy_provenance_shared_builder` and the packaged flow in `test_policy_outbound`. needs-011 item 6 |
| Cross-spec phase, `GateState` (medium) | Owner question 7: either fix moves work between phases. Line for 008 under For other specs |
| Checklist sample: api CHK005, security CHK005, CHK008 (partial) | Fixed: re-marked against FR-054, FR-063 and FR-061 |
| Owner calls | Owner questions 1 and 2 kept; 3 to 6 added for the VOID timing, the hand-edited stage, Phase 3 before the late-fact producers, and the limits, excerpts and write failures |

### Re-check of `dab5963d`, fix pass 3

Source: GPT-6.2-sol's re-check, two blockers, applied by the lead's rulings.

| Source | Disposition |
| --- | --- |
| S1/T4, stale writes (blocker) | Fixed by lead ruling: a commit records `parent`, the last settled commit its caller read, and its id is the parent's plus one, so a stale caller collides and is refused with `flow.write.conflict`. Spec FR-061 and Key Entities; research R17; data-model `WriteBoundary`. "Settled" counts a superseded commit as well as a done one, so that the commit after a superseded one gets the next id. Tests: `bhn-v4jn` `test_stale_callers_three_or_more`; `bhn-sbmn` `test_boundary_parent_mismatch` |
| S1/T4, recovery overwrites (blocker) | Fixed by lead ruling: recovery settles only the newest commit, and completes it only while each target holds its base hash or the commit's text. Otherwise the commit is marked `superseded`, nothing is written, and the call returns `flow.write.conflict` naming the file. Spec FR-061 and SC-012; research R17 Limits. Tests: `bhn-v4jn` `test_recovery_after_newer_commit`, `test_target_changed_before_recovery` |
| C6, refused call and recovery | Fixed by lead ruling: spec FR-017 and FR-061 say a refused call makes no write of its own, and that recovery runs before validation and is reported apart. Data-model, frozen marker: a crash after the effect write and before `.done` leaves the marker effective. Test: `bhn-v4jn` `test_refused_call_completes_pending_commit`; `bhn-bq8` reworded |
| Q6 | Updated by lead ruling: recovery never overwrites, so the question covers only the limits, excerpts and conflict reporting |
| S1/T4, paused recovery overwrites (re-check of `a55a49a0`, blocker) | Fixed by lead ruling. Engine against engine: an advisory `fcntl.flock` on `.benchhand/flow/.lock` from the parent read through `.done`, also taken by the record tools that write flow-effect targets. Against outside saves: the swap renames the target aside, places the new bytes by the no-replace rename, hashes the set-aside file, and restores it and supersedes the commit when it changed. Spec FR-061; research R17, with the race sentence removed. Tests: `bhn-v4jn` `test_paused_recovery_engine_settle`, `test_paused_recovery_external_save`, `test_leftover_set_aside_recovery`; `bhn-sbmn` takes the flock in `record.store`'s saves of flow-effect targets |
| S1/T4, rollback overwrites a later save (re-check of `cba6814f`) | Fixed by lead ruling: no rename ever overwrites a target, and nothing is deleted on conflict. Rollback renames the target aside to `.flow-new-<DR>` and puts `.flow-prev-<DR>` back only when `.flow-new-<DR>` is the commit's text; otherwise the later save goes back and `.flow-prev-<DR>` stays beside it. An occupied target stops the call with every file left in place. `.flow-*` files are deleted only after `.done` and only when they hold the commit's text or the base hash. FR-061 states that no write by benchhand destroys a save. Spec FR-061; research R17. Tests: `bhn-v4jn` `test_save_after_install_before_rollback`, `test_save_during_rollback` |
| S1/T4, delete after a check (re-check of `061aca3c`) | Superseded by security cut S23 (bead `bhn-5wqf.23`): the settled folder and its pruning are gone, and `flow.settled_retention_days` is retired. History: Fixed by lead ruling: benchhand never unlinks a sidecar, since a writer holding the old target open can write after any check. After `.done` the `.flow-*` files move by the no-replace rename to `.benchhand/flow/settled/<DR>/`, pruned only after `flow.settled_retention_days` (default 14) while the flow is idle. FR-061's guarantee now covers saves into a moved-aside file. Spec FR-061; research R17. Test: `bhn-sbmn` `test_open_writer_after_cleanup_keeps_bytes`, which replaces `test_flow_files_deleted_only_when_known`. Line for 003 under For other specs |

## Decisions made at analyze

These are technical and ownership calls, recorded here and in research R17 and R18:

- **VOID timing (FR-017, revised at the analyze check).** A failing full check or a MAJOR light-review finding is
  a pending VOID, in force for every reader as soon as the result exists. The transition service records it at
  the next transition call that the reopened state allows, before that call's step. A refused call writes
  nothing. The producing check writes nothing.
- **Write boundary (FR-061, revised at the analyze check and its re-check).** Superseded by ADR-0026, cuts 3 to 5, and by security cut S23 (bead `bhn-5wqf.23`), which retired `flow.settled_retention_days`. FR-061 holds the current rule. History: One commit per decision id,
  published by spec 003's no-replace rename at `.benchhand/flow/commits/<DR-NNN>/`; the publish is the commit
  point. A commit names its parent, the last settled commit its caller read, and its id is the parent's plus one,
  so a stale caller collides. Then the decision, the effect and a done mark. Recovery settles only the newest
  commit, and marks it superseded instead of overwriting a changed target. A decision is pending until its
  commit is done or every target holds the commit's text, and readers ignore a pending or superseded one. Every
  write and recovery holds an advisory `fcntl.flock` on `.benchhand/flow/.lock` from the parent read through
  `.done`, and so do the record tools' saves of flow-effect targets. Each target is swapped with no-replace
  renames only: set aside, new bytes installed, the set-aside file hashed, and a rollback that keeps every
  version when a save raced it. No benchhand write destroys a save, and benchhand never unlinks a sidecar: after
  `.done` the `.flow-*` files move to `.benchhand/flow/settled/<DR>/`, pruned after `flow.settled_retention_days`
  (default 14) while the flow is idle. The flock is not a lock file of the kind
  003 FR-049 bans, and it goes away when its process exits. No lease.
- **Bounds (FR-063).** Superseded by security cut S23 (bead `bhn-5wqf.23`): files are capped at 4 MiB and 64 levels as fixed constants, and activation lists are unbounded. History: 1 MiB and 64 levels, as spec 011's arguments; 100 issues per load; 10,000 entries per
  activation list.
- **Excerpts (FR-064).** One line of the located expression, at most 200 characters, never a non-expression value
  or an approval quote.
- **Late facts (FR-060).** One `FactReader` seam, a Phase 4 swap and, by lead ruling 1, a Phase 4 gate
  `bhn-atn9`, which is now this spec's final gate.
- **Frozen-marker reader.** This spec owns `frozen()`, as 003's plan M1 and its swap `bhn-psgd` expect.
- **Breaking changes (lead ruling 6).** No task removes or renames a generated model. `flow/flow` 0.2.0
  (`bhn-occu`) is additive. `record/policy` 2.0.0 (`bhn-4hxg`) is a major bump only because it narrows
  `design_freeze.mode` and `release.mode` to refuse `auto`, which FR-027 already forbids, so it needs no split.
  The guide contract was never on `main`, so dropping it removes nothing.
- **Hand-edited stage.** The engine reports `flow.stage.unapproved` when it derives the gate state. A transition
  from there is refused.
- **Graph file.** It keeps its key scheme: T001 to T025 as created, T026 to T030 for the new tasks, and the 13
  enrolled beads by id. It is a record of the live graph and must not be fed to `bd create --graph` again.

## Checklist counts

| Checklist | Before: pass / fail | After: pass / fail |
| --- | --- | --- |
| api | 5 / 4 | 9 / 0 |
| flow | 5 / 4 | 9 / 0 |
| security | 3 / 6 | 9 / 0 |
| requirements | 16 / 0 | 16 / 0 |

The analyze check resampled the 8 items that had failed: 5 passed and 3 were partial (api CHK005, security CHK005
and CHK008). Fix pass 2 re-marked those 3 against FR-054, FR-063 and FR-061, so the counts above stand.

## Coverage

Every active FR maps to at least one task. FR-024 was removed at clarification.

| FR | Tasks |
| --- | --- |
| FR-001 | `bhn-occu`, `bhn-sock`, `bhn-cqv` |
| FR-002 | `bhn-cqv` |
| FR-003 | `bhn-5xx` |
| FR-004 | `bhn-5xx`, `bhn-sock`, `bhn-fl87` |
| FR-005 | `bhn-5xx`, `bhn-fl87` |
| FR-006 | `bhn-0yrk` |
| FR-007 | `bhn-5xx` |
| FR-008 | `bhn-fcc`, `bhn-bnny` |
| FR-009 | `bhn-fcc` |
| FR-010 | `bhn-fcc`, `bhn-qgpq` |
| FR-011 | `bhn-fcc` |
| FR-012 | `bhn-fcc`, `bhn-bmzl`, `bhn-9fbb` |
| FR-013 | `bhn-fcc` |
| FR-014, FR-015 | `bhn-glzn` |
| FR-016 | `bhn-glzn`, `bhn-bnny` |
| FR-017 | `bhn-bq8`, `bhn-pfx`, `bhn-qgpq`, `bhn-ixp` |
| FR-018 | `bhn-fcc`, `bhn-sbmn`, `bhn-bnny` |
| FR-019 | `bhn-5yn`, `bhn-qgpq` |
| FR-020 | `bhn-5yn`, `bhn-bwew` |
| FR-021 | `bhn-5yn`, `bhn-qgpq` |
| FR-022 | `bhn-crd` |
| FR-023 | `bhn-5yn` |
| FR-025, FR-026 | `bhn-et3` |
| FR-027 | `bhn-4hxg`, `bhn-et3`, `bhn-ice`, `bhn-9fbb` |
| FR-028 | `bhn-et3`, `bhn-4hxg` |
| FR-029 | `bhn-et3`, `bhn-cqv` |
| FR-030 | `bhn-et3`, `bhn-gxp0`, `bhn-v4jn` |
| FR-031 | `bhn-et3`, `bhn-crd` |
| FR-032 | `bhn-ice`, `bhn-bnny` |
| FR-033 | `bhn-et3`, regression only (met on `main`) |
| FR-034 | `bhn-dgln` |
| FR-035, FR-036 | `bhn-crd`, `bhn-qgpq` |
| FR-037 | `bhn-3ki5`, backed by spec 008's builder |
| FR-038 | `bhn-pfx`, `bhn-qgpq` |
| FR-039 to FR-041 | `bhn-pfx` |
| FR-042 | `bhn-5xx`, `bhn-8y9r` |
| FR-043, FR-044 | `bhn-ixp` |
| FR-045 | `bhn-occu`, `bhn-sock`, `bhn-ixp` |
| FR-046 | `bhn-cqv`, `bhn-ixp` |
| FR-047, FR-048 | `bhn-u6w` |
| FR-049 | `bhn-g9x` |
| FR-050 | `bhn-ftjx`, `bhn-gxp0` |
| FR-051 | `bhn-lnu`, `bhn-58gb` |
| FR-052, FR-053 | `bhn-p7y1` |
| FR-054 | `bhn-3ki5`, `bhn-gxp0` |
| FR-055 | `bhn-3ki5`, `bhn-gxp0`, backed by spec 011's chain |
| FR-056 | `bhn-ftjx` |
| FR-057 | `bhn-9fbb`, `bhn-ixp`, `bhn-cqv` |
| FR-058 | `bhn-occu`, `bhn-cqv` |
| FR-059 | `bhn-sock`, `bhn-cqv`, `bhn-3srt` |
| FR-060 | `bhn-sock`, `bhn-bmzl`, `bhn-cqv`, `bhn-lnu`, `bhn-e3aj` |
| FR-061 | `bhn-sbmn`, `bhn-v4jn`, `bhn-ixp` |
| FR-062 | `bhn-sbmn` |
| FR-063 | `bhn-jg26` |
| FR-064 | `bhn-zmw6`, `bhn-8y9r` |
| FR-065 | `bhn-u6w` |

Success criteria, each with its tasks:

- SC-001: `bhn-fcc`.
- SC-002: `bhn-cqv`.
- SC-003: `bhn-5xx`, `bhn-fl87`.
- SC-004: `bhn-5yn`.
- SC-005: `bhn-4hxg`, `bhn-et3`, `bhn-ice`.
- SC-006: `bhn-lnu`, `bhn-fl87`.
- SC-007: `bhn-pfx`, `bhn-qgpq`.
- SC-008: `bhn-ixp`.
- SC-009: `bhn-bmzl`, `bhn-lnu`.
- SC-010: `bhn-p7y1`, `bhn-gxp0`.
- SC-011: `bhn-5yn` (IR-001), `bhn-bwew` (IR-048), `bhn-ice` (IR-061), `bhn-58gb` (IR-083).
- SC-012: `bhn-v4jn`.

## needs-011

These are written against spec 011's current FRs. The lead reconciles them after 011's second fix pass.

1. Superseded by security cut S23 (bead `bhn-5wqf.23`): FR-063 now caps files at 4 MiB and no longer matches spec 011's argument bounds. History: `bhn-3ki5`'s argument case uses 011 FR-069: 1 MiB, 64 levels, `chain.validation.arguments_too_large`. FR-063
   reuses the same two numbers for flow and policy files. If 011 changes its wire-size bound, decide whether
   FR-063 follows.
2. `bhn-3ki5` and `bhn-gxp0` assert one audit entry per call, refusals included (011 FR-043). The flow tools are
   `sync` and start no job, so a change to the audit job id doesn't reach them.
3. The job `ResultFinaliser` (011 FR-062) is marked not applicable to all three tools. A change to its signature
   doesn't reach this spec.
4. FR-062 cites 011 FR-065's allowed roots for the engine's own reads.
5. `bhn-ibwg` still waits on `bhn-ixp`, which now waits on `bhn-9fbb`, so 011's swap lands one task later.
6. FR-054 now requires the stamp to come from 011's provenance step (`bhn-r4e5`), and `bhn-3ki5` and `bhn-gxp0`
   assert one call to it per tool call. If 011 changes how a body reports its inputs, those two tests follow.

## For other specs

Lines for the lead. This pass edits no other spec's files or beads.

- **003** (commit boundary, analyze check S1/T4): 001's write boundary publishes one commit folder per decision
  at `.benchhand/flow/commits/<DR-NNN>/`, with an assembly folder beside it. 003 would need to:
  - add `.benchhand/flow/` to FR-063's allowed roots (`bhn-kumu`);
  - keep it out of git through the managed ignores;
  - keep it out of garbage collection (FR-068, `bhn-xgdg`) and out of 004's staging cleanup. Superseded by security
    cut S23 (bead `bhn-5wqf.23`) for the settled folder: S13 and S23 removed `.benchhand/flow/settled/` and its
    pruning, so nothing is left to protect there. History: that included `.benchhand/flow/settled/`, which sits
    inside 001's flow root and is pruned by 001's retention rule (`flow.settled_retention_days`), never by 003's
    collection;
  - let the no-replace publish of `bhn-q6ve` target a folder outside `sealed/`, assembled beside its target,
    or expose the no-replace rename on `SafeRoot`.

  Why: 001 adopts 003's primitive instead of a second one. FR-049 needs no change: 001's advisory flock guards
  no run, holds no owner and goes away with its process.
- **Spec 16, approvals** (`bhn-px53`; writer `bhn-pu2`; 001's swap `bhn-6en6`): the decision writer should
  offer `render(decision)`, giving the path and text for an id that the boundary assigns, because the commit
  holds the text before it is written. AP-7 (changed since approval) should read only effective decisions
  (FR-061), and should read a frozen marker whose digest differs from the current bytes as changed (FR-065).
  Every writer of a `DR-NNN` file, design decisions included, should take its id from 001's boundary: a decision
  written outside it at the next derived id refuses every engine write until it is resolved (research R17,
  Limits).
- **008** (`bhn-c1dt`, analyze check cross-spec phase): its `external_dependency` names the epic `bhn-k8ci`,
  and should name the task that delivers `GateState`, which is `bhn-p7y1` or a Phase 2 split, depending on owner
  question 7. The guide should read gate state through 001's reader, which ignores pending decisions and
  applies pending VOIDs (FR-017, FR-061).
- **002** (analyze check S3): 002 FR-048 and 001 FR-063 should cite the evaluation cost deferral under one open
  question name, `cel-evaluation-cost`, as the lead's 002 ruling asks.

## Owner questions

1. **The release approval step (FR-057).** The user approves release through `flow.transition` at stage
   `release`, and the stage doesn't move. Until then a `release` ask is refused with that step as the next action.
   Recommended: accept. It is the one place the existing rule that release needs the user (FR-027) can be checked.
2. **Profile findings block from `specify` on (FR-059).** An open finding of spec 005's profile check blocks the
   edge out of `specify` and every later gate. Recommended: accept. It follows the prototype's "from specify on",
   which 005 FR-008 quotes.
3. **When a VOID shows (FR-017).** A failing full check or a MAJOR light-review finding takes effect for the
   stage check, the guide and next actions at once, before any VOID is written. The VOID is recorded at the next
   transition that the reopened state allows, and a refused call writes nothing. Recommended: accept. A reader
   never acts on a version whose full check failed, and a refused call never moves the stage (FR-010).
4. **A hand-edited stage is refused.** A transition from a stage that no decision approves is refused with
   `flow.stage.unapproved`. Recommended: accept. FR-018 allows the edit and reports it, and moving on from it
   would let an edit skip a gate.
5. **Phase 3 ships before the late-fact producers.** Until Phase 4, a gate requirement that reads the concept
   handoff, the light reviews or the critique verdicts fails, so those gates stay closed. Recommended: accept.
   An absent fact never passes (RULE-05), and `bhn-e3aj` and `bhn-atn9` hold the swap.
6. **Limits, excerpts and conflict reporting a user sees.** Superseded by security cut S23 (bead `bhn-5wqf.23`): the file cap is 4 MiB, activation lists are unbounded, and no settled copies are kept. History: The limits are 1 MiB and 64 levels per file, 100
   issues per load and 10,000 entries per list. Excerpts are one line of at most 200 characters, with string
   literals elided. Recovery and engine writes never lose a save: a save that races a commit is kept, and the
   commit is superseded and reported as `flow.write.conflict` naming the file. Moved-aside copies are kept under
   `.benchhand/flow/settled/` for 14 days (a setting). The one limit no file-system design can close: a program
   that keeps the old file open for longer than that and writes through that handle during pruning loses that
   write. Recommended: accept, and measure the limits in Phase 2.
7. **`GateState` lands in Phase 2 (analyze check, cross-spec phase).** Spec 008's Phase 2 guide payload
   (`bhn-c1dt`) references `GateState`, which `bhn-p7y1` delivers in Phase 3. Recommended: split `GateState` into
   its own additive Phase 2 contract task, which `bhn-c1dt` relates to, and leave the rest of `bhn-p7y1` in
   Phase 3. The other choice moves 008's guide payload check to Phase 3. Either moves work between phases, so
   this pass leaves the graph as it is until the owner answers.

## Graph-file check

`tasks.graph.json` was regenerated from the live beads (`bd list --parent bhn-mol-g7o --all --json`, 43 tasks).
A script resolved each key to its id. T001 to T025 come from their original titles, and T026 to T030 from
`bd create --graph`'s output. It then compared every node's fields with the live bead and the file's `blocks`
and `related` edges with the live set: equal, with all 43 tasks covered (30 as nodes, 13 enrolled beads by id). The
same pass confirmed that `bhn-atn9` waits on all 42 other tasks and `bhn-ur0w` on all 35 other Phase 2 tasks, that
no 001 task has an outgoing cross-spec `blocks` edge, and that the only incoming one is `bhn-ibwg` to `bhn-ixp`.
`bd dep cycles` found no cycle.

Fix pass 2 patched the nodes of the six changed tasks that the file holds (`bhn-zmw6`, `bhn-sbmn`, `bhn-9fbb`,
`bhn-3ki5`, `bhn-gxp0`, `bhn-v4jn`) from the live beads, and added the two new `related` edges from `bhn-sbmn`
to 003's `bhn-kumu` and `bhn-q6ve`. The same script then compared again: every node field equals its live
bead, and the 227 edges equal the live set. `bd dep cycles` found no cycle. No `blocks` edge changed, so the
phase gates still wait on the same tasks.

Fix pass 3 changed the text of `bhn-sbmn`, `bhn-v4jn` and the enrolled `bhn-bq8`, and no edges. The nodes of
the first two were patched from the live beads. A fresh comparison found every node equal to its live bead and
the 227 edges equal to the live set, and `bd dep cycles` found no cycle.

Fix pass 4 (the flock and the swap) changed the text of `bhn-sbmn` and `bhn-v4jn` and no edges. Their nodes were
patched from the live beads, a fresh comparison again found 43 tasks and 227 edges equal to the live set, and
`bd dep cycles` found no cycle.

Fix pass 5 (the rollback) changed the text of `bhn-sbmn` and `bhn-v4jn` and no edges. Their nodes were patched
from the live beads, a fresh comparison again found 43 tasks and 227 edges equal to the live set, and `bd dep
cycles` found no cycle.

Fix pass 6 (sidecar cleanup) changed the text and acceptance of `bhn-sbmn` only, and no edges. Its node was patched from
the live bead, a fresh comparison found 43 tasks and 227 edges equal to the live set, and `bd dep cycles` found
no cycle.

## Owner decisions

Recorded from the Plannotator Inbox reply `msg_01M8JM09P9ZTKBQ7B5S5PGW0FB`, 2026-11-28. The owner approved this spec for implementation.

- Q1 (FR-057) release approval through `flow.transition`: accepted.
- Q2 (FR-059) open profile findings block leaving `specify` and every later gate: accepted.
- Q3 pending VOID shown at once, recorded on the next allowed transition: accepted.
- Q4 transition out of a hand-edited, unapproved stage refused: accepted.
- Q5 Phase 3 ships with late-fact gates closed until Phase 4: accepted.
- Q6 limits, excerpts, conflict reporting and 14-day retention, with the named open-handle limit: superseded by security cut S23 (bead `bhn-5wqf.23`): the flow file and depth limits are fixed constants, activation lists are unbounded and the retention is gone. History: Owner: accept for now; make the values tuneable and re-verify them later. Applied through the shared tunable-limits registry (spec 009) and the re-verification bead; the owner confirmed the registry design in `msg_01M8KDKC7846J17BX5HXGJJ69C` (ADR-0024), and research R19 lists each limit with its registry name, default and ceiling.
- Q7 `GateState` split into its own Phase 2 contract task: chosen.
- Approval: approved for implementation.
