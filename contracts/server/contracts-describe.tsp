// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

import "@typespec/json-schema";
import "../record/common.tsp";
import "../tool/descriptor.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/server/contracts-describe/")
@extension(
  "x-history",
  #[
    #{
      version: "0.2.0",
      note: """
        `server/contracts-describe.schema.json` (version `0.2.0`) is provisional. Its root, `DescribeInput`, is the arguments of `contracts.describe`: a required `schema_id`, a published schema's `$id` with no fragment, and an optional `field`, a JSON Pointer into that schema to an enumerated property (spec 014, FR-048). The root carries the `ContractsDescribeTool` descriptor: access `read`, stage-gate class `none`, mode `sync`, no key field, phase 3, no flag, and read-only annotations. Its `$defs` hold the payload, `DescribePayload`, which requires `schema_id`, `version`, the schema's `x-version`, and `digest`, its sha256. It holds `schema`, the whole published schema, or `values`, the field's accepted values in schema order. An `if`, `then` and `else` asks for exactly one of `schema` and `values`. The generated Python model drops them, so it accepts both or neither. The bundled JSON Schema refuses either. The chain checks the payload against it. An `$id` that isn't published, and a `field` that isn't an enumerated property, are the envelope's `refused` with `flow.guide` as the next action, never a payload. It stays at 0.x when the tool is registered (ADR-0026, cut 13). Spec 014 owns it. Migration note: none, because no message of this shape existed before.
        
        The 2026-12-21 `$id` move (owner decision, ADR-0017 amendment of 2026-12-21; bead `bhn-vtytl`): every `$id` moved from `https://benchhand.github.io/benchhand/contracts/` to `https://benchhand.dev/contracts/`, and the `pattern` of `cel/scope`, `server/contracts-describe` and `tool/registry` that names the `$id` prefix moved with it. The old `$id` is a published name that disappears, so the change is breaking ("What counts as breaking"): a 1.x or later contract takes a major bump and a 0.x contract a minor bump. No instance changes, and `x-protocol-version` stays. Migration note: a consumer that names a schema by its old `$id` uses the new one. `server/contracts-describe.schema.json` moves from 0.1.0 to 0.2.0.
        """,
    }
  ]
)
namespace Server.ContractsDescribe;

const ContractsDescribeTool: Tool.Descriptor.ToolDescriptor = #{
  name: "contracts.describe",
  title: "Describe a published contract",
  description: "Returns a published schema bundled with the installed package, by its `$id`, with its version and sha256. With `field`, a JSON Pointer into that schema to an enumerated property, returns that property's accepted values in schema order instead. An `$id` that isn't published, or a `field` that isn't an enumerated property, is refused. Reads only the bundled schemas.",
  access: "read",
  stage_gate_class: "none",
  execution_mode: "sync",
  phase: 3,
  annotations: Tool.Descriptor.readOnlyAnnotations,
};

/** Provisional: the arguments of contracts.describe, which reads a schema bundled with the installed package and writes nothing (spec 014, FR-048). The root carries the ContractsDescribeTool descriptor, and the payload is DescribePayload. An $id that isn't published, or a field that isn't an enumerated property of it, is refused with flow.guide as the next action, never a payload */
@summary("contracts.describe arguments, provisional")
@id("https://benchhand.dev/contracts/server/contracts-describe.schema.json")
@extension("x-version", "0.2.0")
@extension("x-status", "provisional")
@extension("x-tool", ContractsDescribeTool)
@extension("x-tool-payload", DescribePayload)
model DescribeInput {
  schema_id: published_schema_id;

  /** A JSON Pointer (RFC 6901) into the schema to an enumerated property; absent asks for the whole schema */
  @pattern("^(/([^~/]|~[01])*)*$")
  field?: string;
}

/** A published schema, whole without field, or the accepted values of the field asked for, in schema order (spec 014, FR-048). Exactly one of schema and values is present. That the schema is the bundled one byte for byte, and that values follow the schema's order, are tool rules, not schema rules */
@extension("if", #{ required: #["schema"] })
@extension("then", #{ not: #{ required: #["values"] } })
@extension("else", #{ required: #["values"] })
model DescribePayload {
  /** The schema described, as asked */
  schema_id: published_schema_id;

  /** The schema's x-version */
  @pattern("^(0|[1-9][0-9]*)\\.(0|[1-9][0-9]*)\\.(0|[1-9][0-9]*)$")
  version: string;

  /** sha256 of the schema, from the shared digest helper */
  digest: Records.Common.sha256;

  /** The whole published schema; present exactly when the call gave no field */
  schema?: Record<unknown>;

  /** The accepted values of the field asked for, in schema order; present exactly when the call gave a field */
  values?: unknown[];
}

/** A published schema's $id: https://benchhand.dev/contracts/<dir>/<name>.schema.json, with no fragment */
@pattern("^https://benchhand\\.dev/contracts/[a-z0-9-]+/[a-z0-9-]+\\.schema\\.json$")
scalar published_schema_id extends string;

@@example(
  DescribeInput,
  #{ schema_id: "https://benchhand.dev/contracts/record/product.schema.json" }
);
@@example(
  DescribeInput,
  #{
    schema_id: "https://benchhand.dev/contracts/record/common.schema.json",
    field: "/$defs/stage",
  }
);
@@example(
  DescribePayload,
  #{
    schema_id: "https://benchhand.dev/contracts/record/common.schema.json",
    version: "3.0.0",
    digest: "4408602628e6e993d2061b354421d009b8aebcd0a8f1e722eb03b2e14e4b52ee",
    values: #[
      "ground",
      "intent",
      "specify",
      "concept",
      "layout",
      "parts",
      "detail",
      "bom",
      "analysis",
      "critique",
      "reconcile",
      "design_freeze",
      "release"
    ],
  }
);
