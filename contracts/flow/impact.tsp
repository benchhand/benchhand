// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// Spec 013 owns this file, in spec 001's contracts/flow/ folder.

import "@typespec/json-schema";
import "../record/common.tsp";
import "../record/change-impact.tsp";
import "../tool/descriptor.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.github.io/benchhand/contracts/flow/impact/")
namespace Flow.Impact;

const flowImpactTool: Tool.Descriptor.ToolDescriptor = #{
  name: "flow.impact",
  title: "Assess a change's impact",
  description: "Compares the record with the sealed version since_version over spec 007's domain fingerprints. Gives the changed domains per subject, the subjects added and removed, the obligations and evidence made stale, the evidence that may carry forward, the selection comparison, the proposed recheck threshold and, after freeze, the affected parts. Refuses a since_version that names no sealed version. Changes nothing.",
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

/** Provisional: the arguments of flow.impact (spec 013, FR-019 to FR-028, FR-039, FR-064). The payload is record/change-impact */
@summary("benchhand flow.impact arguments, provisional")
@id("https://benchhand.github.io/benchhand/contracts/flow/impact.schema.json")
@extension("x-version", "0.1.0")
@extension("x-status", "provisional")
@extension("x-tool", flowImpactTool)
@extension("x-tool-payload", Records.ChangeImpact.ChangeImpact)
model FlowImpactArguments {
  /** The sealed version to compare the record with */
  since_version: Records.Common.version;
}

@@example(FlowImpactArguments, #{ since_version: "v2" });
