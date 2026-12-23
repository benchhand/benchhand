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
@baseUri("https://benchhand.dev/contracts/sdk/describe/")
@extension(
  "x-history",
  #[
    #{
      version: "0.2.0",
      note: """
        `sdk/describe.schema.json` (version `0.2.0`) is provisional. Its root, `SdkDescribeInput`, is the arguments of `sdk.describe`, only an empty object (spec 016, FR-049). It carries the `sdk.describe` descriptor: a read tool, `sync`, with no flag, the baseline tool of `sdk://describe`. Its payload, `SdkDescription`, requires `sdk_version` and `functions`, at most 1,000, each with `module`, `name`, `signature`, `summary` and `kernels`, one or both of `cadquery` and `build123d`. Spec 016 owns it. Migration note: none, because no message of this shape existed before.
        
        The 2026-12-21 `$id` move (owner decision, ADR-0017 amendment of 2026-12-21; bead `bhn-vtytl`): every `$id` moved from `https://benchhand.github.io/benchhand/contracts/` to `https://benchhand.dev/contracts/`, and the `pattern` of `cel/scope`, `server/contracts-describe` and `tool/registry` that names the `$id` prefix moved with it. The old `$id` is a published name that disappears, so the change is breaking ("What counts as breaking"): a 1.x or later contract takes a major bump and a 0.x contract a minor bump. No instance changes, and `x-protocol-version` stays. Migration note: a consumer that names a schema by its old `$id` uses the new one. `sdk/describe.schema.json` moves from 0.1.0 to 0.2.0.
        """,
    }
  ]
)
namespace Sdk.Describe;

const SdkDescribeTool: Tool.Descriptor.ToolDescriptor = #{
  name: "sdk.describe",
  title: "Describe the part SDK",
  description: "Returns the signature of each public function of the installed benchhand-sdk that a model.py imports, with its module, its one-line summary and the kernels that support it. Reads the SDK's generated listing; starts no kernel and writes nothing.",
  access: "read",
  stage_gate_class: "none",
  execution_mode: "sync",
  phase: 4,
  v8_layout: true,
  annotations: Tool.Descriptor.readOnlyAnnotations,
};

/** Provisional: the arguments of sdk.describe, only an empty object (spec 016, FR-049). The root carries the SdkDescribeTool descriptor, and the payload is SdkDescription */
@summary("sdk.describe arguments, provisional")
@id("https://benchhand.dev/contracts/sdk/describe.schema.json")
@extension("x-version", "0.2.0")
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
