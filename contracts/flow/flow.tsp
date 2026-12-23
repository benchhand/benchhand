// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

import "@typespec/json-schema";
import "../common/cel.tsp";
import "./rules.tsp";
import "../record/common.tsp";
import "../record/decision.tsp";
import "./activation.tsp";
import "../record/manufacturing-evidence.tsp";

using TypeSpec.JsonSchema;
using Common.Cel;
using Flow.Rules;
using Flow.Activation;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/flow/flow/")
@extension(
  "x-history",
  #[
    #{
      version: "0.7.0",
      note: """
        The 2026-12-21 `$id` move (owner decision, ADR-0017 amendment of 2026-12-21; bead `bhn-vtytl`): every `$id` moved from `https://benchhand.github.io/benchhand/contracts/` to `https://benchhand.dev/contracts/`, and the `pattern` of `cel/scope`, `server/contracts-describe` and `tool/registry` that names the `$id` prefix moved with it. The old `$id` is a published name that disappears, so the change is breaking ("What counts as breaking"): a 1.x or later contract takes a major bump and a 0.x contract a minor bump. No instance changes, and `x-protocol-version` stays. Migration note: a consumer that names a schema by its old `$id` uses the new one. `flow/flow.schema.json` moves from 0.6.0 to 0.7.0.
        """,
    },
    #{
      version: "0.6.0",
      note: """
        `flow/flow.schema.json` 0.6.0 adds the optional `recheck_domains` to `FlowStage`: the dependency domains whose change reopens the stage's checks, each a `record/manufacturing-evidence` `fingerprint_domain`, at least one and each once (spec 013, D1 and FR-078; bead `bhn-mol-g7o.14`). The change only widens what 0.5.0 accepted, so it is a minor bump. The shipped `flow.yaml` and `hybrid.yaml` don't change: the domains of each stage go in the new profile revision of spec 013's FR-074, and the pinned profiles keep their bytes (spec 001, FR-002 and FR-075). Migration note: none. In `benchhand_contracts.models.flow.flow_schema`, `FlowStage` gains `recheck_domains`.
        """,
    },
    #{
      version: "0.5.0",
      note: """
        `flow/flow.schema.json` 0.5.0 publishes `TransitionRequest`, the request of `flow.transition`, and removes `GateDecisionRequest` and its `GateDecisionStatus` (spec 012, FR-001 to FR-004; lead ruling D2; beads `bhn-e8i` and `bhn-3go9c`). The request is `{to?, version?, decision?, approval?, listing_sha256?}`. `decision` is `void` or spec 001's release marker `{gate: release, status: approved}`. A `void` needs `approval`, and the marker needs `to: release` (FR-010, FR-062). `approval` is `{channel, by, quote}`, with channel `app` or `chat` and a `NonblankText` name and quote. The request refuses `form` and `auto` (FR-002) and has no item list and no interval citation (FR-004). The same version publishes `GateView`, `{gate, transition?, version, items, migrated_decisions, evidence_blockers, incomplete_scope, evidence_sha256?, listing_sha256}` (FR-065, FR-069, FR-073). Its four lists carry spec 008's `x-bounded` mark. A view item without a `baseline` is `added`, and a `removed` or `unreadable` item has no `fingerprint`. `GateTransition`, `{from, to}`, is the edge that the view and `record/decision`'s `gate_decision.transition` both name. `ApprovalScope.items` accepts an empty list (FR-057). `ApprovedItem` gains the optional `reapproves` (FR-066). `ApprovedItemKind` gains `requirement`, `verification`, `variant` and `scores` (FR-058, D6). `ApprovedItemStatus` gains `removed` and `unreadable`, and an `ApprovedItemState` has a `fingerprint` unless its status is one of these two (FR-059, FR-069, D7). The removal is breaking. The breaking-change check against `main` reports `/$defs/GateDecisionRequest` and `/$defs/GateDecisionStatus` as `definition-removed`. It reports the new conditional of `ApprovedItemState` as `constraint-added` at `/if` and as `schema-constrained` at `/then` and `/else`. That conditional refuses no 0.4.0 state: 0.4.0 required `fingerprint` and had neither new status. The schema is provisional 0.x, so the pre-release rule announces the break with the next minor. Migration note: a caller that sent `GateDecisionRequest` sends `TransitionRequest`. The engine finds the provisional decision by gate and version, and `status` is gone: an approval is a request without `decision: void`. A human approval, release included, now names the `listing_sha256` of the view the user saw (FR-073). The field stays optional in the schema: a request without it, or with a stale one, gets `approval.view_stale` and a fresh view to replay. `benchhand_core.flow.activation.answer_facts` reads the new request, and it cites the provisional decision that the activation resolves. The lead ruled this engine edit into the contract PR, because the flow activations of #317 read the old request after D2's survey.
        """,
    },
    #{
      version: "0.4.0",
      note: """
        `flow/flow.schema.json` 0.4.0 refuses a `FlowRecordDocument` that starts with `design/` as well as `hw/`. The one `not` now holds `^(design|hw)/`. The change is safe: a record document is relative to the record folder `design/`, so no valid document path starts with `design/`. A stage `inputs` or `outputs` entry such as `design/requirements.yaml` named the folder twice and never matched a document. The change alters validation, so it raises the minor version, not the patch. The breaking-change check against `main` reports `/$defs/FlowRecordDocument/not` as `unproven-change`. With no release tag reachable it skips, so the change is argued here. Migration note: write `requirements.yaml`, not `design/requirements.yaml`. No shipped flow names either folder.
        """,
    },
    #{
      version: "0.3.1",
      note: """
        `flow/flow.schema.json` (version `0.3.1`) is provisional. It is the shape of `flow.yaml` ([flow definition](../../../flow.md)), and Phase 2 writes the file and its interpreter. Its `ApprovalScope`, `ApprovedItem`, `ApprovedItemState`, `TransitionRequest`, `GateView` and `reapproval_scope` carry `x-status: provisional` as well, because Phase 2's scoped approvals (ADR-0019) own them. `TransitionRequest.approval` names its own channels, `app` and `chat`, and its `by` and `quote` are `NonblankText`. Superseded by `bhn-e8i` (flow/flow 0.5.0). History: "Its `ApprovalScope`, `ApprovedItem`, `ApprovedItemState` and `reapproval_scope` carry `x-status: provisional` as well, because Phase 2's scoped approvals (ADR-0019) own them. `GateDecisionRequest.channel` refers to the decision record's channel, written in place in `record/decision.schema.json`, so the decision schema didn't change. Its `by` and `quote` are `NonblankText`, so `record/common`'s `text` didn't change either." `flow/rules.schema.json` (version `0.2.0`) is provisional too. It is the shape of a `*.celpolicy` rule-list file in the restricted cel-policy profile of ADR-0020. `flow.yaml` and a policy contribution refer to these files by kind. On 2026-11-27 it gained a choice's optional `explanation`, on every choice of a list or on none. No release tag reachable from `HEAD` holds the schema, so the breaking-change check skips it. Version `0.1.0` was never published, and the schema stayed at `0.1.0`. Version `0.1.1` changed its description: each list compiles into its own bundle, beside the list, or under `.benchhand/rules/` for a project's list (spec 002). It also adds a `not` to `RuleListFile` that refuses a control character, as `provider/protocol` 1.1.1 does for `Sha256`. Migration note: none. `flow/flow.schema.json` 0.2.0 added the optional `stage_checks` and a stage's optional `outputs` (spec 001). The change is additive, so it raised the minor version. No flow file exists outside this repository, and the prototype fixture stays valid, so nothing migrates. `flow/flow.schema.json` 0.2.1 moves `NonblankText` to `record/common` as `nonblank_text` and keeps the name as a bare `$ref`. The alias rule reads it as unchanged, and the generated Python model and TypeScript type don't change. The description moved, so the patch version goes up. Migration note: none. `flow/flow.schema.json` 0.3.0 adds the hybrid profile of [the flow delta](../../../flow-hybrid-delta.md) in one bump (spec 001, FR-066, FR-068, FR-070, FR-072 and FR-074). It adds the optional `phases`, `commitments`, `check_evidence` and `finding_routes`, and an optional `asks_user` on both gate kinds, whose absence means true. `commitments` needs all four of `brief`, `approach`, `freeze` and `issue`. A brief lists exactly `requirement` and `verification`, and an approach exactly `variant`, `scores` and `interface`, in any order. A freeze or issue lists none. The keys of `commitments` refer to `record/decision`'s `commitment_kind`, and the keys of `check_evidence` to `flow/activation`'s `CheckId`. Every new field is optional, so a 0.2.1 flow and the prototype fixture stay valid, and the breaking-change check finds no breaking change. The rules that refer across the file belong to the flow loader, in bead `bhn-mol-g7o.4`. Each stage sits in exactly one phase, and each commitment on its gate. A flow with `phases` sets `asks_user` on every human step, and never false on a commitment gate. Each route names a declared stage and role, and no smoke sweep matches a full sweep's entry. Migration note: none. `flow/flow.schema.json` 0.3.1 changes only its example, with no shape change (bead `bhn-eosu`). The example now type-checks against spec 002's real scopes. Its release stage check reads `gates.items`, as `flow/activation` 0.5.0 requires. Its `layout_freeze` human requirement drops the `approvals` clause, because no scope declares `approvals` or `answer.confirms` until spec 16 adds them. Migration note: none.
        """,
    }
  ]
)
namespace Flow.Flow;

