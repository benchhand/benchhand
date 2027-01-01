// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// requirements.toml (design-v8.3 §2; bead bhn-yxm1r.3): one table per requirement, keyed REQ-nnn. Whether a
// verified_by check establishes the quantity, and whether the limit's unit has the quantity's dimension, are
// save checks (M2.7), not schema rules.

import "@typespec/json-schema";
import "../common/quantity.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("${ID_PREFIX}project/requirements/")
@extension(
  "x-history",
  #[
    #{
      version: "0.1.1",
      note: """
        `project/requirements.schema.json` 0.1.1 adds two examples that the stage guides now serve from the contract instead of hand-written copies (bead `bhn-kycoq`): the two requirements that record the intent stage's scope and route answers, which the intent guide held in the old YAML shape, and the specify stage's measured stiffness requirement. No shape changes. Migration note: none.
        """,
    },
    #{
      version: "0.1.0",
      note: """
        `project/requirements.schema.json` (version `0.1.0`) is provisional and new. Its root, `RequirementsFile`, is `requirements.toml`, requirements keyed `REQ-nnn` (design-v8.3 §2; bead `bhn-yxm1r.3`): `text` and `priority` (`must`, `should` or `may`) are required, and `rationale`, `status` (`open` by default, `met` or `not-met`), `quantity`, `limit` (`min`, `max` or both, with a `common/quantity` unit), `verified_by` (`{check, subject}` pairs) and `criteria` are optional. `rationale` is optional because design-v8.3's REQ-007 example has none. Migration note: none, because the contract is new.
        """,
    }
  ]
)
namespace Project.Requirements;

/** Provisional: requirements.toml, the requirements by id. The object is closed (design-v8.3 §2) */
@summary("RequirementsFile")
@id("${ID_PREFIX}project/requirements.schema.json")
@extension("x-version", "0.1.1")
@extension("x-status", "provisional")
@extension("propertyNames", ProjectRequirementId)
model RequirementsFile is Record<ProjectRequirement>;

/** A requirement id, REQ- and three digits */
@pattern("^REQ-[0-9]{3}$")
scalar ProjectRequirementId extends string;

/** One requirement. status = "met" is the author's assertion; credit comes only from verified_by and limit (design-v8.3 §2 Requirements) */
model ProjectRequirement {
  @minLength(1)
  text: string;

  /** Why the requirement exists */
  @minLength(1)
  rationale?: string;

  priority: ProjectRequirementPriority;

  /** The author's status; omitted, open */
  status?: ProjectRequirementStatus = "open";

  /** What a check would measure, such as mass */
  @pattern("^[a-z][a-z0-9_]*$")
  quantity?: string;

  limit?: ProjectRequirementLimit;

  /** The (check, subject) pairs that verify it */
  verified_by?: ProjectCheckSubject[];

  /** The acceptance criteria, in prose */
  @minLength(1)
  criteria?: string;
}

/** The bound a measured value must lie within: max, min or both, in unit */
@extension("anyOf", #[#{ required: #["max"] }, #{ required: #["min"] }])
@extension("x-keyword-order", #["anyOf", "properties"])
model ProjectRequirementLimit {
  min?: float64;
  max?: float64;
  unit: Common.Quantity.units;
}

/** A check and the subject it ran on */
model ProjectCheckSubject {
  /** The check id, such as mass_target or fdm.enclosure */
  @pattern("^[a-z][a-z0-9_]*(\\.[a-z][a-z0-9_]*)?$")
  check: string;

  /** The subject, such as a part number */
  @minLength(1)
  subject: string;
}

/** A requirement's priority: must, should or may */
union ProjectRequirementPriority {
  "must",
  "should",
  "may",
}

/** The author's status of a requirement: open, met or not-met */
union ProjectRequirementStatus {
  "open",
  "met",
  "not-met",
}

@@example(
  RequirementsFile,
  #{
    `REQ-007`: #{
      text: "The head weighs at most 50 g",
      priority: "must",
      quantity: "mass",
      limit: #{ max: 50, unit: "g" },
      verified_by: #[#{ check: "mass_target", subject: "LMP-0004" }],
    },
  }
);

@@example(
  RequirementsFile,
  #{
    `REQ-008`: #{
      text: "The product targets one model, the lamp arm, and no other class of equipment.",
      rationale: "The user wants one lamp arm, not a family of arms.",
      priority: "must",
      criteria: "The record holds one product and no shared-platform parts.",
    },
    `REQ-009`: #{
      text: "Power and data reach the lamp head only through the cable channel in the base and the links. No other route is allowed.",
      rationale: "The user wants no cable outside the arm.",
      priority: "must",
      criteria: "The channel runs unbroken from the base to the head, and no other opening exists.",
    },
  }
);

@@example(
  RequirementsFile,
  #{
    `REQ-004`: #{
      text: "The structure supports a 0.8 kg head at full horizontal reach.",
      rationale: "Avoid excessive sag or structural failure in normal use.",
      priority: "must",
      quantity: "displacement",
      limit: #{ max: 2, unit: "mm" },
      verified_by: #[#{ check: "fea.stiffness", subject: "LMP-0003/reach" }],
      criteria: "Static analysis at the worst-case pose shows the required margin.",
    },
  }
);
