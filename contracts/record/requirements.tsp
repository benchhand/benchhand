// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

import "@typespec/json-schema";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/record/requirements/")
@extension(
  "x-history",
  #[
    #{
      version: "2.0.0",
      note: """
        The 2026-12-21 `$id` move (owner decision, ADR-0017 amendment of 2026-12-21; bead `bhn-vtytl`): every `$id` moved from `https://benchhand.github.io/benchhand/contracts/` to `https://benchhand.dev/contracts/`, and the `pattern` of `cel/scope`, `server/contracts-describe` and `tool/registry` that names the `$id` prefix moved with it. The old `$id` is a published name that disappears, so the change is breaking ("What counts as breaking"): a 1.x or later contract takes a major bump and a 0.x contract a minor bump. No instance changes, and `x-protocol-version` stays. Migration note: a consumer that names a schema by its old `$id` uses the new one. `record/requirements.schema.json` moves from 1.2.0 to 2.0.0.
        """,
    },
    #{
      version: "1.2.0",
      note: """
        `record/requirements.schema.json` 1.2.0 declares `x-dimension` on its one quantity property, an assumption's `bounds`, which takes `any`: the assumption is free text (spec 005, FR-053; lead decision 005-Q3). This is the one exception of FR-060 to FR-046: the Python validator gives `record.unit_dimension_mismatch` for a listed unit of the wrong dimension, and the generated TypeScript validators accept it (FR-086). The validator keyword lands with bead `bhn-gi0j`. Migration note: none, apart from a quantity whose unit has the wrong dimension for its field.
        
        The compatibility boundary of the dimension rule (spec 005, FR-060 and FR-086). A record that validated before `x-dimension` still validates, except a quantity whose listed unit has the wrong dimension for its field, which gives exactly one `record.unit_dimension_mismatch` from the Python validator. That is the one exception to FR-046 and the reason every contract that gains `x-dimension` takes a minor bump and not a patch. The breaking-change check can't see the keyword, so it reports nothing for it. The generated TypeScript validators treat `x-dimension` as an annotation and accept such a quantity, so the Python validator is the authority for the rule. `tests/test_record_model_compatibility.py` holds the whole-change check against the last main commit before spec 005: every pre-change fixture and record document validates, and a wrong-dimension unit gives the one finding.
        
        `tests/test_quantity_contract.py` holds the sweep: every quantity property of these ten contracts declares `x-dimension`, the keyword sits nowhere else, each value is a listed dimension, a list of them or `any`, and the 34 unit-suffixed field names of the record contracts keep their shape and take none (SC-013, FR-058).
        """,
    },
    #{
      version: "1.1.1",
      note: """
        The record folder rename from `hw/` to `design/` (spec 003, FR-001) changed the descriptions, summaries and `@@example` values that named `hw/`, in every other contract that did. Each of these files raised its patch version once: `common/finding`, `env/setup`, `envelope/envelope`, `flow/activation`, `flow/migration`, `flow/view`, `provider/protocol`, `tool/audit`, `tool/provenance`, and under `record/` the `assembly`, `bom-row`, `bundle-manifest`, `decision`, `drawing`, `evidence-assessment`, `interfaces`, `manufacturing-capabilities`, `manufacturing-check-result`, `manufacturing-evidence`, `manufacturing-findings`, `manufacturing-guideline`, `manufacturing-materials`, `manufacturing-selection`, `part`, `policy`, `product`, `requirements`, `trial` and `verification-row` contracts. No accepted instance changed. The generated Python models take their class names from the summaries, so `BenchhandProductRecordHwProductYaml` is now `BenchhandProductRecordDesignProductYaml`, and the same holds for every record document model. An example that shows a prototype value keeps `hw/`. These are a sealed bundle or a producer bundle in a prototype project (`decision`, `evidence-assessment` and `manufacturing-findings`), and the descriptions that name a legacy `hw/` path (`bundle-manifest`, `manufacturing-findings` and `trial`). A sealed path in a description moved to `.benchhand/sealed/` (`evidence-assessment`, `manufacturing-check-result` and `envelope`). Migration note: none for instances. Code that imports a generated record model by its class name takes the new name.
        """,
    },
    #{
      version: "1.1.0",
      note: """
        `record/requirements.schema.json` 1.1.0 adds `verification.trial` to a requirement (spec 001, FR-073; [the flow contract delta](../../../flow-hybrid-delta.md)). It is optional, and it names the commitment that a passing trial of the requirement must come before. The new union `trial_due` is `freeze` or `issue`. An absent `trial` means that no trial is due, and method `T` alone doesn't make one due. The engine reads which trials are due from a version's sealed requirements, never from the live file. The breaking-change check against `main` reports nothing, because the new property is optional. The change is additive, so it raises the minor version. Migration note: none. A requirements record without the field keeps its bytes and validates.
        """,
    }
  ]
)
namespace Records.Requirements;

