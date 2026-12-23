// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The addons record at the root of a built freecad environment (spec 015, FR-033 and F4; data-model.md, FreeCAD
// environment). The core's builder writes it and the provider's runtime report reads it, so neither holds a copy.

import "@typespec/json-schema";
import "../common/runtime.tsp";
import "./protocol.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/provider/environment-record/")
@extension(
  "x-history",
  #[
    #{
      version: "0.2.0",
      note: """
        `provider/environment-record.schema.json` (version `0.2.0`) is provisional and new. Its root, `AddonsRecord`, is the `addons.json` at the root of a built `freecad` environment: `key`, the complete key of the environment the record was written for (a `provider/protocol` `Sha256`), and `addons`, each addon the environment holds as a `common/runtime` `RuntimeAddon`, sorted by url. The core's build writes it and the provider's runtime report reads it, and each used to spell the `{key, addons}` object by hand beside the generated `RuntimeAddon` (spec 015, FR-033 and F4; bead `bhn-ynwu.speckit.implement.3`). The object is closed, and a reader refuses a file that names a member twice, which a schema can't state. The reader also checks `key` against the key in the environment's marker. Spec 015 owns it. Migration note: none, because the contract is new and the bytes of the file are the ones the build wrote before.
        
        The 2026-12-21 `$id` move (owner decision, ADR-0017 amendment of 2026-12-21; bead `bhn-vtytl`): every `$id` moved from `https://benchhand.github.io/benchhand/contracts/` to `https://benchhand.dev/contracts/`, and the `pattern` of `cel/scope`, `server/contracts-describe` and `tool/registry` that names the `$id` prefix moved with it. The old `$id` is a published name that disappears, so the change is breaking ("What counts as breaking"): a 1.x or later contract takes a major bump and a 0.x contract a minor bump. No instance changes, and `x-protocol-version` stays. Migration note: a consumer that names a schema by its old `$id` uses the new one. `provider/environment-record.schema.json` moves from 0.1.0 to 0.2.0.
        """,
    }
  ]
)
namespace Provider.EnvironmentRecord;

/** Provisional: the addons record, addons.json, at the root of a built freecad environment. key is the complete key of the environment the record was written for, which the reader checks against the key in the environment's marker. addons are the addons the environment holds, each as the runtime report names it, sorted by url. The file holds each member once */
@summary("benchhand freecad environment addons record, provisional")
@id("https://benchhand.dev/contracts/provider/environment-record.schema.json")
@extension("x-version", "0.2.0")
@extension("x-status", "provisional")
model AddonsRecord {
  /** The complete key of the environment the record was written for, 64 lowercase hex digits */
  key: Provider.Protocol.Sha256;

  /** The addons the environment holds, sorted by url; empty when it holds none */
  addons: Common.Runtime.RuntimeAddon[];
}

@@example(
  AddonsRecord,
  #{
    key: "0854c321d7b5270dde084b908806a78f8f201ee929cf9316f75bf9a30ec8922a",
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
@@example(
  AddonsRecord,
  #{
    key: "0854c321d7b5270dde084b908806a78f8f201ee929cf9316f75bf9a30ec8922a",
    addons: #[],
  }
);
