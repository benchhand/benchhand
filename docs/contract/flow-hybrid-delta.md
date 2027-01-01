# Flow contract delta for the hybrid phase model (proposal)

Status: proposal for the owner's review. Bead `bhn-db47`, 2026-11-30. **No file under `contracts/` is changed.** The changes below are made after the owner approves them, each in the task bead the [spec 001 amendment](../../specs/001-flow-engine-gate-policy/spec.md#2026-11-30-hybrid-amendment) lists. The decisions come from the council memo of 2026-11-30 and the owner's notes on `bhn-db47`. The evidence is the [replay](../phases/phase-hybrid-replay.md).

Semver follows [versioning.md](versioning.md): an optional field or a new enum value is a minor bump, a narrowing is a major one, and a new file starts at `0.1.0`, provisional. A contract that is planned but not yet on `main` takes its additions before it lands, and needs no bump.

## What is stored and what is derived

| Concept | Stored where | Derived from |
|---|---|---|
| Phase | nowhere: payloads only | the stage, the commitments and the profile (FR-066) |
| Per-phase view | the flow definition names it, and a payload carries its data | one server-side assessment (FR-067) |
| Commitment and its basis | `record/product` `flow.commitments` | not derived |
| Stale state | nowhere: payloads only | each basis item on every version since the commitment, and the commitment's recorded invalidations (FR-069) |
| Invalidation | `record/product` `flow.commitments[].invalidations`, append-only | not derived |
| Finding and disposition | `record/manufacturing-findings` | not derived |
| Accepted, not verified | a disposition status, counted only when its decision's scope covers the current result | not derived |
| Failed version | nowhere: payloads only | the version's own check results, which a rerun never removes (FR-017, FR-072) |
| Expected checks | nowhere: payloads only | the pinned `checks_by_iteration` list over the version's facts (FR-072) |
| Route and attempt count | nowhere: payloads only | the profile's route table, and the finding's input fingerprint on each version (FR-070). Release 0.3.0 derives the route only and counts no attempt (FR-070, amended 2026-12-20; bead `bhn-mol-g7o.25`) |
| Trial | `record/trial`, new | not derived |
| Profile identity | `record/product` `flow.definition` | not derived |

## Per file

### `contracts/flow/flow.tsp`: 0.2.0 to 0.3.0, minor, still provisional

All additions are optional, so the prototype fixture and any 0.2.0 flow stay valid. A flow without `phases` is the legacy profile: the engine derives no phase, and every human step asks.

- `phases?: FlowPhase[]`. A `FlowPhase` has:
  - `id`, `label`;
  - `view`, one of `obligations`, `risks_and_options`, `iterations_and_coverage`, `packets` and `trials`;
  - `stages`, a list of `Common.stage`;
  - `optional?`, true for Make and test.

  The phase is the projection's *input*. No record field holds a phase.
- `asks_user?: boolean` on `FlowSingleHumanGate` and `FlowStagedGate`, applying to the human step. Absent means true, the legacy behaviour (FR-074).
- `commitments?: FlowCommitments`, with `brief`, `approach`, `freeze` and `issue`, each holding:
  - `gate`, a `Records.Common.gate_id`;
  - `items`, the kinds of named basis item it binds, as ADR-0019 binds approved items: `requirement` and `verification` for the brief, `variant`, `scores` and `interface` for the approach. A freeze or issue binds the sealed bytes of its version and evidence, and lists none (FR-068, FR-069).
- `check_evidence?: Record<CheckEvidence>`, keyed by a check id of the `checks_by_iteration` list. A `CheckEvidence` says how the record shows that check: `top` (`checks`, `motion` or `drawings`), and optional `kind`, `producer`, `operation`, `options` and `case_excludes`. A check without an entry is the check bundle named by its id. The pinned list decides which checks are expected (FR-072).
- `finding_routes?: {prefix: string, activity: string}[]`, where `prefix` is the start of a `Common.finding_code`. Each activity names a stage and a role that the stage's `guides` declare (FR-070).
- **Loader rules**, which the schema can't express:
  - every stage sits in exactly one phase;
  - the four commitments are `brief`, `approach`, `freeze` and `issue` on the gates `brief`, `layout_freeze`, `design_freeze` and `release`, and a profile that drops or moves one is refused;
  - `asks_user: false` is refused on each of those four gates (FR-027, FR-074);
  - a commitment names a declared gate;
  - a route's activity names a declared stage and role;
  - a `check_evidence` entry for a full sweep must require `smoke: false` and `changed_only: null` and exclude a smoke case, so no smoke sweep matches it.
