// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The body of GET /api/requirements (design-v8.8-m6 §M6.1; bead bhn-bn3w.9.31): the requirements of a saved
// version's tree, each with its verified_by pairs and its kept build's result for each, and its outcome, which is
// requirements_met's (design-v8.7 §2 Requirements, M4.5), never derived from those results here. The requirement is
// project/requirements' and each result process/check-result's, never a copy.

import "@typespec/json-schema";
import "../common/finding.tsp";
import "../process/check-result.tsp";
import "../project/requirements.tsp";
import "../store/manifest.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("${ID_PREFIX}serve/requirements/")
@extension(
  "x-history",
  #[
    #{
      version: "0.2.0",
      note: """
        `serve/requirements.schema.json` moves from 0.1.0 to 0.2.0 (design-v8.8 §M6.1; bead `bhn-5p7ka`). A pair's `result` is `process/check-result` 0.3.0's `CheckResult`, so it may now carry `limit`, the typed limit its check judged `measured` by, as the kept build's `checks.json` holds it, unchanged; the examples' `mass_target` results show it. The `requirements_met` evaluation leaves `limit` out: the requirement's own `limit` is the row's, and the evaluator sets none. Migration note: none for a reader that ignores it; a result without `limit` reads as before.
        """,
    },
    #{
      version: "0.1.0",
      note: """
        `serve/requirements.schema.json` (version `0.1.0`) is provisional and new (design-v8.8-m6 §M6.1; bead `bhn-bn3w.9.31`). Its root, `ServeRequirements`, is the body of `GET /api/requirements`: `version`, the saved version whose `requirements.toml` was read, `build_commit`, its kept build or null, and `requirements`, one `ServeRequirement` per requirement by id, at most 10,000: `id`, the requirement's identity, `requirement`, as `project/requirements`' `ProjectRequirement` without `verified_by`, `pairs`, each of its `verified_by` pairs in order with the kept build's `process/check-result` result for it or null, shown as evidence and uncapped, as `verified_by` is, and `outcome`. The evaluation's `subject` is derived from `id`: the schema refuses one that differs from it in any digit. That the evaluation is the one `requirements_met` gave this row's requirement, joined by id and never by position, is a server invariant of M6.1a (bead `bhn-bn3w.9.1`) that JSON Schema can't express. The reply is bounded by its readers' caps on `requirements.toml`, 4 MiB, and on the kept build's `checks.json`, and a file past its cap answers `serve/error`'s 500, never a shorter list. The outcome is the per-requirement outcome of M4.5's `requirements_met` evaluator (design-v8.7 §2 Requirements; bead `bhn-hdcaj.5`) for `version` and `build_commit`, one of four distinct states: `credited`, measured and met, `not_credited`, measured and not met, `unknown`, with a finding code and a message, and `waived`, an unknown the release approval waived, never measured. `credited`, `not_credited` and `waived` each carry the evaluator's own `requirements_met` result, at the `release` milestone, whose status is `pass`, `fail`, and `unknown` or `warn`. The route never infers an outcome from the pairs' raw statuses: a passing check can still fail its requirement, such as a 60 g part that passes `mass_target` against a requirement of at most 50 g. `credited` also needs a `quantity` and at least one pair, every pair with a result that is `pass`, so a pair with no result never reads as met, and a `waived` has no pair whose result is `fail`. With no kept build every pair's result is null and every outcome is `unknown`. **Dependency:** `requirements_met` isn't built yet (bead `bhn-hdcaj.5`), so until it is, the route answers every requirement of a built version `unknown` with `requirement.not_evaluated`; with no kept build, `serve.not_built` comes first. The author's `status` never gives credit. Migration note: none, because the contract is new.
        """,
    }
  ]
)
namespace Serve.Requirements;

