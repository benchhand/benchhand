// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

import "@typespec/json-schema";
import "../common/check.tsp";
import "./flow.tsp";
import "../record/common.tsp";
import "../record/policy.tsp";
import "../record/product.tsp";
import "../record/bundle-manifest.tsp";
import "../record/manufacturing-findings.tsp";
import "../record/part.tsp";
import "../project/decision.tsp";
import "../project/flow.tsp";
import "../project/requirements.tsp";

using TypeSpec.JsonSchema;
using Flow.Flow;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/flow/activation/")
namespace Flow.Activation;

/** Provisional: the activations of the flow's CEL expressions, what each standalone slot of flow.yaml and each rule-list kind sees (spec 001, research R2). The engine builds one for each evaluation from the validated record, the decision records, the evidence assessment and the policy, and spec 002's flow and rule-list scopes point at these models (ADR-0020, "Structural scopes"). Every model is sealed and every node has one shape: no oneOf with shaped branches, no untyped node, no map of lists. A fact whose producer lands after Phase 2 is optional, and the shipped flow guards it with has(), so an absent fact fails the requirement and never passes it (FR-060). The version facts are of the exact version the step judges, never of an earlier one. The engine checks the invariant of freeze and issue over them itself, outside CEL (FR-057, FR-072); a profile's requirements may add conditions on those steps, never remove one. The root accepts any value: the activations are its $defs */
@summary("benchhand flow activations: the variables each flow slot and rule-list kind sees, provisional")
@id("https://benchhand.dev/contracts/flow/activation.schema.json")
@extension("x-version", "0.11.0")
@extension("x-status", "provisional")
union Activation {
  unknown,
}

// The check id shape is defined once, in common/check (Common.Check.check_id). CheckId only refers to it, with no
// description, so the alias rule reads it as one definition (docs/contract/versioning.md).
union CheckId {
  global.Common.Check.check_id,
}

/** The iteration a checks_by_iteration list is evaluated for: a unit's inner loop, a commit, the provisional gate, the full gate, the design freeze or the release */
union Iteration {
  "inner",
  "commit",
  "provisional",
  "full",
  "design_freeze",
  "release",
}

/** A stage's position: its id and its index in the record's stage enum (record/common.schema.json#/$defs/stage), from 0 */
model StagePosition {
  id: Records.Common.stage;

  @minValue(0)
  index: int32;
}

/** Each stage's index in the record's stage enum, by stage id */
@extension(
  "propertyNames",
  #{ $ref: "../record/common.schema.json#/$defs/stage" }
)
model StageOrder {
  ...Record<int32>;
}

/** Whether a fact is recorded. Derived */
model Presence {
  present: boolean;
}

/** What a gate requirement sees, for any of the gate's steps. The provisional and full steps have no answer; only the human step does */
model GateActivation {
  gate: GateFacts;

  /** The version the step judges. Absent for a gate on no built version */
  version?: VersionFacts;

  /** The full-check packet on this version. Absent until it exists */
  full_check?: FullCheckFacts;

  /** A late fact (FR-060): the light reviews of this version, read through FactReader.light_reviews(version). The engine always binds light_review, as {} until check orchestration produces them (Phase 4), so a requirement guards each field with has(light_review.mechanical) */
  light_review: LightReviewFacts;

  /** The previous human gate's state. Absent for the first human gate */
  prev_human_gate?: GateStateFacts;

  policy: GatePolicyFacts;

  /** The approval in the request. Only the human step has it */
  answer?: AnswerFacts;

  /** The gate's provisional decision on this version. Absent until it is recorded */
  provisional?: ProvisionalFacts;

  /** The decision records */
  decisions: DecisionRecords;

  /** The state of every gate of the flow */
  gates: GateStates;

  record: RecordFacts;

  /** The migrated decisions the owner hasn't confirmed, unscoped acceptances included (FR-069, FR-071). Each blocks freeze and issue */
  unconfirmed_decisions: UnconfirmedDecisions;

  /** The state on this version of every commitment the record holds, derived from record/product's flow.commitments on every read (FR-068, FR-069). Empty under the legacy profile */
  commitments: CommitmentStates;

  // STUB(bhn-8vwk): trials and trial_claim (FR-073) join once record/trial and the release purpose are on main.
}