- **No schema change for the brief.** `gate_id` is a plain string, so the shipped hybrid flow adds a `brief` gate of kind `single-human` on the edge out of `specify`, beside that edge's guard.

### `contracts/flow/activation.tsp`: planned 0.1.0 (bead `bhn-sock`), no bump

- `GateActivation` and `StageCheckActivation` gain typed facts of the exact sealed version, never of an earlier one:
  - `commitments`, a list of `{kind, version, decision, current, stale, unconfirmed, changed}`;
  - `version.label` and `version.manifest_sha256`, the sealed identity every other fact is bound to;
  - `version.failed`, a list of the expected checks with a failed applicable result on this version. A failed diagnostic that no check expects isn't listed and blocks nothing (FR-072);
  - `version.outputs`, a list of `{part?, path, sha256, sealed}`, one per applicable output: each made part's manufacturing files and each drawing's sheets. `part` is absent for an assembly-wide output, such as a top-level or subassembly sheet;
  - `version.expected_checks`, a list of `{check, iteration, present, bound, sealed, complete}`. The set is the `checks_by_iteration` result for this version's facts. The `release` iteration's set always holds the `design_freeze` iteration's, so issue keeps every expectation of freeze;
  - `version.results`, a list of `{check, bundle, obligation, outcome, due, in_scope, accepted_not_verified}`, where `outcome` is `pass`, `fail`, `unknown` or `missing`, `due` is the stage predicate, and `in_scope` is spec 007's `scope.in_scope()` for the version's service class. A result is applicable only when both hold (FR-072). `accepted_not_verified` is true only on the one row a disposition names, and only while `outcome` is `unknown`;
  - `version.frozen`, present once the version is frozen: the manifest sha256 and the evidence digest the freeze recorded (FR-065);
  - `trial_claim`, present when the release claims trial evidence: `{revision, specimen?}`, the target revision and the specimen of the trial that backs it;
  - `trials`, a list of `{requirement, revision, version, specimen, result}`, with the due trials read from the version's sealed requirements (FR-073);
  - `unconfirmed_decisions`, the migrated decisions not yet confirmed, unscoped acceptances included.
- **The invariant is the engine's, outside CEL.** Before it evaluates the `design_freeze` or `release` step's requirements, the engine refuses the step unless the facts above show: no failed check, every expected check present, bound, sealed and complete, every applicable result a pass or an effective acceptance, every output sealed, every commitment current and scoped to its owner decision, no unconfirmed decision, and the trial claim met. The engine checks the invariant against the frozen identity again when the stage check is asked for a `release`, for packaging. An approved release decision doesn't stand in for that check (FR-057). A profile's requirements may add conditions on those steps. They can't remove or weaken the invariant. Loading refuses a profile that sets a key it doesn't know, delegates either step, or maps a full sweep that a smoke sweep would match.

### `contracts/flow/transition.tsp`: planned 0.1.0 (bead `bhn-p7y1`), no bump

- `TransitionPayload` gains:
  - `phase`, with its id and label, *derived*;
  - `commitments`, a list of `CommitmentState`;
  - `blockers`, a list of `{reason, owner}`, where `owner` is `agent` or `user`.
- A `CommitmentState` has:
  - `kind`, `version`, `decision`;
  - `state`, `current`, `stale` or `unconfirmed`;
  - `changed`, a list of basis items;
  - `migrated`, a boolean.

  This is the stale state's only wire form ("Approved on v4 · 3 items changed since"). The record holds no stale flag, only the invalidations it derives from.

### `contracts/flow/view.tsp`: new, 0.1.0, provisional

Amended 2026-12-31 (M5.7h, bead `bhn-dvcjf.7`): `flow/view` and `record/manufacturing-check-result` are removed. No tool returned a `PhaseView`, so no code read either one ([archived history](versions/flow/view.md)). `policy/contribution` is removed in the same change.