/** Provisional: the body of GET /api/requirements, from a saved version's requirements.toml and its kept build's checks.json (design-v8.8-m6 §M6.1). Each requirement's outcome is requirements_met's for version and build_commit, the evaluator of M4.5 (design-v8.7 §2 Requirements), never derived here from the pairs' results, which are only its evidence. Until that evaluator exists (bead bhn-hdcaj.5), every outcome of a built version is unknown with requirement.not_evaluated; with no kept build, the reason is serve.not_built, which comes first. The author's status = "met" is an assertion and never gives credit. With no kept build, build_commit is null, every pair's result is null and every outcome is unknown. The object is closed */
@summary("ServeRequirements")
@id("${ID_PREFIX}serve/requirements.schema.json")
@extension("x-version", "0.2.0")
@extension("x-status", "provisional")
@extension("x-route", "GET /api/requirements")
@extension("if", #{ properties: #{ build_commit: #{ type: "null" } } })
@extension(
  "then",
  #{
    properties: #{
      requirements: #{
        items: #{
          properties: #{
            pairs: #{ items: #{ properties: #{ result: #{ type: "null" } } } },
            outcome: #{ properties: #{ credit: #{ `const`: "unknown" } } },
          },
        },
      },
    },
  }
)
model ServeRequirements {
  /** The saved version whose requirements.toml was read */
  version: Store.Manifest.ManifestSemver;

  /** The version's kept build, whose checks.json gave the results and which requirements_met evaluated, or null when the version has none */
  build_commit: Store.Manifest.CommitId | null;

  /** One entry per requirement, ordered by id, at most 10,000 */
  @maxItems(10000)
  requirements: ServeRequirement[];
}

