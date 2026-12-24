// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The body of GET /api/diff/<A>-<B> (design-v8.8-m6 §M6.1 Compare; bead bhn-bn3w.9.31): the entity diff of two
// saved versions merged with the kernel's per-part geometry diff over their kept builds' STEP files. The entity
// diff is version/diff's and each geometry row model/diff's, never a copy; only the unknown row is the compare's
// own, because its reasons include a build with no STEP, which model.diff never meets.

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
        `serve/diff.schema.json` (version `0.1.0`) is provisional and new (design-v8.8-m6 §M6.1 Compare; bead `bhn-bn3w.9.31`). Its root, `ServeCompare`, is the body of `GET /api/diff/<A>-<B>`: `a` and `b`, each a saved version with its version commit and its kept build's commit or null; `entities`, `version.diff`'s payload from A to B (`version/diff`'s `VersionDiffPayload`); `parts`, one geometry row per part in either version by part number, at most 10,000, each one of `model/diff`'s unchanged, exact, approximate, added or removed and error rows or a `CompareUnknownRow`; `budget_s`, the budget in force; and `complete`. A `CompareUnknownRow` is `unknown` with its reason, `diff.budget_exceeded`, `diff.no_geometry` (a side has no kept build or its build has no STEP for the part) or `diff.provider_failed`, and a message: a part with no answer is never unchanged. `complete` is false exactly when a row is approximate, unknown or an error. Migration note: none, because the contract is new.
        """,
    }
  ]
)
namespace Serve.Diff;

/** Provisional: the body of GET /api/diff/<A>-<B>, the compare of two saved versions (design-v8.8-m6 §M6.1 Compare). entities is version.diff's entity diff from a to b. parts merges it with the kernel's per-part exact partition over the STEP files of the two kept builds, run under input.budget_s: one row per part in either version, ordered by part number. A part whose STEP data sections hash equal is unchanged by hash; a changed part gives its shared, A-only and B-only volumes. A part whose comparison exceeds the budget, or whose side has no kept build or no STEP, reads unknown with its reason: a missing answer is never shown as unchanged. complete is false exactly when a row is approximate, unknown or an error. The result measures and holds no verdict. The object is closed */
@summary("ServeCompare")
@id("https://benchhand.dev/contracts/serve/diff.schema.json")
@extension("x-version", "0.1.0")
@extension("x-status", "provisional")
@extension("x-route", "GET /api/diff/<A>-<B>")
@extension(
  "if",
  #{
    properties: #{
      parts: #{
        contains: #{
          anyOf: #[
            #{
              required: #["method"],
              properties: #{ method: #{ `const`: "approximate" } },
            },
            #{ properties: #{ state: #{ `enum`: #["unknown", "error"] } } }
          ],
        },
      },
    },
  }
)
@extension("then", #{ properties: #{ complete: #{ `const`: false } } })
@extension("else", #{ properties: #{ complete: #{ `const`: true } } })
model ServeCompare {
  /** The earlier version */
  a: CompareSide;

  /** The later version */
  b: CompareSide;

  /** The entity diff from a to b, as version.diff gives it */
  entities: Version.Diff.VersionDiffPayload;

  /** One geometry row per part in either version, ordered by part number, at most 10,000 */
  @maxItems(10000)
  parts: CompareRow[];

  /** The budget in force for the exact partition, in seconds, at most kernel.diff_time_budget_s's ceiling of 480 */
  @minValue(0)
  @maxValue(480)
  budget_s: float64;

  /** false when any row is approximate, unknown or an error, and true otherwise */
  complete: boolean;
}

/** A side of the compare: a saved version, its version commit, and its kept build's commit, or null when the version has no kept build, so that every part of it with geometry to compare reads unknown with diff.no_geometry */
model CompareSide {
  version: Store.Manifest.ManifestSemver;
  version_commit: Store.Manifest.CommitId;
  build_commit: Store.Manifest.CommitId | null;
}

/** One part's geometry row: one of model/diff's rows that give an answer or an error, or a CompareUnknownRow. model/diff's own unknown row isn't one: its reasons are the compare's under their finding codes */
@oneOf
union CompareRow {
  Models.Diff.DiffUnchangedRow,
  Models.Diff.DiffExactRow,
  Models.Diff.DiffApproximateRow,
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
      from: #{
        version: "0.1.0",
        version_commit: "2222222222222222222222222222222222222222",
      },
      to: #{
        version: "0.2.0",
        version_commit: "4444444444444444444444444444444444444444",
      },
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
    entities: #{
      from: #{
        version: "0.1.0",
        version_commit: "2222222222222222222222222222222222222222",
      },
      to: #{
        version: "0.2.0",
        version_commit: "4444444444444444444444444444444444444444",
      },
      changes: #[],
      machines: #[],
      reasons: #[],
      bump: null,
    },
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
