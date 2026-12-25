// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// A build's checks.json, in its job directory (design-v8.7 §§2 Check results, 3 Build tree, 5 Build; M3.7, bead
// bhn-ni4ib.8): one result for each pair of the build's expected set, after matching. A check result is
// process/check-result's, never a copy. The format field is the record's format dispatch key [C-40].

import "@typespec/json-schema";
import "../process/check-result.tsp";
import "../project/part.tsp";
import "../project/shared.tsp";
import "./manifest.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/store/checks/")
@extension(
  "x-history",
  #[
    #{
      version: "0.2.0",
      note: """
        `store/checks.schema.json` 0.2.0 adds the optional `declared_mass` to `BuildChecks`, each a closed `BuildDeclaredMass` (design-v8.8 M6.9c; bead `bhn-vxfcy`): the `part`, its `declared` mass as its `part.toml` declares it, `project/part`'s `PartDeclaredMass` with its `source`, and `mass_g`, the grams above 0 the motion cases sent it at. A build lists each part once, however many motion cases it ran, and each judged `motion.hold` result names the parts it rests on by part number in its report's `declared_mass`, in place of a copy of every row in every result, which could push a large scene's `checks.json` past the 64 MiB its evidence reader reads. The change is minor, because the field is optional. Migration note: none for a reader of this version, since a `0.1.0` file holds no `declared_mass` and the field is optional. A writer's `checks.json` has two layouts. Until this version a `motion.hold` result's report carried each declared mass inline, as objects. Now it names the parts by part number in `declared_mass`, and the document holds the rows. A reader of the old layout that expects objects in the report reads strings, and a strict `0.1.0` reader refuses the new root property. A build that would write a document past 64 MiB fails with `build.checks_too_large`; nothing is cut.
        """,
    },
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
@extension("x-version", "0.2.0")
@extension("x-status", "provisional")
model BuildChecks {
  format: "benchhand.checks/1";

  /** The version commit V the build read */
  version_commit: Store.Manifest.CommitId;

  /** One result per expected pair, in the expected set's order, at most 100,000 */
  @maxItems(100000)
  checks: Process.CheckResult.CheckResult[];

  /** Each part the motion cases ran at the mass its part.toml declares, once per build, in part-number order. A judged motion.hold result names the parts it rests on by part number in its report's declared_mass, each listed here (design-v8.8 M6.9c) */
  @maxItems(100000)
  declared_mass?: BuildDeclaredMass[];
}

/** One part the motion cases ran at its declared mass. The object is closed */
model BuildDeclaredMass {
  part: Project.Shared.ProjectPartNumber;

  /** The mass and its source, as the version's part.toml declares them */
  declared: Project.Part.PartDeclaredMass;

  /** The mass in grams the motion cases sent the part at */
  @minValueExclusive(0)
  mass_g: float64;
}

@@example(
  BuildDeclaredMass,
  #{
    part: "LMP-0004",
    declared: #{
      value: #{ value: 42.5, units: "g" },
      source: "slicer export, PLA draft profile 17",
    },
    mass_g: 42.5,
  }
);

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
