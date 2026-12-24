// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The body of GET /api/diff/<A>-<B> (design-v8.8-m6 §M6.1 Compare; bead bhn-bn3w.9.31): the entity diff of two
// saved versions merged with the kernel's per-part geometry diff over their kept builds' STEP files. The sides are
// version/diff's saved side, the entity diff is version/diff's payload without its own sides, and each geometry row
// is model/diff's, never a copy; only the unknown row is the compare's own, because its reasons include a build with
// no STEP, which model.diff never meets.

import "@typespec/json-schema";
import "../model/diff.tsp";
import "../project/shared.tsp";
import "../store/manifest.tsp";
import "../version/diff.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/serve/diff/")
@extension(
  "x-history",
  #[
    #{
      version: "0.1.0",
      note: """
        `serve/diff.schema.json` (version `0.1.0`) is provisional and new (design-v8.8-m6 §M6.1 Compare; bead `bhn-bn3w.9.31`). Its root, `ServeCompare`, is the body of `GET /api/diff/<A>-<B>`: `a` and `b`, the only version identities of the body, each `version/diff`'s `SavedDiffSide`, a saved version and its version commit, never `@working`, with its kept build's commit or null; `entities`, `version.diff`'s payload from A to B (`version/diff`'s `VersionDiffPayload`) without its own `from` and `to`, so the entity diff can't name other sides than the geometry; `parts`, one geometry row per part in either saved tree by part number, at most 10,000, each one of `model/diff`'s unchanged, exact, added or removed and error rows or a `CompareUnknownRow`; `budget_s`, the budget in force; and `complete`. A `CompareUnknownRow` is `unknown` with its reason, `diff.budget_exceeded` (the budget ran out before or during the part's exact partition), `diff.no_geometry` (a side has no kept build or its build has no STEP for the part) or `diff.provider_failed`, and a message: a part with no answer is never unchanged. `model/diff`'s approximate row, its fallback when the budget didn't reach a part, is no row of this route: such a part reads `unknown` with `diff.budget_exceeded`. When either side has no kept build no comparison ran, so every row is `added`, `removed` or `unknown` with `diff.no_geometry`. `complete` is false exactly when a row is unknown or an error. Migration note: none, because the contract is new.
        """,
    }
  ]
)
namespace Serve.Diff;

/** Provisional: the body of GET /api/diff/<A>-<B>, the compare of two saved versions (design-v8.8-m6 §M6.1 Compare). a and b are the body's only version identities, each a saved version, never `@working`, with its kept build or null. entities is version.diff's entity diff from a to b, without its own sides. parts merges it with the kernel's per-part exact partition over the STEP files of the two kept builds, run under input.budget_s: the producer accounts for every part of the two saved trees, one row per part in either, ordered by part number. A part whose STEP data sections hash equal is unchanged by hash; a changed part gives its shared, A-only and B-only volumes. A part whose comparison exceeds the budget reads unknown with diff.budget_exceeded, never model.diff's approximate fallback, and a part whose side has no kept build or no STEP reads unknown with diff.no_geometry: a missing answer is never shown as unchanged. With either build null no comparison ran, so every row is added, removed or unknown with diff.no_geometry. complete is false exactly when a row is unknown or an error. The result measures and holds no verdict. The object is closed */
@summary("ServeCompare")
@id("https://benchhand.dev/contracts/serve/diff.schema.json")
@extension("x-version", "0.1.0")
@extension("x-status", "provisional")
@extension("x-route", "GET /api/diff/<A>-<B>")
@extension(
  "allOf",
  #[
    #{
      `if`: #{
        properties: #{
          parts: #{
            contains: #{
              properties: #{ state: #{ `enum`: #["unknown", "error"] } },
            },
          },
        },
      },
      then: #{ properties: #{ complete: #{ `const`: false } } },
      `else`: #{ properties: #{ complete: #{ `const`: true } } },
    },
    #{
      `if`: #{
        anyOf: #[
          #{
            properties: #{
              a: #{ properties: #{ build_commit: #{ type: "null" } } },
            },
          },
          #{
            properties: #{
              b: #{ properties: #{ build_commit: #{ type: "null" } } },
            },
          }
        ],
      },
      then: #{
        properties: #{
          parts: #{
            items: #{
              anyOf: #[
                #{
                  properties: #{ state: #{ `enum`: #["added", "removed"] } },
                },
                #{
                  properties: #{
                    state: #{ `const`: "unknown" },
                    reason: #{ `const`: "diff.no_geometry" },
                  },
                }
              ],
            },
          },
        },
      },
    }
  ]
)
model ServeCompare {
  /** The earlier version */
  a: CompareSide;

  /** The later version */
  b: CompareSide;

  /** The entity diff from a to b, as version.diff gives it, without its own sides: a and b are the sides */
  entities: CompareEntities;

  /** One geometry row per part in either saved tree, ordered by part number, at most 10,000 */
  @maxItems(10000)
  parts: CompareRow[];

  /** The budget in force for the exact partition, in seconds, at most kernel.diff_time_budget_s's ceiling of 480 */
  @minValue(0)
  @maxValue(480)
  budget_s: float64;

  /** false when any row is unknown or an error, and true otherwise */
  complete: boolean;
}

