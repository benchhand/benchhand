// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// One check result, the shape every check returns, a process plugin's check included (design-v8.3 §§2 Check
// results, 6; RC-2, RP-4; constitution V; bead bhn-yxm1r.3). Matching results against the expected
// (check, subject) pairs, check.not_run and check.duplicate, is the build's (M3.2), not the schema's.

import "@typespec/json-schema";
import "../common/finding.tsp";
import "../common/quantity.tsp";
import "../jobs/job.tsp";
import "../store/manifest.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("${ID_PREFIX}process/check-result/")
@extension(
  "x-history",
  #[
    #{
      version: "0.4.0",
      note: """
        `process/check-result.schema.json` moves from 0.3.1 to 0.4.0 (bead `bhn-2nzqh`; result cache design, beads `bhn-kagsv` and `bhn-f01qs`). `CheckResult` gains the optional `source`, `reused` alone, and `reused_from`, a closed `CheckResultReusedFrom`, which come together, so a row that says it was reused can't lose its provenance: the saved `version`, its `version_commit` and the build `job` whose kernel or solver output the result was judged from, when that output came from the result cache (`store/result-cache-entry`) instead of a run in this build. The check still judged it again, with the current record, so its status, reason, measured value and message are what a fresh run's would be; `source` and `reused_from` are a mark, not a finding. A row without them reads as run in its build, so the build receipt's `reused_results` (`store/receipt` 0.5.0) is what a release checks. No build sets it yet. Migration note: none for a reader that ignores it; a result without it was judged from output of its own build.
        """,
    },
    #{
      version: "0.3.1",
      note: """
        `process/check-result.schema.json` 0.3.1 changes one example's text only (bead `bhn-b8h6v`): the `fdm.min_feature` example's `message` is worded for a person, naming what was measured and what to do. No key, type or bound changes.
        Migration note: none.
        """,
    },
    #{
      version: "0.3.0",
      note: """
        `process/check-result.schema.json` moves from 0.2.0 to 0.3.0 (design-v8.8 M6.1; bead `bhn-5p7ka`). `CheckResult` gains the optional `limit`, a closed `CheckResultLimit`: the limit the check compared its `measured` value with, as `quantity`, `comparison` (`at_least`, `at_most` or `within`) and `unit`, with `value` for `at_least` and `at_most` and the closed `lower` and `upper` for `within`, which an `if`, `then` and `else` on `comparison` enforce. `dependentRequired` asks a result with `limit` for `measured`. Only a check that judges a measured value against a limit sets it, from the limit it judged by, never from its message, and the status stays the check's: no reader takes a second verdict from it. `mass_target` gives `within` its target plus or minus its tolerance, `fdm.min_feature` gives the wall limit it judged its sampled minimum by, and now sets `measured` to that minimum as `wall_thickness` in mm, `fea.strength`'s fail gives a safety factor of `at_least` 1, and `motion.hold` gives the limit of the one drift requirement that bounds its subject, none when several or none do. The generated Python model and the TypeScript types leave out the `if`, `then`, `else` and `dependentRequired`; the published schema and the Ajv validator check them. Migration note: none for a reader that ignores it; a writer may leave it out, and a result without it reads as before.
        """,
    },
    #{
      version: "0.2.0",
      note: """
        `process/check-result.schema.json` moves from 0.1.0 to 0.2.0 (PR #1440 delta review, P0; bead `bhn-isgpj`). `CheckResultMeasured` gains the optional `exact`, the measured value as an exact fraction string, `<numerator>/<denominator>` in lowest terms or an integer, at most 2,048 characters. `value` stays the float the report shows; a reader that compares the value with a limit, such as the release gate's requirement criterion, compares `exact` when it is present, so a value rounded onto a limit is never taken for one on it. `mass_target` gives it. A result whose `exact` doesn't round to its `value` can't be judged against a limit. Migration note: none for a reader that ignores it; a writer may leave it out, and a result without it is judged by `value` as before.
        """,
    },
    #{
      version: "0.1.0",
      note: """
        `process/check-result.schema.json` (version `0.1.0`) is provisional and new. Its root, `CheckResult`, is one check's result on one subject, the shape every check returns, a process plugin's included (design-v8.3 §§2 Check results and 6; bead `bhn-yxm1r.3`): `milestone` (`save`, `build` or `release`), `check`, `subject`, `status` (`pass`, `fail`, `warn`, `unknown` or `not_applicable`) and `message` are required, and `basis` (`machine`, `calibrated` or `generic`), `reason` (a finding code), `measured` (`{quantity, value, unit}`) and `report` are optional. `not_applicable` needs a `reason`. Matching results against the expected pairs is the build's (M3.2). Migration note: none, because the contract is new.
        """,
    }
  ]
)
namespace Process.CheckResult;

