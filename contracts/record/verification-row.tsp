// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

import "@typespec/json-schema";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.github.io/benchhand/contracts/record/verification-row/")
namespace Records.VerificationRow;

/**
 * One design/verification.csv row; the column order is the property order. A file may state both, either or
 * neither of the reason and decision columns. A not_applicable row states a reason or a decision id, and a waived
 * row states both. A blank cell reads back as null, so a null reason or decision counts as absent.
 */
@summary("benchhand verification matrix row (design/verification.csv)")
@id("https://benchhand.github.io/benchhand/contracts/record/verification-row.schema.json")
@extension("x-version", "2.0.1")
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