/** One requirement with each of its verified_by pairs and the kept build's result for it, and its outcome. id is the requirement's identity, and the evaluation's subject is derived from it: the schema refuses an evaluation whose subject differs from id in any digit, so an outcome never names another requirement than its row. A credited requirement has a quantity and at least one pair, and every pair has a result and it is pass; a waived one has no pair whose result is fail. These only refuse an outcome the results contradict: the outcome itself is requirements_met's. Server invariant (M6.1a, bead bhn-bn3w.9.1), which JSON Schema can't express: the evaluation is requirements_met's result for this row's requirement, joined by id, never by position, and it judged this row's own pairs against this row's limit */
@extension(
  "allOf",
  #[
    #{
      `if`: #{
        properties: #{
          outcome: #{ properties: #{ credit: #{ `const`: "credited" } } },
        },
      },
      then: #{
        properties: #{
          requirement: #{
            required: #["quantity"],
            properties: #{ quantity: #{ type: "string" } },
          },
          pairs: #{
            minItems: 1,
            items: #{
              properties: #{
                result: #{
                  type: "object",
                  properties: #{ status: #{ `const`: "pass" } },
                },
              },
            },
          },
        },
      },
    },
    #{
      `if`: #{
        properties: #{
          outcome: #{ properties: #{ credit: #{ `const`: "waived" } } },
        },
      },
      then: #{
        properties: #{
          pairs: #{
            not: #{
              contains: #{
                properties: #{
                  result: #{
                    type: "object",
                    properties: #{ status: #{ `const`: "fail" } },
                  },
                },
              },
            },
          },
        },
      },
    },
    #{
      `if`: #{ properties: #{ id: #{ pattern: "^REQ-0" } } },
      then: #{
        properties: #{
          outcome: #{
            properties: #{
              evaluation: #{ properties: #{ subject: #{ pattern: "^REQ-0" } } },
            },
          },
        },
      },
    },
    #{
      `if`: #{ properties: #{ id: #{ pattern: "^REQ-1" } } },
      then: #{
        properties: #{
          outcome: #{
            properties: #{
              evaluation: #{ properties: #{ subject: #{ pattern: "^REQ-1" } } },
            },
          },
        },
      },
    },
    #{
      `if`: #{ properties: #{ id: #{ pattern: "^REQ-2" } } },
      then: #{
        properties: #{
          outcome: #{
            properties: #{
              evaluation: #{ properties: #{ subject: #{ pattern: "^REQ-2" } } },
            },
          },
        },
      },
    },
    #{
      `if`: #{ properties: #{ id: #{ pattern: "^REQ-3" } } },
      then: #{
        properties: #{
          outcome: #{
            properties: #{
              evaluation: #{ properties: #{ subject: #{ pattern: "^REQ-3" } } },
            },
          },
        },
      },
    },
    #{
      `if`: #{ properties: #{ id: #{ pattern: "^REQ-4" } } },
      then: #{
        properties: #{
          outcome: #{
            properties: #{
              evaluation: #{ properties: #{ subject: #{ pattern: "^REQ-4" } } },
            },
          },
        },
      },
    },
    #{
      `if`: #{ properties: #{ id: #{ pattern: "^REQ-5" } } },
      then: #{
        properties: #{
          outcome: #{
            properties: #{
              evaluation: #{ properties: #{ subject: #{ pattern: "^REQ-5" } } },
            },
          },
        },
      },
    },
    #{
      `if`: #{ properties: #{ id: #{ pattern: "^REQ-6" } } },
      then: #{
        properties: #{
          outcome: #{
            properties: #{
              evaluation: #{ properties: #{ subject: #{ pattern: "^REQ-6" } } },
            },
          },
        },
      },
    },
    #{
      `if`: #{ properties: #{ id: #{ pattern: "^REQ-7" } } },
      then: #{
        properties: #{
          outcome: #{
            properties: #{
              evaluation: #{ properties: #{ subject: #{ pattern: "^REQ-7" } } },
            },
          },
        },
      },
    },
    #{
      `if`: #{ properties: #{ id: #{ pattern: "^REQ-8" } } },
      then: #{
        properties: #{
          outcome: #{
            properties: #{
              evaluation: #{ properties: #{ subject: #{ pattern: "^REQ-8" } } },
            },
          },
        },
      },
    },
    #{
      `if`: #{ properties: #{ id: #{ pattern: "^REQ-9" } } },
      then: #{
        properties: #{
          outcome: #{
            properties: #{
              evaluation: #{ properties: #{ subject: #{ pattern: "^REQ-9" } } },
            },
          },
        },
      },
    },
    #{
      `if`: #{ properties: #{ id: #{ pattern: "^REQ-[0-9]0" } } },
      then: #{
        properties: #{
          outcome: #{
            properties: #{
              evaluation: #{
                properties: #{ subject: #{ pattern: "^REQ-[0-9]0" } },
              },
            },
          },
        },
      },
    },
    #{
      `if`: #{ properties: #{ id: #{ pattern: "^REQ-[0-9]1" } } },
      then: #{
        properties: #{
          outcome: #{
            properties: #{
              evaluation: #{
                properties: #{ subject: #{ pattern: "^REQ-[0-9]1" } },
              },
            },
          },
        },
      },
    },
    #{
      `if`: #{ properties: #{ id: #{ pattern: "^REQ-[0-9]2" } } },
      then: #{
        properties: #{
          outcome: #{
            properties: #{
              evaluation: #{
                properties: #{ subject: #{ pattern: "^REQ-[0-9]2" } },
              },
            },
          },
        },
      },
    },
    #{
      `if`: #{ properties: #{ id: #{ pattern: "^REQ-[0-9]3" } } },
      then: #{
        properties: #{
          outcome: #{
            properties: #{
              evaluation: #{
                properties: #{ subject: #{ pattern: "^REQ-[0-9]3" } },
              },
            },
          },
        },
      },
    },
    #{
      `if`: #{ properties: #{ id: #{ pattern: "^REQ-[0-9]4" } } },
      then: #{
        properties: #{
          outcome: #{
            properties: #{
              evaluation: #{
                properties: #{ subject: #{ pattern: "^REQ-[0-9]4" } },
              },
            },
          },
        },
      },
    },
    #{
      `if`: #{ properties: #{ id: #{ pattern: "^REQ-[0-9]5" } } },
      then: #{
        properties: #{
          outcome: #{
            properties: #{
              evaluation: #{
                properties: #{ subject: #{ pattern: "^REQ-[0-9]5" } },
              },
            },
          },
        },
      },
    },
    #{
      `if`: #{ properties: #{ id: #{ pattern: "^REQ-[0-9]6" } } },
      then: #{
        properties: #{
          outcome: #{
            properties: #{
              evaluation: #{
                properties: #{ subject: #{ pattern: "^REQ-[0-9]6" } },
              },
            },
          },
        },
      },
    },
    #{
      `if`: #{ properties: #{ id: #{ pattern: "^REQ-[0-9]7" } } },
      then: #{
        properties: #{
          outcome: #{
            properties: #{
              evaluation: #{
                properties: #{ subject: #{ pattern: "^REQ-[0-9]7" } },
              },
            },
          },
        },
      },
    },
    #{
      `if`: #{ properties: #{ id: #{ pattern: "^REQ-[0-9]8" } } },
      then: #{
        properties: #{
          outcome: #{
            properties: #{
              evaluation: #{
                properties: #{ subject: #{ pattern: "^REQ-[0-9]8" } },
              },
            },
          },
        },
      },
    },
    #{
      `if`: #{ properties: #{ id: #{ pattern: "^REQ-[0-9]9" } } },
      then: #{
        properties: #{
          outcome: #{
            properties: #{
              evaluation: #{
                properties: #{ subject: #{ pattern: "^REQ-[0-9]9" } },
              },
            },
          },
        },
      },
    },
    #{
      `if`: #{ properties: #{ id: #{ pattern: "^REQ-[0-9][0-9]0" } } },
      then: #{
        properties: #{
          outcome: #{
            properties: #{
              evaluation: #{
                properties: #{ subject: #{ pattern: "^REQ-[0-9][0-9]0" } },
              },
            },
          },
        },
      },
    },
    #{
      `if`: #{ properties: #{ id: #{ pattern: "^REQ-[0-9][0-9]1" } } },
      then: #{
        properties: #{
          outcome: #{
            properties: #{
              evaluation: #{
                properties: #{ subject: #{ pattern: "^REQ-[0-9][0-9]1" } },
              },
            },
          },
        },
      },
    },
    #{
      `if`: #{ properties: #{ id: #{ pattern: "^REQ-[0-9][0-9]2" } } },
      then: #{
        properties: #{
          outcome: #{
            properties: #{
              evaluation: #{
                properties: #{ subject: #{ pattern: "^REQ-[0-9][0-9]2" } },
              },
            },
          },
        },
      },
    },
    #{
      `if`: #{ properties: #{ id: #{ pattern: "^REQ-[0-9][0-9]3" } } },
      then: #{
        properties: #{
          outcome: #{
            properties: #{
              evaluation: #{
                properties: #{ subject: #{ pattern: "^REQ-[0-9][0-9]3" } },
              },
            },
          },
        },
      },
    },
    #{
      `if`: #{ properties: #{ id: #{ pattern: "^REQ-[0-9][0-9]4" } } },
      then: #{
        properties: #{
          outcome: #{
            properties: #{
              evaluation: #{
                properties: #{ subject: #{ pattern: "^REQ-[0-9][0-9]4" } },
              },
            },
          },
        },
      },
    },
    #{
      `if`: #{ properties: #{ id: #{ pattern: "^REQ-[0-9][0-9]5" } } },
      then: #{
        properties: #{
          outcome: #{
            properties: #{
              evaluation: #{
                properties: #{ subject: #{ pattern: "^REQ-[0-9][0-9]5" } },
              },
            },
          },
        },
      },
    },
    #{
      `if`: #{ properties: #{ id: #{ pattern: "^REQ-[0-9][0-9]6" } } },
      then: #{
        properties: #{
          outcome: #{
            properties: #{
              evaluation: #{
                properties: #{ subject: #{ pattern: "^REQ-[0-9][0-9]6" } },
              },
            },
          },
        },
      },
    },
    #{
      `if`: #{ properties: #{ id: #{ pattern: "^REQ-[0-9][0-9]7" } } },
      then: #{
        properties: #{
          outcome: #{
            properties: #{
              evaluation: #{
                properties: #{ subject: #{ pattern: "^REQ-[0-9][0-9]7" } },
              },
            },
          },
        },
      },
    },
    #{
      `if`: #{ properties: #{ id: #{ pattern: "^REQ-[0-9][0-9]8" } } },
      then: #{
        properties: #{
          outcome: #{
            properties: #{
              evaluation: #{
                properties: #{ subject: #{ pattern: "^REQ-[0-9][0-9]8" } },
              },
            },
          },
        },
      },
    },
    #{
      `if`: #{ properties: #{ id: #{ pattern: "^REQ-[0-9][0-9]9" } } },
      then: #{
        properties: #{
          outcome: #{
            properties: #{
              evaluation: #{
                properties: #{ subject: #{ pattern: "^REQ-[0-9][0-9]9" } },
              },
            },
          },
        },
      },
    }
  ]
)
model ServeRequirement {
  id: global.Project.Requirements.ProjectRequirementId;

  /** The requirement as project/requirements holds it, without verified_by: the pairs field lists each verified_by pair with its result */
  requirement: ServeRequirementRecord;

  /** Each of the requirement's verified_by pairs, in verified_by order, with the kept build's result for it: the evidence shown, never the source of the outcome. Uncapped, as verified_by is, so every binding of a valid record is shown and none is cut: the reply is bounded by its readers' caps on requirements.toml (project/read's TOML_CAP_BYTES, 4 MiB) and on the kept build's checks.json, and a file past its cap answers serve/error's 500, never a shorter list */
  pairs: ServeVerifiedPair[];

  outcome: ServeRequirementOutcome;
}