/** The decision records. A list wrapped in a message, because a scope variable is a CEL primitive or a message, never a list (spec 002, cel.profile.unknown_type) */
model DecisionRecords {
  items: DecisionFacts[];
}

/** The state of every gate of the flow. A list wrapped in a message, because a scope variable is a CEL primitive or a message, never a list (spec 002, cel.profile.unknown_type) */
model GateStates {
  items: GateStateFacts[];
}

/** The migrated decisions the owner hasn't confirmed, each once. A list wrapped in a message, because a scope variable is a CEL primitive or a message, never a list (spec 002, cel.profile.unknown_type) */
model UnconfirmedDecisions {
  @uniqueItems
  items: Records.Common.decision[];
}

/** The state of every commitment the record holds. A list wrapped in a message, because a scope variable is a CEL primitive or a message, never a list (spec 002, cel.profile.unknown_type) */
model CommitmentStates {
  items: CommitmentFacts[];
}

/** One commitment's state on the version the step judges. The record holds no stale flag: current, stale and unconfirmed are derived (FR-069). A brief's or an approach's staleness is judged over every sealed version since the commitment, so an item changed on a later version and put back stays changed; a freeze's or an issue's over its sealed files. Where that history isn't read yet, current, stale and changed_count are absent rather than false or 0: a typed read of an absent field gives its zero, so a rule guards each with has() and fails closed */
model CommitmentFacts {
  kind: Records.Product.commitment.kind;
  version: Records.Product.commitment.version;
  decision: Records.Product.commitment.decision;

  /** Every basis item is unchanged on every version since the commitment and now, and its decision is the owner's scoped decision. false when a change or an invalidation is known, or the commitment is unconfirmed. Absent when neither is known and the history its currency needs isn't read. Derived */
  current?: boolean;

  /** A basis item changed since the commitment, or it has an invalidation. It stays stale until the owner re-confirms it. Absent when no change is known and the history its staleness needs isn't read. Derived */
  stale?: boolean;

  /** The commitment was migrated from a legacy approval, or its decision isn't a scoped owner decision. It blocks freeze and issue. Derived */
  unconfirmed: boolean;

  /** How many basis items changed since the commitment. Absent when the history its count needs isn't read, since items could have changed that no fact names yet. Derived */
  @minValue(0)
  changed_count?: int32;

  /** The basis items that changed since the commitment, each once. When changed_count is present, a producer supplies the complete list whenever it is above 0. When changed_count is absent, the list holds the items known to have changed, such as those of an invalidation, which may not be all. The list is optional because a repeated field has no presence (ADR-0020): a rule reads an absent list as empty, so a rule that relies on the list being complete checks it against changed_count. A rule reads each item as a string. Derived */
  @uniqueItems
  changed?: Records.Product.basis_item_name[];
}

/** The gate the requirement belongs to, as the flow declares it */
model GateFacts {
  id: Records.Common.gate_id;
  kind: FlowSingleHumanGate.kind | FlowStagedGate.kind;

  /** The stage the gate closes */
  stage: Records.Common.stage;
}

/** One gate's state. approved is derived from the gate's effective decisions */
model GateStateFacts {
  id: Records.Common.gate_id;
  kind: FlowSingleHumanGate.kind | FlowStagedGate.kind;
  approved: boolean;
}

/** The effective policy for this gate */
model GatePolicyFacts {
  /** The gate's effective mode */
  mode: Records.Policy.mode;

  /** The effective rigor: standard when the policy sets none */
  rigor: Records.Policy.rigor;
}

/** The approval in a human step's request. An empty, blank or declined answer reads approved false (FR-012) */
model AnswerFacts {
  present: boolean;
  approved: boolean;

  /** The decisions the approval cites */
  @uniqueItems
  cites: Records.Common.decision[];
}

/** A provisional decision */
model ProvisionalFacts {
  id: Records.Common.decision;
}

