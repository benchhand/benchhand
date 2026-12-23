// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

import "@typespec/json-schema";
import "./bundle-manifest.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/record/decision/")
@extension(
  "x-history",
  #[
    #{
      version: "3.0.0",
      note: """
        The 2026-12-21 `$id` move (owner decision, ADR-0017 amendment of 2026-12-21; bead `bhn-vtytl`): every `$id` moved from `https://benchhand.github.io/benchhand/contracts/` to `https://benchhand.dev/contracts/`, and the `pattern` of `cel/scope`, `server/contracts-describe` and `tool/registry` that names the `$id` prefix moved with it. The old `$id` is a published name that disappears, so the change is breaking ("What counts as breaking"): a 1.x or later contract takes a major bump and a 0.x contract a minor bump. No instance changes, and `x-protocol-version` stays. Migration note: a consumer that names a schema by its old `$id` uses the new one. `record/decision.schema.json` moves from 2.4.0 to 3.0.0.
        """,
    },
    #{
      version: "2.4.0",
      note: """
        `record/decision.schema.json` 2.4.0 adds two optional fields to a design decision. `subject` names what the decision approves as a whole. `subject_digest` is the sha256 of the canonical JSON of the answers it approved (spec 001, `RecordFacts` `flow.profile`; spec 005, FR-005; bead `bhn-3r35o`). The one `subject` value is `product.flow.profile`, the project's flow profile, and its digest covers `flow.profile` without `decision`. A decision with `subject` and no `subject_digest` approves no answers. The profile recording sets both on the accepted design decision that holds the profile answers, and marks the decision of the profile it replaces `superseded`. The activation lists the settings of the profile only when the decision `flow.profile.decision` cites is recorded and approves. That decision must also carry the subject, and its digest must be the current profile's. An unrelated accepted decision, a profile edited after its decision and an old citation kept beside a later recording's answers give no setting credit. The profile check reports a changed profile as `profile.decision_stale`. The fields are optional and the change only widens what 2.3.0 accepted, so it is a minor bump. Migration note: a profile decision recorded before 2.4.0 has no `subject`, so its profile lists no setting until the profile is recorded again, and `profile.conflict` still refuses regulated rigor meanwhile. In `benchhand_contracts.models.record.decision_schema`, `DesignDecision` gains `subject`, a `Literal`, and `subject_digest`.
        """,
    },
    #{
      version: "2.3.0",
      note: """
        `record/decision.schema.json` 2.3.0 adds the optional `accepts_unproved_intervals` to a design decision, an `interval_acceptance` `{version}` (spec 012, FR-011 and FR-051; bead `bhn-px53.2`). It marks the decision that accepts the unproved between-sample intervals of that version's full sweep, which 2.1.0 could only cite, in a gate decision's `accepts_intervals`, and never record. Only an accepted decision with this scope accepts them, and only on the version it names. The transition then lets a staged gate's human step on that version pass with the intervals left, and the approval cites the highest-numbered such decision in `accepts_intervals`. The activation's `decisions[].accepts_unproved_intervals` is now derived from it. Validation reads a design decision's version for an `accepts_intervals` citation from this scope first, then from `accepts`. The change only widens what 2.2.0 accepted, and the breaking-change check against `main` reports nothing. Migration note: none. In `benchhand_contracts.models.record.decision_schema`, `DesignDecision` gains the field, and `IntervalAcceptance` is new.
        """,
    },
    #{
      version: "2.2.0",
      note: """
        `record/decision.schema.json` 2.2.0 adds the optional `recheck` to a design decision. It is a `recheck_scope` of `from`, `to` and `impact`. Sources: spec 013 FR-043, ADR-0019 §2, spec 001, bead `bhn-mol-g7o.18` and the lead ruling of 12-18. It records a lowered `flow.recheck_from`. `from` is the recorded value before the change and `to` the lowered value, each a `Common.stage`. `impact` is the sha256 of the RFC 8785 canonical JSON of the `record/change-impact` payload whose `proposed_recheck_from` was applied. The flow engine writes it at the next transition, with status `accepted` and `decision_makers` `benchhand flow engine`. It goes in the record transaction that lowers `flow.recheck_from`, and only when the proposal is earlier than the recorded value. `to` is earlier than `from`. The engine's decision writer refuses another pair with `decision.recheck_not_lower`; the schema doesn't check it. The decision records the change only. A citation of it approves no commitment, freeze, acceptance or waiver. A stored `flow.commitments[]` entry that cites it is `decision.not_approving`. It is exclusive, too: a design decision with `recheck` carries none of `accepts`, `confirms` or `migrated_gate`. The record enforces that rule, and the schema leaves it alone. The record store refuses such a decision on every write with `decision.recheck_exclusive`. Record validation reports one written another way with the same code. The approval readers skip any decision that has `recheck` (`is_recheck_record`). The field is optional and the schema adds no constraint. The change is additive, so it raises the minor version. Migration note: none. Every committed decision record, fixture and example still validates. In `benchhand_contracts.models.record.decision_schema`, `DesignDecision` gains `recheck`, and a new model is `RecheckScope`.
        """,
    },
    #{
      version: "2.1.0",
      note: """
        `record/decision.schema.json` 2.1.0 adds every gate- and design-decision field of spec 012 in one minor bump (beads `bhn-3go9c` and `bhn-e8i`; plan, Contract deltas; research R8 and R9). Each field is optional. A gate decision gains `transition`, a `flow/flow` `GateTransition` (FR-015). It gains `scope`, a `$ref` to `flow/flow`'s `ApprovalScope` (FR-024), and `evidence_sha256` (FR-032). It gains `confirms`, the shape of `design_decision.confirms` (FR-046). It gains `relaxation` and `accepts_intervals`, each a decision id (FR-051, D3), and `removes`, the `{kind, id}` of each confirmed removal (FR-059, D7). A design decision gains `chosen_options`, non-blank names, at least one and each once. It gains `carry_forward`, `{version, evidence}`, with evidence ids, at least one and each once (FR-018). It gains `policy`, the policy file's sha256 `before` and `after` (FR-052, D4). The rule that a `void` gate decision carries no approval is dropped, so the user-named VOID keeps its approval (FR-047). Validation, not the schema, reports a `void` whose approval is channel `auto`. `migrated_gate` and `approval.manifest_sha256` are unchanged. Every change only widens what 2.0.0 accepted, and the breaking-change check against `main` reports nothing. `record/decision` now refers to `flow/flow` for `scope`, `transition` and `removes`. `flow/flow` refers back only through the `propertyNames` of `FlowCommitments`, so the generated Python models import in one direction. Migration note: none. Every committed decision record, fixture and example still validates. In `benchhand_contracts.models.record.decision_schema`, `GateDecision` and `DesignDecision` gain the fields above.
        """,
    },
    #{
      version: "2.0.0",
      note: """
        `record/decision.schema.json` 2.0.0 adds the optional `approval.manifest_sha256`, a `Common.sha256`, beside the approval's channel, `by` and `quote` (spec 005, FR-027 and FR-028; research R10). It is the sha256 of the sealed version manifest the approver saw, the same bytes a freeze records the hash of. A third conditional joins the gate decision's `allOf`: a gate decision without `version` holds no `approval.manifest_sha256`. That is the contrapositive of "a hash needs the version", so it refuses the same instances, and its refusal points at `/approval`, the approval that holds the hash. A rule that required `version` at the root lost to the design branch's `/kind` in the root `oneOf`'s best match, so a reader's `record.schema` finding would have named the wrong place. A decision without the hash is unchanged. The breaking-change check against the stack base and against `main` reports `/$defs/gate_decision/allOf/2` as `schema-constrained`. The change still widens the schema. A 1.2.1 approval is a closed object that can't hold `manifest_sha256`, so the new `then` never refuses a 1.2.1 decision. The schema doesn't check the hash against the sealed manifest of that version. Validation does that (FR-029, FR-030 and FR-079). A second stated exception sits beside that one: a fail-open fix. `title`, the scalar behind a decision's `title` and each `decision_makers`, `consulted` and `informed` entry, now refuses every line break `str.splitlines` breaks at: LF, VT, FF, CR, U+001C to U+001E, NEL (U+0085), LS (U+2028) and PS (U+2029). In 1.2.1 the pattern's padding classes, `[^\\n]*`, excluded only LF, so a title holding a bare CR, U+2028 or U+2029 passed both the Python validators and Ajv. The padding classes and the non-blank class now exclude the whole set, and a schema-level `not` with a pattern of the same set refuses it again. One TypeSpec `const` in `decision.tsp` writes both. A title still needs one character that isn't whitespace, and a tab, a no-break space or any Unicode letter inside it still validates. A `title` holding a line break, which 1.2.1 accepted, is refused. A scan of every decision record in a copy of the real test project (2,255 decision titles) and every title value in the repository's fixtures and examples (1,263) found 0 titles holding any of these characters. The breaking-change check reports `/$defs/title/pattern` as `pattern-changed` and `/$defs/title/not` as `constraint-added`. The root `oneOf`'s best match reports an invalid gate title at `/kind`, not `/title`, since it ranks the design branch's `kind` const first. A gate decision that carries a manifest hash without `version` still reports `/approval`. Migration note: none. In `benchhand_contracts.models.record.decision_schema`, `Approval` gains the optional `manifest_sha256`. The generated model leaves the conditional out, and a reader checks a decision's front matter with `benchhand_contracts.violations`.
        
        The change takes a major version, from 1.2.1 to 2.0.0, and not the 1.1.0 or 1.2.0 the plan named (lead ruling 2026-12-05, after PR #206 closed). The breaking-change check against the stack base reports three changes: `/$defs/gate_decision/allOf/2` as `schema-constrained`, `/$defs/title/pattern` as `pattern-changed` and `/$defs/title/not` as `constraint-added`. It can't prove that the gate conditional widens the schema, and the title fix is a stated narrowing. The major announces both, and the check accepts them with the major bump. Migration note: none. Every committed decision record, fixture and example still validates, as `tests/test_decision_records.py` pins. Validation reads the one bundled schema and compares no major version. `record_version` stays 3, so no `record/migrate` step is involved.
        """,
    },
    #{
      version: "1.2.1",
      note: """
        The record folder rename from `hw/` to `design/` (spec 003, FR-001) changed the descriptions, summaries and `@@example` values that named `hw/`, in every other contract that did. Each of these files raised its patch version once: `common/finding`, `env/setup`, `envelope/envelope`, `flow/activation`, `flow/migration`, `flow/view`, `provider/protocol`, `tool/audit`, `tool/provenance`, and under `record/` the `assembly`, `bom-row`, `bundle-manifest`, `decision`, `drawing`, `evidence-assessment`, `interfaces`, `manufacturing-capabilities`, `manufacturing-check-result`, `manufacturing-evidence`, `manufacturing-findings`, `manufacturing-guideline`, `manufacturing-materials`, `manufacturing-selection`, `part`, `policy`, `product`, `requirements`, `trial` and `verification-row` contracts. No accepted instance changed. The generated Python models take their class names from the summaries, so `BenchhandProductRecordHwProductYaml` is now `BenchhandProductRecordDesignProductYaml`, and the same holds for every record document model. An example that shows a prototype value keeps `hw/`. These are a sealed bundle or a producer bundle in a prototype project (`decision`, `evidence-assessment` and `manufacturing-findings`), and the descriptions that name a legacy `hw/` path (`bundle-manifest`, `manufacturing-findings` and `trial`). A sealed path in a description moved to `.benchhand/sealed/` (`evidence-assessment`, `manufacturing-check-result` and `envelope`). Migration note: none for instances. Code that imports a generated record model by its class name takes the new name.
        """,
    },
    #{
      version: "1.1.0",
      note: """
        `record/decision.schema.json` 1.1.0 adds the decision side of the hybrid profile (spec 001, FR-069 and FR-071; ADR-0019, amendment 2026-11-28). It adds these optional fields and definitions:
        
        - A gate decision gains `commits`, a `commitment_scope` of `kind`, `version` and `basis`, the sha256 of the commitment's basis. The new union `commitment_kind` is `brief`, `approach`, `freeze` or `issue`.
        - A design decision gains `accepts`, an `acceptance_scope` of `requirement`, `obligation`, `version`, `bundle` and `result`. `bundle` is a `sealed_bundle_path` of `record/bundle-manifest`, under `.benchhand/sealed/`, and `result` is the sha256 of that bundle's manifest. It covers one row of one bundle. A design decision without it accepts no result.
        - A design decision also gains `confirms`, the migrated decisions it confirms.
        
        The gate decision's approval rules now hold one rule for each status, and one for `commits`:
        
        - An approved decision keeps its 1.0.0 rules.
        - A provisional decision may carry an `approval` only with channel `auto`, and it may carry none, as before. The engine records the provisional `layout_freeze` step itself with channel `auto` (FR-014 and FR-034), which 1.0.0 refused. This widens the contract.
        - A void decision carries no approval, as before.
        - A decision with `commits` must be approved, and it requires `approval` with channel `chat` and with `by` and `quote` that each match `Common.nonblank_text`. That pattern is the transition request's rule, so a blank or whitespace-only quote commits nothing. The rule refuses channel `auto`, so a provisional decision can't commit. Validation checks that `by` names the record's `owner`.
        
        The breaking-change check against `main` reports `/$defs/gate_decision/if` as `unproven-change`, and its `then`, `allOf/0` and `allOf/1` as `schema-constrained`. The change still widens the schema. The root `if` and `then` used to refuse an approval on every status but `approved`. They now refuse it on `void` only, and `allOf/1` limits a provisional approval to channel `auto`. A 1.0.0 provisional or void decision carries no approval, so it meets both rules. The `if` of `allOf/0` matches only a decision with `commits`, which 1.0.0 refused, because a gate decision is a closed object. So every 1.0.0 decision skips its `then`. With no release tag reachable the check skips, so the widening is argued here and raises the minor version. Spec 005's `approval.manifest_sha256` (bead `bhn-x5la`) named 1.1.0 for its change, and takes 1.2.0 instead. Migration note: none. In `benchhand_contracts.models.record.decision_schema`, the new enum `CommitmentKind` and the models `CommitmentScope` and `AcceptanceScope` are added, and `product_schema` refers to the same `CommitmentKind`. The generated model leaves the conditional out. A reader checks a decision's front matter with `benchhand_contracts.violations`.
        """,
    }
  ]
)
namespace Records.Decision;