/** project/requirements' ProjectRequirement without verified_by */
model ServeRequirementRecord {
  ...OmitProperties<
    global.Project.Requirements.ProjectRequirement,
    "verified_by"
  >;
}

/** A verified_by pair and the kept build's result for it, or null when there is no kept build or its checks.json has no result for the pair */
model ServeVerifiedPair {
  ...global.Project.Requirements.ProjectCheckSubject;
  result: Process.CheckResult.CheckResult | null;
}

/** The requirement's outcome, requirements_met's for the version and its kept build: credited, not_credited, unknown or waived, each distinct */
@oneOf
union ServeRequirementOutcome {
  ServeRequirementCredited,
  ServeRequirementNotCredited,
  ServeRequirementUnknown,
  ServeRequirementWaived,
}

/** Measured and met: requirements_met's result on the requirement is pass */
model ServeRequirementCredited {
  credit: "credited";
  evaluation: RequirementsMetPass;
}

/** Measured and not met: requirements_met's result on the requirement is fail, and its message names the measured value against the limit, such as 60 g against at most 50 g */
model ServeRequirementNotCredited {
  credit: "not_credited";
  evaluation: RequirementsMetFail;
}

/** No credit can be given, with the code that says why: serve.not_built when the version has no kept build, which comes before any other, requirement.not_evaluated until requirements_met exists or when it gave no result for the requirement, or requirements_met's own reason, such as a pair with no result, an empty verified_by, or a scalar quantity with no limit. evaluation, when present, is requirements_met's unknown or warn result */
model ServeRequirementUnknown {
  credit: "unknown";
  reason: Common.Finding.FindingCode;

  /** Why, in words, of 1 to 4,000 characters */
  @minLength(1)
  @maxLength(4000)
  message: string;

  /** requirements_met's result on this requirement, when it gave one */
  evaluation?: RequirementsMetUnknown;
}

