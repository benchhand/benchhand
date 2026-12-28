// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// version.delete: delete a saved version and leave its tombstone, which keeps its name taken and its line edges
// (design-v8.7 §5 Delete; bead bhn-dvcjf.3, M5.3).

import "@typespec/json-schema";
import "../store/tombstone.tsp";
import "../tool/descriptor.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/version/delete/")
@extension(
  "x-history",
  #[
    #{
      version: "0.1.0",
      note: """
        `version/delete.schema.json` (version `0.1.0`) is provisional and new (design-v8.7 §5 Delete; bead `bhn-dvcjf.3`, M5.3). Its root, `VersionDeleteArguments`, is the arguments of `version.delete`, only `version`, and carries its write tool (`sync`, stage-gate class `none`, phase 3, `v8_layout`, destructive, idempotent since a rerun gives the first reply). The payload, `VersionDeletePayload`, names the deleted `version`, its `tombstone` ref `<P>/deleted/<tag-object-oid>` and the tombstone `record` that ref names. Migration note: none, because the contract is new.
        """,
    }
  ]
)
namespace Version.Delete;

const versionDeleteTool: Tool.Descriptor.ToolDescriptor = #{
  name: "version.delete",
  title: "Delete a saved version",
  description: "Deletes a saved version of the open project: it writes the version's tombstone, refs/benchhand/<project-id>/deleted/<tag-object-oid>, then deletes the version's tag and its kept build ref. The tombstone keeps the version's name taken, so no later save takes it, and keeps its previous and merged line edges. Every reader hides the tag from then on, even when a fetch brings it back, and the next open deletes it again. A released version gives delete.released. A version with a pending release gives delete.pending until release.withdraw clears it or release.compose issues it; so does one that a worktree's head, running write plan or unfinished save names, such as the version the last save made. A worktree state that can't be read gives delete.worktree_unreadable, and a version this project has no live tag of gives delete.version_unknown; each changes nothing. A rerun after a crash finishes the delete and gives the same reply. Runs under the project lock, at any flow stage.",
  access: "write",
  stage_gate_class: "none",
  execution_mode: "sync",
  phase: 3,
  v8_layout: true,
  annotations: #{
    read_only: false,
    destructive: true,
    idempotent: true,
    open_world: false,
  },
};

/** Provisional: the arguments of version.delete (design-v8.7 §5 Delete). version names a saved version of the open project, without its tag prefix or with it. The payload is VersionDeletePayload */
@summary("benchhand version.delete arguments, provisional")
@id("https://benchhand.dev/contracts/version/delete.schema.json")
@extension("x-version", "0.1.0")
@extension("x-status", "provisional")
@extension("x-tool", versionDeleteTool)
@extension("x-tool-payload", VersionDeletePayload)
model VersionDeleteArguments {
  /** The saved version, by its name or its tag's */
  @minLength(1)
  @maxLength(300)
  version: string;
}

/** What version.delete returns: the deleted version, its tombstone's ref and the tombstone record that ref names */
model VersionDeletePayload {
  version: Store.Manifest.ManifestSemver;

  /** refs/benchhand/<project-id>/deleted/<tag-object-oid> */
  @minLength(1)
  @maxLength(200)
  tombstone: string;

  record: Store.Tombstone.TombstoneRecord;
}

@@example(VersionDeleteArguments, #{ version: "0.2.0" });
@@example(
  VersionDeletePayload,
  #{
    version: "0.2.0",
    tombstone: "refs/benchhand/01JH0000000000000000000001/deleted/1111111111111111111111111111111111111111",
    record: #{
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
    },
  }
);
