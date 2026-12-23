// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

import "@typespec/json-schema";
import "./flow.tsp";
import "./activation.tsp";
import "../record/decision.tsp";
import "../record/manufacturing-check-result.tsp";
import "../record/manufacturing-selection.tsp";
import "../record/requirements.tsp";
import "../record/trial.tsp";
import "../record/verification-row.tsp";

using TypeSpec.JsonSchema;
using Flow.Activation;
using Flow.Flow;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/flow/view/")
@extension(
  "x-history",
  #[
    #{
      version: "0.3.0",
      note: """
        The 2026-12-21 `$id` move (owner decision, ADR-0017 amendment of 2026-12-21; bead `bhn-vtytl`): every `$id` moved from `https://benchhand.github.io/benchhand/contracts/` to `https://benchhand.dev/contracts/`, and the `pattern` of `cel/scope`, `server/contracts-describe` and `tool/registry` that names the `$id` prefix moved with it. The old `$id` is a published name that disappears, so the change is breaking ("What counts as breaking"): a 1.x or later contract takes a major bump and a 0.x contract a minor bump. No instance changes, and `x-protocol-version` stays. Migration note: a consumer that names a schema by its old `$id` uses the new one. `flow/view.schema.json` moves from 0.2.1 to 0.3.0.
        """,
    },
    #{
      version: "0.2.1",
      note: """
        The record folder rename from `hw/` to `design/` (spec 003, FR-001) changed the descriptions, summaries and `@@example` values that named `hw/`, in every other contract that did. Each of these files raised its patch version once: `common/finding`, `env/setup`, `envelope/envelope`, `flow/activation`, `flow/migration`, `flow/view`, `provider/protocol`, `tool/audit`, `tool/provenance`, and under `record/` the `assembly`, `bom-row`, `bundle-manifest`, `decision`, `drawing`, `evidence-assessment`, `interfaces`, `manufacturing-capabilities`, `manufacturing-check-result`, `manufacturing-evidence`, `manufacturing-findings`, `manufacturing-guideline`, `manufacturing-materials`, `manufacturing-selection`, `part`, `policy`, `product`, `requirements`, `trial` and `verification-row` contracts. No accepted instance changed. The generated Python models take their class names from the summaries, so `BenchhandProductRecordHwProductYaml` is now `BenchhandProductRecordDesignProductYaml`, and the same holds for every record document model. An example that shows a prototype value keeps `hw/`. These are a sealed bundle or a producer bundle in a prototype project (`decision`, `evidence-assessment` and `manufacturing-findings`), and the descriptions that name a legacy `hw/` path (`bundle-manifest`, `manufacturing-findings` and `trial`). A sealed path in a description moved to `.benchhand/sealed/` (`evidence-assessment`, `manufacturing-check-result` and `envelope`). Migration note: none for instances. Code that imports a generated record model by its class name takes the new name.
        """,
    },
    #{
      version: "0.2.0",
      note: """
        `flow/view.schema.json` (version `0.2.0`) is provisional. `PhaseView` is the read-only data of one phase's view (spec 001, FR-066 and FR-067; [the flow delta](../../../flow-hybrid-delta.md)). It is a `oneOf` of five variants, one per value of `flow/flow`'s `FlowPhaseView`, and `view` tells them apart. Each variant holds `phase`, a `$ref` to `flow/flow`'s `FlowPhase`. An `if`/`then` on the variant requires the phase's `view` to equal the variant's `view`, because FR-067 names one view for each phase. Each variant holds three more fields:
        
        - `decisions_on_version`, each item a `gate_decision` or `design_decision` of `record/decision`;
        - `accepted_not_verified`, each item a `flow/activation` `ResultFacts`;
        - `findings_by_route`, each group naming an optional `flow/flow` `FlowActivity`, with at least one `flow/activation` `FindingFacts`. The builder groups the findings by `FindingFacts.activity`, which already holds the route table's result, and doesn't route them again. A group without an activity holds the findings that no route matches.
        
        The obligations variant adds `record/requirements` and the rows of `record/verification-row`. The risks and options variant adds `record/requirements` and `record/manufacturing-selection`. The trials variant adds the trials of `record/trial` 0.1.0, each a `$ref` to its `trial`. Each field is a `$ref` to its owner, and every object is closed. The generated Python model drops the `if`/`then`, so a reader checks that the two tags agree with `benchhand_contracts.violations`. The Ajv validator checks it as well. The view holds record fields and the profile's labels, and no prose of its own. Several fields wait on contracts that aren't on `main` yet:
        
        - `blockers` and `commitments` wait on `flow/transition` (`bhn-p7y1`).
        
        Each joins in a later version. Which tool returns the view is still open. Migration note: none, because no file of this shape existed before.
        
        `flow/view.schema.json` 0.2.0 adds the data of the iterations and coverage and packets variants, as FR-067 now names it (spec 001, FR-067 as amended 2026-12-03, and FR-072; bead `bhn-1w2n`). Each field is a `$ref` to its owner:
        
        - The iterations and coverage variant adds `iterations`, each a `flow/activation` `ExpectedCheckFacts`, and `coverage`, each a `flow/activation` `ResultFacts`.
        - The packets variant adds `packets`, each a `record/manufacturing-check-result`, at most 3,200. The packets are the ones spec 007's evidence reader validated. A refused packet stays a `packet.invalid` or `packet.unupgradable` finding in the envelope. 3,200 is the ceiling of the registry entry `flow.max_view_packets`, whose default is 200. It also adds the entry criteria, the facts FR-072 reads for an issue: `release_checks` (`ExpectedCheckFacts`), `release_results` (`ResultFacts`), `failed` (`CheckId`, each once) and `outputs` (`OutputFacts`).
        
        The packets variant's `then` narrows each `release_checks` item to the `release` iteration, because a `$ref` takes no sibling constraint. The generated Python model drops that `then` as well. Every new field is required and may be empty. The change is breaking, made while the schema is provisional: the breaking-change check against `main` reports the newly required fields of the two variants. No builder gives the view yet, so no instance of `0.1.0` exists. Migration note: none.
        """,
    }
  ]
)
namespace Flow.View;