/** Provisional: the flow definition, flow.yaml (ADR-0014). The stage and gate graph is data, and every condition in it is a CEL expression: the edge guards, the gate requirements, the VOID cascade scope and the stage checks. The rule lists are files of their own (flow/rules.schema.json), and rules names them by kind. A gate of kind single-human advances its edge when the user approves it; a gate of kind provisional+full+human advances its edge at the provisional gate, and its human gate opens after the full check. The schema checks the shape of one file: every stage of the record's stage enum, once, with at least one gate and one edge. The flow loader checks what refers across the file when it loads it: it refuses a duplicate YAML key, two gates with the same id, an edge that names a gate the file doesn't declare, a standalone CEL expression that doesn't compile or type-check, and a fidelity rule list with an output that is the literal "none", the no-match value only a contributed list gives. No schema can refuse it, as a rule-list file doesn't say its kind; the evaluator records a computed "none" from the flow's list as UNKNOWN */
@summary("benchhand flow definition (flow.yaml), provisional")
@id("https://benchhand.dev/contracts/flow/flow.schema.json")
@extension("x-version", "0.7.0")
@extension("x-status", "provisional")
model Flow {
  flow_version: 1;
  stages: FlowStages;

  @minItems(1)
  gates: FlowGate[];

  @minItems(1)
  edges: FlowEdge[];

  /** The rule-list files, by kind, each relative to flow.yaml */
  rules: FlowRuleLists;

  /** Selects the stages a VOID reopens besides the voided stage, evaluated for each stage after it */
  void_scope: CelExpression;

  /** Provisional (ADR-0019, owned by Phase 2): selects the approved items a change affects, next to void_scope. An affected item whose fingerprint differs from its approval is changed_since_approval */
  @extension("x-status", "provisional")
  reapproval_scope?: CelExpression;

  /** The stages at which a tool of each stage-gate class may run. A flow without stage_checks refuses every seal, freeze and release */
  stage_checks?: FlowStageChecks;

  /** The hybrid profile's phases (spec 001, FR-066). A flow without phases is the legacy profile: the engine derives no phase. The phase is the input of a read's projection, derived from the stage, the commitments and the profile on every read; no record field holds it. The flow loader refuses a stage that sits in no phase or in two */
  @minItems(1)
  phases?: FlowPhase[];

  /** The owner's four commitments, each on its human step (spec 001, FR-068). The flow loader refuses a commitment on a gate the flow doesn't declare, and one that isn't brief, approach, freeze and issue on the gates brief, layout_freeze, design_freeze and release */
  commitments?: FlowCommitments;

  /** How the record shows a check of the checks_by_iteration list, by its check id. A check without an entry is the check bundle named by its id. The pinned list decides which checks are expected (spec 001, FR-072). The flow loader refuses an entry for a full sweep that doesn't require smoke false and changed_only null and exclude a smoke case, so that no smoke sweep matches it */
  @extension("propertyNames", CheckId)
  check_evidence?: Record<CheckEvidence>;

  /** The activity that owns a finding, by the first route whose prefix starts its code (spec 001, FR-070). The flow loader refuses a route whose activity names a stage the flow doesn't have or a role that stage's guides don't declare */
  finding_routes?: FindingRoute[];
}