/** One decision record */
model DecisionFacts {
  id: Records.Common.decision;

  /** The version the decision is on. Absent for a decision on no version */
  version?: Records.Common.version;

  /** The decision accepts the unproved between-sample intervals of the full sweep on its version */
  accepts_unproved_intervals: boolean;
}

/** The full-check packet on one version */
model FullCheckFacts {
  status: Records.Common.outcome;
  version: Records.Common.version;
  cases: FullCheckCase[];
  sweep: SweepFacts;
}

/** One case of a full check, such as joint_sweep or fea */
model FullCheckCase {
  kind: string;
  status: Records.Common.outcome;
}

/** The full sweep of a full check */
model SweepFacts {
  /** The ids of the between-sample intervals the sweep left unproved */
  @uniqueItems
  unproved_intervals: string[];
}

/** The light reviews of one version. Each field is absent until its producer returns it */
model LightReviewFacts {
  mechanical?: ReviewReturn;
  dfm?: ReviewReturn;

  /** The light-review findings. A list wrapped in a message, so has(light_review.findings) tells findings not yet returned from a return with none (ADR-0020: a repeated field has no presence) */
  findings?: LightReviewFindings;
}

/** The light-review findings of one version */
model LightReviewFindings {
  items: LightReviewFinding[];
}

/** Whether a reviewer returned */
model ReviewReturn {
  returned: boolean;
}

/** One light-review finding */
model LightReviewFinding {
  /** The reviewer's severity, such as MAJOR */
  severity: string;
}

/** The facts of one built version, all of that exact version. The facts of its sealed identity, its outputs, its expected checks and its results are what the engine checks the invariant of freeze and issue over (FR-072) */
model VersionFacts {
  label: Records.Common.version;

  /** The version digest: the sha256 of the sealed version's manifest.json, the identity every other fact is bound to. Absent until the version is sealed */
  manifest_sha256?: Records.Common.sha256;

  /** The version's fast checks. current is derived from the fingerprints */
  fast_checks: FastCheckFacts[];

  // STUB(bhn-bmzl): activation.py fills provisional_checks from the verified checks_by_iteration list.
  /** The fast checks a staged gate's provisional step requires on this version: those the pinned checks_by_iteration list selects for this version's facts at the provisional iteration, with the gate's stage. The set holds only the step's pre-advance prerequisites: a check that runs after the stage advances, such as the prototype's evidence.check_stage_after_advance, is never in it. Each must be among fast_checks, passed and current (FR-014). A list wrapped in a message, so has(version.provisional_checks) tells a set not yet derived from an empty one (ADR-0020: a repeated field has no presence). Absent until it is derived, and on any activation but a staged gate's */
  provisional_checks?: ProvisionalChecks;

  /** The version's drawings */
  drawings: DrawingFacts[];

  /** The ids of the expected checks, by the pinned checks_by_iteration list, with a failed applicable result on this version. A rerun never removes one, so a version with any stays ineligible for freeze and issue for good. A failed diagnostic that no check expects isn't listed and blocks nothing (FR-017, FR-072) */
  @uniqueItems
  failed: CheckId[];

  /** One entry per applicable output: each made part's manufacturing files and each drawing's sheets */
  outputs: OutputFacts[];

  /** The checks the pinned checks_by_iteration list selects for this version's facts, at the full, design_freeze and release iterations. The release iteration's set holds the design_freeze iteration's */
  expected_checks: ExpectedCheckFacts[];

  /** The results of the expected checks, one per check, bundle and obligation */
  results: ResultFacts[];

  /** The version's frozen marker, as the record holds it. Present once the version is frozen (FR-065) */
  frozen?: Records.Product.frozen;

  /** The findings the runs gave on this version, each with its effective disposition and the activity that owns it (FR-070, FR-071). A list wrapped in a message, so has(version.findings) tells findings not yet built from a version with none (ADR-0020: a repeated field has no presence). Findings are facts of the version and never a commitment's basis item (FR-068, FR-069) */
  findings?: VersionFindings;
}

/** The fast checks a provisional step requires on one version, each once */
model ProvisionalChecks {
  @uniqueItems
  items: CheckId[];
}