/** An unknown that the release approval waived by (check, subject): waived, never measured. evaluation is requirements_met's unknown or warn result, which a waiver can cover; a fail is never waived */
model ServeRequirementWaived {
  credit: "waived";
  evaluation: RequirementsMetUnknown;

  /** The person's reason for the waiver, of 1 to 4,000 characters */
  @minLength(1)
  @maxLength(4000)
  waiver_reason: string;
}

/** requirements_met's pass on one requirement: process/check-result's CheckResult at the release milestone, with the row's id as its subject */
model RequirementsMetPass {
  milestone: "release";
  check: "requirements_met";
  subject: global.Project.Requirements.ProjectRequirementId;
  status: "pass";
  ...RequirementsMetDetail;
}

/** requirements_met's fail on one requirement: process/check-result's CheckResult at the release milestone, with the row's id as its subject */
model RequirementsMetFail {
  milestone: "release";
  check: "requirements_met";
  subject: global.Project.Requirements.ProjectRequirementId;
  status: "fail";
  ...RequirementsMetDetail;
}

/** requirements_met's unknown or warn on one requirement: process/check-result's CheckResult at the release milestone, with the row's id as its subject */
model RequirementsMetUnknown {
  milestone: "release";
  check: "requirements_met";
  subject: global.Project.Requirements.ProjectRequirementId;
  status: RequirementsMetUnknownStatus;
  ...RequirementsMetDetail;
}

/** The statuses of requirements_met that give no measured answer, unknown and warn, which a release approval can waive */
union RequirementsMetUnknownStatus {
  "unknown",
  "warn",
}

/** The fields of a CheckResult besides its milestone, check, subject and status. requirements_met sets no typed limit: the requirement's own limit is the row's. It is evaluated for each reply, so nothing of it is reused: it carries no source or reused_from */
alias RequirementsMetDetail = OmitProperties<
  Process.CheckResult.CheckResult,
  | "milestone"
  | "check"
  | "subject"
  | "status"
  | "limit"
  | "source"
  | "reused_from"
>;