/** One phase of the hybrid profile: its id and label, the view the server assesses for it, and the stages it covers. Make and test is optional, and covers no stage of the enum */
model FlowPhase {
  /** The phase id, such as brief or make_and_test */
  id: Records.Common.text;

  label: Records.Common.nonblank_text;
  view: FlowPhaseView;

  @uniqueItems
  stages: Records.Common.stage[];

  /** True for a phase the project switches on, such as Make and test. Absent means false */
  optional?: boolean;
}

/** The per-phase view a phase's read shows, one server-side assessment of the version (spec 001, FR-067) */
union FlowPhaseView {
  "obligations",
  "risks_and_options",
  "iterations_and_coverage",
  "packets",
  "trials",
}

/** The four commitments, by their kind (record/decision.schema.json#/$defs/commitment_kind). A brief or approach binds named basis items and lists their kinds; a freeze or issue binds the sealed bytes of its version and evidence, and lists none (spec 001, FR-068, FR-069) */
@extension("propertyNames", Records.Decision.commitment_kind)
model FlowCommitments {
  brief: FlowBriefCommitment;
  approach: FlowApproachCommitment;
  freeze: FlowSealedCommitment;
  issue: FlowSealedCommitment;
}

/** The brief: the gate whose human step makes it, and the kinds of named basis item it binds, as ADR-0019 binds approved items. It binds requirement and verification, each once, in any order */
model FlowBriefCommitment {
  gate: Records.Common.gate_id;

  @minItems(2)
  @maxItems(2)
  @uniqueItems
  items: BriefItemKind[];
}

