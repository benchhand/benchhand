// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The body of GET /api/files/<V> (design-v8.8-m6 §M6.1; bead bhn-bn3w.9.31): the files of a saved version's tree,
// each by its path and size. The bytes come through the server's bounded file route, never in this body.

import "@typespec/json-schema";
import "../common/finding.tsp";
import "../store/manifest.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/serve/files/")
@extension(
  "x-history",
  #[
    #{
      version: "0.1.0",
      note: """
        `serve/files.schema.json` (version `0.1.0`) is provisional and new (design-v8.8-m6 §M6.1; bead `bhn-bn3w.9.31`). Its root, `ServeFiles`, is the body of `GET /api/files/<V>`: `version`, `version_commit`, and `files`, one `ServeFile` per file of the version's tree by path, at most 100,000, each its `path`, relative to the project folder, and its `size` in bytes. Migration note: none, because the contract is new.
        """,
    }
  ]
)
namespace Serve.Files;

/** Provisional: the body of GET /api/files/<V>, the files of the version's tree, read from the version commit (design-v8.8-m6 §M6.1). The names and sizes only: the bytes come through the server's bounded file route. The object is closed */
@summary("ServeFiles")
@id("https://benchhand.dev/contracts/serve/files.schema.json")
@extension("x-version", "0.1.0")
@extension("x-status", "provisional")
@extension("x-route", "GET /api/files/<V>")
model ServeFiles {
  version: Store.Manifest.ManifestSemver;
  version_commit: Store.Manifest.CommitId;

  /** One entry per file of the tree, ordered by path, at most 100,000 */
  @maxItems(100000)
  files: ServeFile[];
}

/** One file of the version's tree */
model ServeFile {
  /** Relative to the project folder, with / separators */
  path: Common.Finding.ProjectPath;

  /** In bytes */
  @minValue(0)
  size: integer;
}

@@example(
  ServeFiles,
  #{
    version: "0.2.0",
    version_commit: "4444444444444444444444444444444444444444",
    files: #[
      #{ path: "benchhand.toml", size: 412 },
      #{ path: "parts/LMP-0004/model.py", size: 2310 },
      #{ path: "parts/LMP-0004/part.toml", size: 388 }
    ],
  }
);
