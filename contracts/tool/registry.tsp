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
@extension(
  "x-history",
  #[
    #{
      version: "0.2.1",
      note: """
        `tool/registry.schema.json` 0.2.1 changes one `@@example` (bead `bhn-frwtm`). It listed `policy.get`, which the v8 registry doesn't hold, with input and payload ids of a contract that doesn't exist. It is the entry of `version.list` now, as the registry holds it. No accepted instance changes and no field or constraint changes.
        """,
    },
    #{
      version: "0.2.0",
      note: """
        `tool/registry.schema.json` (version `0.2.0`) is provisional too. It is the list of built tools that the generator lifts from those extensions, and nothing else writes it. Both move to `1.0.0` when spec 24 registers the first MCP tools in Phase 3.\n
        The 2026-12-21 `$id` move (owner decision, ADR-0017 amendment of 2026-12-21; bead `bhn-vtytl`): every `$id` moved from `https://benchhand.github.io/benchhand/contracts/` to `https://benchhand.dev/contracts/`, and the `pattern` of `cel/scope`, `server/contracts-describe` and `tool/registry` that names the `$id` prefix moved with it. The old `$id` is a published name that disappears, so the change is breaking ("What counts as breaking"): a 1.x or later contract takes a major bump and a 0.x contract a minor bump. No instance changes, and `x-protocol-version` stays. Migration note: a consumer that names a schema by its old `$id` uses the new one. `tool/registry.schema.json` moves from 0.1.0 to 0.2.0.
        """,
    }
  ]
)
namespace Tool.Registry;

/** Provisional: every built benchhand tool, as the generator lifts it from the contracts. tools holds one entry per descriptor, sorted by name. just capabilities reads it to see the built tools, and the server registers its MCP tools from it */
@summary("benchhand tool registry, provisional")
@id("https://benchhand.dev/contracts/tool/registry.schema.json")
@extension("x-version", "0.2.1")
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

// The entry is the one the shipped registry holds for version.list.

@@example(
  ToolRegistry,
  #{
    tools: #[
      #{
        descriptor: #{
          name: "version.list",
          title: "List the saved versions",
          description: "Lists the saved versions of the open project, oldest first: each version's name, tag and commit, the version it follows, its message, who asked for it, when it was saved and the bump its save chose, with the reasons. Also names the version the next save follows. A project with more than 10,000 saved versions lists its newest 10,000, with the warning version.list_capped naming how many it left out. A tag that names this project and isn't what a save writes is left out, with a warning naming it. Reads the tags and manifests only, takes no lock, and writes nothing.",
          access: "read",
          stage_gate_class: "none",
          execution_mode: "sync",
          phase: 3,
          v8_layout: true,
          annotations: #{
            read_only: true,
            destructive: false,
            idempotent: true,
            open_world: false,
          },
        },
        input: #{
          id: "https://benchhand.dev/contracts/version/list.schema.json",
          version: "0.2.0",
        },
        payload: #{
          id: "https://benchhand.dev/contracts/version/list.schema.json#/$defs/VersionListPayload",
          version: "0.2.0",
        },
        input_schema: "version.list.input.schema.json",
        output_schema: "version.list.output.schema.json",
      }
    ],
  }
);
