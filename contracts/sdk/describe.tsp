// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The sdk.describe tool (spec 016, FR-049; research R15): the part SDK's signature listing, the baseline tool of
// spec 014's sdk://describe resource. It needs no provider and no flag: benchhand-sdk imports without a kernel.

import "@typespec/json-schema";
import "../provider/protocol.tsp";
import "../tool/descriptor.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.github.io/benchhand/contracts/sdk/describe/")
namespace Sdk.Describe;

const SdkDescribeTool: Tool.Descriptor.ToolDescriptor = #{
  name: "sdk.describe",
  title: "Describe the part SDK",
  description: "Returns the signature of each public function of the installed benchhand-sdk that a model.py imports, with its module, its one-line summary and the kernels that support it. Reads the SDK's generated listing; starts no kernel and writes nothing.",
  access: "read",
  stage_gate_class: "none",
  execution_mode: "sync",
  phase: 4,
  annotations: #{
    read_only: true,
    destructive: false,
    idempotent: true,
    open_world: false,
  },
};

/** Provisional: the arguments of sdk.describe, only an empty object (spec 016, FR-049). The root carries the SdkDescribeTool descriptor, and the payload is SdkDescription */
@summary("sdk.describe arguments, provisional")
@id("https://benchhand.github.io/benchhand/contracts/sdk/describe.schema.json")
@extension("x-version", "0.1.0")
@extension("x-status", "provisional")
@extension("x-tool", SdkDescribeTool)
@extension("x-tool-payload", SdkDescription)
model SdkDescribeInput {}

/** The part SDK's signature listing: its version, and each public function a model.py may import (FR-043, FR-049). kernels names the kernels that support the function: build123d alone for the printed-thread helper (FR-048) */
model SdkDescription {
  /** The installed benchhand-sdk's version */
  @minLength(1)
  @maxLength(64)
  sdk_version: string;

  /** Each public function, at most 1,000 */
  @maxItems(1000)
  functions: SdkFunction[];
}

/** One public function of the SDK */
model SdkFunction {
  /** The module that exports it, such as benchhand_sdk.safe */
  @maxLength(200)
  @pattern("^[a-z_][a-z0-9_]*(\\.[a-z_][a-z0-9_]*)*$")
  module: string;

  /** Its name */
  @maxLength(100)
  @pattern("^[A-Za-z_][A-Za-z0-9_]*$")
  name: string;

  /** Its signature as Python writes it, such as (body, tool, *, require_change=False) -> Shape */
  @minLength(2)
  @maxLength(2000)
  signature: string;

  /** Its docstring's first line */
  @maxLength(500)
  summary: string;

  /** The kernels that support it, each once */
  @minItems(1)
  @maxItems(2)
  @uniqueItems
  kernels: Provider.Protocol.KernelName[];
}

@@example(SdkDescribeInput, #{});
@@example(
  SdkDescription,
  #{
    sdk_version: "0.3.0",
    functions: #[
      #{
        module: "benchhand_sdk.safe",
        name: "safe_cut",
        signature: "(body, tool, *, require_change=False, expected_removal_mm3=None, tolerance=0.05)",
        summary: "Cut tool from body, refusing an impossible result with a named error.",
        kernels: #["cadquery", "build123d"],
      },
      #{
        module: "benchhand_sdk.threads",
        name: "printed_thread",
        signature: "(diameter_mm, pitch_mm, length_mm, *, profile, calibration)",
        summary: "A printed thread whose included angle comes from the process profile.",
        kernels: #["build123d"],
      }
    ],
  }
);