/** The findings of one version: every finding of every result bundle on the version, a rerun's bundles included. The findings are append-only, so a rerun adds findings and never removes a fail (FR-070) */
model VersionFindings {
  items: FindingFacts[];
}

/** One producer finding on the version, as its result bundle holds it, with its effective disposition from the findings record (record/manufacturing-findings). The effective disposition is the latest disposition that names the same finding id and the same producer bundle and manifest sha256; a finding that no disposition names reads open. An accepted_not_verified disposition names a result row, never a finding, so it sets no finding's status and shows only as the row's accepted_not_verified (FR-071) */
model FindingFacts {
  id: Records.Common.finding.id;
  code: Records.Common.finding.code;
  obligation?: Records.Common.finding.obligation;
  severity: Records.Common.finding.severity;
  outcome: Records.Common.finding.outcome;

  /** The result bundle that holds the finding and its manifest sha256, the key a disposition names */
  producer: Records.ManufacturingFindings.producer_bundle;

  /** The effective disposition's status. open when no disposition names the finding. An accepted_not_verified disposition names a result row, so it is never a finding's status. Derived */
  status: Records.ManufacturingFindings.finding_status;

  /** The effective disposition's decision. Absent when it has none or no disposition names the finding */
  decision?: Records.ManufacturingFindings.disposition.decision;

  /** The activity that owns the finding: that of the first route of the flow profile's route table whose prefix starts its code. Absent when no route matches or the flow has no route table, as under the legacy profile. Derived */
  activity?: FindingRoute.activity;

  /** The count of attempts in a row on which the inputs the finding depends on changed: the geometry and parameters of its subject, and its run's own inputs. A rerun on unchanged inputs isn't an attempt. Absent until it is computed. Derived (FR-070) */
  @minValue(0)
  attempts?: integer;
}

/** One fast check of a version */
model FastCheckFacts {
  id: CheckId;
  status: Records.Common.outcome;

  /** Its fingerprints match the version's inputs. Derived */
  current: boolean;
}

/** One drawing of a version */
model DrawingFacts {
  id: string;
  published: boolean;
}

/** One applicable output of a version */
model OutputFacts {
  /** The made part the output belongs to. Absent for an assembly-wide output, such as a top-level or subassembly drawing sheet */
  part?: Records.Common.pn;

  /** The output's path, as the version manifest's files key it */
  path: string;

  sha256: Records.Common.sha256;

  /** The version's seal covers the output with this sha256 */
  sealed: boolean;
}

/** One expected check of a version, at one iteration */
model ExpectedCheckFacts {
  check: CheckId;
  iteration: Iteration;

  /** A result of the check exists on the version */
  present: boolean;

  /** Its bundle is bound to the version's manifest */
  bound: boolean;

  /** Its seal verifies over every file it lists */
  sealed: boolean;

  /** It has an outcome for every expected obligation */
  complete: boolean;
}

/** An expected check's result on one obligation of one bundle. missing is a result absent from the bundle */
union ResultOutcome {
  "pass",
  "fail",
  "unknown",
  "missing",
}

/** One result of an expected check. A result is applicable only when both due and in_scope hold (FR-072) */
model ResultFacts {
  check: CheckId;

  /** The result bundle */
  bundle: Records.BundleManifest.sealed_bundle_path;

  obligation: Records.Common.obligation_id;

  /** An unknown status or not_assessed reads unknown, never pass */
  outcome: ResultOutcome;

  /** The obligation is due at or before the version's stage */
  due: boolean;

  /** The obligation is in scope for the version's service class, by spec 007's scope.in_scope() */
  in_scope: boolean;

  /** An accepted_not_verified disposition names this row, its decision counts (FR-071), and outcome is unknown. Never true on any other row */
  accepted_not_verified: boolean;
}