/** Provisional: one check's result on one subject. not_applicable needs a reason, and a limit needs the measured value it bounds. The object is closed (design-v8.3 §2 Check results) */
@summary("CheckResult")
@id("${ID_PREFIX}process/check-result.schema.json")
@extension("x-version", "0.4.0")
@extension("x-status", "provisional")
@extension("if", #{ properties: #{ status: #{ `const`: "not_applicable" } } })
@extension("then", #{ required: #["reason"] })
@extension(
  "dependentRequired",
  #{ limit: #["measured"], source: #["reused_from"], reused_from: #["source"] }
)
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
  limit?: CheckResultLimit;

  /** What the report shows for this result */
  @minLength(1)
  message: string;

  /** The check's own detail for the report section */
  report?: Record<unknown>;

  /** reused when the result cache gave the kernel or solver output this result was judged from, instead of a run in this build; it and reused_from come together. Absent, this build ran it. A reused result is also listed in its build receipt's reused_results, which a release reads */
  source?: "reused";

  /** The build whose kernel or solver output this result was judged from, when source is reused; it and source come together. The check judged it again with the current record */
  reused_from?: CheckResultReusedFrom;
}

/** Where reused output came from: the saved version, its commit and the build job that ran it and stored it in the result cache (store/result-cache-entry). The object is closed */
model CheckResultReusedFrom {
  /** The saved version that build read, such as 0.9.1 */
  version: Store.Manifest.ManifestSemver;

  /** That version's commit, the build's identity */
  version_commit: Store.Manifest.CommitId;

  /** The build job that ran it */
  job: Jobs.Job.JobId;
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

  /** The value as a float, as the report shows it */
  value: float64;

  /** The value exactly, as a fraction in lowest terms, numerator/denominator, or an integer, such as 17/16: a limit is compared with it when it is present. It rounds to value */
  @pattern("^-?(0|[1-9][0-9]*)(/[1-9][0-9]*)?$")
  @maxLength(2048)
  exact?: string;

  unit: Common.Quantity.units;
}

/** The limit the check compared its measured value with, in the quantity measured names: at least or at most value, or within lower to upper, both included. Only a check that judges measured against a limit sets it, and the status is the check's: the limit is what the report shows beside measured, never a second verdict. It names one unit of the closed list, and a value and a limit are compared in their dimension's canonical unit (design-v8.8 §M6.1) */
@extension("if", #{ properties: #{ comparison: #{ `const`: "within" } } })
@extension(
  "then",
  #{ required: #["lower", "upper"], not: #{ required: #["value"] } }
)
@extension(
  "else",
  #{
    required: #["value"],
    not: #{ anyOf: #[#{ required: #["lower"] }, #{ required: #["upper"] }] },
  }
)
model CheckResultLimit {
  /** The quantity the limit bounds, the one measured names, such as mass or wall_thickness */
  @pattern("^[a-z][a-z0-9_]*$")
  quantity: string;

  comparison: CheckResultComparison;

  /** The bound of at_least or at_most */
  value?: float64;

  /** The low end of within, included */
  lower?: float64;

  /** The high end of within, included */
  upper?: float64;

  unit: Common.Quantity.units;
}

/** How measured stands to the limit for the check to clear it: at_least value, at_most value, or within lower to upper */
union CheckResultComparison {
  "at_least",
  "at_most",
  "within",
}

@@example(
  CheckResult,
  #{
    milestone: "build",
    check: "mass_target",
    subject: "LMP-0004",
    status: "pass",
    measured: #{ quantity: "mass", value: 58.2, unit: "g" },
    limit: #{
      quantity: "mass",
      comparison: "within",
      lower: 54,
      upper: 66,
      unit: "g",
    },
    message: "58.2 g, within 10 % of the 60 g target",
  }
);

@@example(
  CheckResult,
  #{
    milestone: "build",
    check: "no_interference",
    subject: "arm-upper|shelf",
    status: "pass",
    message: "arm-upper and shelf don't overlap",
    source: "reused",
    reused_from: #{
      version: "0.9.1",
      version_commit: "3f2a9c1d8e7b6a5f4e3d2c1b0a9f8e7d6c5b4a39",
      job: "01JFZ8Q4K3V7X2M9N5P6R8S0TA",
    },
  }
);

@@example(
  CheckResultReusedFrom,
  #{
    version: "0.9.1",
    version_commit: "3f2a9c1d8e7b6a5f4e3d2c1b0a9f8e7d6c5b4a39",
    job: "01JFZ8Q4K3V7X2M9N5P6R8S0TA",
  }
);

@@example(
  CheckResult,
  #{
    milestone: "build",
    check: "fdm.min_feature",
    subject: "LMP-0004",
    status: "unknown",
    basis: "machine",
    reason: "wall.sampled",
    measured: #{ quantity: "wall_thickness", value: 1.2, unit: "mm" },
    limit: #{
      quantity: "wall_thickness",
      comparison: "at_least",
      value: 0.8,
      unit: "mm",
    },
    message: "no thin wall was found (the thinnest wall measured is 1.2 mm, over 400 sample points), but walls between the sample points weren't measured, so a thin wall isn't ruled out. Check the thin areas in your slicer's preview, and waive fdm.min_feature at release only if they print as intended",
  }
);
