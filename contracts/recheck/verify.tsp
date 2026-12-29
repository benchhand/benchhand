// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

import "@typespec/json-schema";
import "../common/finding.tsp";
import "../record/common.tsp";
import "../tool/descriptor.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/recheck/verify/")
@extension(
  "x-history",
  #[
    #{
      version: "0.3.0",
      note: """
        `recheck/verify.schema.json` 0.3.0 removes the `recheckVerifyTool` descriptor from `RecheckVerifyArguments`, so the tool registry no longer holds `recheck.verify` and no surface serves it (design-v8.7 §13 and §14, M5.7b; bead `bhn-dvcjf.7`). The published schema doesn't change, but the registry entry goes, which is breaking, so the 0.x contract takes a minor bump. The shapes stay, historical, until M5.7h removes the contract. Its descriptions and examples are historical: they describe the removed tool. Migration note: a call to `recheck.verify` is refused as an unknown tool (`chain.dispatch.unknown_tool`); v8 has no recheck stamp to verify.
        """,
    },
    #{
      version: "0.2.0",
      note: """
        The 2026-12-21 `$id` move (owner decision, ADR-0017 amendment of 2026-12-21; bead `bhn-vtytl`): every `$id` moved from `https://benchhand.github.io/benchhand/contracts/` to `https://benchhand.dev/contracts/`, and the `pattern` of `cel/scope`, `server/contracts-describe` and `tool/registry` that names the `$id` prefix moved with it. The old `$id` is a published name that disappears, so the change is breaking ("What counts as breaking"): a 1.x or later contract takes a major bump and a 0.x contract a minor bump. No instance changes, and `x-protocol-version` stays. Migration note: a consumer that names a schema by its old `$id` uses the new one. `recheck/verify.schema.json` moves from 0.1.0 to 0.2.0.
        """,
    },
    #{
      version: "0.1.0",
      note: """
        `selection/assess.schema.json`, `flow/impact.schema.json`, `recheck/stamp.schema.json` and `recheck/verify.schema.json` (each version `0.1.0`) are provisional. They hold the arguments of spec 013's four tools and carry their descriptors (spec 013, FR-039, FR-042 and FR-064; research R12). Each descriptor is `sync`, with stage-gate class `none` and phase 3:\n
        - `selection/assess`: its root, `SelectionAssessArguments`, is `NoArguments` and carries the read tool `selectionAssessTool`. The payload is `record/selection-assessment`.
        - `flow/impact`: its root, `FlowImpactArguments`, requires `since_version`, a `record/common` `version`, and carries the read tool `flowImpactTool`. The payload is `record/change-impact`. The file sits in spec 001's `contracts/flow/` folder, and spec 013 owns it.
        - `recheck/stamp`: its root, `RecheckStampArguments`, is `NoArguments`, because the tool stamps the staged record. It carries the write tool `recheckStampTool`. The payload is the written `record/recheck-stamp`.
        - `recheck/verify`: its root, `RecheckVerdict`, is the payload. It requires `mode` (`staged` or `committed`), `required`, `status` (`pass`, `not_required` or `fail`), `changed_inputs`, `changed_inputs_omitted` and `findings`, and refuses any other key. An `if` ties `status` `not_required` to `required` false, and a `fail` requires at least one finding. `changed_inputs` lists `record/common` `project_path` values, sorted by path. The tool cuts the list at the fixed constant `RECHECK_MAX_CHANGED_INPUTS` in `benchhand_core.recheck.limits`, and the schema carries no bound. Its `$defs` entry `RecheckVerifyArguments` holds the optional `committed`, false by default, and carries the read tool `recheckVerifyTool`.\n
        Each payload is a `$ref` to its owner's contract. No tool body or MCP binding exists yet, and spec 014 binds the tools in phase 3. Spec 013 owns the four contracts. Migration note: none, because no message of these shapes existed before.
        """,
    }
  ]
)
namespace Recheck.Verify;

/** Historical: the verdict of recheck.verify, which no surface serves since M5.7b, its payload (spec 013, FR-034 to FR-038, FR-052, FR-064, FR-079). required says a recheck is due at the judged tree. not_required goes with required false and pass with required true; a fail goes with either, since a check such as recheck.threshold_raised fails below the threshold too (FR-063), and it carries its finding. changed_inputs lists the record files changed since the stamp, sorted by path and cut at the fixed RECHECK_MAX_CHANGED_INPUTS; changed_inputs_omitted counts the paths left out. The envelope's verdict is pass for pass and not_required, and fail for fail */
@summary("benchhand recheck.verify verdict, provisional")
@id("https://benchhand.dev/contracts/recheck/verify.schema.json")
@extension("x-version", "0.3.0")
@extension("x-status", "provisional")
@extension(
  "allOf",
  #[
    #{
      `if`: #{ properties: #{ status: #{ `const`: "not_required" } } },
      then: #{ properties: #{ required: #{ `const`: false } } },
    },
    #{
      `if`: #{ properties: #{ status: #{ `const`: "pass" } } },
      then: #{ properties: #{ required: #{ `const`: true } } },
    },
    #{
      `if`: #{ properties: #{ status: #{ `const`: "fail" } } },
      then: #{ properties: #{ findings: #{ minItems: 1 } } },
    }
  ]
)
model RecheckVerdict {
  mode: RecheckMode;

  /** A recheck is due at the judged tree */
  required: boolean;

  status: RecheckStatus;

  /** The record files changed since the stamp, sorted by path, at most RECHECK_MAX_CHANGED_INPUTS */
  changed_inputs: Records.Common.project_path[];

  /** How many changed paths changed_inputs leaves out */
  @minValue(0)
  changed_inputs_omitted: integer;

  /** In spec 008's order */
  findings: global.Common.Finding.Finding[];
}

/** staged judges the index, against the baseline of HEAD; committed judges HEAD, against the baseline of its first parent */
union RecheckMode {
  "staged",
  "committed",
}

union RecheckStatus {
  "pass",
  "not_required",
  "fail",
}

/** Historical: the arguments of recheck.verify, which no surface serves since M5.7b (spec 013, FR-034, FR-039, FR-064). The payload is RecheckVerdict */
model RecheckVerifyArguments {
  /** Judge the HEAD commit rather than the staged record */
  committed?: boolean = false;
}

@@example(RecheckVerifyArguments, #{});
@@example(RecheckVerifyArguments, #{ committed: true });
@@example(
  RecheckVerdict,
  #{
    mode: "staged",
    required: true,
    status: "pass",
    changed_inputs: #[],
    changed_inputs_omitted: 0,
    findings: #[],
  }
);
@@example(
  RecheckVerdict,
  #{
    mode: "committed",
    required: false,
    status: "not_required",
    changed_inputs: #[],
    changed_inputs_omitted: 0,
    findings: #[],
  }
);
@@example(
  RecheckVerdict,
  #{
    mode: "staged",
    required: true,
    status: "fail",
    changed_inputs: #[
      "design/parts/TST-0001/part.yaml",
      "design/requirements.yaml"
    ],
    changed_inputs_omitted: 0,
    findings: #[
      #{
        code: "recheck.stamp_stale",
        severity: "error",
        path: ".benchhand/recheck.json",
        message: "the recheck stamp predates 2 staged record files: design/parts/TST-0001/part.yaml, design/requirements.yaml",
        action: "Historical: recheck.stamp went with the recheck tools (M5.7b), so no tool stamps a recheck now",
      }
    ],
  }
);