/** The approach: the gate whose human step makes it, and the kinds of named basis item it binds, as ADR-0019 binds approved items. It binds variant, scores and interface, each once, in any order */
model FlowApproachCommitment {
  gate: Records.Common.gate_id;

  @minItems(3)
  @maxItems(3)
  @uniqueItems
  items: ApproachItemKind[];
}

/** A freeze or issue: the gate whose human step makes it. It binds the sealed bytes of its version and evidence, so it lists no items */
model FlowSealedCommitment {
  gate: Records.Common.gate_id;
}

/** The kind of a named basis item of the brief, the part before the colon of record/product.schema.json#/$defs/named_basis_item: requirement:<REQ id> or verification:<REQ id> */
union BriefItemKind {
  "requirement",
  "verification",
}

/** The kind of a named basis item of the approach, the part before the colon of record/product.schema.json#/$defs/named_basis_item: variant:chosen, scores:<candidate id> or interface:<IF id> */
union ApproachItemKind {
  "variant",
  "scores",
  "interface",
}

/** How the record shows one check: a bundle under top whose properties match each one given. kind is the check bundle's directory under checks/<version>/; producer starts the bundle's producer; operation is its recipe's operation; options are values its recipe's options must equal; case_excludes is text its recipe's case must not contain */
model CheckEvidence {
  top: CheckEvidenceTop;
  kind?: Records.Common.text;
  producer?: Records.Common.text;
  operation?: Records.Common.text;
  options?: Record<unknown>;
  case_excludes?: Records.Common.text;
}

/** The bundle kind that holds a check's evidence, a kind of record/bundle-manifest.schema.json#/$defs/BundleKind */
union CheckEvidenceTop {
  "checks",
  "motion",
  "drawings",
}

/** One route of the route table: a finding whose code starts with prefix goes to activity */
model FindingRoute {
  prefix: FindingCodePrefix;
  activity: FlowActivity;
}

/** The start of a finding code (record/common.schema.json#/$defs/finding_code), such as process. or engineering.fea */
@pattern("^[a-z][a-z0-9_]*(\\.[a-z0-9][a-z0-9_]*)*\\.?$")
scalar FindingCodePrefix extends string;

/** An activity, a stage id and a role its guides declare, such as detail/cad-part-designer or layout/lead */
@pattern("^[a-z][a-z_]*/[a-z][a-z0-9-]*$")
scalar FlowActivity extends string;

/** One condition for each stage-gate class the stage check runs (tool/descriptor.schema.json#/$defs/StageGateClass; class none is never checked). Each is evaluated against Flow.Activation.StageCheckActivation, the current stage and the gate state, and holds where a tool of the class may run. A condition that can't be evaluated refuses */
model FlowStageChecks {
  seal: CelExpression;
  freeze: CelExpression;
  release: CelExpression;
}

/** Every stage of the record's stage enum (record/common.schema.json#/$defs/stage), by its id, each once. The order of the stages is the enum's, and the graph is the edges; the order of the keys means nothing */
model FlowStages {
  ground: FlowStage;
  intent: FlowStage;
  specify: FlowStage;
  concept: FlowStage;
  layout: FlowStage;
  parts: FlowStage;
  detail: FlowStage;
  bom: FlowStage;
  analysis: FlowStage;
  critique: FlowStage;
  reconcile: FlowStage;
  design_freeze: FlowStage;
  release: FlowStage;
}

model FlowStage {
  guides: FlowGuides;

  /** The record documents the stage produces. Record validation reports a missing one only from this stage on */
  @minItems(1)
  @uniqueItems
  outputs?: FlowRecordDocument[];

  /** The dependency domains whose change reopens the stage's checks (spec 013, D1 and FR-078), each a domain of spec 007's fingerprints. Each is listed once. Absent, the stage names no domain; a changed domain that no stage names reopens every stage up to the current one (spec 013, fail closed) */
  @minItems(1)
  @uniqueItems
  recheck_domains?: Records.ManufacturingEvidence.fingerprint_domain[];
}