- `PhaseView` is the read-only payload of one phase's view. It holds:
  - `phase`, `view`, `blockers`, `commitments`;
  - `decisions_on_version`, the owner's decisions on the current version (memo, "Accepted findings");
  - `accepted_not_verified`;
  - `findings_by_route`.

  It also holds the view's own data: obligations with their verification method, risks and options, iterations and coverage, packets and their entry criteria, or trials.
- Which tool returns it is open. It's either spec 008's `flow.guide` or a new read tool of this spec. The page reads it and asks nothing.

### `contracts/record/product.tsp`: 1.1.0 to 1.2.0, minor

- `flow.definition?: {id, revision}`: the profile the record runs under. Absent means the pinned legacy profile (FR-075).
- `flow.commitments?: commitment[]`. Each `commitment` has:
  - `kind`, which is `brief`, `approach`, `freeze` or `issue`;
  - `version`, a `Common.version`;
  - `decision`, a `Common.decision`;
  - `basis`, a list of `{item, sha256}`, where `item` names one basis item, such as `requirement:REQ-001`, `verification:REQ-001`, `variant:chosen` (the chosen candidate and its decision, read from the version's concept selection), `scores:<candidate id>` (a candidate's preference scores in the concept selection) or `interface:IF-002`, or a sealed file of a freeze or issue;
  - `migrated_from?`, the legacy decision a migration took it from, which marks it unconfirmed;
  - `invalidations?`, append-only, a list of `{observed_on, changed}`, written when the engine sees a freeze or issue item change. A later restore of the bytes adds nothing and removes nothing.

  `flow.frozen` stays. Validation checks that a freeze commitment and `flow.frozen` name the same version and decision.
- `flow.make_and_test?: boolean`: the project's opt-in for the fifth phase.
- `flow.release_purpose?: {revision, claims_trial_evidence}` (FR-073). `revision` is the revision being issued, and every trial due before issue must name it.
- `owner?: Common.nonblank_text`: the project owner, whose approval in chat a commitment decision needs (FR-069). A blank or whitespace-only name is refused, because FR-069 needs an owner who can be identified.

### `contracts/record/manufacturing-findings.tsp`: 1.0.0 to 1.1.0, minor

This file already holds the lead's dispositions of producer findings, each bound to a producer bundle and its manifest sha256. The hybrid extends it rather than adding a second disposition record.

- `disposition.status` gains `accepted_not_verified`. With it, `requirement`, `version`, the result `bundle`, `obligation` and `decision` are required, by a validation rule, and the named row's outcome must be `unknown`. A disposition with that status on a `pass` or a `fail` is refused (FR-071).
- No failure ledger. The failed check result is the record of the failure, and a rerun publishes beside it (FR-017).
- **Open.** The file name and its `design/manufacturing/findings.yaml` path are narrower than their use, since access, motion and CAD findings go here too. Renaming either is a major bump, so it waits for a release boundary.

### `contracts/record/trial.tsp`: new, 0.1.0, provisional

- `design/trials.yaml` holds `trials`, a list. Each trial has:
  - `id`, `revision`, `version`, `specimen`, `requirement`;
  - `conditions`, `observed`;
  - `result`, which is `pass`, `fail` or `inconclusive`;
  - `decision?`.
- A trial names a revision and a specimen. Geometry alone doesn't identify what was tested (memo, "The invariant"; DR-016). A trial counts only with a revision that matches and a specimen, and the due trials come from the candidate's sealed requirements (FR-073).

### `contracts/record/requirements.tsp`: 1.0.0 to 1.1.0, minor

- `verification.trial?`, which is `freeze` or `issue`: the requirement calls for a trial before that commitment. Absent means no trial is due before issue. Method T alone doesn't make a trial due: the test project has 4 such requirements and no trial before freeze (replay, "Trials").

### `contracts/record/evidence-assessment.tsp`: 1.0.0 to 1.1.0, minor