/** Provisional: the read-only data of one phase's view (spec 001, FR-067). The engine gives it from one server-side assessment of the version, so the page and the agent read the same blockers; the page reads it and asks nothing. The phase is derived on every read and never stored (FR-066). A view holds record fields and the profile's fixed labels only, never prose of its own. One variant per view of flow/flow's FlowPhaseView, told apart by view */
@summary("benchhand per-phase view data, provisional")
@id("https://benchhand.dev/contracts/flow/view.schema.json")
@extension("x-version", "0.3.0")
@extension("x-status", "provisional")
@oneOf
union PhaseView {
  ObligationsView,
  RisksAndOptionsView,
  IterationsAndCoverageView,
  PacketsView,
  TrialsView,
}

/** What every phase's view holds, beside its own data. An alias, so each variant holds the fields itself. Each variant's if/then holds its phase's view to the variant's own view */
alias PhaseViewCommon = {
  /** The phase the record shows, derived from the stage, the commitments and the profile (FR-066). Its view is the variant's view */
  phase: FlowPhase;

  // STUB(bhn-p7y1): blockers and commitments join once flow/transition's blockers and CommitmentState are on
  // main (docs/contract/flow-hybrid-delta.md, "contracts/flow/transition.tsp").

  /** The owner's decisions on the version the view assesses ("your decisions on this version") */
  decisions_on_version: OwnerDecision[];

  /** The result rows the assessment lets through on an accepted unknown: each row's accepted_not_verified is true and its outcome unknown (FR-071) */
  accepted_not_verified: ResultFacts[];

  /** The version's findings, grouped by their FindingFacts.activity, the activity the profile's route table gives each (FR-070). The builder groups them by that field, and routes none itself */
  findings_by_route: FindingsOfActivity[];
};

/** One of the owner's decision records, a gate decision or a design decision, as record/decision holds it */
@oneOf
union OwnerDecision {
  Records.Decision.gate_decision,
  Records.Decision.design_decision,
}

/** The findings that share one FindingFacts.activity. activity is absent for the findings that no route matches, whose FindingFacts.activity is absent */
model FindingsOfActivity {
  activity?: FlowActivity;

  @minItems(1)
  findings: FindingFacts[];
}

/** Brief: the obligations, with their verification method (FR-067) */
@extension("if", #{ required: #["phase"] })
@extension(
  "then",
  #{
    properties: #{
      phase: #{ properties: #{ view: #{ `const`: "obligations" } } },
    },
  }
)
model ObligationsView {
  @extension("const", "obligations")
  view: FlowPhaseView;

  ...PhaseViewCommon;

  /** design/requirements.yaml, each requirement with its verification method. Absent until the document exists */
  requirements?: Records.Requirements.Requirements;

  /** The rows of design/verification.csv. Empty until the document exists */
  verification: Records.VerificationRow.VerificationRow[];
}

/** Choose a design: the risks and the options (FR-067) */
@extension("if", #{ required: #["phase"] })
@extension(
  "then",
  #{
    properties: #{
      phase: #{ properties: #{ view: #{ `const`: "risks_and_options" } } },
    },
  }
)
model RisksAndOptionsView {
  @extension("const", "risks_and_options")
  view: FlowPhaseView;

  ...PhaseViewCommon;

  /** design/requirements.yaml, each requirement with its risk. Absent until the document exists */
  requirements?: Records.Requirements.Requirements;

  /** The concept selection, whose candidates are the options. Absent until the document exists */
  selection?: Records.ManufacturingSelection.ManufacturingSelection;
}

