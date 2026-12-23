// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// A deleted version's tombstone, the blob that <P>/deleted/<tag-object-oid> names (design-v8.7 §§3, 4 Taken names,
// 5 Delete). Delete (M5.3) writes it; a named save reads it (M2.8), so a deleted version's name is never taken
// again. The format field is the record's format dispatch key [C-40].

import "@typespec/json-schema";
import "./intent.tsp";
import "./manifest.tsp";
import "./result.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/store/tombstone/")
@extension(
  "x-history",
  #[
    #{
      version: "0.1.0",
      note: """
        `store/tombstone.schema.json` (version `0.1.0`) is provisional and new. Its root, `TombstoneRecord`, is the blob that `<P>/deleted/<tag-object-oid>` names once a version is deleted (design-v8.7 §§3, 4 Taken names, 5 Delete; beads `bhn-gp6tx.9` and M5.3). It holds `format` (`benchhand.tombstone/1`, the format dispatch key [C-40]), `version`, `tag_object`, `version_commit`, `build_commit`, `deleted_at`, and the deleted version's line edges `previous` and `merged`. A named save reads `version`, so a deleted version's name is taken. Migration note: none, because the contract is new.
        """,
    }
  ]
)
namespace Store.Tombstone;

/** Provisional: a deleted version, the blob that <P>/deleted/<tag-object-oid> names (design-v8.7 §5 Delete). version is the deleted version's semver, a name no save of the project takes again; tag_object and version_commit are what its tag named and peeled to; build_commit its build, or null with none; deleted_at when it was deleted, in UTC to the second; previous and merged its line edges, or null. The object is closed */
@summary("TombstoneRecord")
@id("https://benchhand.dev/contracts/store/tombstone.schema.json")
@extension("x-version", "0.1.0")
@extension("x-status", "provisional")
model TombstoneRecord {
  format: "benchhand.tombstone/1";
  version: Store.Manifest.ManifestSemver;
  tag_object: Store.Intent.ObjectId;
  version_commit: Store.Intent.ObjectId;
  build_commit: Store.Intent.ObjectId | null;
  deleted_at: Store.Result.ResultTimestamp;
  previous: Store.Manifest.LineEdge | null;
  merged: Store.Manifest.LineEdge | null;
}

@@example(
  TombstoneRecord,
  #{
    format: "benchhand.tombstone/1",
    version: "0.2.0",
    tag_object: "1111111111111111111111111111111111111111",
    version_commit: "2222222222222222222222222222222222222222",
    build_commit: null,
    deleted_at: "2026-12-23T10:00:00Z",
    previous: #{
      version: "0.1.0",
      version_commit: "3333333333333333333333333333333333333333",
    },
    merged: null,
  }
);
