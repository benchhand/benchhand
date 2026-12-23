// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// One check result, the shape every check returns, a process plugin's check included (design-v8.3 §§2 Check
// results, 6; RC-2, RP-4; constitution V; bead bhn-yxm1r.3). Matching results against the expected
// (check, subject) pairs, check.not_run and check.duplicate, is the build's (M3.2), not the schema's.

import "@typespec/json-schema";
import "../common/finding.tsp";
import "../common/quantity.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/process/check-result/")
@extension(
  "x-history",
  #[
    #{
      version: "0.1.0",
      note: """
        `process/check-result.schema.json` (version `0.1.0`) is provisional and new. Its root, `CheckResult`, is one check's result on one subject, the shape every check returns, a process plugin's included (design-v8.3 §§2 Check results and 6; bead `bhn-yxm1r.3`): `milestone` (`save`, `build` or `release`), `check`, `subject`, `status` (`pass`, `fail`, `warn`, `unknown` or `not_applicable`) and `message` are required, and `basis` (`machine`, `calibrated` or `generic`), `reason` (a finding code), `measured` (`{quantity, value, unit}`) and `report` are optional. `not_applicable` needs a `reason`. Matching results against the expected pairs is the build's (M3.2). Migration note: none, because the contract is new.
        """,
    }
  ]
)
namespace Process.CheckResult;

/** Provisional: one check's result on one subject. not_applicable needs a reason. The object is closed (design-v8.3 §2 Check results) */
@summary("CheckResult")
@id("https://benchhand.dev/contracts/process/check-result.schema.json")
@extension("x-version", "0.1.0")
@extension("x-status", "provisional")
@extension("if", #{ properties: #{ status: #{ `const`: "not_applicable" } } })
@extension("then", #{ required: #["reason"] })
model CheckResult {
  milestone: CheckResultMilestone;

  /** The check id, such as mass_target or fdm.enclosure */
  @pattern("^[a-z][a-z0-9_]*(\\.[a-z][a-z0-9_]*)?$")
  check: string;

  /** What the check ran on, such as a part number or a scene pair */
  @minLength(1)
  subject: string;

  status: CheckResultStatus;
  basis?: CheckResultBasis;

  /** The code that says why, such as wall.sampled, process.unsupported or check.not_run; required for not_applicable */
  reason?: Common.Finding.FindingCode;

  measured?: CheckResultMeasured;

  /** What the report shows for this result */
  @minLength(1)
  message: string;

  /** The check's own detail for the report section */
  report?: Record<unknown>;
}

/** The milestone whose checks the result belongs to */
union CheckResultMilestone {
  "save",
  "build",
  "release",
}

/** A result's status: pass, fail, warn, unknown or not_applicable. An aggregate over passes and unknowns is never pass (constitution V) */
union CheckResultStatus {
  "pass",
  "fail",
  "warn",
  "unknown",
  "not_applicable",
}

/** Where a limit came from: the machine's field, its calibration, or a stated generic rule */
union CheckResultBasis {
  "machine",
  "calibrated",
  "generic",
}

/** The scalar quantity a check establishes, with its value and unit, such as a part's mass (design-v8.3 §2 Requirements) */
model CheckResultMeasured {
  /** The quantity's name, as a requirement's quantity names it, such as mass */
  @pattern("^[a-z][a-z0-9_]*$")
  quantity: string;

  value: float64;
  unit: Common.Quantity.units;
}

@@example(
  CheckResult,
  #{
    milestone: "build",
    check: "mass_target",
    subject: "LMP-0004",
    status: "pass",
    measured: #{ quantity: "mass", value: 58.2, unit: "g" },
    message: "58.2 g, within 10 % of the 60 g target",
  }
);
