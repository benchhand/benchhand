// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

import "@typespec/json-schema";
import "../record/common.tsp";
import "../tool/descriptor.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.github.io/benchhand/contracts/server/contracts-describe/")
namespace Server.ContractsDescribe;

const ContractsDescribeTool: Tool.Descriptor.ToolDescriptor = #{
  name: "contracts.describe",
  title: "Describe a published contract",
  description: "Returns a published schema bundled with the installed package, by its `$id`, with its version and sha256. With `field`, a JSON Pointer into that schema to an enumerated property, returns that property's accepted values in schema order instead. An `$id` that isn't published, or a `field` that isn't an enumerated property, is refused. Reads only the bundled schemas.",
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

/** Provisional: the arguments of contracts.describe, which reads a schema bundled with the installed package and writes nothing (spec 014, FR-048). The root carries the ContractsDescribeTool descriptor, and the payload is DescribePayload. An $id that isn't published, or a field that isn't an enumerated property of it, is refused with flow.guide as the next action, never a payload */
@summary("contracts.describe arguments, provisional")
@id("https://benchhand.github.io/benchhand/contracts/server/contracts-describe.schema.json")
@extension("x-version", "0.1.0")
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

/** A published schema's $id: https://benchhand.github.io/benchhand/contracts/<dir>/<name>.schema.json, with no fragment */
@pattern("^https://benchhand\\.github\\.io/benchhand/contracts/[a-z0-9-]+/[a-z0-9-]+\\.schema\\.json$")
scalar published_schema_id extends string;

@@example(
  DescribeInput,
  #{
    schema_id: "https://benchhand.github.io/benchhand/contracts/record/product.schema.json",
  }
);
@@example(
  DescribeInput,
  #{
    schema_id: "https://benchhand.github.io/benchhand/contracts/record/common.schema.json",
    field: "/$defs/stage",
  }
);
@@example(
  DescribePayload,
  #{
    schema_id: "https://benchhand.github.io/benchhand/contracts/record/common.schema.json",
    version: "2.0.0",
    digest: "46b1d18383c89b75231420719c0290940581826f46a79387bb5a94dad2fea290",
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
