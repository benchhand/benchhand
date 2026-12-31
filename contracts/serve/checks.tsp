// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The body of GET /api/checks/<V> (design-v8.8-m6 §M6.1; bead bhn-bn3w.9.31): the checks.json of a version's kept
// build. The results are store/checks', so each keeps its status, measured value, typed limit, basis, reason and report
// detail, never a copy. The body holds no counts: the rows are the only evidence, so the page derives its summary from them.

import "@typespec/json-schema";
import "../store/checks.tsp";
import "../store/manifest.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/serve/checks/")
@extension(
  "x-history",
  #[
    #{
      version: "0.2.0",
      note: """
        `serve/checks.schema.json` moves from 0.1.0 to 0.2.0 (design-v8.8 §M6.1; bead `bhn-5p7ka`). Each result in `checks` may now carry `limit`, `process/check-result` 0.3.0's typed limit, beside its `measured`: the `quantity`, the `comparison` (`at_least`, `at_most` or `within`), the bound in `value`, or `lower` and `upper` for `within`, and its `unit`. The route carries both as the build's `checks.json` holds them, unchanged. A result whose check judged no limit has none, and the route derives none from its message. The status stays the check's. Migration note: none for a reader that ignores it; a result without `limit` reads as before.
        """,
    },
    #{
      version: "0.1.0",
      note: """
        `serve/checks.schema.json` (version `0.1.0`) is provisional and new (design-v8.8-m6 §M6.1; bead `bhn-bn3w.9.31`). Its root, `ServeChecks`, is the body of `GET /api/checks/<V>`: `version`, `build_commit`, the version's kept build, and `checks`, the build's `checks.json` as `store/checks`' `BuildChecks` holds it. The body holds no counts, so no summary can contradict the rows: the page derives its summary from `checks`, and the counts are `serve/versions`'. Each result carries what `process/check-result` holds, its `status`, `basis`, `reason`, `measured` and the check's own `report` detail, and no typed limit or findings list, which no v8 check result has. A version with no kept build is `serve/error`'s 404, never a body with no results. Migration note: none, because the contract is new.
        """,
    }
  ]
)
namespace Serve.Checks;

/** Provisional: the body of GET /api/checks/<V>, the check results of the version's kept build (design-v8.8-m6 §M6.1). checks is the build's checks.json, one result per expected pair after matching, so a pair with no result reads unknown with its reason, never pass. The body holds no counts: the rows are the only evidence, so a summary is derived from them, and the per-version counts are serve/versions'. Each result has its status, basis, reason, measured value, the typed limit its check judged that value by, and the check's own report detail, as process/check-result holds them, unchanged; a result whose check judged no limit has none, and a findings list is not in a v8 check result, so the route gives none. A version with no kept build is serve/error's 404 with serve.not_built, never a body with no results. The object is closed */
@summary("ServeChecks")
@id("https://benchhand.dev/contracts/serve/checks.schema.json")
@extension("x-version", "0.2.0")
@extension("x-status", "provisional")
@extension("x-route", "GET /api/checks/<V>")
model ServeChecks {
  version: Store.Manifest.ManifestSemver;

  /** The version's kept build, whose checks.json this is */
  build_commit: Store.Manifest.CommitId;

  checks: Store.Checks.BuildChecks;
}

@@example(
  ServeChecks,
  #{
    version: "0.2.0",
    build_commit: "5555555555555555555555555555555555555555",
    checks: #{
      format: "benchhand.checks/1",
      version_commit: "4444444444444444444444444444444444444444",
      checks: #[
        #{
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
        #{
          milestone: "build",
          check: "readback",
          subject: "LMP-0004",
          status: "unknown",
          reason: "check.not_run",
          message: "no result for readback on LMP-0004",
        }
      ],
    },
  }
);