/** The record facts the shipped flow reads, all derived from the validated record */
model RecordFacts {
  /** The use case is recorded */
  use_case: Presence;

  requirements: RequirementFacts[];

  /** The interfaces document exists */
  interfaces: Presence;

  selection: SelectionFacts;
  concept: ConceptFacts;
  bom: BomFacts;
  made_parts: MadePartFacts[];

  /** The record has a frozen marker */
  frozen: Presence;

  flow: RecordFlowFacts;
  profile: ProfileFacts;
}

/** One requirement */
model RequirementFacts {
  id: Records.Common.requirement_id;

  /** A visibility check verifies the requirement. Derived */
  binds_visibility: boolean;
}

/** The concept selection: decision is that of the manufacturing-selection record (record/manufacturing-selection) */
model SelectionFacts {
  decision: Presence;

  /** A late fact (FR-060): whether the confirmed selection is current, read through FactReader.selection_current() from spec 013's currency fact (spec 013, FR-044 and FR-074). True when the recorded assessment's digest equals the digest of the current selection inputs. Absent when no assessment is recorded or the current digest can't be computed, and until its producer lands: an absent fact is unavailable, so a rule guards it with has(record.selection.current) and fails closed */
  current?: boolean;
}

/** The concept's facts */
model ConceptFacts {
  /** A late fact (FR-060): the concept handoff, read through FactReader.concept_handoff(). Absent until its producer lands (Phase 4) */
  handoff?: ConceptHandoffFacts;
}

/** The concept handoff */
model ConceptHandoffFacts {
  checked: boolean;
}

/** The BOM */
model BomFacts {
  /** The BOM reconciles with the assembly */
  reconciled: boolean;
}

/** One made part */
model MadePartFacts {
  pn: Records.Common.pn;
  manufacturing_outputs: ManufacturingOutputsFacts;
}

/** A made part's manufacturing outputs */
model ManufacturingOutputsFacts {
  complete: boolean;
}

/** The record's flow settings */
model RecordFlowFacts {
  /** The approved profile's settings */
  profile: ProfileSettingFacts[];
}

/** One setting of the approved flow profile */
model ProfileSettingFacts {
  /** The setting turns a check off */
  turns_check_off: boolean;
}

/** Spec 005's profile check */
model ProfileFacts {
  /** The open findings of the profile check, which block from specify on (FR-059) */
  findings: ProfileFinding[];
}

/** One open profile-check finding */
model ProfileFinding {
  code: Records.Common.finding_code;
}

/** What an edge guard sees */
model EdgeActivation {
  record: RecordFacts;

  /** A late fact (FR-060): the critique verdicts, read through FactReader.critique(). The engine always binds critique, as {} until their producer lands (Phase 4), so a guard checks each field with has(critique.mechanical) */
  critique: CritiqueFacts;
}

/** The critique verdicts. Each field is absent until its producer returns it */
model CritiqueFacts {
  mechanical?: CritiqueReview;
  dfm?: CritiqueReview;

  /** The critique findings. A list wrapped in a message, so has(critique.findings) tells findings not yet returned from a critique with none (ADR-0020: a repeated field has no presence) */
  findings?: CritiqueFindings;
}

/** The critique findings */
model CritiqueFindings {
  items: CritiqueFinding[];
}

/** One critique review */
model CritiqueReview {
  /** The review gave its verdict */
  verdict: Presence;
}

/** One critique finding */
model CritiqueFinding {
  /** The finding has a disposition */
  disposition: Presence;
}

/** What the VOID scope sees, evaluated once for each stage after the voided one */
model VoidScopeActivation {
  stage: VoidScopeStage;
  voided: VoidedFacts;
}

/** The stage the VOID scope is evaluated for */
model VoidScopeStage {
  id: Records.Common.stage;

  @minValue(0)
  index: int32;

  /** The version the stage's approval is on. Absent when it has none */
  built_on?: Records.Common.version;
}

/** The VOID */
model VoidedFacts {
  stage: StagePosition;

  /** The voided version */
  version: Records.Common.version;
}