/** The YAML front matter between the two --- lines at the top of a decision record; the Markdown body after it is kept verbatim and has no required sections. kind gate records a flow gate state (approved, provisional or void); kind design records a design decision (proposed, accepted, rejected or superseded). A decision cited as the approval of a freeze, an engineering change or the flow profile must be a gate decision with status approved or a design decision with status accepted */
@summary("benchhand decision record front matter (design/decisions/DR-###-<slug>.md)")
@id("https://benchhand.dev/contracts/record/decision.schema.json")
@extension("x-version", "3.0.0")
@extension(
  "oneOf",
  #[#{ $ref: "#/$defs/gate_decision" }, #{ $ref: "#/$defs/design_decision" }]
)
model DecisionFrontMatter {
  id: Common.decision;
  kind: "gate" | "design";
  ...Record<unknown>;
}

/** The characters str.splitlines breaks a line at: LF, VT, FF, CR, U+001C to U+001E, NEL, LS and PS. The title pattern's padding classes and its not name this one set */
const lineBreaks = "\\n\\v\\f\\r\\u001c-\\u001e\\u0085\\u2028\\u2029";

/** One line of text: at least one character that isn't whitespace, and no line break of any kind */
@pattern("^[^${lineBreaks}]*[^${lineBreaks}\\t \\u00a0\\u1680\\u2000-\\u200a\\u202f\\u205f\\u3000\\ufeff][^${lineBreaks}]*$")
@extension("not", #{ pattern: "[${lineBreaks}]" })
scalar title extends string;

@minItems(1)
@uniqueItems
model decisions is Common.decision[];

@minItems(1)
model people is title[];

/** Who approved a gate and through which channel: app (an MCP App), form (a form elicitation), chat (the user's words in the conversation) or auto (the policy mode auto, without a human). Every channel but auto names who approved and quotes their words. manifest_sha256 is the sha256 of the sealed version manifest the approver saw, the bytes of the file a freeze records the same hash of (spec 005, FR-028); a gate decision whose approval carries it names its version. That the hash matches the sealed manifest of that version is a validation rule, not a schema rule (FR-029, FR-030) */
@extension("if", #{ properties: #{ channel: #{ `const`: "auto" } } })
@extension("then", #{ not: #{ required: #["quote"] } })
@extension("else", #{ required: #["by", "quote"] })
model approval {
  channel: approval_channel;
  by?: Common.text;
  quote?: Common.text;

  /** The sha256 of the sealed version manifest the approver saw */
  manifest_sha256?: Common.sha256;
}

@extension("x-inline", true)
union approval_channel {
  "app",
  "form",
  "chat",
  "auto",
}

/** A flow gate state. provisional: the fast checks passed and the flow may build on it until the full check and the human gate; approved: the gate is passed; void: a provisional or approved gate is withdrawn. An approved gate supersedes its provisional one, and a void supersedes what it withdraws. An approved gate carries its approval unless the policy mode of its gate is auto, which validation checks against design/policy.yaml. A provisional gate carries no approval, or one with channel auto: the engine records the provisional layout_freeze step itself (spec 001, FR-014 and FR-034). A void the user names carries their approval, and the engine's own VOIDs carry none; that a void's approval isn't channel auto is a validation rule (spec 012, FR-047). A decision that commits records the owner's commitment (spec 001, FR-069), so it is approved, in chat, and names who approved and quotes their words, each with at least one character that isn't whitespace (Common.nonblank_text), as the transition request's approval does; channel auto never commits. That by names the project owner (record/product's owner) is a validation rule, not a schema rule. The writer fills transition, scope and evidence_sha256 (spec 012, FR-015, FR-024 and FR-032); a gate decision in the 2.0.0 shape has none of them and authorises no transition (FR-063) */
@extension(
  "allOf",
  #[
    #{
      `if`: #{ required: #["commits"] },
      then: #{
        required: #["approval"],
        properties: #{
          status: #{ `const`: "approved" },
          approval: #{
            required: #["by", "quote"],
            properties: #{
              channel: #{ `const`: "chat" },
              by: #{ $ref: "common.schema.json#/$defs/nonblank_text" },
              quote: #{ $ref: "common.schema.json#/$defs/nonblank_text" },
            },
          },
        },
      },
    },
    #{
      `if`: #{ properties: #{ status: #{ `const`: "provisional" } } },
      then: #{
        properties: #{
          approval: #{ properties: #{ channel: #{ `const`: "auto" } } },
        },
      },
    },
    #{
      `if`: #{ not: #{ required: #["version"] } },
      then: #{
        properties: #{
          approval: #{ not: #{ required: #["manifest_sha256"] } },
        },
      },
    }
  ]
)
model gate_decision {
  id: Common.decision;
  kind: "gate";
  title: title;
  date: Common.date;
  status: "approved" | "provisional" | "void";
  gate: Common.gate_id;

  /** The flow stage the gate belongs to */
  stage: Common.stage;

  /** The built version the gate decided on */
  version?: Common.version;

  /** The result files the gate decided on, project-relative: files of check bundles a seal carried under .benchhand/sealed/, or legacy hw/ paths */
  @minItems(1)
  @uniqueItems
  evidence?: (BundleManifest.sealed_bundle_path | Common.project_path)[];

  supersedes?: decisions;
  approval?: approval;

  /** The owner's commitment this decision records. Only a decision with this scope satisfies a commitment, and only for the kind, the version and the basis it names; an accepted decision with another scope, or none, authorizes no commitment */
  commits?: commitment_scope;

  /** The declared edge the decision approves. The edgeless release gate has none (spec 012, FR-015, FR-054) */
  transition?: Flow.Flow.GateTransition;

  /** The items a human-gate approval covers, each with its fingerprint at approval. An empty scope covers no items; a decision without scope is unscoped (spec 012, FR-024, FR-057) */
  scope?: Flow.Flow.ApprovalScope;

  /** The evidence assessment's canonical digest at the decision (spec 012, FR-032) */
  evidence_sha256?: Common.sha256;

  /** The migrated decisions the owner confirms by this approval, as design_decision.confirms (spec 012, FR-046) */
  confirms?: decisions;

  /** The decision that set this gate's policy mode other than ask (spec 012, FR-051) */
  relaxation?: Common.decision;

  /** The decision on the same version that accepts the unproved between-sample intervals of the full check (spec 012, FR-051) */
  accepts_intervals?: Common.decision;

  /** The removed items this approval confirms, each by its kind and id (spec 012, FR-059) */
  @minItems(1)
  @uniqueItems
  removes?: removed_item[];
}

