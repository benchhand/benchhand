// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The runtime report (spec 015, FR-033 and FR-050; research R13; lead ruling D2). It is the one shape of what a
// provider's runtime reports about itself. Spec 010's initialize result and tool/provenance's ProvenanceProvider
// both refer to it, so no contract holds a copy.

import "@typespec/json-schema";
import "../provider/manifest.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.github.io/benchhand/contracts/common/runtime/")
namespace Common.Runtime;

/** Provisional: the runtime shapes every benchhand contract shares. tool/provenance's ProvenanceProvider.runtime refers to RuntimeReport, and spec 010's initialize result will too */
@summary("benchhand runtime shapes, provisional")
@id("https://benchhand.github.io/benchhand/contracts/common/runtime.schema.json")
@extension("x-version", "0.1.0")
@extension("x-status", "provisional")
union Runtime {
  unknown,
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
  addons: Provider.Manifest.FreecadAddon[];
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
