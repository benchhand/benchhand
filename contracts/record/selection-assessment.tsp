// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

import "@typespec/json-schema";
import "./common.tsp";
import "../common/finding.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/record/selection-assessment/")
@extension(
  "x-history",
  #[
    #{
      version: "0.2.0",
      note: """
        `record/selection-assessment.schema.json` (version `0.2.0`) is provisional. It is the payload of `selection.assess`, which the tool computes from the record and never stores (spec 013, FR-007, FR-008 and FR-050). It requires `input_sha256`, `report_sha256`, `recorded`, `use_case`, `decisions` and `findings`, and refuses any other key. The parts:
        
        - `recorded` is the recorded selection's status (`absent`, `not_assessed`, `assessed` or `confirmed`), its digest and decision when it has them, and `current`.
        - `use_case` holds `ready`, each `missing` fact with its question and its `material_to_choice` and `safety_relevant` flags, and the ids of the open questions material to the choice or to safety.
        - A decision names one `part`, its `candidates` and its `recommendation`. A candidate holds `id`, `route`, `material`, `evaluations` and `status` (`final`, `conditional` or `eliminated`).
        - An evaluation judges a `subject`, which is a `requirement` or a hard `constraint`. A requirement's `id` must be a requirement id. Its `outcome` is `pass`, `fail`, `unknown` or `not_applicable`, and an `unknown` requires its `reason`. The item isn't `record/manufacturing-selection`'s evaluation item: that one allows `not_assessed`, requires `method` and refuses a reason on an unknown.
        - The recommendation holds an optional `primary`, `conditional`, `reason` and `families_not_considered`, from the closed list `additive`, `hybrid`, `machined`, `purchased` and `sheet`.
        
        The tool sorts decisions by part, candidates by id and evaluations by subject id; the schema doesn't check the order. Spec 013 owns it. Migration note: none, because no message of this shape existed before.
        
        The 2026-12-21 `$id` move (owner decision, ADR-0017 amendment of 2026-12-21; bead `bhn-vtytl`): every `$id` moved from `https://benchhand.github.io/benchhand/contracts/` to `https://benchhand.dev/contracts/`, and the `pattern` of `cel/scope`, `server/contracts-describe` and `tool/registry` that names the `$id` prefix moved with it. The old `$id` is a published name that disappears, so the change is breaking ("What counts as breaking"): a 1.x or later contract takes a major bump and a 0.x contract a minor bump. No instance changes, and `x-protocol-version` stays. Migration note: a consumer that names a schema by its old `$id` uses the new one. `record/selection-assessment.schema.json` moves from 0.1.0 to 0.2.0.
        """,
    }
  ]
)
namespace Records.SelectionAssessment;

/** Provisional: the payload of selection.assess, computed from the record and never stored (spec 013, FR-007, FR-008, FR-050). One decision per part, each candidate's result per hard constraint and requirement, the use-case facts still missing with their questions, the recommendation and the findings. input_sha256 is the digest of the record values the assessment read; report_sha256 is the digest of this payload with report_sha256 left out, which a confirmation takes as the reviewed digest. Decisions are sorted by part, candidates by id and evaluations by subject id: a tool rule, not a schema rule */
@summary("benchhand selection assessment (selection.assess payload), provisional")
@id("https://benchhand.dev/contracts/record/selection-assessment.schema.json")
@extension("x-version", "0.2.0")
@extension("x-status", "provisional")
model SelectionAssessment {
  /** The selection input digest of the record values the assessment read (its DIGEST_SCOPE) */
  input_sha256: Common.sha256;

  /** The digest of this payload with report_sha256 left out, attached after hashing */
  report_sha256: Common.sha256;

  recorded: recorded_selection;
  use_case: use_case_readiness;

  /** One decision per part */
  decisions: selection_decision[];

  /** In spec 008's order */
  findings: global.Common.Finding.Finding[];
}

/** The assessment recorded in design/manufacturing/selection.yaml, and whether its digest equals input_sha256 */
model recorded_selection {
  /** absent: the record holds no selection.yaml */
  status: "absent" | "not_assessed" | "assessed" | "confirmed";

  input_sha256?: Common.sha256;
  decision?: Common.decision;

  /** true when the recorded digest equals input_sha256 */
  current: boolean;
}