/** Develop and verify: the iterations and the coverage (FR-067) */
@extension("if", #{ required: #["phase"] })
@extension(
  "then",
  #{
    properties: #{
      phase: #{
        properties: #{ view: #{ `const`: "iterations_and_coverage" } },
      },
    },
  }
)
model IterationsAndCoverageView {
  @extension("const", "iterations_and_coverage")
  view: FlowPhaseView;

  ...PhaseViewCommon;

  /** The iterations: the version's expected checks, each at its iteration, as flow/activation's VersionFacts.expected_checks holds them (FR-067, FR-072) */
  iterations: ExpectedCheckFacts[];

  /** The coverage: the results of the expected checks, one per check, bundle and obligation, as flow/activation's VersionFacts.results holds them, applicable or not (FR-067, FR-072) */
  coverage: ResultFacts[];
}

/** Issue a revision: the packets and their entry criteria (FR-067). The entry criteria are the facts FR-072 reads for an issue: the expected checks at the release iteration, their results, the failed checks and the applicable outputs. The if, which every view meets, narrows release_checks to the release iteration without a sibling beside the items' $ref */
@extension("if", #{ required: #["phase"] })
@extension(
  "then",
  #{
    properties: #{
      phase: #{ properties: #{ view: #{ `const`: "packets" } } },
      release_checks: #{
        items: #{ properties: #{ iteration: #{ `const`: "release" } } },
      },
    },
  }
)
model PacketsView {
  @extension("const", "packets")
  view: FlowPhaseView;

  ...PhaseViewCommon;

  /** The packets: the version's validated manufacturing-check packets, each a result.json that spec 007's evidence reader collects from a sealed result bundle bound to the version and that meets record/manufacturing-check-result, upgraded in memory when it is the prototype's. A packet the reader refuses is never here: it stays its packet.invalid or packet.unupgradable finding, in the result envelope's findings. At most the ceiling of flow.max_view_packets, which counts these packets; a version with more than its tuned value refuses the view, which never drops a packet */
  @maxItems(3200)
  packets: Records.ManufacturingCheckResult.ManufacturingCheckResult[];

  /** The version's expected checks at the release iteration, which keeps the freeze's checks (FR-072) */
  release_checks: ExpectedCheckFacts[];

  /** The results of the release iteration's checks, as flow/activation's VersionFacts.results holds them, applicable or not (FR-072) */
  release_results: ResultFacts[];

  /** The expected checks with a failed applicable result on the version, as flow/activation's VersionFacts.failed holds them. Any one keeps the version from issue for good (FR-072) */
  @uniqueItems
  failed: CheckId[];

  /** The version's applicable outputs, each with its seal, as flow/activation's VersionFacts.outputs holds them (FR-072) */
  outputs: OutputFacts[];
}

/** Make and test: the trials (FR-067) */
@extension("if", #{ required: #["phase"] })
@extension(
  "then",
  #{
    properties: #{ phase: #{ properties: #{ view: #{ `const`: "trials" } } } },
  }
)
model TrialsView {
  @extension("const", "trials")
  view: FlowPhaseView;

  ...PhaseViewCommon;

  /** The trials of design/trials.yaml, as the document holds them. Empty until the document exists */
  trials: Records.Trial.trial[];
}

const briefBeforeTheDocuments = #{
  view: "obligations",
  phase: #{
    id: "brief",
    label: "Brief",
    view: "obligations",
    stages: #[
      Records.Common.stage.ground,
      Records.Common.stage.intent,
      Records.Common.stage.specify
    ],
  },
  decisions_on_version: #[],
  accepted_not_verified: #[],
  findings_by_route: #[],
  verification: #[],
};

const issueARevisionOfV3 = #{
  view: "packets",
  phase: #{
    id: "issue",
    label: "Issue a revision",
    view: "packets",
    stages: #[Records.Common.stage.release],
  },
  decisions_on_version: #[],
  accepted_not_verified: #[
    #{
      check: "sweep.full",
      bundle: ".benchhand/sealed/checks/v3/assembly-access",
      obligation: "assembly.access@op:op-1",
      outcome: "unknown",
      due: true,
      in_scope: true,
      accepted_not_verified: true,
    }
  ],
  findings_by_route: #[],
  packets: #[],
  release_checks: #[
    #{
      check: "sweep.full",
      iteration: "release",
      present: true,
      bound: true,
      sealed: true,
      complete: true,
    }
  ],
  release_results: #[
    #{
      check: "sweep.full",
      bundle: ".benchhand/sealed/checks/v3/assembly-access",
      obligation: "assembly.access@op:op-1",
      outcome: "unknown",
      due: true,
      in_scope: true,
      accepted_not_verified: true,
    }
  ],
  failed: #[],
  outputs: #[],
};

@@example(PhaseView, briefBeforeTheDocuments);
@@example(PhaseView, issueARevisionOfV3);
@@example(ObligationsView, briefBeforeTheDocuments);
@@example(PacketsView, issueARevisionOfV3);