/** A removed approved item, by its kind and its id in the record */
model removed_item {
  kind: Flow.Flow.ApprovedItemKind;

  @minLength(1)
  id: string;
}

/** The four commitments of the hybrid flow profile, each an owner act on its gate (spec 001, FR-068): brief, the human step on the edge out of specify; approach, the layout_freeze human step; freeze, the design_freeze human step; issue, the release step */
union commitment_kind {
  "brief",
  "approach",
  "freeze",
  "issue",
}

/** What a commitment decision commits to: the commitment's kind, the version it is made on, and the sha256 of its basis, the named items with their sha256 that record/product's flow.commitments entry holds */
model commitment_scope {
  kind: commitment_kind;
  version: Common.version;
  basis: Common.sha256;
}

/** The one result row a decision accepts as not verified (spec 001, FR-071): the requirement, the obligation, the version, the sealed result bundle under .benchhand/sealed/, and result, the sha256 of that bundle's manifest. It covers that exact row and no rerun of it */
model acceptance_scope {
  requirement: Common.requirement_id;
  obligation: Common.obligation_id;
  version: Common.version;
  bundle: BundleManifest.sealed_bundle_path;
  result: Common.sha256;
}

/** A design decision. superseded names the decisions that replace it in superseded_by; no other status has superseded_by. A decision with recheck is audit only: it carries none of accepts, confirms or migrated_gate, so it can scope no acceptance, confirm no migrated decision and trace no prototype gate. That exclusion is a validation rule (decision.recheck_exclusive), not a schema rule */
@extension("if", #{ properties: #{ status: #{ `const`: "superseded" } } })
@extension("then", #{ required: #["superseded_by"] })
@extension("else", #{ not: #{ required: #["superseded_by"] } })
model design_decision {
  id: Common.decision;
  kind: "design";
  title: title;
  date: Common.date;
  status: "proposed" | "accepted" | "rejected" | "superseded";
  superseded_by?: decisions;
  decision_makers?: people;
  consulted?: people;
  informed?: people;

  /** The unknown result this decision accepts as not verified. A decision that accepts results without it is an unscoped acceptance, which counts for no result */
  accepts?: acceptance_scope;

  /** The migrated decisions the owner confirms by this decision, which lifts their block on freeze and issue */
  confirms?: decisions;

  /** The prototype gate this decision recorded, kept by record migrate when it turns a prototype gate decision into a design decision (docs/contract/record-migration.md). Provenance only: it grants no consent, and the commitment a migration to the hybrid profile takes from it is unconfirmed (spec 001, FR-075). Only record migrate writes it; the engine only reads it, and its write boundary refuses it on any other write */
  migrated_gate?: migrated_gate;

  /** The options the decision chose, each a non-blank name, at least one and each once (spec 012, FR-018) */
  @minItems(1)
  @uniqueItems
  chosen_options?: Common.nonblank_text[];

  /** The carry-forward disposition: the evidence the decision carries onto a version. Evidence it doesn't list isn't carried (spec 012, FR-018) */
  carry_forward?: carry_forward;

  /** The policy change this decision authorises: the policy file's sha256 before and after. Only a decision with this scope authorises a policy change, and only the one it names (spec 012, FR-052) */
  policy?: policy_scope;

  /** The version whose full sweep this decision accepts with its between-sample intervals left unproved. Only an accepted decision with this scope accepts them, and only on the version it names: a staged gate's human step on that version may then pass, and its approval cites the decision in accepts_intervals (spec 012, FR-011, FR-051) */
  accepts_unproved_intervals?: interval_acceptance;

  /** The lowered recheck threshold this decision records (spec 013, FR-043; ADR-0019 §2). The flow engine writes it, with status accepted and decision_makers benchhand flow engine, in the record transaction that lowers flow.recheck_from. It is a record, not an approval: a decision with it authorises no commitment, freeze, acceptance, waiver or policy change, whoever wrote it, and carries none of accepts, confirms or migrated_gate, which every decision write refuses and record validation reports (decision.recheck_exclusive) */
  recheck?: recheck_scope;

  /** What the decision approves, when it approves one record field as a whole. product.flow.profile marks the decision that holds the project's profile answers (spec 005, FR-005); only an accepted decision with it gives the settings of the profile that cites it any credit (spec 001, data-model.md, RecordFacts flow.profile). A decision without it, such as an unrelated accepted one, approves no profile, and one with it but no subject_digest approves no answers */
  subject?: decision_subject;

  /** The sha256 of the canonical JSON (sorted keys, no whitespace, UTF-8) of the answers the decision approves: for the subject product.flow.profile, the flow.profile mapping of design/product.yaml without its decision field. The profile recording writes it beside the subject. A decision approves its subject only while the record's value has this digest, so a profile edited after the decision, or an old citation kept beside the answers of a later recording, gives no setting credit (profile.decision_stale; spec 001, data-model.md, RecordFacts flow.profile) */
  subject_digest?: Common.sha256;
}

/** The record field a decision approves as a whole: product.flow.profile, the project's flow profile in design/product.yaml */
union decision_subject {
  "product.flow.profile",
}

/** The version whose unproved between-sample intervals a decision accepts */
model interval_acceptance {
  version: Common.version;
}

/** The version a decision carries evidence onto, and the ids of the evidence it carries, at least one and each once */
model carry_forward {
  version: Common.version;

  @minItems(1)
  @uniqueItems
  evidence: Common.evidence_id[];
}

/** A policy change, by the sha256 of design/policy.yaml before and after it */
model policy_scope {
  before: Common.sha256;
  after: Common.sha256;
}

/** A prototype gate, by the flow edge it approved: the stage it moved from and the stage it moved to */
model migrated_gate {
  from: Common.stage;
  to: Common.stage;
}

/** A lowered recheck threshold: from, the recorded flow.recheck_from before the change; to, the lowered value; impact, the sha256 of the RFC 8785 canonical JSON of the change-impact payload whose proposed_recheck_from was applied. to is earlier than from: the flow engine's decision writer checks that, and the schema doesn't */
model recheck_scope {
  from: Common.stage;
  to: Common.stage;
  impact: Common.sha256;
}

@@example(
  DecisionFrontMatter,
  #{
    id: "DR-012",
    kind: "gate",
    title: "Provisional layout freeze of v3",
    date: "2026-11-22",
    status: "provisional",
    gate: "layout_freeze",
    stage: "layout",
    version: "v3",
    evidence: #["hw/checks/v3/assembly/result.json"],
  }
);
@@example(
  DecisionFrontMatter,
  #{
    id: "DR-013",
    kind: "gate",
    title: "Layout freeze of v3",
    date: "2026-11-23",
    status: "approved",
    gate: "layout_freeze",
    stage: "layout",
    version: "v3",
    supersedes: #["DR-012"],
    approval: #{
      channel: "chat",
      by: "the user",
      quote: "Yes, freeze the layout.",
    },
  }
);
@@example(
  DecisionFrontMatter,
  #{
    id: "DR-014",
    kind: "gate",
    title: "The approach of v3 agreed",
    date: "2026-11-24",
    status: "approved",
    gate: "layout_freeze",
    stage: "layout",
    version: "v3",
    supersedes: #["DR-012"],
    approval: #{
      channel: "chat",
      by: "A. Owner",
      quote: "Yes, that's the approach.",
    },
    commits: #{
      kind: "approach",
      version: "v3",
      basis: "5d41402abc4b2a76b9719d911017c592ae0f1e3b5c7f1fc2b2f9a6c1d3e4f5a6",
    },
  }
);
@@example(
  DecisionFrontMatter,
  #{
    id: "DR-015",
    kind: "gate",
    title: "Design freeze of v3, on the manifest the owner saw",
    date: "2026-11-27",
    status: "approved",
    gate: "design_freeze",
    stage: "design_freeze",
    version: "v3",
    approval: #{
      channel: "app",
      by: "A. Owner",
      quote: "Freeze v3.",
      manifest_sha256: "0c4f2a9e7d3b1c5a8f6e2d4b9a7c3e1f5d8b2a6c4e9f1d3b7a5c8e2f4d6b9a1c",
    },
  }
);
@@example(
  DecisionFrontMatter,
  #{
    id: "DR-016",
    kind: "gate",
    title: "Layout freeze of v4, the changed interface confirmed",
    date: "2026-11-28",
    status: "approved",
    gate: "layout_freeze",
    stage: "layout",
    version: "v4",
    supersedes: #["DR-015"],
    approval: #{ channel: "app", by: "A. Owner", quote: "Yes, freeze v4." },
    transition: #{ from: Common.stage.layout, to: Common.stage.parts },
    scope: #{
      items: #[
        #{
          kind: "interface",
          id: "IF-001",
          fingerprint: "fd61a03af4f77d870fc21e05e7e80678095c92d808cfb3b5c279ee04c74aca13",
          reapproves: "DR-013",
        }
      ],
    },
    evidence_sha256: "a665a45920422f9d417e4867efdc4fb8a04a1f3fff1fa07e998e86f7f7a27ae3",
    confirms: #["DR-002"],
    accepts_intervals: "DR-022",
    removes: #[#{ kind: "part", id: "LMP-0007" }],
  }
);
@@example(
  DecisionFrontMatter,
  #{
    id: "DR-017",
    kind: "gate",
    title: "The provisional layout freeze of v3 withdrawn",
    date: "2026-11-28",
    status: "void",
    gate: "layout_freeze",
    stage: "layout",
    version: "v3",
    supersedes: #["DR-012"],
    approval: #{
      channel: "chat",
      by: "the user",
      quote: "The arm needs 20 mm more reach; don't freeze this.",
    },
    transition: #{ from: Common.stage.layout, to: Common.stage.parts },
  }
);
@@example(
  DecisionFrontMatter,
  #{
    id: "DR-020",
    kind: "design",
    title: "Access of op-1 accepted, not verified",
    date: "2026-11-25",
    status: "accepted",
    decision_makers: #["A. Owner"],
    accepts: #{
      requirement: "REQ-001",
      obligation: "assembly.access@op:op-1",
      version: "v3",
      bundle: ".benchhand/sealed/checks/v3/assembly-access",
      result: "9b74c9897bac770ffc029102a200c5de4c5e7d1f3a2b6c8d9e0f1a2b3c4d5e6f",
    },
  }
);
@@example(
  DecisionFrontMatter,
  #{
    id: "DR-021",
    kind: "design",
    title: "The migrated layout freeze confirmed",
    date: "2026-11-26",
    status: "accepted",
    decision_makers: #["A. Owner"],
    confirms: #["DR-002"],
  }
);
@@example(
  DecisionFrontMatter,
  #{
    id: "DR-022",
    kind: "design",
    title: "The unproved sweep intervals of v4 accepted",
    date: "2026-11-27",
    status: "accepted",
    decision_makers: #["A. Owner"],
    accepts_unproved_intervals: #{ version: "v4" },
  }
);
@@example(
  DecisionFrontMatter,
  #{
    id: "DR-024",
    kind: "design",
    title: "Layout freeze on v4",
    date: "2026-11-24",
    status: "accepted",
    decision_makers: #["the user"],
    migrated_gate: #{ from: Common.stage.layout, to: Common.stage.parts },
  }
);
@@example(
  DecisionFrontMatter,
  #{
    id: "DR-025",
    kind: "design",
    title: "Two clamp variants, the v3 FEA carried onto v4",
    date: "2026-11-29",
    status: "accepted",
    decision_makers: #["A. Owner"],
    chosen_options: #["Screw clamp", "Spring clamp"],
    carry_forward: #{ version: "v4", evidence: #["EV-002", "EV-004"] },
  }
);
@@example(
  DecisionFrontMatter,
  #{
    id: "DR-026",
    kind: "design",
    title: "The concept gate asks again",
    date: "2026-11-30",
    status: "accepted",
    decision_makers: #["A. Owner"],
    policy: #{
      before: "b5bb9d8014a0f9b1d61e21e796d78dccdf1352f23cd32812f4850b878ae4944c",
      after: "7d865e959b2466918c9863afca942d0fb89d7c9ac0c99bafc3749504ded97730",
    },
  }
);
@@example(
  DecisionFrontMatter,
  #{
    id: "DR-027",
    kind: "design",
    title: "Recheck from specify (was layout)",
    date: "2026-12-01",
    status: "accepted",
    decision_makers: #["benchhand flow engine"],
    recheck: #{
      from: Common.stage.layout,
      to: Common.stage.specify,
      impact: "3f79bb7b435b05321651daefd374cdc681dc06faa65e374e38337b88ca046dea",
    },
  }
);
@@example(
  DecisionFrontMatter,
  #{
    id: "DR-003",
    kind: "design",
    title: "Press-fit pivot pins",
    date: "2026-10-26",
    status: "superseded",
    superseded_by: #["DR-004"],
  }
);
@@example(
  DecisionFrontMatter,
  #{
    id: "DR-005",
    kind: "design",
    title: "Print the PETG parts in-house on a Bambu Lab H2D",
    date: "2026-11-18",
    status: "accepted",
    decision_makers: #["the user"],
  }
);