/** A record document, relative to design/ and so never starting with design/ or hw/: a file such as requirements.yaml, or a directory that ends in /, such as parts/ */
@pattern("^[a-z0-9][a-z0-9_-]*(/[a-z0-9][a-z0-9_-]*)*(\\.[a-z0-9]+|/)$")
@extension("not", #{ pattern: "^(design|hw)/" })
scalar FlowRecordDocument extends string;

/** The guide fragment for each role at this stage, by role: lead is the lead agent, any other key an agent profile such as cad-part-designer. flow.guide returns a role's own fragment, else the lead's */
@extension("propertyNames", #{ pattern: "^[a-z][a-z0-9-]*$" })
model FlowGuides {
  lead: FlowGuideFragment;
  ...Record<FlowGuideFragment>;
}

/** A Markdown file under guides/, relative to flow.yaml, with an optional heading anchor */
@pattern("^guides/[a-z0-9][a-z0-9_-]*(/[a-z0-9][a-z0-9_-]*)*\\.md(#[a-z0-9][a-z0-9-]*)?$")
scalar FlowGuideFragment extends string;

@oneOf
union FlowGate {
  FlowSingleHumanGate,
  FlowStagedGate,
}

/** A gate the user approves in one step. Each requirement must hold */
model FlowSingleHumanGate {
  id: Records.Common.gate_id;

  /** The stage the gate closes */
  stage: Records.Common.stage;

  kind: "single-human";

  /** Whether the human step asks the user. false makes it agent-owned (spec 001, FR-011, FR-074). Absent means true, the legacy behaviour. The flow loader refuses false on the four commitment gates, brief, layout_freeze, design_freeze and release (FR-027), and a flow with phases that leaves it out of a human step */
  asks_user?: boolean;

  requires: {
    human: CelExpressions;
  };
}

/** A gate that approves a built version in three steps: the provisional gate after the fast checks, the full check on the same version, then the human gate. Each step's requirements must hold */
model FlowStagedGate {
  id: Records.Common.gate_id;

  /** The stage the gate closes */
  stage: Records.Common.stage;

  kind: "provisional+full+human";

  /** Whether the human step asks the user, as on a single-human gate */
  asks_user?: boolean;

  requires: {
    provisional: CelExpressions;

    /** When the full check counts as done */
    full: CelExpressions;

    human: CelExpressions;
  };
}

/** A transition between two stages. gate names the gate it passes through; guard must also hold */
model FlowEdge {
  from: Records.Common.stage;
  to: Records.Common.stage;
  gate?: Records.Common.gate_id;
  guard?: CelExpression;
}

/** Provisional: the request of flow.transition (spec 012, FR-001). to is the stage the step moves to: release for the edgeless release gate, its one exception; otherwise the engine resolves it from the recorded step or the one declared edge out of the current stage when it is absent (FR-062). version is the built version the step decides on, and a provisional step needs it (FR-020). decision is void, a VOID the user names, which withdraws the gate's provisional decision that the engine finds by gate and version and so carries the user's approval (FR-010), or spec 001's release marker, which goes with to release (FR-062). approval is the user's: channel app or chat, who decided and their words, each with at least one character that isn't whitespace (NonblankText). The request never takes channel form, as form elicitation is not used (ADR-0018), nor auto, which only the engine records (FR-002). listing_sha256 is the digest of the gate view the user saw, which a request that approves a human gate carries and the write boundary rechecks (FR-065). The request names no items (research R4) and has no field for the decision that accepts unproved between-sample intervals: the engine supplies that citation from the record (FR-004) */
@extension("x-status", "provisional")
@extension(
  "allOf",
  #[
    #{
      `if`: #{
        required: #["decision"],
        properties: #{ decision: #{ `const`: "void" } },
      },
      then: #{ required: #["approval"] },
    },
    #{
      `if`: #{
        required: #["decision"],
        properties: #{ decision: #{ type: "object" } },
      },
      then: #{
        required: #["to"],
        properties: #{ to: #{ `const`: "release" } },
      },
    }
  ]
)
model TransitionRequest {
  /** The stage the step moves to */
  to?: Records.Common.stage;

  /** The built version the step decides on */
  version?: Records.Common.version;

  decision?: TransitionDecision;
  approval?: TransitionApproval;

  /** The listing_sha256 of the gate view the user saw */
  listing_sha256?: Records.Common.sha256;
}

/** The decision a transition request names: void, a VOID the user names, or spec 001's release marker */
union TransitionDecision {
  "void",
  ReleaseDecision,
}