@@example(
  ServeRequirements,
  #{
    version: "0.2.0",
    build_commit: "5555555555555555555555555555555555555555",
    requirements: #[
      #{
        id: "REQ-101",
        requirement: #{
          text: "The head weighs at most 50 g",
          priority: "must",
          quantity: "mass",
          limit: #{ max: 50, unit: "g" },
        },
        pairs: #[
          #{
            check: "mass_target",
            subject: "LMP-0004",
            result: #{
              milestone: "build",
              check: "mass_target",
              subject: "LMP-0004",
              status: "pass",
              basis: "generic",
              measured: #{ quantity: "mass", value: 60, unit: "g" },
              limit: #{
                quantity: "mass",
                comparison: "within",
                lower: 54,
                upper: 66,
                unit: "g",
              },
              message: "60 g, within 10 % of the 60 g target",
            },
          }
        ],
        outcome: #{
          credit: "unknown",
          reason: "requirement.not_evaluated",
          message: "requirements_met has not evaluated REQ-101 for this build",
        },
      },
      #{
        id: "REQ-102",
        requirement: #{
          text: "The lamp stands on a 10 degree slope",
          priority: "should",
          status: "met",
        },
        pairs: #[],
        outcome: #{
          credit: "unknown",
          reason: "requirement.not_evaluated",
          message: "requirements_met has not evaluated REQ-102 for this build",
        },
      }
    ],
  }
);
@@example(
  ServeRequirements,
  #{
    version: "0.2.0",
    build_commit: "5555555555555555555555555555555555555555",
    requirements: #[
      #{
        id: "REQ-004",
        requirement: #{
          text: "The base holds a 0.8 kg load at its pivot",
          priority: "must",
          quantity: "safety_factor",
          limit: #{ min: 2, unit: "dimensionless" },
        },
        pairs: #[
          #{
            check: "fea.strength",
            subject: "LMP-0001",
            result: #{
              milestone: "build",
              check: "fea.strength",
              subject: "LMP-0001",
              status: "unknown",
              reason: "fea.not_converged",
              message: "the solve did not converge",
            },
          }
        ],
        outcome: #{
          credit: "waived",
          evaluation: #{
            milestone: "release",
            check: "requirements_met",
            subject: "REQ-004",
            status: "unknown",
            reason: "fea.not_converged",
            message: "safety factor not measured: the solve did not converge",
          },
          waiver_reason: "a bench test of the base held 2 kg",
        },
      },
      #{
        id: "REQ-007",
        requirement: #{
          text: "The head weighs at most 65 g",
          priority: "must",
          quantity: "mass",
          limit: #{ max: 65, unit: "g" },
        },
        pairs: #[
          #{
            check: "mass_target",
            subject: "LMP-0004",
            result: #{
              milestone: "build",
              check: "mass_target",
              subject: "LMP-0004",
              status: "pass",
              basis: "generic",
              measured: #{ quantity: "mass", value: 60, unit: "g" },
              limit: #{
                quantity: "mass",
                comparison: "within",
                lower: 54,
                upper: 66,
                unit: "g",
              },
              message: "60 g, within 10 % of the 60 g target",
            },
          }
        ],
        outcome: #{
          credit: "credited",
          evaluation: #{
            milestone: "release",
            check: "requirements_met",
            subject: "REQ-007",
            status: "pass",
            measured: #{ quantity: "mass", value: 60, unit: "g" },
            message: "measured, met: 60 g against at most 65 g",
          },
        },
      },
      #{
        id: "REQ-101",
        requirement: #{
          text: "The head weighs at most 50 g",
          priority: "must",
          quantity: "mass",
          limit: #{ max: 50, unit: "g" },
        },
        pairs: #[
          #{
            check: "mass_target",
            subject: "LMP-0004",
            result: #{
              milestone: "build",
              check: "mass_target",
              subject: "LMP-0004",
              status: "pass",
              basis: "generic",
              measured: #{ quantity: "mass", value: 60, unit: "g" },
              limit: #{
                quantity: "mass",
                comparison: "within",
                lower: 54,
                upper: 66,
                unit: "g",
              },
              message: "60 g, within 10 % of the 60 g target",
            },
          }
        ],
        outcome: #{
          credit: "not_credited",
          evaluation: #{
            milestone: "release",
            check: "requirements_met",
            subject: "REQ-101",
            status: "fail",
            measured: #{ quantity: "mass", value: 60, unit: "g" },
            message: "measured, not met: 60 g against at most 50 g",
          },
        },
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
        id: "REQ-101",
        requirement: #{
          text: "The head weighs at most 50 g",
          priority: "must",
          quantity: "mass",
          limit: #{ max: 50, unit: "g" },
        },
        pairs: #[#{ check: "mass_target", subject: "LMP-0004", result: null }],
        outcome: #{
          credit: "unknown",
          reason: "serve.not_built",
          message: "version 0.1.0 has no kept build",
        },
      }
    ],
  }
);
