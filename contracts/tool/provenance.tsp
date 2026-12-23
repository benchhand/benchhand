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
@baseUri("https://benchhand.dev/contracts/tool/provenance/")
@extension(
  "x-history",
  #[
    #{
      version: "0.4.0",
      note: """
        `tool/provenance.schema.json` (version `0.4.0`) is provisional too, and is a result's provenance stamp (spec 011, FR-048 to FR-052). It names the tool, or marks an unknown tool name with `unknown_tool: true` and no name or hash, with the benchhand version and the tool's input and payload contracts. It holds the arguments digest, each input file's digest by project-relative path or by named root, each provider's name, version and code digest, and the cache flag. It holds no time and no call id, and `inputs[].path` refers to `common/finding`'s `ProjectPath`, the rule of `Finding.path`. Spec 008 places the stamp in the envelope as `provenance` (`envelope/envelope` 0.3.0 introduced the field, and 0.4.0 is the stamp-shape migration), and the stamp moves to `1.0.0` with the descriptor and the registry. No stamp existed before this contract, so the migration note is none. Version `0.2.0` is a breaking change, announced by a minor version before the first release: `tool_sha256` is gone, and the stamp of an unknown tool name holds `unknown_tool: true`, which must be `true`, in its place. The `oneOf` now asks for exactly one of `tool` and `unknown_tool`. The stamp holds neither the name the caller sent nor a hash of it (ADR-0026; spec 011, FR-043 and FR-066). Migration note: a producer sets `unknown_tool: true` in place of `tool_sha256`, and a consumer that read `tool_sha256` reads `unknown_tool`. A stamp that holds `tool_sha256` no longer validates.
        
        The 2026-12-21 `$id` move (owner decision, ADR-0017 amendment of 2026-12-21; bead `bhn-vtytl`): every `$id` moved from `https://benchhand.github.io/benchhand/contracts/` to `https://benchhand.dev/contracts/`, and the `pattern` of `cel/scope`, `server/contracts-describe` and `tool/registry` that names the `$id` prefix moved with it. The old `$id` is a published name that disappears, so the change is breaking ("What counts as breaking"): a 1.x or later contract takes a major bump and a 0.x contract a minor bump. No instance changes, and `x-protocol-version` stays. Migration note: a consumer that names a schema by its old `$id` uses the new one. `tool/provenance.schema.json` moves from 0.3.0 to 0.4.0.
        """,
    },
    #{
      version: "0.3.0",
      note: """
        `tool/provenance.schema.json` 0.3.0 gives `ProvenanceProvider` the optional `runtime`, a `$ref` to `common/runtime`'s `RuntimeReport`: the runtime report the provider's process sent, such as FreeCAD's version and its addons' commits (spec 015, FR-033 and FR-050; spec 011, FR-050; bead `bhn-jo67`). The determinism rule covers it: equal arguments, input bytes, provider code and runtime report give equal stamps, and a different runtime version or addon commit gives a different stamp (spec 015, FR-053). The field is optional, so the change is additive and raises the minor version. `envelope/envelope`, `envelope/retrieve` and `tool/audit` refer to the stamp and don't change. Migration note: none. A consumer pinned to the closed `0.2.0` schema refuses a stamp whose provider carries `runtime`.
        """,
    },
    #{
      version: "0.1.1",
      note: """
        The record folder rename from `hw/` to `design/` (spec 003, FR-001) changed the descriptions, summaries and `@@example` values that named `hw/`, in every other contract that did. Each of these files raised its patch version once: `common/finding`, `env/setup`, `envelope/envelope`, `flow/activation`, `flow/migration`, `flow/view`, `provider/protocol`, `tool/audit`, `tool/provenance`, and under `record/` the `assembly`, `bom-row`, `bundle-manifest`, `decision`, `drawing`, `evidence-assessment`, `interfaces`, `manufacturing-capabilities`, `manufacturing-check-result`, `manufacturing-evidence`, `manufacturing-findings`, `manufacturing-guideline`, `manufacturing-materials`, `manufacturing-selection`, `part`, `policy`, `product`, `requirements`, `trial` and `verification-row` contracts. No accepted instance changed. The generated Python models take their class names from the summaries, so `BenchhandProductRecordHwProductYaml` is now `BenchhandProductRecordDesignProductYaml`, and the same holds for every record document model. An example that shows a prototype value keeps `hw/`. These are a sealed bundle or a producer bundle in a prototype project (`decision`, `evidence-assessment` and `manufacturing-findings`), and the descriptions that name a legacy `hw/` path (`bundle-manifest`, `manufacturing-findings` and `trial`). A sealed path in a description moved to `.benchhand/sealed/` (`evidence-assessment`, `manufacturing-check-result` and `envelope`). Migration note: none for instances. Code that imports a generated record model by its class name takes the new name.
        """,
    }
  ]
)
namespace Tool.Provenance;

/** Provisional: what a result was made from. A known tool is named by tool, with its input and payload contracts; an unknown tool name only by unknown_tool: true, with no name, no hash and no contracts. A stamp holds no time and no call id, so two calls with the same arguments, input bytes, provider code and runtime report give equal stamps. A different runtime version or addon commit gives a different stamp, and a cache hit's stamp differs from its miss's only in cached */
@summary("benchhand provenance stamp, provisional")
@id("https://benchhand.dev/contracts/tool/provenance.schema.json")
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
        id: "https://benchhand.dev/contracts/versioning/seal.schema.json#/$defs/VersionSealInput",
        version: "0.1.0",
      },
      payload: #{
        id: "https://benchhand.dev/contracts/versioning/seal.schema.json#/$defs/VersionSealPayload",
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
