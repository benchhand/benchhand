// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The version.restore tool (design-v8.7 §5 Restore; bead bhn-gp6tx.12, M2.11): the MCP surface of the restore of a
// saved version over a write plan, without autosave.

import "@typespec/json-schema";
import "../store/intent.tsp";
import "../store/manifest.tsp";
import "../tool/descriptor.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/version/restore/")
@extension(
  "x-history",
  #[
    #{
      version: "0.1.0",
      note: """
        `version/restore.schema.json` (version `0.1.0`) is provisional and new. Its root, `VersionRestoreInput`, is the arguments of `version.restore` (design-v8.7 §5 Restore; bead `bhn-gp6tx.12`, M2.11): the required `version`, the name of a saved version of the open project, and `op_id`, a ULID the caller makes for each new call. The root carries the write tool `versionRestoreTool`: `sync`, stage-gate class `none`, phase 3, `v8_layout`, no flag, and annotations that are destructive, since it replaces the project's files, and idempotent, since a retry with the `op_id` returns the first reply. Its `$defs` hold the payload, `VersionRestorePayload`: the `version` restored and `to`, the version commit the folder now holds. A restore that stopped with its write plan kept, as after a `write.conflict`, and any refusal are the envelope's error, with the core's findings. Migration note: none, because the contract is new.
        """,
    }
  ]
)
namespace Version.Restore;

const versionRestoreTool: Tool.Descriptor.ToolDescriptor = #{
  name: "version.restore",
  title: "Restore a saved version",
  description: "Puts the open project's files back as a saved version holds them. First it takes a draft of every file it will change, so nothing in the folder is lost, then it writes each file through a write plan: a file an editor changed meanwhile gives write.conflict and keeps its bytes, and the plan waits for benchhand's --resume or --abort. Git's HEAD, the branch and the index are never touched. op_id is a ULID you make for each new call: a retry with the same op_id returns the first reply and changes nothing. A version this project hasn't saved is restore.version_unknown, and an interrupted write plan is write.interrupted, each with nothing changed. Takes the project lock.",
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

/** Provisional: the arguments of version.restore (design-v8.7 §5 Restore; bead bhn-gp6tx.12). The root carries the versionRestoreTool descriptor, and the payload is VersionRestorePayload */
@summary("benchhand version.restore arguments, provisional")
@id("https://benchhand.dev/contracts/version/restore.schema.json")
@extension("x-version", "0.1.0")
@extension("x-status", "provisional")
@extension("x-tool", versionRestoreTool)
@extension("x-tool-payload", VersionRestorePayload)
model VersionRestoreInput {
  /** The saved version to restore, such as 0.1.0 */
  @maxLength(256)
  version: Store.Manifest.ManifestSemver;

  /** A ULID you make for each new call; a retry with the same op_id returns the first reply */
  op_id: Store.Intent.Ulid;
}

/** What version.restore returns once its plan finished: the version restored and to, the version commit the project's files now match */
model VersionRestorePayload {
  version: Store.Manifest.ManifestSemver;
  to: Store.Intent.ObjectId;
}

@@example(
  VersionRestoreInput,
  #{ version: "0.1.0", op_id: "01JH0000000000000000000003" }
);
@@example(
  VersionRestorePayload,
  #{ version: "0.1.0", to: "2222222222222222222222222222222222222222" }
);
