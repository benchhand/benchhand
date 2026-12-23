// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

import "@typespec/json-schema";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/record/verification-row/")
@extension(
  "x-history",
  #[
    #{
      version: "3.0.0",
      note: """
        The 2026-12-21 `$id` move (owner decision, ADR-0017 amendment of 2026-12-21; bead `bhn-vtytl`): every `$id` moved from `https://benchhand.github.io/benchhand/contracts/` to `https://benchhand.dev/contracts/`, and the `pattern` of `cel/scope`, `server/contracts-describe` and `tool/registry` that names the `$id` prefix moved with it. The old `$id` is a published name that disappears, so the change is breaking ("What counts as breaking"): a 1.x or later contract takes a major bump and a 0.x contract a minor bump. No instance changes, and `x-protocol-version` stays. Migration note: a consumer that names a schema by its old `$id` uses the new one. `record/verification-row.schema.json` moves from 2.0.1 to 3.0.0.
        """,
    },
    #{
      version: "2.0.1",
      note: """
        The record folder rename from `hw/` to `design/` (spec 003, FR-001) changed the descriptions, summaries and `@@example` values that named `hw/`, in every other contract that did. Each of these files raised its patch version once: `common/finding`, `env/setup`, `envelope/envelope`, `flow/activation`, `flow/migration`, `flow/view`, `provider/protocol`, `tool/audit`, `tool/provenance`, and under `record/` the `assembly`, `bom-row`, `bundle-manifest`, `decision`, `drawing`, `evidence-assessment`, `interfaces`, `manufacturing-capabilities`, `manufacturing-check-result`, `manufacturing-evidence`, `manufacturing-findings`, `manufacturing-guideline`, `manufacturing-materials`, `manufacturing-selection`, `part`, `policy`, `product`, `requirements`, `trial` and `verification-row` contracts. No accepted instance changed. The generated Python models take their class names from the summaries, so `BenchhandProductRecordHwProductYaml` is now `BenchhandProductRecordDesignProductYaml`, and the same holds for every record document model. An example that shows a prototype value keeps `hw/`. These are a sealed bundle or a producer bundle in a prototype project (`decision`, `evidence-assessment` and `manufacturing-findings`), and the descriptions that name a legacy `hw/` path (`bundle-manifest`, `manufacturing-findings` and `trial`). A sealed path in a description moved to `.benchhand/sealed/` (`evidence-assessment`, `manufacturing-check-result` and `envelope`). Migration note: none for instances. Code that imports a generated record model by its class name takes the new name.
        """,
    },
    #{
      version: "2.0.0",
      note: """
        `record/verification-row.schema.json` 2.0.0 adds the `not_applicable` result and two optional columns, `reason` and `decision` (spec 007, FR-005, FR-009 and FR-031). `reason` is non-empty text, and `decision` is a decision record id such as `DR-004`. Either may be null, because a blank cell in `hw/verification.csv` reads back as null, and a null column counts as absent. An `allOf` of two `if` and `then` rules asks a `not_applicable` row for a `reason` or a `decision`, and a `waived` row for both. The generated Python model leaves the rules out, so `benchhand_contracts.VerificationRow` checks each row it builds against the published schema, as `Envelope` and `Finding` do.
        
        The `waived` rule narrows the contract: a 1.0.0 row that is `waived` with no reason is now refused. Before the first release a narrowing may keep its version, but lead decision 007-Q3 announces it with a major version. The breaking-change check against `main` reports `/allOf/0` and `/allOf/1` as `schema-constrained`, and accepts them with the major bump. Migration note: a `waived` row needs a reason and a decision id. A prototype matrix with a `waived` row fails its contract until both columns are filled. The migrated reference records hold no `waived` row, so `migrate` needs no new rule.
        """,
    }
  ]
)
namespace Records.VerificationRow;

/**
 * One design/verification.csv row; the column order is the property order. A file may state both, either or
 * neither of the reason and decision columns. A not_applicable row states a reason or a decision id, and a waived
 * row states both. A blank cell reads back as null, so a null reason or decision counts as absent.
 */
@summary("benchhand verification matrix row (design/verification.csv)")
@id("https://benchhand.dev/contracts/record/verification-row.schema.json")
@extension("x-version", "3.0.0")
@extension(
  "allOf",
  #[
    #{
      `if`: #{ properties: #{ result: #{ `const`: "not_applicable" } } },
      then: #{
        anyOf: #[
          #{
            required: #["reason"],
            properties: #{ reason: #{ type: "string" } },
          },
          #{
            required: #["decision"],
            properties: #{ decision: #{ type: "string" } },
          }
        ],
      },
    },
    #{
      `if`: #{ properties: #{ result: #{ `const`: "waived" } } },
      then: #{
        required: #["reason", "decision"],
        properties: #{
          reason: #{ type: "string" },
          decision: #{ type: "string" },
        },
      },
    }
  ]
)
model VerificationRow {
  requirement: Common.requirement_id;
  method: VerificationRowMethod;

  @minLength(1)
  criteria: string;

  result: VerificationRowResult;
  evidence: string;

  /** Why the row is not_applicable or waived */
  @minLength(1)
  reason?: string | null;

  /** The decision record that makes the row not_applicable or waived */
  decision?: Common.decision | null;
}

@extension("x-inline", true)
enum VerificationRowMethod {
  I,
  A,
  D,
  T,
}

@extension("x-inline", true)
enum VerificationRowResult {
  planned,
  pass,
  fail,
  waived,
  not_assessed,
  not_applicable,
}

@@example(
  VerificationRow,
  #{
    requirement: "REQ-001",
    method: VerificationRowMethod.T,
    criteria: "Measure head travel on both sides of nominal; each direction is at least 45 degrees.",
    result: VerificationRowResult.planned,
    evidence: "",
  }
);
@@example(
  VerificationRow,
  #{
    requirement: "REQ-002",
    method: VerificationRowMethod.T,
    criteria: "Sweep the elbow joint and verify both endpoints.",
    result: VerificationRowResult.planned,
    evidence: "",
  }
);
@@example(
  VerificationRow,
  #{
    requirement: "REQ-003",
    method: VerificationRowMethod.I,
    criteria: "Inspect the mains inlet for its certification mark.",
    result: VerificationRowResult.not_applicable,
    evidence: "",
    reason: "The lamp runs from a USB supply and has no mains inlet.",
    decision: null,
  }
);
@@example(
  VerificationRow,
  #{
    requirement: "REQ-004",
    method: VerificationRowMethod.T,
    criteria: "Drop the base from 1 m onto concrete.",
    result: VerificationRowResult.not_applicable,
    evidence: "",
    reason: null,
    decision: "DR-004",
  }
);
@@example(
  VerificationRow,
  #{
    requirement: "REQ-005",
    method: VerificationRowMethod.T,
    criteria: "Run the arm through 10000 elbow cycles.",
    result: VerificationRowResult.waived,
    evidence: "",
    reason: "The prototype run is too short for a fatigue test.",
    decision: "DR-005",
  }
);
