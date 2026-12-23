// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The version.save tool (design-v8.7 §§4, 5 Named save, 12; bead bhn-gp6tx.12, M2.11): the MCP surface of the named
// save, which captures the project folder and publishes it as a version under the tag <pfx><semver>.

import "@typespec/json-schema";
import "../process/check-result.tsp";
import "../store/intent.tsp";
import "../store/manifest.tsp";
import "../store/pending-save.tsp";
import "../tool/descriptor.tsp";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/version/save/")
@extension(
  "x-history",
  #[
    #{
      version: "0.1.0",
      note: """
        `version/save.schema.json` (version `0.1.0`) is provisional and new. Its root, `VersionSaveInput`, is the arguments of `version.save` (design-v8.7 §5 Named save; bead `bhn-gp6tx.12`, M2.11): a required `message`, at most 65,536 characters with one that isn't white space, a required `op_id`, a ULID the caller makes for each new call, and an optional `version`, a semver the caller chooses over the suggestion. The root carries the write tool `versionSaveTool`: `sync`, stage-gate class `none`, phase 3, `v8_layout`, no flag, and annotations that are neither read-only nor destructive, and idempotent, since a retry with the `op_id` returns the first reply. Its `$defs` hold the payload, `VersionSavePayload`: the `version`, its `tag`, the `tag_object`, the `version_commit`, `base`, the commit the version follows in git or null in an unborn repository, the `disposition` of the branch, worktree-file and index update, the save `checks`, the `suggestion` and `retried`, true when the `op_id` found an earlier save's reply. A message past 64 KiB as UTF-8, a refusal and a save whose settlement waits are the envelope's error, with the core's findings. Migration note: none, because the contract is new.
        """,
    }
  ]
)
namespace Version.Save;

const versionSaveTool: Tool.Descriptor.ToolDescriptor = #{
  name: "version.save",
  title: "Save a version",
  description: "Saves the open project as a named version: captures the project folder, derives its entities, resolves its machines from the machine library and the project's machines.toml, runs the save checks, which record and never block, and publishes the version under the tag <prefix><semver>. Without a version it takes the suggested one, the previous version bumped by the largest change since; a chosen version must be a valid semver above the previous one. Refuses with save.no_change when the source and the machine snapshots equal the previous version's, and makes no version on any refusal. op_id is a ULID you make for each new save: a retry with the same op_id after a lost reply returns the first reply and makes no second version. With [git] branch = \"always\" the branch, the managed files and the index move to the version too. Takes the project lock and HEAD.lock while it runs.",
  access: "write",
  stage_gate_class: "none",
  execution_mode: "sync",
  phase: 3,
  v8_layout: true,
  annotations: #{
    read_only: false,
    destructive: false,
    idempotent: true,
    open_world: false,
  },
};

/** Provisional: the arguments of version.save (design-v8.7 §5 Named save; bead bhn-gp6tx.12). The root carries the versionSaveTool descriptor, and the payload is VersionSavePayload. A message past 64 KiB as UTF-8 is the tool's save.too_large, and nothing is written */
@summary("benchhand version.save arguments, provisional")
@id("https://benchhand.dev/contracts/version/save.schema.json")
@extension("x-version", "0.1.0")
@extension("x-status", "provisional")
@extension("x-tool", versionSaveTool)
@extension("x-tool-payload", VersionSavePayload)
model VersionSaveInput {
  /** What the version holds, in a line or a few: it goes into the manifest and the version commit's message */
  @minLength(1)
  @maxLength(65536)
  @pattern("[^ \\t\\n\\r]")
  message: string;

  /** A ULID you make for each new save; a retry with the same op_id returns the first reply */
  op_id: Store.Intent.Ulid;

  /** The version to save as, over the suggestion: a valid semver above the previous version */
  @maxLength(256)
  version?: Store.Manifest.ManifestSemver;
}

/** What version.save returns: the version and its tag, the tag object and the version commit, base, the commit the version follows in git, or null in an unborn repository, the disposition of the branch, worktree-file and index update, the save checks, the suggestion, and retried, true when the op_id found the reply of an earlier save */
model VersionSavePayload {
  version: Store.Manifest.ManifestSemver;
  tag: Store.PendingSave.TagName;
  tag_object: Store.Intent.ObjectId;
  version_commit: Store.Intent.ObjectId;
  base: Store.Intent.ObjectId | null;
  disposition: Store.PendingSave.SaveDisposition;
  checks: Process.CheckResult.CheckResult[];
  suggestion: Store.PendingSave.SaveSuggestion;
  retried: boolean;
}

@@example(
  VersionSaveInput,
  #{
    message: "Raise the knuckle radius to 9.5 mm",
    op_id: "01JH0000000000000000000002",
  }
);
@@example(
  VersionSavePayload,
  #{
    version: "0.1.1",
    tag: "v0.1.1",
    tag_object: "1111111111111111111111111111111111111111",
    version_commit: "2222222222222222222222222222222222222222",
    base: "3333333333333333333333333333333333333333",
    disposition: #{ outcome: "skipped", reason: "tag_only" },
    checks: #[],
    suggestion: #{
      previous: "0.1.0",
      suggested: "0.1.1",
      bump: "patch",
      reasons: #[
        #{
          code: "semver.parameter_changed",
          bump: "patch",
          subject: "LMP-0004/knuckle_r",
        }
      ],
    },
    retried: false,
  }
);