/** Spec 001's release marker: the release gate's decision request, with status approved (spec 001, FR-057) */
model ReleaseDecision {
  gate: "release";
  status: "approved";
}

/** The user's approval in a transition request: the human channel, who decided and their words, quoted */
model TransitionApproval {
  channel: TransitionApprovalChannel;

  /** Who decided */
  by: NonblankText;

  /** The user's words, quoted */
  quote: NonblankText;
}

/** The human channels of record/decision's approval_channel: app (an MCP App) or chat (the user's words in the conversation) */
union TransitionApprovalChannel {
  "app",
  "chat",
}

// The non-blank text scalar moved to record/common as nonblank_text. This bare $ref keeps the name, and the
// breaking check reads it as unchanged (docs/contract/versioning.md, the alias rule).
union NonblankText {
  Records.Common.nonblank_text,
}

/** Provisional (ADR-0019, owned by Phase 2): the items a human-gate approval covers, each with its fingerprint at approval time, computed the way the evidence service fingerprints its inputs. An empty list covers no items: the approved version held none of the approved item kinds (spec 012, FR-057). record/decision's gate_decision.scope refers to it */
@extension("x-status", "provisional")
model ApprovalScope {
  @uniqueItems
  items: ApprovedItem[];
}

/** Provisional (ADR-0019): one approved item. reapproves names the item's baseline decision when this approval approves the item again (spec 012, FR-066) */
@extension("x-status", "provisional")
model ApprovedItem {
  kind: ApprovedItemKind;

  /** The item's id in the record, such as an interface id or a PN */
  @minLength(1)
  id: string;

  fingerprint: Records.Common.sha256;

  /** The item's baseline decision, which this approval approves it again after */
  reapproves?: Records.Common.decision;
}

union ApprovedItemStatus {
  "approved",
  "changed_since_approval",
  "removed",
  "unreadable",
}

/** The kinds of approved item (spec 012, FR-058). requirement and verification take a requirement id, variant takes chosen and scores a candidate id, as spec 001's basis items do */
union ApprovedItemKind {
  "concept",
  "envelope",
  "interface",
  "joint",
  "part",
  "requirement",
  "verification",
  "variant",
  "scores",
}

/** Provisional (ADR-0019): an approved item now. approved: its fingerprint is the one recorded at approval; changed_since_approval: it differs, and the next human gate shows the item with a diff and confirms it; removed: the item is gone, and a later decision's removes confirms it; unreadable: a file the item relies on doesn't read. A removed or unreadable item has no fingerprint, and every other item has one (spec 012, FR-059, FR-069). decision is the item's baseline, so an item that was never approved is never an ApprovedItemState. The stage stays where it is */
@extension("x-status", "provisional")
@extension(
  "if",
  #{ properties: #{ status: #{ `enum`: #["removed", "unreadable"] } } }
)
@extension("then", #{ not: #{ required: #["fingerprint"] } })
@extension("else", #{ required: #["fingerprint"] })
model ApprovedItemState {
  kind: ApprovedItemKind;

  @minLength(1)
  id: string;

  /** The decision that approved it */
  decision: Records.Common.decision;

  status: ApprovedItemStatus;

  /** The item's fingerprint now */
  fingerprint?: Records.Common.sha256;
}

/** Provisional: the gate view a human gate shows (spec 012, FR-065, FR-073). It holds the gate, the transition the engine resolved (none on the edgeless release gate), the version, the current evidence digest (none when spec 007 gives none, FR-068) and four sections that match the card. listing_sha256 is the sha256 of the canonical JSON of the whole view with only listing_sha256 left out, every section included (FR-025's digest()). Each section is marked x-bounded, so spec 008's cut may shorten it; a caller assembles the whole view before it asks the user to approve */
@extension("x-status", "provisional")
model GateView {
  gate: Records.Common.gate_id;
  transition?: GateTransition;
  version: Records.Common.version;

  /** The changed, added, removed and unreadable items, each with its diff inline */
  @extension("x-bounded", true)
  items: GateViewItem[];

  /** Each unconfirmed migrated decision (FR-040, FR-042) */
  @extension("x-bounded", true)
  migrated_decisions: GateViewMigratedDecision[];

  /** Each evidence blocker (FR-068) */
  @extension("x-bounded", true)
  evidence_blockers: GateViewEvidenceBlocker[];

  /** Each item that was never approved and can't be fingerprinted. An approval is refused while it isn't empty (FR-069) */
  @extension("x-bounded", true)
  incomplete_scope: GateViewIncompleteItem[];

  /** The current evidence digest */
  evidence_sha256?: Records.Common.sha256;

  listing_sha256: Records.Common.sha256;
}

/** A flow edge a gate decision approves, by the stage it moves from and the stage it moves to. record/decision's gate_decision.transition refers to it */
model GateTransition {
  from: Records.Common.stage;
  to: Records.Common.stage;
}

/** How an item of the gate view differs from its baseline: changed, added (no approval scope lists it), removed or unreadable */
union GateViewItemStatus {
  "changed",
  "added",
  "removed",
  "unreadable",
}

/** One item of the gate view. baseline is the item's baseline decision with its version and fingerprint (FR-066): an added item has none, and every other item has one. fingerprint is the current one: a removed or unreadable item has none, and every other item has one. diff is the item's rendered diff as text, baseline values against current values, an added or removed item against nothing, and for an unreadable item the file that doesn't read. It is cut at a constant per-item cap, and truncated is true when it was cut */
@extension(
  "allOf",
  #[
    #{
      `if`: #{ properties: #{ status: #{ `const`: "added" } } },
      then: #{ not: #{ required: #["baseline"] } },
      `else`: #{ required: #["baseline"] },
    },
    #{
      `if`: #{
        properties: #{ status: #{ `enum`: #["removed", "unreadable"] } },
      },
      then: #{ not: #{ required: #["fingerprint"] } },
      `else`: #{ required: #["fingerprint"] },
    }
  ]
)
model GateViewItem {
  kind: ApprovedItemKind;

  @minLength(1)
  id: string;

  status: GateViewItemStatus;
  baseline?: GateViewBaseline;

  /** The item's fingerprint now */
  fingerprint?: Records.Common.sha256;

  diff: string;
  truncated: boolean;
}

