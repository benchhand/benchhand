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
      version: "0.3.0",
      note: """
        `version/delete.schema.json` moves from 0.2.0 to 0.3.0, breaking (bead `bhn-yotcr`): 0.2.0's sealed `VersionDeleteStopped` refuses the new property, and 0.3.0's refuses a 0.2.0 reply. `VersionDeleteStopped` replaces the boolean `published` with the required enum `publication`: `published` when the tombstone of this version is in place, so every reader hides it and the next open or a rerun finishes the delete; `not_published` when the read of that ref proves it isn't, so the version stays and a rerun deletes it; `unknown` when libgit2 couldn't read it. `unknown` means the tombstone may already be in place: rerun `version.delete` with the same `tag_object` once reads work again, which finishes the delete if its tombstone is in place and deletes the version if not. Migration note: a consumer that read `published` reads `publication`, and never takes `unknown` for "the version stays".
        """,
    },
    #{
      version: "0.2.0",
      note: """
        `version/delete.schema.json` moves from 0.1.0 to 0.2.0, additive (design-v8.7 §3, What `published` means; §14 M5.5; bead `bhn-dvcjf.5`). The payload is now `VersionDeleteResult`, one of two shapes. `VersionDeletePayload`, on `ok`, is 0.1.0's payload, unchanged. `VersionDeleteStopped`, on the `error` of a write that an ENOSPC, an EIO or a failed sync stopped (`store.write_failed` or `store.sync_failed`), holds only `published`: true when the tombstone of this version, under the key `tag_object` names, is in place, so every reader hides the version and the next open or a rerun finishes the delete, and false when it isn't, so the version stays and a rerun deletes it. A refusal carries no payload, as before. Migration note: a consumer reads `published` on such an `error`, where the finding codes alone don't say whether the version is deleted.
        """,
    },
    #{
      version: "0.1.0",
      note: """
        `version/delete.schema.json` (version `0.1.0`) is provisional and new (design-v8.7 §5 Delete; bead `bhn-dvcjf.3`, M5.3). Its root, `VersionDeleteArguments`, is the arguments of `version.delete`: `version`, and `tag_object`, the tag object the caller read for it from `version.list` or `version.save`, which binds the call to that one object, and it carries its write tool (`sync`, stage-gate class `none`, phase 3, `v8_layout`, destructive, idempotent since a rerun with the same `tag_object` gives the first reply and never deletes another object). The payload, `VersionDeletePayload`, names the deleted `version`, its `tombstone` ref `<P>/deleted/<tag-object-oid>` and the tombstone `record` that ref names. Migration note: none, because the contract is new.
        """,
    }
  ]
)
namespace Version.Delete;

const versionDeleteTool: Tool.Descriptor.ToolDescriptor = #{
  name: "version.delete",
  title: "Delete a saved version",
  description: "Deletes a saved version of the open project: it writes the version's tombstone, refs/benchhand/<project-id>/deleted/<tag-object-oid>, then deletes the version's tag and its kept build ref. The tombstone keeps the version's name taken, so no later save takes it, and keeps its previous and merged line edges. Every reader hides the tag from then on, even when a fetch brings it back, and the next open deletes it again. A released version gives delete.released. A version with a pending release gives delete.pending until release.withdraw clears it or release.compose issues it; so does one that a worktree's head, running write plan or unfinished save names, such as the version the last save made. A worktree state that can't be read gives delete.worktree_unreadable, and a version this project has no live tag of gives delete.version_unknown; each changes nothing. tag_object binds the call to one tag object, as version.list or version.save gave it: a live tag of that version that holds another object, such as one another clone made and a fetch brought, gives delete.tag_moved and stays. A rerun after a lost reply or a crash finds the tombstone of that object, finishes the delete and gives the same reply. Runs under the project lock, at any flow stage, on the project the session bound; a folder that holds another project now gives project.stale_open.",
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

/** Provisional: the arguments of version.delete (design-v8.7 §5 Delete). version names a saved version of the open project, by its exact semver or its exact tag name; tag_object is the tag object its tag named when the caller read it, so the call deletes only that object. The payload is VersionDeleteResult */
@summary("benchhand version.delete arguments, provisional")
@id("https://benchhand.dev/contracts/version/delete.schema.json")
@extension("x-version", "0.3.0")
@extension("x-status", "provisional")
@extension("x-tool", versionDeleteTool)
@extension("x-tool-payload", VersionDeleteResult)
model VersionDeleteArguments {
  /** The saved version, by its name or its tag's */
  @minLength(1)
  @maxLength(300)
  version: string;

  /** The tag object of the version's tag, as version.list or version.save gave it */
  tag_object: Store.Intent.ObjectId;
}

/** What version.delete returns: VersionDeletePayload on ok, the deleted version, and VersionDeleteStopped on the error of a write that stopped, which says whether its tombstone is in place */
union VersionDeleteResult {
  VersionDeletePayload,
  VersionDeleteStopped,
}

/** A delete that an ENOSPC, an EIO or a failed sync stopped, with the core's finding on the envelope */
model VersionDeleteStopped {
  /** Whether the tombstone of this version is in place: published, every reader hides it and the next open or a rerun finishes the delete; not_published, the read of that ref proves it isn't, the version stays and a rerun deletes it; unknown, libgit2 couldn't read it, so the tombstone may be in place and rerunning version.delete with the same tag_object settles either way */
  publication: VersionDeletePublication;
}

/** Whether the commit point of a stopped write is in place: published, not_published as its read proves, or unknown when libgit2 couldn't read it */
union VersionDeletePublication {
  "published",
  "not_published",
  "unknown",
}

/** What version.delete returns on ok: the deleted version, its tombstone's ref and the tombstone record that ref names */
model VersionDeletePayload {
  version: Store.Manifest.ManifestSemver;

  /** refs/benchhand/<project-id>/deleted/<tag-object-oid> */
  @minLength(1)
  @maxLength(200)
  tombstone: string;

  record: Store.Tombstone.TombstoneRecord;
}

@@example(
  VersionDeleteArguments,
  #{ version: "0.2.0", tag_object: "1111111111111111111111111111111111111111" }
);
@@example(VersionDeleteStopped, #{ publication: "not_published" });
@@example(VersionDeleteStopped, #{ publication: "published" });
@@example(VersionDeleteStopped, #{ publication: "unknown" });
@@example(
  VersionDeletePayload,
  #{
    version: "0.2.0",
    tombstone: "refs/benchhand/01JH0000000000000000000001/deleted/1111111111111111111111111111111111111111",
    record: #{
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
    },
  }
);