/** Provisional: what reapproval_scope sees, evaluated once for each approved item in scope, once per approval and once per gate view, also when change.items is empty (spec 012, FR-030, FR-067). It gives a bool, true when the change affects the item. The selector only adds: an item whose own fingerprint differs is changed_since_approval whatever it gives. The gate activation gains no approvals */
@extension("x-status", "provisional")
model ReapprovalScopeActivation {
  /** The approved item the selector is evaluated for */
  item: ReapprovalItem;

  /** The change the item is judged against */
  change: ReapprovalChange;
}

/** One approved item in scope: its kind, its id and its fingerprint, as flow/flow's ApprovedItem holds them */
model ReapprovalItem {
  kind: ApprovedItemKind;
  id: ApprovedItem.id;
  fingerprint: ApprovedItem.fingerprint;
}

/** The change: each approved item in scope whose fingerprint differs from its baseline, each once. A list wrapped in a message, because a scope variable is a CEL primitive or a message, never a list (spec 002, cel.profile.unknown_type) */
model ReapprovalChange {
  @uniqueItems
  items: ReapprovalChangedItem[];
}

/** One changed item: its kind and its id */
model ReapprovalChangedItem {
  kind: ApprovedItemKind;
  id: ApprovedItem.id;
}

/** What a stage-check condition sees (FR-045). The shipped release condition reads the release gate's approval from gates (FR-057) */
model StageCheckActivation {
  stage: StagePosition;

  /** The state of every gate of the flow */
  gates: GateStates;

  /** The version the seal, freeze or release is asked for: for a release, the frozen version. Absent when the ask names none */
  version?: VersionFacts;

  /** The migrated decisions the owner hasn't confirmed, unscoped acceptances included (FR-069, FR-071). Each blocks freeze and issue */
  unconfirmed_decisions: UnconfirmedDecisions;

  /** The state on this version of every commitment the record holds, as on GateActivation */
  commitments: CommitmentStates;

  // STUB(bhn-8vwk): trials and trial_claim, as on GateActivation, join once record/trial is on main.
}

/** What the checks_by_iteration list sees */
model ChecksByIterationActivation {
  iteration: Iteration;
  stage: Records.Common.stage;
  stage_order: StageOrderEntries;

  /** Each gate's approval, by gate id */
  gates: GateApprovalEntries;

  version: ChecksVersionFacts;

  /** The unit in its scratch workspace. Present only for the inner iteration */
  unit?: UnitFacts;

  /** The stale evidence families */
  stale: StaleFamilies;

  record: RecordFacts;
}

/** Each stage's index in the record's stage enum. A map wrapped in a message, because a scope variable is a CEL primitive or a message, never a map (spec 002, cel.profile.unknown_type) */
model StageOrderEntries {
  entries: StageOrder;
}

/** Each gate's approval, by gate id. A map wrapped in a message, because a scope variable is a CEL primitive or a message, never a map (spec 002, cel.profile.unknown_type) */
model GateApprovalEntries {
  entries: GateApprovals;
}

/** The stale evidence families. A list wrapped in a message, because a scope variable is a CEL primitive or a message, never a list (spec 002, cel.profile.unknown_type) */
model StaleFamilies {
  items: StaleFacts[];
}

/** Each gate's approval, by gate id */
@extension(
  "propertyNames",
  #{ $ref: "../record/common.schema.json#/$defs/gate_id" }
)
model GateApprovals {
  ...Record<GateApproval>;
}

/** Whether a gate is approved. Derived from the gate's effective decisions */
model GateApproval {
  approved: boolean;
}

/** The version facts the checks_by_iteration list reads */
model ChecksVersionFacts {
  /** The version is stamped at a git commit of design/ */
  git_commit: boolean;

  /** The version has an independent movable joint */
  has_independent_joint: boolean;
}

/** A unit of the inner loop */
model UnitFacts {
  /** A moving pair of the unit changed */
  moving_pairs_changed: boolean;

  /** The agent profile the unit runs under, such as cad-analyst */
  role: string;
}

/** One stale evidence family */
model StaleFacts {
  /** The evidence family, such as form, drawing, sourcing, sweep or fea */
  family: string;

  /** A changed part made it stale */
  changed_part: boolean;
}