/** An item's baseline: the decision that last approved it, the version it was on, and the fingerprint that decision's scope recorded */
model GateViewBaseline {
  decision: Records.Common.decision;
  version: Records.Common.version;
  fingerprint: Records.Common.sha256;
}

/** An unconfirmed migrated decision, by its id and its gate-key trace, the from and to of its design_decision.migrated_gate in record/decision */
model GateViewMigratedDecision {
  id: Records.Common.decision;
  migrated_gate: GateTransition;
}

/** An evidence blocker: the decision whose stored evidence_sha256 no longer matches the current digest, with that stored digest */
model GateViewEvidenceBlocker {
  decision: Records.Common.decision;
  evidence_sha256: Records.Common.sha256;
}

/** An item that was never approved and can't be fingerprinted, with the path of the file that doesn't read when there is one */
model GateViewIncompleteItem {
  kind: ApprovedItemKind;

  @minLength(1)
  id: string;

  path?: Records.Common.project_path;
}

@@example(
  Flow,
  #{
    flow_version: 1,
    stages: #{
      ground: #{
        guides: #{ lead: "guides/ground.md" },
        outputs: #["product.yaml"],
      },
      intent: #{ guides: #{ lead: "guides/intent.md" } },
      specify: #{
        guides: #{ lead: "guides/specify.md" },
        outputs: #["requirements.yaml", "interfaces.yaml", "verification.csv"],
      },
      concept: #{ guides: #{ lead: "guides/concept.md" } },
      layout: #{
        guides: #{ lead: "guides/layout.md" },
        outputs: #["assembly.yaml", "bom.csv", "parts/"],
        recheck_domains: #["geometry"],
      },
      parts: #{
        guides: #{
          lead: "guides/parts.md",
          `cad-part-designer`: "guides/parts.md#part-designer",
        },
      },
      detail: #{ guides: #{ lead: "guides/detail.md" } },
      bom: #{ guides: #{ lead: "guides/bom.md" } },
      analysis: #{ guides: #{ lead: "guides/analysis.md" } },
      critique: #{ guides: #{ lead: "guides/critique.md" } },
      reconcile: #{ guides: #{ lead: "guides/reconcile.md" } },
      design_freeze: #{ guides: #{ lead: "guides/design-freeze.md" } },
      release: #{ guides: #{ lead: "guides/release.md" } },
    },
    gates: #[
      #{
        id: "layout_freeze",
        stage: Records.Common.stage.layout,
        kind: "provisional+full+human",
        requires: #{
          provisional: #["version.fast_checks.all(c, c.status == \"pass\")"],
          full: #["full_check.status == \"pass\""],
          human: #[
            "full_check.status == \"pass\" && prev_human_gate.approved && (policy.mode == \"auto\" || answer.present)"
          ],
        },
      }
    ],
    edges: #[
      #{
        from: Records.Common.stage.layout,
        to: Records.Common.stage.parts,
        gate: "layout_freeze",
      }
    ],
    void_scope: "stage.index > voided.stage.index && has(stage.built_on) && stage.built_on == voided.version",
    reapproval_scope: "change.items.exists(c, c.kind == item.kind && c.id == item.id)",
    stage_checks: #{
      seal: "stage.index >= 4",
      freeze: "stage.id == \"design_freeze\"",
      release: "stage.id == \"release\" && gates.items.exists(g, g.id == \"release\" && g.approved)",
    },
    rules: #{
      checks_by_iteration: #{
        file: "checks-by-iteration.celpolicy",
        rules_version: 1,
      },
      dispatch: #{ file: "dispatch.celpolicy", rules_version: 1 },
      fidelity: #{ file: "fidelity.celpolicy", rules_version: 1 },
      rigor: #{ file: "rigor.celpolicy", rules_version: 1 },
    },
  }
);
@@example(
  TransitionRequest,
  #{ to: Records.Common.stage.parts, version: "v3" }
);
@@example(
  TransitionRequest,
  #{
    version: "v3",
    approval: #{
      channel: "chat",
      by: "the user",
      quote: "Yes, freeze the layout.",
    },
    listing_sha256: "3e23e8160039594a33894f6564e1b1348bbd7a0088d42c4acb73eeaed59c009d",
  }
);
@@example(
  TransitionRequest,
  #{
    version: "v3",
    decision: "void",
    approval: #{
      channel: "chat",
      by: "the user",
      quote: "The arm needs 20 mm more reach; don't freeze this.",
    },
  }
);
@@example(
  TransitionRequest,
  #{
    to: Records.Common.stage.release,
    version: "v4",
    decision: #{ gate: "release", status: "approved" },
    approval: #{ channel: "app", by: "A. Owner", quote: "Release v4." },
  }
);
@@example(
  ApprovalScope,
  #{
    items: #[
      #{
        kind: "interface",
        id: "IF-001",
        fingerprint: "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08",
      },
      #{
        kind: "part",
        id: "LMP-0003",
        fingerprint: "60303ae22b998861bce3b28f33eec1be758a213c86c93c076dbe9f558c11c752",
        reapproves: "DR-013",
      }
    ],
  }
);
@@example(ApprovalScope, #{ items: #[] });
@@example(
  ApprovedItemState,
  #{
    kind: "interface",
    id: "IF-001",
    decision: "DR-013",
    status: "changed_since_approval",
    fingerprint: "fd61a03af4f77d870fc21e05e7e80678095c92d808cfb3b5c279ee04c74aca13",
  }
);
@@example(
  ApprovedItemState,
  #{ kind: "part", id: "LMP-0007", decision: "DR-013", status: "removed" }
);
@@example(
  GateView,
  #{
    gate: "layout_freeze",
    transition: #{
      from: Records.Common.stage.layout,
      to: Records.Common.stage.parts,
    },
    version: "v4",
    items: #[
      #{
        kind: "interface",
        id: "IF-001",
        status: "changed",
        baseline: #{
          decision: "DR-013",
          version: "v3",
          fingerprint: "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08",
        },
        fingerprint: "fd61a03af4f77d870fc21e05e7e80678095c92d808cfb3b5c279ee04c74aca13",
        diff: "- bore: 8 mm\n+ bore: 10 mm\n",
        truncated: false,
      },
      #{
        kind: "part",
        id: "LMP-0009",
        status: "added",
        fingerprint: "60303ae22b998861bce3b28f33eec1be758a213c86c93c076dbe9f558c11c752",
        diff: "+ LMP-0009 Cable clip\n",
        truncated: false,
      },
      #{
        kind: "part",
        id: "LMP-0007",
        status: "removed",
        baseline: #{
          decision: "DR-013",
          version: "v3",
          fingerprint: "2c26b46b68ffc68ff99b453c1d30413413422d706483bfa0f98a5e886266e7ae",
        },
        diff: "- LMP-0007 Spacer\n",
        truncated: false,
      }
    ],
    migrated_decisions: #[
      #{
        id: "DR-002",
        migrated_gate: #{
          from: Records.Common.stage.layout,
          to: Records.Common.stage.parts,
        },
      }
    ],
    evidence_blockers: #[],
    incomplete_scope: #[
      #{ kind: "joint", id: "J-003", path: "design/assembly.yaml" }
    ],
    evidence_sha256: "a665a45920422f9d417e4867efdc4fb8a04a1f3fff1fa07e998e86f7f7a27ae3",
    listing_sha256: "3e23e8160039594a33894f6564e1b1348bbd7a0088d42c4acb73eeaed59c009d",
  }
);