/** Requirements, preferences, assumptions and open questions, kept apart: a mandatory requirement is never downgraded into a preference or an assumption to pass, and an unknown with a filled-in reason is still unknown. Record version 2 carries all four lists; preferences, assumptions and open_questions may be empty. */
@summary("benchhand requirements record (design/requirements.yaml)")
@id("https://benchhand.dev/contracts/record/requirements.schema.json")
@extension("x-version", "2.0.0")
model Requirements {
  /** What ranks feasible options; a preference never compensates a mandatory failure */
  preferences?: {
    id: Common.preference_id;
    text: Common.text;
    source: Common.source;

    @minValueExclusive(0)
    @maxValue(1000)
    @extension("x-plausible", #{ max: 100 })
    weight: float64;

    criterion?: Common.criterion;

    @minItems(1)
    subjects?: Common.subject[];
  }[];

  /** Bounded statements taken as true for now, each with its owner and the obligation that would validate it */
  assumptions?: RequirementsAssumptionsItem[];

  /** Questions still to answer; material_to_choice or safety_relevant open questions block a final material/process recommendation */
  open_questions?: RequirementsOpenQuestionsItem[];

  @minItems(1)
  requirements: {
    id: Common.requirement_id;

    @minLength(1)
    text: string;

    @minLength(1)
    rationale: string;

    @minLength(1)
    source: string;

    priority: RequirementsRequirementsItemPriority;
    verification: {
      method: RequirementsRequirementsItemVerificationMethod;

      @minLength(1)
      criteria: string;

      /** The flow step that verifies it, so validation can flag a profile that turns that step off (flow.conflict): fea for a strength or stiffness requirement, physical for a trial or inspection outside CAD */
      step?:
        | "interference"
        | "form"
        | "visibility"
        | "access"
        | "process"
        | "motion"
        | "stack_up"
        | "fea"
        | "drawing"
        | "critique"
        | "physical";

      /** The commitment that a passing trial of the requirement must precede (spec 001, FR-073). Absent means no trial is due. Method T alone doesn't make a trial due */
      trial?: trial_due;
    };

    @minItems(1)
    subjects?: Common.subject[];

    /** Structured acceptance criteria; the prose criteria stay, and a final selection evaluates these, never an automatic reading of prose */
    @minItems(1)
    acceptance?: Common.criterion[];

    /** the service conditions the requirement holds under */
    conditions?: Common.text;

    risk?: {
      severity: Common.consequence_severity;
      consequence: Common.text;
    };

    /** The evidence levels a pass needs */
    @minItems(1)
    @uniqueItems
    evidence_required?: Common.evidence_level[];

    waiver_policy?: "forbidden" | "approval_required";

    /** Show-the-motion checks: from view, rendering only the window and target parts at the nominal pose, each target's own visible share of its projected area must reach min_visible_fraction (default 0.5); the check fails when any target falls short. Only transparency: transparent window parts are see-through */
    @minItems(1)
    visibility?: {
      /** A render view: iso, front, side, or a dir-X-Y-Z direction in assembly coordinates */
      @pattern("^(?:iso|front|side|dir-[pm](?:0|[1-9][0-9]{0,5})(?:d[0-9]{0,5}[1-9])?-[pm](?:0|[1-9][0-9]{0,5})(?:d[0-9]{0,5}[1-9])?-[pm](?:0|[1-9][0-9]{0,5})(?:d[0-9]{0,5}[1-9])?)$")
      @extension(
        "not",
        #{
          description: "a direction needs a non-zero component",
          pattern: "^dir-[pm]0-[pm]0-[pm]0$",
        }
      )
      view: string;

      @minItems(1)
      @uniqueItems
      window: Assembly.part_ref[];

      @minItems(1)
      @uniqueItems
      targets: Assembly.part_ref[];

      @minValueExclusive(0)
      @maxValue(1)
      min_visible_fraction?: float64 = 0.5;
    }[];
  }[];
}

