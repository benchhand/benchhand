// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// A result's provenance stamp (spec 011, FR-048 to FR-052). The provenance step builds it from its own
// allowlist (FR-066), and spec 008 places it in the envelope as the optional provenance part. Determinism is the
// stamp's rule (FR-050): the same arguments, input bytes, provider code and runtime report give an equal stamp, so
// it holds no time and no call id, which go in the audit entry. A provider's runtime report is common/runtime's
// RuntimeReport, the shape spec 010's initialize result refers to (spec 015, FR-050 and FR-053).

import "@typespec/json-schema";
import "../common/finding.tsp";
import "../common/runtime.tsp";
import "../provider/protocol.tsp";
import "./descriptor.tsp";
import "./registry.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.github.io/benchhand/contracts/tool/provenance/")
namespace Tool.Provenance;

/** Provisional: what a result was made from. A known tool is named by tool, with its input and payload contracts; an unknown tool name only by unknown_tool: true, with no name, no hash and no contracts. A stamp holds no time and no call id, so two calls with the same arguments, input bytes, state rows, provider code and runtime report give equal stamps. A different runtime version or addon commit gives a different stamp, and a cache hit's stamp differs from its miss's only in cached */
@summary("benchhand provenance stamp, provisional")
@id("https://benchhand.github.io/benchhand/contracts/tool/provenance.schema.json")
@extension("x-version", "0.4.0")
@extension("x-status", "provisional")
@extension(
  "oneOf",
  #[#{ required: #["tool"] }, #{ required: #["unknown_tool"] }]
)
@extension("dependentRequired", #{ tool: #["contracts"], contracts: #["tool"] })
model ProvenanceStamp {
  tool?: Tool.Descriptor.ToolName;

  /** True for an unknown tool name, in place of the name. The stamp holds neither the name nor a hash of it */
  unknown_tool?: true;

  /** The running benchhand version */
  @minLength(1)
  benchhand_version: string;

  contracts?: ProvenanceContracts;

  /** The sha256 of the validated arguments in RFC 8785 canonical JSON, less the descriptor's idempotency key field; absent when validation refused the call */
  arguments_sha256?: Provider.Protocol.Sha256;

  /** Each input file the tool reported it read, sorted by root and path */
  inputs: ProvenanceInput[];

  /** Each state-database row the tool reported it relied on, which is no file, sorted by table, then by the RFC 8785 canonical JSON of its key; absent when it reported none */
  state_rows?: ProvenanceStateRow[];

  /** Each provider the call used, policy providers included, sorted by name */
  providers: ProvenanceProvider[];

  /** The result came from the cache */
  cached: boolean;
}

/** The tool's input and payload contracts, as in the tool registry */
model ProvenanceContracts {
  input: Tool.Registry.ContractReference;
  payload: Tool.Registry.ContractReference;
}

/** One input file the tool read, and the sha256 of its bytes. Without root, path is relative to the project root; with root, it is relative to that root */
model ProvenanceInput {
  /** The named root of a file outside the project: the user's configuration folder, benchhand's package, or a provider's package */
  root?: "user-config" | "package" | "provider";

  path: Common.Finding.ProjectPath;
  sha256: Provider.Protocol.Sha256;
}

/** One row of the project's state database that the tool read and relied on, such as the staged_results row that lets version.seal trust a staged check's writer. A row is no file, so it is named by its table and its primary key, and sha256 is the sha256 of the RFC 8785 canonical JSON of the row's columns the tool read, by column name, its key columns included: the same row gives the same digest */
model ProvenanceStateRow {
  /** The table the row is in */
  table: "staged_results";

  /** The row's primary key: each key column by name, with its value as text */
  @minProperties(1)
  key: Record<string>;

  sha256: Provider.Protocol.Sha256;
}

/** One provider the call used, with the fields the provider host reports */
model ProvenanceProvider {
  @minLength(1)
  name: string;

  @minLength(1)
  version: string;

  /** The sha256 of the provider's code, when the provider reports one */
  code_sha256?: Provider.Protocol.Sha256;

  /** The runtime report the provider's process sent, when it sent one, such as FreeCAD's version and its addons' commits */
  runtime?: Common.Runtime.RuntimeReport;
}

// The contract ids are hypothetical, as in tool/registry's example: spec 24 owns version.seal's contracts.

@@example(
  ProvenanceStamp,
  #{
    tool: "version.seal",
    benchhand_version: "0.3.0",
    contracts: #{
      input: #{
        id: "https://benchhand.github.io/benchhand/contracts/versioning/seal.schema.json#/$defs/VersionSealInput",
        version: "0.1.0",
      },
      payload: #{
        id: "https://benchhand.github.io/benchhand/contracts/versioning/seal.schema.json#/$defs/VersionSealPayload",
        version: "0.1.0",
      },
    },
    arguments_sha256: "3f2a9c1e7b5d40868a1f6e2c9d3b7a5014e8c6f2a9d3b1e7c5f08a2d4b6e9c13",
    inputs: #[
      #{
        path: "design/parts/LMP-0001/part.yaml",
        sha256: "9b1e4c7a2d5f8036b9e2a4c7d1f5b8e3a6c9d2f4b7e1a5c8d3f6b9e2a4c7d1f5",
      },
      #{
        path: "design/product.yaml",
        sha256: "c4e7a1d3f6b9e2a5c8d1f4b7e3a6c9d2f5b8e1a4c7d3f6b9e2a5c8d1f4b7e3a6",
      },
      #{
        root: "user-config",
        path: "benchhand.toml",
        sha256: "e2a5c8d1f4b7e3a6c9d2f5b8e1a4c7d3f6b9e2a5c8d1f4b7e3a6c9d2f5b8e1a4",
      }
    ],
    state_rows: #[
      #{
        table: "staged_results",
        key: #{
          build_digest: "7d3f6b9e2a5c8d1f4b7e3a6c9d2f5b8e1a4c7d3f6b9e2a5c8d1f4b7e3a6c9d2f",
          kind: "checks",
          subject: "LMP-0001",
        },
        sha256: "b8e1a4c7d3f6b9e2a5c8d1f4b7e3a6c9d2f5b8e1a4c7d3f6b9e2a5c8d1f4b7e3",
      }
    ],
    providers: #[
      #{
        name: "cad-app-freecad",
        version: "1.0.0",
        code_sha256: "0854c321d7b5270dde084b908806a78f8f201ee929cf9316f75bf9a30ec8922a",
        runtime: #{
          name: "freecad",
          version: "1.0.2",
          addons: #[
            #{
              url: "https://github.com/shaise/FreeCAD_FastenersWB",
              commit: "e1f0d9c8b7a6958473625140f9e8d7c6b5a49382",
            },
            #{
              url: "https://github.com/shaise/FreeCAD_SheetMetal",
              commit: "5c2a6d3e9f0b1a4c7d8e2f3a6b9c0d1e4f5a7b8c",
            }
          ],
        },
      },
      #{
        name: "kicad-drc",
        version: "1.4.2",
        code_sha256: "a6c9d2f5b8e1a4c7d3f6b9e2a5c8d1f4b7e3a6c9d2f5b8e1a4c7d3f6b9e2a5c8",
      }
    ],
    cached: false,
  }
);
@@example(
  ProvenanceStamp,
  #{
    unknown_tool: true,
    benchhand_version: "0.3.0",
    inputs: #[],
    providers: #[],
    cached: false,
  }
);
