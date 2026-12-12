// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

import "@typespec/json-schema";
import "../record/recheck-stamp.tsp";
import "../tool/descriptor.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.github.io/benchhand/contracts/recheck/stamp/")
namespace Recheck.Stamp;

const recheckStampTool: Tool.Descriptor.ToolDescriptor = #{
  name: "recheck.stamp",
  title: "Stamp the recheck",
  description: "Writes the recheck stamp, .benchhand/recheck.json, which binds the evidence packet of the staged record to the gate decision that approved its stage, and replaces any earlier stamp. Refuses, and writes nothing, when the packet has a due unknown check, a partial changed-only check or a blocking result, or belongs to another record or stage.",
  access: "write",
  stage_gate_class: "none",
  execution_mode: "sync",
  phase: 3,
  annotations: #{
    read_only: false,
    destructive: true,
    idempotent: true,
    open_world: false,
  },
};

/** Provisional: the arguments of recheck.stamp, which takes none: it stamps the staged record (spec 013, FR-032, FR-033, FR-039, FR-064). The payload is the written record/recheck-stamp */
@summary("benchhand recheck.stamp arguments, provisional")
@id("https://benchhand.github.io/benchhand/contracts/recheck/stamp.schema.json")
@extension("x-version", "0.1.0")
@extension("x-status", "provisional")
@extension("x-tool", recheckStampTool)
@extension("x-tool-payload", Records.RecheckStamp.RecheckStamp)
model RecheckStampArguments is Tool.Descriptor.NoArguments;

@@example(RecheckStampArguments, #{});