Amended 2026-12-31 (bead `bhn-p1tp1`): `record/evidence-assessment` is removed. The contract had no remaining consumer at removal: the `evidence.assess` tool that once returned an `EvidenceAssessment` is gone, and no shipped code reads one ([archived history](versions/record/evidence-assessment.md)).

- `accepted_not_verified?: {bundle, obligation}[]`: the rows the assessment let through on an accepted unknown, so the freeze's evidence digest covers them and the view lists them.
- `missing_checks?: string[]`: the expected checks absent on the version.

### `contracts/record/policy.tsp`: planned 2.0.0 (bead `bhn-4hxg`) to 2.1.0, minor

- Before 2.0.0 lands, at no extra bump: its rule that refuses `auto` on `design_freeze` and `release` covers `brief` and `layout_freeze` too, so all four commitment gates refuse `auto`, and `default: auto` leaves all four at `ask` (FR-027, as amended).
- `gates.<id>.asks_user?: true`. A policy may make an agent-owned step ask, which adds assurance and needs no citation. Only `true` is allowed: a policy can't stop a step from asking.

### `contracts/record/decision.tsp`: 1.0.0 to 1.1.0, minor (the approvals spec owns it)

- A `gate_decision` gains `commits?: {kind, version, basis}`: the owner's commitment it records, scoped to the commitment kind, the version and the sha256 of the basis. Only a decision with that scope satisfies the commitment; an accepted decision with another scope or none authorizes nothing (FR-069). A decision with `commits` also needs `approval` with channel `chat`, `by` the project owner and a non-blank `quote`, a validation rule on the existing `approval` model. Non-blank follows the transition request's rule: `TransitionApproval.quote` in `contracts/flow/flow.tsp` is a `NonblankText` (superseded by `bhn-e8i`; history: "`GateDecisionRequest.quote`"), text with at least one character outside its whitespace class. The record's `approval.quote` is a plain `Common.text` today, so the rule applies the same `NonblankText` pattern to it. A blank or whitespace-only quote authorizes nothing. `auto` is refused on it. The provisional `layout_freeze` decision of FR-014 carries no `commits` and keeps channel `auto` (FR-034).
- A `design_decision` gains `accepts?: {requirement, obligation, version, bundle, result}`, for a decision that accepts an unknown as not verified. `bundle` names the result bundle and `result` is the sha256 of its manifest, so the acceptance covers that exact row and no rerun of it. A legacy decision without `accepts` is unscoped, and counts for no result.
- A `design_decision` gains `confirms?: decision[]`: the owner's confirmation of migrated decisions, which lifts their block on freeze and issue.
- All three requested here, made in the approvals spec's contract task.

### No change

- `contracts/common/finding.tsp`: the finding shape stays, and the route and attempt count are derived.
- `contracts/flow/rules.tsp`: no new rule-list kind.
- `contracts/policy/contribution.tsp`: a contribution can add requirements to a commitment's gate as it can to any gate.

## Summary

| File | Kind | Version |
|---|---|---|
| `flow/flow.tsp` | phases, views, `asks_user`, commitment items, check evidence, routes | 0.2.0 → 0.3.0, minor |
| `flow/activation.tsp` | typed exact-version facts of the invariant | planned 0.1.0 |
| `flow/transition.tsp` | phase, commitment state, blockers | planned 0.1.0 |
| `flow/view.tsp` | per-phase view payload | new 0.1.0 |
| `record/product.tsp` | profile identity, owner, commitments with invalidations, Make and test opt-in, release purpose | 1.1.0 → 1.2.0, minor |
| `record/manufacturing-findings.tsp` | `accepted_not_verified` | 1.0.0 → 1.1.0, minor |
| `record/trial.tsp` | trials | new 0.1.0 |
| `record/requirements.tsp` | `verification.trial` | 1.0.0 → 1.1.0, minor |
| `record/evidence-assessment.tsp` | accepted results and missing checks | 1.0.0 → 1.1.0, minor |
| `record/policy.tsp` | `auto` refused on all four commitment gates; `asks_user: true` per gate | planned 2.0.0 → 2.1.0, minor |
| `record/decision.tsp` | commitment kind, scoped acceptance, confirmation | 1.0.0 → 1.1.0, minor |

No change is major, and only `record/trial.tsp` adds a document to `design/`.
