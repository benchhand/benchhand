// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The body of GET /api/checks/<V> (design-v8.8-m6 §M6.1; bead bhn-bn3w.9.31): the checks.json of a version's kept
// build, with its counts. The results are store/checks', so each keeps its status, measured value, basis,
// reason and report detail, never a copy.

import "@typespec/json-schema";
import "../store/checks.tsp";
import "../store/manifest.tsp";
import "./shared.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/serve/checks/")
@extension(
  "x-history",
  #[
    #{
      version: "0.1.0",
      note: """
        `serve/checks.schema.json` (version `0.1.0`) is provisional and new (design-v8.8-m6 §M6.1; bead `bhn-bn3w.9.31`). Its root, `ServeChecks`, is the body of `GET /api/checks/<V>`: `version`, `build`, the kept build with the counts of its results (`serve/shared`'s `ServeBuild`), and `checks`, the build's `checks.json` as `store/checks`' `BuildChecks` holds it. A version with no kept build is `serve/error`'s 404, never a body with no results. Migration note: none, because the contract is new.
        """,
    }
  ]
)
namespace Serve.Checks;

/** Provisional: the body of GET /api/checks/<V>, the check results of the version's kept build (design-v8.8-m6 §M6.1). checks is the build's checks.json, one result per expected pair after matching, so a pair with no result reads unknown with its reason, never pass. build.counts counts those results. A version with no kept build is serve/error's 404 with serve.not_built, never a body with no results. The object is closed */
@summary("ServeChecks")
@id("https://benchhand.dev/contracts/serve/checks.schema.json")
@extension("x-version", "0.1.0")
@extension("x-status", "provisional")
@extension("x-route", "GET /api/checks/<V>")
model ServeChecks {
  version: Store.Manifest.ManifestSemver;
  build: Serve.Shared.ServeBuild;
  checks: Store.Checks.BuildChecks;
}

@@example(
  ServeChecks,
  #{
    version: "0.2.0",
    build: #{
      build_commit: "5555555555555555555555555555555555555555",
      counts: #{ pass: 1, fail: 0, warn: 0, `unknown`: 1, not_applicable: 0 },
    },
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
          measured: #{ quantity: "mass", value: 58.2, unit: "g" },
          message: "58.2 g, within 10 % of the 60 g target",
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
