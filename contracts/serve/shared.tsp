// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The definitions the serve read API's route bodies share (design-v8.8-m6 §M6.1; bead bhn-bn3w.9.31): a
// version's kept build and its check counts. A definitions-only contract, so each route refers to one file.

import "@typespec/json-schema";
import "../store/manifest.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/serve/shared/")
@extension(
  "x-history",
  #[
    #{
      version: "0.1.0",
      note: """
        `serve/shared.schema.json` (version `0.1.0`) is provisional and new, a definitions-only contract of what the `serve` read API's route bodies share (design-v8.8-m6 §M6.1; bead `bhn-bn3w.9.31`): `ServeBuild`, a version's kept build by its build commit with the counts of its `checks.json`, and `ServeCheckCounts`, one count per check status. Migration note: none, because the contract is new.
        """,
    }
  ]
)
namespace Serve.Shared;

/** Provisional: the definitions the serve read API's route bodies share. A definitions-only contract */
@summary("ServeShared")
@id("https://benchhand.dev/contracts/serve/shared.schema.json")
@extension("x-version", "0.1.0")
@extension("x-status", "provisional")
union ServeShared {
  unknown,
}

/** A version's kept build: the build commit <P>/builds/<V> names, whose parent is the version commit, and the counts of the build's checks.json (design-v8.7 §3 Build tree) */
model ServeBuild {
  build_commit: Store.Manifest.CommitId;
  counts: ServeCheckCounts;
}

/** How many of a build's check results have each status. They count results, and no count is a verdict: a build whose results are all pass or unknown hasn't passed (constitution V) */
model ServeCheckCounts {
  @minValue(0)
  pass: int32;

  @minValue(0)
  fail: int32;

  @minValue(0)
  warn: int32;

  @minValue(0)
  `unknown`: int32;

  @minValue(0)
  not_applicable: int32;
}

@@example(
  ServeBuild,
  #{
    build_commit: "5555555555555555555555555555555555555555",
    counts: #{ pass: 41, fail: 1, warn: 2, `unknown`: 3, not_applicable: 4 },
  }
);
@@example(
  ServeCheckCounts,
  #{ pass: 0, fail: 0, warn: 0, `unknown`: 0, not_applicable: 0 }
);
@@example(
  ServeShared,
  #{
    build_commit: "5555555555555555555555555555555555555555",
    counts: #{ pass: 41, fail: 1, warn: 2, `unknown`: 3, not_applicable: 4 },
  }
);
