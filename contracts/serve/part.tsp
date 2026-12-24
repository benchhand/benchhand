// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The body of GET /api/parts/<PN> (design-v8.8-m6 §M6.1; bead bhn-bn3w.9.31): one part of a saved version's tree,
// its part.toml and its entity documents (M2.4). The part file is project/part's and each entity is
// store/entities', never a copy.

import "@typespec/json-schema";
import "../project/part.tsp";
import "../store/entities.tsp";
import "../store/manifest.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/serve/part/")
@extension(
  "x-history",
  #[
    #{
      version: "0.1.0",
      note: """
        `serve/part.schema.json` (version `0.1.0`) is provisional and new (design-v8.8-m6 §M6.1; bead `bhn-bn3w.9.31`). Its root, `ServePart`, is the body of `GET /api/parts/<PN>`: `version`, the saved version whose tree was read, `pn`, `part`, the part's `part.toml` as `project/part`'s `PartFile`, and `entities`, the entity documents the save derived from it (`store/entities`), by key, at most 10,000. Migration note: none, because the contract is new.
        """,
    }
  ]
)
namespace Serve.Part;

/** Provisional: the body of GET /api/parts/<PN>, from a saved version's tree (design-v8.8-m6 §M6.1). part is the part.toml as the version holds it, its parameters by the name the model reads; entities are the documents the save derived from it, the part and its parameters, inputs, hints, drawing and load cases, ordered by key. A part number the version doesn't hold is serve/error's 404. The object is closed */
@summary("ServePart")
@id("https://benchhand.dev/contracts/serve/part.schema.json")
@extension("x-version", "0.1.0")
@extension("x-status", "provisional")
@extension("x-route", "GET /api/parts/<PN>")
model ServePart {
  /** The saved version whose tree the part was read from */
  version: Store.Manifest.ManifestSemver;

  pn: global.Project.Shared.ProjectPartNumber;
  part: global.Project.Part.PartFile;

  /** The part's entity documents, ordered by key, at most 10,000 */
  @maxItems(10000)
  entities: Store.Entities.EntityDocument[];
}

@@example(
  ServePart,
  #{
    version: "0.2.0",
    pn: "LMP-0004",
    part: #{
      title: "Lamp head housing",
      supply: "make",
      material: "petg",
      process: "fdm",
      mass_target_g: 60,
      `model`: "model.py",
      parameters: #{ wall: #{ value: 2, min: 1.6, max: 4 } },
    },
    entities: #[
      #{
        schema: "benchhand.part/1",
        key: "LMP-0004",
        title: "Lamp head housing",
        supply: "make",
        material: "petg",
        process: "fdm",
        mass_target_g: 60,
        `model`: "model.py",
      },
      #{
        schema: "benchhand.parameter/1",
        key: "LMP-0004/wall",
        value: 2,
        min: 1.6,
        max: 4,
      }
    ],
  }
);
