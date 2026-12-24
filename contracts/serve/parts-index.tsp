// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The body of GET /api/parts/index (design-v8.8-m6 §M6.1; bead bhn-bn3w.9.31): one row per part of a saved
// version's tree, its part number with the fields of its part.toml that a list shows. Each field is
// project/part's, never a copy.

import "@typespec/json-schema";
import "../project/part.tsp";
import "../store/manifest.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/serve/parts-index/")
@extension(
  "x-history",
  #[
    #{
      version: "0.1.0",
      note: """
        `serve/parts-index.schema.json` (version `0.1.0`) is provisional and new (design-v8.8-m6 §M6.1; bead `bhn-bn3w.9.31`). Its root, `ServePartsIndex`, is the body of `GET /api/parts/index`: `version`, the saved version whose tree was read, and `parts`, one `ServePartRow` per part by part number, at most 10,000, holding `pn` and the `title`, `supply`, `material` and `process` of its `part.toml`, as `project/part`'s `PartFile` types them. Migration note: none, because the contract is new.
        """,
    }
  ]
)
namespace Serve.PartsIndex;

/** Provisional: the body of GET /api/parts/index, from the part.toml files of a saved version's tree (design-v8.8-m6 §M6.1). version names the version read; parts holds one row per part, by part number. The object is closed */
@summary("ServePartsIndex")
@id("https://benchhand.dev/contracts/serve/parts-index.schema.json")
@extension("x-version", "0.1.0")
@extension("x-status", "provisional")
@extension("x-route", "GET /api/parts/index")
model ServePartsIndex {
  /** The saved version whose tree the parts were read from */
  version: Store.Manifest.ManifestSemver;

  /** One row per part, ordered by part number, at most 10,000 */
  @maxItems(10000)
  parts: ServePartRow[];
}

/** One part of the version: its part number and the fields of its part.toml that a list shows */
model ServePartRow {
  pn: global.Project.Shared.ProjectPartNumber;
  ...PickProperties<
    global.Project.Part.PartFile,
    "title" | "supply" | "material" | "process"
  >;
}

@@example(
  ServePartsIndex,
  #{
    version: "0.2.0",
    parts: #[
      #{
        pn: "LMP-0001",
        title: "Lamp base",
        supply: "make",
        material: "petg",
        process: "fdm",
      },
      #{
        pn: "LMP-0004",
        title: "Lamp head housing",
        supply: "make",
        material: "petg",
        process: "fdm",
      },
      #{ pn: "LMP-0009", title: "M3 x 8 screw", supply: "buy" }
    ],
  }
);
