// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// A deleted version's tombstone, the blob that <P>/deleted/<tag-object-oid> names (design-v8.7 §§3, 4 Taken names,
// 5 Delete). Delete (M5.3) writes it; a named save reads it (M2.8), so a deleted version's name is never taken
// again. The format field is the record's format dispatch key [C-40].

import "@typespec/json-schema";
import "./intent.tsp";
import "./manifest.tsp";
import "./pending-save.tsp";
import "./result.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/store/tombstone/")
@extension(
  "x-history",
  #[
    #{
      version: "0.2.0",
      note: """
        `store/tombstone.schema.json` moves from 0.1.0 to 0.2.0, a breaking change, announced by the minor version while the contract is 0.x (review of bead `bhn-dvcjf.3`, M5.3). `TombstoneRecord` gains a required `tag_name`, the exact name of the deleted version's tag without `refs/tags/`. A delete, a release and the open's settling match a name against `tag_name` or `version` exactly, never by suffix, and the settling finds the tag's ref by `tag_name` after `git gc` dropped the tag object. `tag_object` must equal the last segment of the ref `<P>/deleted/<tag-object-oid>` that names the blob; a blob under another key is no tombstone. Migration note: none, because nothing wrote a tombstone before M5.3's delete, which writes 0.2.0.
        """,
    },
    #{
      version: "0.1.0",
      note: """
        `store/tombstone.schema.json` (version `0.1.0`) is provisional and new. Its root, `TombstoneRecord`, is the blob that `<P>/deleted/<tag-object-oid>` names once a version is deleted (design-v8.7 §§3, 4 Taken names, 5 Delete; beads `bhn-gp6tx.9` and M5.3). It holds `format` (`benchhand.tombstone/1`, the format dispatch key [C-40]), `version`, `tag_object`, `version_commit`, `build_commit`, `deleted_at`, and the deleted version's line edges `previous` and `merged`. A named save reads `version`, so a deleted version's name is taken. Migration note: none, because the contract is new.
        """,
    }
  ]
)
namespace Store.Tombstone;

/** Provisional: a deleted version, the blob that <P>/deleted/<tag-object-oid> names (design-v8.7 §5 Delete). version is the deleted version's semver, a name no save of the project takes again; tag_name the exact name its tag had, without refs/tags/; tag_object and version_commit are what its tag named and peeled to, and tag_object equals the last segment of the ref that names this blob; build_commit its build, or null with none; deleted_at when it was deleted, in UTC to the second; previous and merged its line edges, or null. The object is closed */
@summary("TombstoneRecord")
@id("https://benchhand.dev/contracts/store/tombstone.schema.json")
@extension("x-version", "0.2.0")
@extension("x-status", "provisional")
model TombstoneRecord {
  format: "benchhand.tombstone/1";
  version: Store.Manifest.ManifestSemver;
  tag_name: Store.PendingSave.TagName;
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
    tag_name: "v0.2.0",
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
