// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The tool registry (spec 011, research R3). Only the generator writes an instance: it lifts each tool's
// x-tool and x-tool-payload out of the published schemas (tool/descriptor).

import "@typespec/json-schema";
import "./descriptor.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/tool/registry/")
namespace Tool.Registry;

/** Provisional: every built benchhand tool, as the generator lifts it from the contracts. tools holds one entry per descriptor, sorted by name. just capabilities reads it to see the built tools, and the server registers its MCP tools from it */
@summary("benchhand tool registry, provisional")
@id("https://benchhand.dev/contracts/tool/registry.schema.json")
@extension("x-version", "0.2.0")
@extension("x-status", "provisional")
model ToolRegistry {
  tools: ToolRegistryEntry[];
}

/** One tool: its descriptor, its input and payload contracts, and the schemas generated for the host */
model ToolRegistryEntry {
  descriptor: Tool.Descriptor.ToolDescriptor;

  /** The input contract, which validates the whole arguments object */
  input: ContractReference;

  /** The payload contract, which narrows the envelope's payload */
  payload: ContractReference;

  /** The bundled input schema generated for the host */
  input_schema: ToolSchemaPath;

  /** The bundled output schema generated for the host: the envelope with its payload narrowed */
  output_schema: ToolSchemaPath;
}

/** A published benchhand contract, or a definition in one, by its $id and the contract's x-version */
model ContractReference {
  /** The contract's $id, with a #/$defs/<name> fragment for a definition */
  @pattern("^https://benchhand\\.dev/contracts/[a-z0-9-]+/[a-z0-9-]+\\.schema\\.json(#/\\$defs/[A-Za-z0-9_]+)?$")
  id: string;

  /** The contract's x-version */
  @pattern("^(0|[1-9][0-9]*)\\.(0|[1-9][0-9]*)\\.(0|[1-9][0-9]*)$")
  version: string;
}

/** A generated schema file, relative to the directory of the registry file: no leading / or backslash, no drive letter, no .. segment and no backslash anywhere */
@pattern("^[^/\\\\][^\\\\]*$")
@extension("not", #{ pattern: "(^|/)\\.\\.(/|$)|^[A-Za-z]:" })
scalar ToolSchemaPath extends string;

// The input and payload ids are hypothetical. policy.get's input is its own model, which extends NoArguments
// (`model PolicyGetInput is Tool.Descriptor.NoArguments`) and carries the tool's x-tool. Its payload is the
// effective policy. Spec 001 owns both and plans them in contracts/policy/effective.tsp (001 FR-052 and
// FR-053). That contract doesn't exist yet.

@@example(
  ToolRegistry,
  #{
    tools: #[
      #{
        descriptor: #{
          name: "policy.get",
          title: "Read the gate policy",
          description: "Returns each gate's effective mode, the decision each relaxation cites, and the rigor. Without a policy file, every gate reads ask and the rigor standard.",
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
        },
        input: #{
          id: "https://benchhand.dev/contracts/policy/effective.schema.json#/$defs/PolicyGetInput",
          version: "0.1.0",
        },
        payload: #{
          id: "https://benchhand.dev/contracts/policy/effective.schema.json#/$defs/EffectivePolicy",
          version: "0.1.0",
        },
        input_schema: "policy.get.input.schema.json",
        output_schema: "policy.get.output.schema.json",
      }
    ],
  }
);