/** Whether the use case supports a final choice */
model use_case_readiness {
  ready: boolean;
  missing: missing_fact[];

  /** The open questions material to the choice or to safety */
  open_questions: Common.question_id[];
}

/** A use-case fact the record doesn't hold, with the question that tracks it and that question's flags. A fact no question tracks has no flags to read, so it could change the choice and safety: both flags are true (FR-008, FR-066) */
@extension(
  "anyOf",
  #[
    #{ required: #["question"] },
    #{
      properties: #{
        material_to_choice: #{ `const`: true },
        safety_relevant: #{ `const`: true },
      },
    }
  ]
)
model missing_fact {
  /** The use-case fact path, such as environment.temperature */
  fact: Common.text;

  question?: Common.question_id;

  /** true when the fact could change the material or process choice */
  material_to_choice: boolean;

  /** true when the fact could change safety */
  safety_relevant: boolean;
}

/** The candidates for one part and the recommendation among them */
model selection_decision {
  part: Common.pn;
  candidates: selection_candidate[];
  recommendation: selection_recommendation;
}

model selection_candidate {
  id: Common.semantic_id;

  @minItems(1)
  route: Common.route_kind[];

  @oneOf
  material: Common.profile_id | Common.fact_open;

  evaluations: selection_evaluation[];

  /** eliminated by a mandatory fail; conditional while a mandatory result is unknown */
  status: "final" | "conditional" | "eliminated";
}

/** One candidate's result for one hard constraint or requirement. An unknown result carries its reason */
@extension("if", #{ properties: #{ outcome: #{ `const`: "unknown" } } })
@extension("then", #{ required: #["reason"] })
model selection_evaluation {
  subject: evaluation_subject;
  outcome: "pass" | "fail" | "unknown" | "not_applicable";
  reason?: Common.text;
  criterion?: Common.criterion;

  @oneOf
  @extension("x-dimension", "any")
  value?: Common.quantity_alias | Common.text;

  uncertainty?: Common.text;
  source?: Common.source;
}

/** What an evaluation judges: a requirement, by its REQ id, or a hard constraint */
@extension("if", #{ properties: #{ kind: #{ `const`: "requirement" } } })
@extension(
  "then",
  #{
    properties: #{ id: #{ $ref: "common.schema.json#/$defs/requirement_id" } },
  }
)
model evaluation_subject {
  kind: "requirement" | "constraint";
  id: Common.text;
}

/** Conditional while the use case is incomplete. When no candidate is feasible, it names the route families not yet considered */
model selection_recommendation {
  primary?: Common.semantic_id;
  conditional: boolean;
  reason: Common.text;
  families_not_considered: route_family[];
}

union route_family {
  "additive",
  "hybrid",
  "machined",
  "purchased",
  "sheet",
}

@@example(
  SelectionAssessment,
  #{
    input_sha256: "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
    report_sha256: "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
    recorded: #{
      status: "assessed",
      input_sha256: "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
      current: true,
    },
    use_case: #{
      ready: false,
      missing: #[
        #{
          fact: "environment.temperature",
          question: "Q-001",
          material_to_choice: true,
          safety_relevant: false,
        }
      ],
      open_questions: #["Q-001"],
    },
    decisions: #[
      #{
        part: "TST-0001",
        candidates: #[
          #{
            id: "printed",
            route: #["fdm"],
            material: "tst_polymer_printed",
            evaluations: #[
              #{
                subject: #{ kind: "constraint", id: "see_through" },
                outcome: "not_applicable",
              },
              #{
                subject: #{ kind: "requirement", id: "REQ-001" },
                outcome: "unknown",
                reason: "no creep data at the operating temperature",
              }
            ],
            status: "conditional",
          }
        ],
        recommendation: #{
          primary: "printed",
          conditional: true,
          reason: "the operating temperature is not known",
          families_not_considered: #[],
        },
      }
    ],
    findings: #[],
  }
);
