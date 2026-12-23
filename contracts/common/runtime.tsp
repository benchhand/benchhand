// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The runtime report (spec 015, FR-033 and FR-050; research R13; lead ruling D2). It is the one shape of what a
// provider's runtime reports about itself. Spec 010's initialize result and tool/provenance's ProvenanceProvider
// both refer to it, so no contract holds a copy of the report.

import "@typespec/json-schema";
import "./url.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/common/runtime/")
@extension(
  "x-history",
  #[
    #{
      version: "0.2.0",
      note: """
        `common/runtime.schema.json` (version `0.2.0`) is provisional and new. Its `RuntimeReport` is the one shape of what a provider's runtime reports once per process: the runtime's `name` and `version`, and `addons`, each addon it loaded as a `RuntimeAddon`, its repository url and full commit id, sorted by url. `RuntimeAddon` has the two fields of `provider/manifest`'s `FreecadAddon`, and a test holds the two shapes equal: the manifest refers to `provider/protocol`, which now refers to this contract, so a reference back to the manifest would close a cycle the generator can't read. It reports what is installed and pins nothing. `tool/provenance`'s `ProvenanceProvider.runtime` refers to it, and spec 010's `initialize` result refers to the same shape (`provider/protocol` 1.4.0), so no contract holds a copy (spec 015, research R13; lead ruling D2). Spec 015 owns it. Migration note: none, because the contract is new.
        
        The 2026-12-21 `$id` move (owner decision, ADR-0017 amendment of 2026-12-21; bead `bhn-vtytl`): every `$id` moved from `https://benchhand.github.io/benchhand/contracts/` to `https://benchhand.dev/contracts/`, and the `pattern` of `cel/scope`, `server/contracts-describe` and `tool/registry` that names the `$id` prefix moved with it. The old `$id` is a published name that disappears, so the change is breaking ("What counts as breaking"): a 1.x or later contract takes a major bump and a 0.x contract a minor bump. No instance changes, and `x-protocol-version` stays. Migration note: a consumer that names a schema by its old `$id` uses the new one. `common/runtime.schema.json` moves from 0.1.0 to 0.2.0.
        """,
    }
  ]
)
namespace Common.Runtime;

/** Provisional: the runtime shapes every benchhand contract shares. tool/provenance's ProvenanceProvider.runtime refers to RuntimeReport, and spec 010's initialize result will too */
@summary("benchhand runtime shapes, provisional")
@id("https://benchhand.dev/contracts/common/runtime.schema.json")
@extension("x-version", "0.2.0")
@extension("x-status", "provisional")
union Runtime {
  unknown,
}

/** A full git commit id, 40 lowercase hex digits. The not refuses a final newline, which a pattern's $ admits in some engines */
@pattern("^[0-9a-f]{40}$")
@extension("not", #{ pattern: "[\\u0000-\\u001f\\u007f]" })
scalar AddonCommit extends string;

// The addon has the manifest's FreecadAddon fields (url and commit), declared here because provider/manifest
// refers to provider/protocol, which refers to this file: a reference back to the manifest would close a cycle.
// tests/test_runtime_contract.py holds the two shapes equal.

/** A FreeCAD addon the runtime loaded, at one commit of its repository */
model RuntimeAddon {
  /** The addon's git repository */
  url: Common.Url.https_url;

  /** The full commit id, never a branch, a tag or an abbreviated id */
  commit: AddonCommit;
}

/** What a provider's runtime reports once per process, such as FreeCAD's version and the commit of each addon it loaded. It reports what is installed and pins nothing: the pins are the manifest's. The provider reports it and the host doesn't verify it */
model RuntimeReport {
  /** The runtime's name, such as freecad */
  @minLength(1)
  name: string;

  /** The runtime's version, as the runtime reports it */
  @minLength(1)
  version: string;

  /** Each addon the runtime loaded, by its repository url and full commit id, sorted by url; empty when it loaded none */
  addons: RuntimeAddon[];
}

@@example(Runtime, "freecad");
@@example(
  RuntimeReport,
  #{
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
  }
);
