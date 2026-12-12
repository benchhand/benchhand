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
@baseUri("https://benchhand.github.io/benchhand/contracts/flow/view/")
namespace Flow.View;

/** Provisional: the read-only data of one phase's view (spec 001, FR-067). The engine gives it from one server-side assessment of the version, so the page and the agent read the same blockers; the page reads it and asks nothing. The phase is derived on every read and never stored (FR-066). A view holds record fields and the profile's fixed labels only, never prose of its own. One variant per view of flow/flow's FlowPhaseView, told apart by view */
@summary("benchhand per-phase view data, provisional")
@id("https://benchhand.github.io/benchhand/contracts/flow/view.schema.json")
@extension("x-version", "0.2.1")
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
