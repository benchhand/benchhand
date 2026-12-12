// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

import "@typespec/json-schema";
import "../common/finding.tsp";
import "../record/common.tsp";
import "../tool/descriptor.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.github.io/benchhand/contracts/recheck/verify/")
namespace Recheck.Verify;

const recheckVerifyTool: Tool.Descriptor.ToolDescriptor = #{
  name: "recheck.verify",
  title: "Verify the recheck stamp",
  description: "Checks the recheck stamp against the staged record, or with committed against the HEAD commit. It reads the decision and the flow profile from that same tree and compares the stamp manifest's blob ids with the tree's. A recheck is required from the flow's recheck threshold on. A missing, stale or out-of-stage stamp fails, and a stale stamp's finding lists the record files changed since it. Changes nothing.",
  access: "read",
  stage_gate_class: "none",
  execution_mode: "sync",
  phase: 3,
  annotations: #{
    read_only: true,
    destructive: false,
    idempotent: true,
    open_world: false,
  },
};

/** Provisional: the verdict of recheck.verify, its payload (spec 013, FR-034 to FR-038, FR-052, FR-064, FR-079). required says a recheck is due at the judged tree. not_required goes with required false and pass with required true; a fail goes with either, since a check such as recheck.threshold_raised fails below the threshold too (FR-063), and it carries its finding. changed_inputs lists the record files changed since the stamp, sorted by path and cut at the fixed RECHECK_MAX_CHANGED_INPUTS; changed_inputs_omitted counts the paths left out. The envelope's verdict is pass for pass and not_required, and fail for fail */
@summary("benchhand recheck.verify verdict, provisional")
@id("https://benchhand.github.io/benchhand/contracts/recheck/verify.schema.json")
@extension("x-version", "0.1.0")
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

/** The arguments of recheck.verify (spec 013, FR-034, FR-039, FR-064). The payload is RecheckVerdict */
@extension("x-tool", recheckVerifyTool)
@extension("x-tool-payload", RecheckVerdict)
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
        action: "Run the recheck again, then stamp it with recheck.stamp",
      }
    ],
  }
);