/** What the dispatch list sees: one obligation the process-check producer owns */
model DispatchActivation {
  obligation: Records.Common.obligation;

  /** The route operation that obligation.subject.operation names, which the dispatcher supplies. The dispatcher always binds operation, as {} when the subject names no operation, so a list guards it with has(operation.kind) */
  operation: DispatchOperation;
}

/** The route operation of a dispatched obligation */
model DispatchOperation {
  /** The operation's kind. Absent when obligation.subject.operation names no operation */
  kind?: Records.Common.route_kind;
}

/** What the fidelity list sees */
model FidelityActivation {
  stage: Records.Common.stage;
  stage_order: StageOrderEntries;
}

/** What the rigor list sees */
model RigorActivation {
  policy: RigorPolicy;
  record: RecordFacts;
}

/** The project's rigor policy */
model RigorPolicy {
  /** The effective rigor: standard when the policy sets none */
  rigor: Records.Policy.rigor;
}

/** What a rule across one part's design parameters sees (spec 002, FR-044): the part's parameters, in canonical units */
model DesignParametersActivation {
  part: DesignParameterFacts;
}

/** One part's design parameters by name, as its part.yaml states them (Records.Part.parameter_spec) but with each default, min and max converted to its dimension's canonical unit (spec 005, to_canonical), so that a rule never compares values in two units. A map wrapped in a message, because a scope variable is a CEL primitive or a message, never a map (spec 002, cel.profile.unknown_type) */
model DesignParameterFacts {
  parameters: Record<Records.Part.parameter_spec>;
}

/** What a condition of flow.toml sees (design-v8.7 §5 Flow graph). The loader checks each `[[transitions.when]]` cel against it, and the advisory engine builds one for each evaluation from the current capture, the newest version on the line and its build. version and build are left out of the activation until they exist, and a condition that reads one then evaluates to unknown, never true (constitution V): the host gives no value, and a caller reads none as unmet. A list is a field of a message, never a scope variable, and a map sits in a message too (spec 002, cel.profile.unknown_type) */
model FlowConditionActivation {
  /** The flow's current stage */
  stage: FlowStageFacts;

  /** The entities of the current capture */
  record: FlowRecordFacts;

  /** The newest version on the line and its save checks. Absent before the first named save */
  version?: FlowVersionFacts;

  /** That version's build checks. Absent until a build of it exists */
  build?: FlowBuildFacts;

  /** Each requirement, as the release reads it */
  requirements: FlowRequirementResults;

  /** The decisions, each with its status as read (design-v8.7 §5 Decisions): an accepted or rejected decision without its matching approval reads as proposed */
  decisions: FlowDecisions;

  /** The output of each rule list that flow.toml names under [rules], by the list's name */
  rules: FlowRuleOutputs;
}

/** The current stage: its id, and its place in the flow's order from 0 */
model FlowStageFacts {
  id: global.Project.Flow.FlowName;

  @minValue(0)
  index: int32;
}

/** What the current capture holds, by entity kind */
model FlowRecordFacts {
  /** The ids of the requirements in requirements.toml */
  requirements: global.Project.Requirements.ProjectRequirementId[];

  /** The ids of the interfaces in interfaces.toml */
  interfaces: string[];

  /** The part numbers of the parts under parts/ */
  parts: string[];
}

/** The newest version on the line */
model FlowVersionFacts {
  /** The version's name, such as v1.2.0 */
  name: string;

  /** The results of the save's checks, one for each (check, subject) pair the save expected */
  save_checks: FlowCheckResult[];
}

/** The build of the newest version */
model FlowBuildFacts {
  /** The results of the build's checks, one for each (check, subject) pair the build expected */
  checks: FlowCheckResult[];
}

/** One check result (design-v8.7 §2 Check results) */
model FlowCheckResult {
  /** The registry's check id, such as readback or fdm.enclosure */
  check: Common.Check.check_id;

  /** What the check judged, such as a part number */
  subject: string;

  status: FlowCheckStatus;
}

/** A check result's status. not_applicable counts only where the registry declares the check inapplicable to its subject */
union FlowCheckStatus {
  "pass",
  "fail",
  "warn",
  "unknown",
  "not_applicable",
}

