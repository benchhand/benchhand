// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The version.restore tool (design-v8.7 §5 Restore; bead bhn-gp6tx.12, M2.11): the MCP surface of the restore of a
// saved version over a write plan, without autosave.

import "@typespec/json-schema";
import "../store/intent.tsp";
import "../store/manifest.tsp";
import "../tool/descriptor.tsp";
import "./save.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("${ID_PREFIX}version/restore/")
@extension(
  "x-history",
  #[
    #{
      version: "0.4.0",
      note: """
        `version/restore.schema.json` version `0.4.0` adds the optional `remove_newly_managed` (bead `bhn-lnuka`). A save now captures `docs/**`, so a restore of a version saved before that, or under a `benchhand.toml` whose globs didn't make a path source, no longer removes the live files it never held: it keeps each, and names them in the warning `restore.paths_kept`. `remove_newly_managed: true`, which the user asks for, removes them as before. The change is additive, so the minor version goes up. Migration note: none; a call without it keeps those files, where 0.3.0 removed them. It follows 0.3.0, which made `op_id` optional, and builds on it.
        """,
    },
    #{
      version: "0.3.0",
      note: """
        `version/restore.schema.json` 0.3.0 makes `op_id` optional on `version.restore` (bead `bhn-9rd01`). A call that leaves it out gets a ULID the server makes, and the envelope's `op_id` (`envelope/envelope` 0.10.0) reports the one the write ran on, so a caller that wants to retry has it; a call that gives one works as before. Every caller had to make a ULID, which cost an agent a hand-written generator in each script. The change loosens a required argument, so it is additive. Its `idempotentHint` is now false: a call that leaves `op_id` out and is sent again runs as a new write, so only a caller that gives its own `op_id` before the first attempt can retry safely. Migration note: none.
        """,
    },
    #{
      version: "0.2.2",
      note: """
        `version/restore.schema.json` version `0.2.2` changes only what the descriptor says (the owner's decision of 2026-12-24; bead `bhn-y0fx9`): a restore that stopped with its write plan kept is finished by the tool `write.replay`, which an agent may now call in either direction, as well as by `benchhand replay --resume` or `benchhand replay --abort`, and the description names the tool where it said that only the user finished it, with direction resume, and abort only when the user asked to go back or a resume is refused. The shape is unchanged. Migration note: none.
        """,
    },
    #{
      version: "0.2.1",
      note: """
        `version/restore.schema.json` version `0.2.1` changes only what the descriptor says (bead `bhn-y0fx9`): a restore that stopped with its write plan kept is finished by `benchhand replay --resume` or `benchhand replay --abort`, which the description now names where it said that no command finished it. The shape is unchanged. Migration note: none.
        """,
    },
    #{
      version: "0.2.0",
      note: """
        `version/restore.schema.json` moves from 0.1.0 to 0.2.0, a breaking change, announced by the minor version while the contract is 0.x (review of bead `bhn-gp6tx.12`). The payload, `VersionRestorePayload`, gives the stored reply as the core stored it: `direction`, `resume` or `abort`, `to`, the commit the plan ended at, and `version`, the saved version that commit's own manifest names, read from the commit and never from the tags, so a tag removed since doesn't change the reply; `version` is null after an abort, when `to` is the draft taken before the restore. A restore finished by `resume` is `ok`; one finished by `abort` is an error with `restore.aborted` and the same payload. `op_id` is now `Version.Save.OperationId`, a ULID whose first character is at most 7, so the schema refuses an ID above 128 bits at `/op_id`. The descriptor names `op_id` as its `idempotency_key`, so the audit and provenance digests of the arguments leave it out. Migration note: a consumer reads `version` and `to` as before, and `direction`.
        """,
    },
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
  description: "Puts the open project's files back as a saved version holds them. First it takes a draft of every file it will change, so nothing in the folder is lost, then it writes each file through a write plan: a file an editor changed meanwhile gives write.conflict and keeps its bytes, and the plan's intent stays, which blocks every benchhand write in this worktree until write.replay finishes it: call it with direction resume, and with abort only when the user asked to go back or a resume is refused, as its description says. benchhand replay --resume and --abort do the same from the command line. A file the version never managed, because it was saved before benchhand captured its path, such as docs/ before 0.3.0, or under a benchhand.toml that didn't make it source, stays, and the warning restore.paths_kept names it; remove_newly_managed: true, only when the user asks, removes it. Git's HEAD, the branch and the index are never touched. op_id is a ULID you make now for each new call: a retry with the same op_id returns the first reply and changes nothing, and one made more than 30 days ago with no stored reply is op.expired. The payload's direction is resume when the files reached the version, and abort when a replay went back to the draft, which is an error with restore.aborted. A version this project hasn't saved is restore.version_unknown, and an interrupted write plan, this op_id's included, is write.interrupted, each with nothing changed. Takes the project lock.",
  access: "write",
  stage_gate_class: "none",
  execution_mode: "sync",
  idempotency_key: "op_id",
  phase: 3,
  v8_layout: true,
  annotations: #{
    read_only: false,
    destructive: true,
    idempotent: false,
    open_world: false,
  },
};

/** Provisional: the arguments of version.restore (design-v8.7 §5 Restore; bead bhn-gp6tx.12). The root carries the versionRestoreTool descriptor, whose idempotency key field is op_id, and the payload is VersionRestorePayload. The example's op_id only shows the form: its time is long past, so a call takes a ULID made now */
@summary("benchhand version.restore arguments, provisional")
@id("${ID_PREFIX}version/restore.schema.json")
@extension("x-version", "0.4.0")
@extension("x-status", "provisional")
@extension("x-tool", versionRestoreTool)
@extension("x-tool-payload", VersionRestorePayload)
model VersionRestoreInput {
  /** The saved version to restore, such as 0.1.0 */
  @maxLength(256)
  version: Store.Manifest.ManifestSemver;

  /** The call's id, a ULID, optional. A retry with the op_id of a write that finished returns its stored first reply and writes nothing; a refusal stores none. To retry safely after a lost reply, give your own op_id before the first attempt: a call that leaves it out gets a new one, which only the result's op_id reports, so the same call sent again runs as a new write */
  op_id?: Version.Save.OperationId;

  /** True only when the user asks to remove the files the version never managed, because it was saved before their path was source; without it the restore keeps them and names them in restore.paths_kept */
  remove_newly_managed?: boolean;
}

/** What version.restore returns once its plan finished, as the restore stored it: direction, resume when the project's files reached the version and abort when a replay went back, to, the commit the plan ended at, and version, the saved version to's own manifest names, or null after an abort, when to is the draft taken before the restore. An abort is the envelope's error, with restore.aborted */
model VersionRestorePayload {
  direction: "resume" | "abort";
  to: Store.Intent.ObjectId;
  version: Store.Manifest.ManifestSemver | null;
}

@@example(
  VersionRestoreInput,
  #{ version: "0.1.0", op_id: "01JH0000000000000000000003" }
);
@@example(
  VersionRestorePayload,
  #{
    direction: "resume",
    to: "2222222222222222222222222222222222222222",
    version: "0.1.0",
  }
);
@@example(
  VersionRestorePayload,
  #{
    direction: "abort",
    to: "5555555555555555555555555555555555555555",
    version: null,
  }
);