/** A side of the compare: a saved version and its version commit, as version/diff's SavedDiffSide, never `@working`, and its kept build's commit, or null when the version has no kept build, so that every part of it with geometry to compare reads unknown with diff.no_geometry */
model CompareSide {
  ...Version.Diff.SavedDiffSide;
  build_commit: Store.Manifest.CommitId | null;
}

/** version.diff's payload from a to b without its from and to: the compare's a and b are its sides, so the entity diff and the geometry rows can't be of different versions */
model CompareEntities {
  ...OmitProperties<Version.Diff.VersionDiffPayload, "from" | "to">;
}

/** One part's geometry row: one of model/diff's rows that give an exact answer or an error, or a CompareUnknownRow. model/diff's approximate row isn't one, because a part the budget didn't reach reads unknown with diff.budget_exceeded, and its unknown row isn't one, because its reasons are the compare's under their finding codes */
@oneOf
union CompareRow {
  Models.Diff.DiffUnchangedRow,
  Models.Diff.DiffExactRow,
  Models.Diff.DiffPresenceRow,
  Models.Diff.DiffErrorRow,
  CompareUnknownRow,
}

/** A part with no geometry answer, never read as unchanged: diff.budget_exceeded when the budget ran out before or during its comparison, diff.no_geometry when a side has no kept build or its build has no STEP for the part, diff.provider_failed when the kernel provider died or missed its deadline */
model CompareUnknownRow {
  pn: global.Project.Shared.ProjectPartNumber;
  state: "unknown";
  method: "unknown";
  reason: CompareUnknownReason;

  /** Why, in words, of 1 to 4,000 characters */
  @minLength(1)
  @maxLength(4000)
  message: string;
}

/** Why a part has no geometry answer */
union CompareUnknownReason {
  "diff.budget_exceeded",
  "diff.no_geometry",
  "diff.provider_failed",
}

@@example(
  ServeCompare,
  #{
    a: #{
      version: "0.1.0",
      version_commit: "2222222222222222222222222222222222222222",
      build_commit: "3333333333333333333333333333333333333333",
    },
    b: #{
      version: "0.2.0",
      version_commit: "4444444444444444444444444444444444444444",
      build_commit: "5555555555555555555555555555555555555555",
    },
    entities: #{
      changes: #[
        #{
          kind: "parameter",
          key: "LMP-0004/wall",
          field: "value",
          `op`: "changed",
          before: 1.6,
          after: 2,
          reasons: #[
            #{
              code: "semver.parameter_changed",
              bump: "minor",
              subject: "LMP-0004/wall",
            }
          ],
        }
      ],
      machines: #[],
      reasons: #[
        #{
          code: "semver.parameter_changed",
          bump: "minor",
          subject: "LMP-0004/wall",
        }
      ],
      bump: "minor",
    },
    parts: #[
      #{ pn: "LMP-0001", state: "unchanged", method: "hash" },
      #{
        pn: "LMP-0004",
        state: "changed",
        method: "exact",
        shared_mm3: 18250.5,
        a_only_mm3: 0.0,
        b_only_mm3: 2410.25,
      }
    ],
    budget_s: 25.0,
    complete: true,
  }
);
@@example(
  ServeCompare,
  #{
    a: #{
      version: "0.1.0",
      version_commit: "2222222222222222222222222222222222222222",
      build_commit: "3333333333333333333333333333333333333333",
    },
    b: #{
      version: "0.2.0",
      version_commit: "4444444444444444444444444444444444444444",
      build_commit: null,
    },
    entities: #{ changes: #[], machines: #[], reasons: #[], bump: null },
    parts: #[
      #{
        pn: "LMP-0001",
        state: "unknown",
        method: "unknown",
        reason: "diff.no_geometry",
        message: "version 0.2.0 has no kept build",
      },
      #{
        pn: "LMP-0004",
        state: "unknown",
        method: "unknown",
        reason: "diff.no_geometry",
        message: "version 0.2.0 has no kept build",
      }
    ],
    budget_s: 0.0,
    complete: false,
  }
);
@@example(
  CompareUnknownRow,
  #{
    pn: "LMP-0004",
    state: "unknown",
    method: "unknown",
    reason: "diff.budget_exceeded",
    message: "the 0 s budget ran out before LMP-0004's exact partition",
  }
);