/** The requirements. A list wrapped in a message, because a scope variable is a CEL primitive or a message, never a list */
model FlowRequirementResults {
  items: FlowRequirementResult[];
}

/** One requirement and whether the build meets it */
model FlowRequirementResult {
  id: global.Project.Requirements.ProjectRequirementId;
  priority: global.Project.Requirements.ProjectRequirementPriority;

  /** What requirements_met reads: met, not_met, or unknown when no check measured it */
  outcome: FlowRequirementOutcome;
}

/** Whether a requirement is met, as the release reads it */
union FlowRequirementOutcome {
  "met",
  "not_met",
  "unknown",
}

/** The decisions. A list wrapped in a message, because a scope variable is a CEL primitive or a message, never a list */
model FlowDecisions {
  items: FlowDecisionResult[];
}

/** One decision, with the status it reads as */
model FlowDecisionResult {
  id: global.Project.Decision.ProjectDecisionId;
  status: global.Project.Decision.ProjectDecisionStatus;
}

/** The output of each rule list, by name, each rendered as text. A map wrapped in a message, because a scope variable is a CEL primitive or a message, never a map. A condition reads one as rules.outputs.<name> */
model FlowRuleOutputs {
  outputs: Record<string>;
}

const flowConditionAtSpecify = #{
  stage: #{ id: "specify", index: 2 },
  record: #{
    requirements: #["REQ-101"],
    interfaces: #["INT-001"],
    parts: #["LMP-0001"],
  },
  requirements: #{
    items: #[#{ id: "REQ-101", priority: "must", outcome: "unknown" }],
  },
  decisions: #{ items: #[#{ id: "DR-001", status: "proposed" }] },
  rules: #{ outputs: #{ fidelity: "F1" } },
};

const designParametersOfAKnob = #{
  part: #{
    parameters: #{
      grip_diameter: #{
        description: "Outside diameter of the knob's grip",
        default: #{ value: 32, units: "mm" },
        min: #{ value: 24, units: "mm" },
        max: #{ value: 45, units: "mm" },
        role: "editable",
      },
      rib_pitch_angle: #{
        description: "Angle between two neighbouring ribs",
        default: #{ value: 30, units: "deg" },
        min: #{ value: 15, units: "deg" },
        max: #{ value: 60, units: "deg" },
        role: "derived",
      },
    },
  },
};

const dispatchOfAnFdmOperation = #{
  obligation: #{
    id: "process.fdm.orientation@LMP-0002/print",
    family: "process.fdm.orientation",
    subject: #{ PN: "LMP-0002", operation: "print" },
    level: "process_planned",
    stage: Records.Common.stage.parts,
    basis: "the fdm route operation print",
  },
  operation: #{ kind: "fdm" },
};

const dispatchOfNoOperation = #{
  obligation: #{
    id: "purchase.identity@LMP-0004",
    family: "purchase.identity",
    subject: #{ PN: "LMP-0004" },
    level: "cad_valid",
    stage: Records.Common.stage.parts,
    basis: "the bought part LMP-0004",
  },
  operation: #{},
};

const fidelityAtParts = #{
  stage: Records.Common.stage.parts,
  stage_order: #{
    entries: #{
      ground: 0,
      intent: 1,
      specify: 2,
      concept: 3,
      layout: 4,
      parts: 5,
      detail: 6,
      bom: 7,
      analysis: 8,
      critique: 9,
      reconcile: 10,
      design_freeze: 11,
      release: 12,
    },
  },
};

@@example(Activation, dispatchOfAnFdmOperation);
@@example(Activation, dispatchOfNoOperation);
@@example(Activation, fidelityAtParts);
@@example(DispatchActivation, dispatchOfAnFdmOperation);
@@example(DispatchActivation, dispatchOfNoOperation);
@@example(FidelityActivation, fidelityAtParts);
@@example(Activation, designParametersOfAKnob);
@@example(DesignParametersActivation, designParametersOfAKnob);
@@example(Activation, flowConditionAtSpecify);
@@example(FlowConditionActivation, flowConditionAtSpecify);
