// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The body of GET /api/requirements (design-v8.8-m6 §M6.1; bead bhn-bn3w.9.31): the requirements of a saved
// version's tree, each with the results of its kept build that verify it and the credit those give. The
// requirement is project/requirements' and each result process/check-result's, never a copy.

import "@typespec/json-schema";
import "../process/check-result.tsp";
import "../project/requirements.tsp";
import "../store/manifest.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/serve/requirements/")
@extension(
  "x-history",
  #[
    #{
      version: "0.1.0",
      note: """
        `serve/requirements.schema.json` (version `0.1.0`) is provisional and new (design-v8.8-m6 §M6.1; bead `bhn-bn3w.9.31`). Its root, `ServeRequirements`, is the body of `GET /api/requirements`: `version`, the saved version whose `requirements.toml` was read, `build_commit`, its kept build or null, and `requirements`, one `ServeRequirement` per requirement by id, at most 10,000: `id`, `requirement`, as `project/requirements`' `ProjectRequirement`, `results`, the kept build's `process/check-result` result for each of its `verified_by` pairs, and `credit`. `credit` is `credited` only when there is at least one result and every one is `pass`, `not_credited` when one is `fail`, and `unknown` otherwise; with no kept build every credit is `unknown`. The schema refuses a `credited` that a result doesn't bear out, and an `unknown` that hides a `fail`. The author's `status` never gives credit. Migration note: none, because the contract is new.
        """,
    }
  ]
)
namespace Serve.Requirements;

/** Provisional: the body of GET /api/requirements, from a saved version's requirements.toml and its kept build's checks.json (design-v8.8-m6 §M6.1). The author's status = "met" is an assertion and never gives credit: credit comes only from the results of the verified_by pairs (design-v8.3 §2 Requirements). With no kept build, build_commit is null and every credit is unknown. The object is closed */
@summary("ServeRequirements")
@id("https://benchhand.dev/contracts/serve/requirements.schema.json")
@extension("x-version", "0.1.0")
@extension("x-status", "provisional")
@extension("x-route", "GET /api/requirements")
@extension("if", #{ properties: #{ build_commit: #{ type: "null" } } })
@extension(
  "then",
  #{
    properties: #{
      requirements: #{
        items: #{ properties: #{ credit: #{ `const`: "unknown" } } },
      },
    },
  }
)
model ServeRequirements {
  /** The saved version whose requirements.toml was read */
  version: Store.Manifest.ManifestSemver;

  /** The version's kept build, whose checks.json gave the results, or null when the version has none */
  build_commit: Store.Manifest.CommitId | null;

  /** One entry per requirement, ordered by id, at most 10,000 */
  @maxItems(10000)
  requirements: ServeRequirement[];
}

/** One requirement with the results that verify it and the credit they give. credited needs at least one result, every one pass; not_credited needs a fail; unknown is everything else, such as no verified_by, a pair with no result, or a warn, unknown or not_applicable result, and never holds a fail */
@extension(
  "allOf",
  #[
    #{
      `if`: #{ properties: #{ credit: #{ `const`: "credited" } } },
      then: #{
        properties: #{
          results: #{
            minItems: 1,
            items: #{ properties: #{ status: #{ `const`: "pass" } } },
          },
        },
      },
    },
    #{
      `if`: #{ properties: #{ credit: #{ `const`: "not_credited" } } },
      then: #{
        properties: #{
          results: #{
            contains: #{ properties: #{ status: #{ `const`: "fail" } } },
          },
        },
      },
    },
    #{
      `if`: #{ properties: #{ credit: #{ `const`: "unknown" } } },
      then: #{
        properties: #{
          results: #{
            not: #{
              contains: #{ properties: #{ status: #{ `const`: "fail" } } },
            },
          },
        },
      },
    }
  ]
)
model ServeRequirement {
  id: global.Project.Requirements.ProjectRequirementId;
  requirement: global.Project.Requirements.ProjectRequirement;

  /** The kept build's result for each verified_by pair that has one, in verified_by order, at most 256 */
  @maxItems(256)
  results: Process.CheckResult.CheckResult[];

  credit: ServeRequirementCredit;
}

/** What the results give the requirement: credited, not_credited or unknown */
union ServeRequirementCredit {
  "credited",
  "not_credited",
  "unknown",
}

@@example(
  ServeRequirements,
  #{
    version: "0.2.0",
    build_commit: "5555555555555555555555555555555555555555",
    requirements: #[
      #{
        id: "REQ-007",
        requirement: #{
          text: "The head weighs at most 60 g",
          priority: "must",
          quantity: "mass",
          limit: #{ max: 60, unit: "g" },
          verified_by: #[#{ check: "mass_target", subject: "LMP-0004" }],
        },
        results: #[
          #{
            milestone: "build",
            check: "mass_target",
            subject: "LMP-0004",
            status: "pass",
            measured: #{ quantity: "mass", value: 58.2, unit: "g" },
            message: "58.2 g, within 10 % of the 60 g target",
          }
        ],
        credit: "credited",
      },
      #{
        id: "REQ-008",
        requirement: #{
          text: "The lamp stands on a 10 degree slope",
          priority: "should",
          status: "met",
        },
        results: #[],
        credit: "unknown",
      }
    ],
  }
);
@@example(
  ServeRequirements,
  #{
    version: "0.1.0",
    build_commit: null,
    requirements: #[
      #{
        id: "REQ-007",
        requirement: #{
          text: "The head weighs at most 60 g",
          priority: "must",
          verified_by: #[#{ check: "mass_target", subject: "LMP-0004" }],
        },
        results: #[],
        credit: "unknown",
      }
    ],
  }
);