@extension("x-inline", true)
@extension(
  "if",
  #{ properties: #{ status: #{ `enum`: #["validated", "invalidated"] } } }
)
@extension("then", #{ required: #["decision"] })
model RequirementsAssumptionsItem {
  id: Common.assumption_id;
  text: Common.text;
  origin: Common.text;
  reason: Common.text;

  @oneOf
  @extension("x-dimension", "any")
  bounds?: Common.quantity_alias | Common.text;

  requirements?: Common.requirement_ids;
  owner: Common.text;

  /** the check, test or answer that would confirm or refute it */
  validation: Common.text;

  status: "open" | "validated" | "invalidated";
  decision?: Common.decision;
}

@extension("x-inline", true)
@extension("if", #{ properties: #{ status: #{ `const`: "resolved" } } })
@extension("then", #{ required: #["resolution"] })
@extension("else", #{ not: #{ required: #["resolution"] } })
model RequirementsOpenQuestionsItem {
  id: Common.question_id;
  question: Common.text;

  @minItems(1)
  subjects?: Common.subject[];

  owner: Common.text;
  material_to_choice: boolean;
  safety_relevant: boolean;
  status: "open" | "resolved";

  @extension(
    "anyOf",
    #[#{ required: #["source"] }, #{ required: #["decision"] }]
  )
  @extension("x-keyword-order", #["anyOf", "properties"])
  resolution?: {
    answer: Common.text;
    source?: Common.source;
    decision?: Common.decision;
  };
}

@extension("x-inline", true)
enum RequirementsRequirementsItemPriority {
  must,
  should,
  could,
  MUST,
  SHOULD,
  COULD,
}

@extension("x-inline", true)
enum RequirementsRequirementsItemVerificationMethod {
  I,
  A,
  D,
  T,
}

/** The commitment a trial is due before: freeze, the design freeze, or issue, the release */
union trial_due {
  "freeze",
  "issue",
}

@@example(
  Requirements,
  #{
    requirements: #[
      #{
        id: "REQ-001",
        text: "Replace with a measurable product requirement.",
        rationale: "Explain why this requirement matters.",
        source: "Project brief or other source",
        priority: RequirementsRequirementsItemPriority.must,
        verification: #{
          method: RequirementsRequirementsItemVerificationMethod.T,
          criteria: "Describe the acceptance criteria for verification.",
        },
      }
    ],
    preferences: #[],
    assumptions: #[],
    open_questions: #[
      #{
        id: "Q-001",
        question: "Which service class applies: appearance or concept model, fit or assembly prototype, functional demonstration with limited loads and supervised operation, working prototype, production or end-use product, or safety-critical, regulated or high-consequence application?",
        subjects: #[#{ product: true }],
        owner: "lead",
        material_to_choice: true,
        safety_relevant: true,
        status: "open",
      },
      #{
        id: "Q-002",
        question: "What must the product do, and who uses it?",
        subjects: #[#{ product: true }],
        owner: "lead",
        material_to_choice: true,
        safety_relevant: false,
        status: "open",
      },
      #{
        id: "Q-003",
        question: "What operating temperature range and heat sources apply?",
        subjects: #[#{ product: true }],
        owner: "lead",
        material_to_choice: true,
        safety_relevant: true,
        status: "open",
      },
      #{
        id: "Q-004",
        question: "What moisture, chemical, UV and corrosion exposure applies?",
        subjects: #[#{ product: true }],
        owner: "lead",
        material_to_choice: true,
        safety_relevant: false,
        status: "open",
      },
      #{
        id: "Q-005",
        question: "Which loads act on it: magnitude, direction, static or sustained, cyclic, impact and vibration?",
        subjects: #[#{ product: true }],
        owner: "lead",
        material_to_choice: true,
        safety_relevant: true,
        status: "open",
      },
      #{
        id: "Q-006",
        question: "Which motions occur: speed, range, duty cycle, friction, wear and expected service life?",
        subjects: #[#{ product: true }],
        owner: "lead",
        material_to_choice: true,
        safety_relevant: false,
        status: "open",
      },
      #{
        id: "Q-007",
        question: "What accuracy, repeatability, surface finish and dimensional stability are required?",
        subjects: #[#{ product: true }],
        owner: "lead",
        material_to_choice: true,
        safety_relevant: false,
        status: "open",
      },
      #{
        id: "Q-008",
        question: "What are the consequences of failure, the forbidden outcomes, the applicable standards or safety requirements, the supervision and the approving authority?",
        subjects: #[#{ product: true }],
        owner: "lead",
        material_to_choice: true,
        safety_relevant: true,
        status: "open",
      },
      #{
        id: "Q-009",
        question: "What quantity, budget, lead time, maintenance and repair needs apply?",
        subjects: #[#{ product: true }],
        owner: "lead",
        material_to_choice: true,
        safety_relevant: false,
        status: "open",
      },
      #{
        id: "Q-010",
        question: "Which equipment and operators are available, and is outsourcing acceptable?",
        subjects: #[#{ product: true }],
        owner: "lead",
        material_to_choice: true,
        safety_relevant: false,
        status: "open",
      },
      #{
        id: "Q-011",
        question: "What may a release claim: its purpose, operating limits, exclusions and the evidence each requirement needs?",
        subjects: #[#{ product: true }],
        owner: "lead",
        material_to_choice: false,
        safety_relevant: true,
        status: "open",
      },
      #{
        id: "Q-012",
        question: "How is the assembly installed: which operations, in which order, with which tools, access and closure?",
        subjects: #[#{ product: true }],
        owner: "lead",
        material_to_choice: true,
        safety_relevant: true,
        status: "open",
      },
      #{
        id: "Q-013",
        question: "Which general tolerance must the drawings state for dimensions without their own tolerance: a standard tolerance class or a linear value in mm?",
        subjects: #[#{ product: true }],
        owner: "lead",
        material_to_choice: true,
        safety_relevant: false,
        status: "open",
      }
    ],
  }
);
