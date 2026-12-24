// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// A build's checks.json, in its job directory (design-v8.7 §§2 Check results, 3 Build tree, 5 Build; M3.7, bead
// bhn-ni4ib.8): one result for each pair of the build's expected set, after matching. A check result is
// process/check-result's, never a copy. The format field is the record's format dispatch key [C-40].

import "@typespec/json-schema";
import "../process/check-result.tsp";
import "./manifest.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/store/checks/")
@extension(
  "x-history",
  #[
    #{
      version: "0.1.0",
      note: """
        `store/checks.schema.json` (version `0.1.0`) is provisional and new. Its root, `BuildChecks`, is a build's `checks.json` in its job directory (design-v8.7 §§2, 3 Build tree, 5 Build; M3.7, bead `bhn-ni4ib.8`). It holds `format` (`benchhand.checks/1`, the format dispatch key [C-40]), `version_commit`, the commit the build read, and `checks`, one `process/check-result` `CheckResult` for each pair of the build's expected set, in the expected set's order, after matching: a pair with no result reads `unknown` with its reason, never `pass`. Migration note: none, because the contract is new.
        """,
    }
  ]
)
namespace Store.Checks;

/** Provisional: the check results of one build, one per expected pair, matched. The object is closed (design-v8.7 §§2, 3) */
@summary("BuildChecks")
@id("https://benchhand.dev/contracts/store/checks.schema.json")
@extension("x-version", "0.1.0")
@extension("x-status", "provisional")
model BuildChecks {
  format: "benchhand.checks/1";

  /** The version commit V the build read */
  version_commit: Store.Manifest.CommitId;

  /** One result per expected pair, in the expected set's order, at most 100,000 */
  @maxItems(100000)
  checks: Process.CheckResult.CheckResult[];
}

@@example(
  BuildChecks,
  #{
    format: "benchhand.checks/1",
    version_commit: "3f2a9c1d8e7b6a5f4e3d2c1b0a9f8e7d6c5b4a39",
    checks: #[
      #{
        milestone: "build",
        check: "readback",
        subject: "LMP-0001",
        status: "unknown",
        reason: "check.not_run",
        message: "no result for readback on LMP-0001",
      },
      #{
        milestone: "release",
        check: "outputs_present",
        subject: "project",
        status: "fail",
        reason: "output.missing",
        message: "7 of 8 planned outputs have no bytes, such as step/product.step",
        report: #{ missing: #["step/product.step"] },
      }
    ],
  }
);
