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
@baseUri("${ID_PREFIX}version/save/")
@extension(
  "x-history",
  #[
    #{
      version: "0.5.0",
      note: """
        `version/save.schema.json` moves from 0.4.0 to 0.5.0, a breaking change, announced by the minor version while the contract is 0.x: it adds the optional argument `dry_run` and a third payload shape (bead `bhn-ylhmg`). This change was first written as part of 0.3.0, re-cut onto 0.3.1 (PR #1838) and then onto 0.4.0, which made `op_id` optional, and builds on it (PR #1842). With `dry_run: true` the call runs what a save runs up to its naming (the capture, the record findings, the machines, the save checks and the suggestion) and stops there: it makes no tag, version commit, draft, record or stored reply, so the `op_id` stays free and no version number is used. Its `ok` payload is the new `VersionSaveChecked`: `dry_run`, always true, the `version` and `tag` a save would take now, or null when the suggestion refuses, whose finding is then among the envelope's, the save `checks`, the `suggestion` or null, and `published`, always false. Its envelope verdict is `fail` with an error finding, `unknown` with a `warn` or `unknown` check, and `pass` otherwise. A refusal a save would give, before its checks or from them, is the envelope's error with `VersionSaveStopped` and `published: false`, and names no version or tag: a dry run whose own save check fails gives the save's `save.checks_failed`, the error findings of the failed checks after it and a `version.save` next action, so it never names a version the save would refuse; it keeps no draft. A save that makes a version gives its envelope the same verdict from its checks and findings; since 0.3.1 a save whose check fails makes none, so a saved version reads `ok` with verdict `unknown` at worst from its checks, and `fail` only from an error finding. Both `ok` replies also name each save check that didn't pass as an envelope finding, `save.check_not_passed`, a warning for a `warn` or `unknown` one, at most 50, and one `save.checks_not_passed_counted` information finding counts the rest: the cut pages findings and never evicts an error for its summary, where it may stand in for `payload.checks` whole. Migration note: a caller that leaves `dry_run` out gets the payloads of before, and a saved version's envelope now carries `verdict`; a consumer of the payload accepts the third shape.
        """,
    },
    #{
      version: "0.4.0",
      note: """
        `version/save.schema.json` 0.4.0 makes `op_id` optional on `version.save` (bead `bhn-9rd01`). A call that leaves it out gets a ULID the server makes, and the envelope's `op_id` (`envelope/envelope` 0.10.0) reports the one the write ran on, so a caller that wants to retry has it; a call that gives one works as before. Every caller had to make a ULID, which cost an agent a hand-written generator in each script. The change loosens a required argument, so it is additive. Its `idempotentHint` is now false: a call that leaves `op_id` out and is sent again runs as a new write, so only a caller that gives its own `op_id` before the first attempt can retry safely. Migration note: none.
        """,
    },
    #{
      version: "0.3.1",
      note: """
        `version/save.schema.json` moves from 0.3.0 to 0.3.1, a description change (bead `bhn-v9chz`). A save whose own save check fails makes no version: it is refused with `save.checks_failed`, the error findings of the failed checks follow it, the capture is kept as a draft, and a `version.save` next action follows, so no tag holds a version whose `references` or `schema` check failed. The description said the save checks record and never block. Migration note: none, because no instance changes; a caller that saved over a failed check fixes what the findings name and saves again.
        """,
    },
    #{
      version: "0.3.0",
      note: """
        `version/save.schema.json` moves from 0.2.0 to 0.3.0, a breaking change, announced by the minor version while the contract is 0.x (bead `bhn-if30t`; bead `bhn-bj34o`). The `version` argument is bounded to 32 characters, from 256. A saved version's name reaches a sheet's `revision` (`kernel/inspect`'s `KernelSheetTitle`, at most 32) and the FreeCAD document's version name (at most 64), and its tag, with the prefix, is at most 250 bytes, so a longer name saved a version that no build could carry or no tag could hold. Migration note: a caller that chose a version of 33 to 256 characters is refused at `/version` with `chain.validation.argument_invalid`, where `save.version_order` or `save.write_failed` refused it before; no tool made such a version that a build could use. Choose a shorter one, or leave `version` out for the suggestion, which is never longer than 32.
        """,
    },
    #{
      version: "0.2.0",
      note: """
        `version/save.schema.json` moves from 0.1.0 to 0.2.0, a breaking change, announced by the minor version while the contract is 0.x (review of bead `bhn-gp6tx.12`). The payload, `VersionSavePayload`, is now one of two shapes, each with a typed `published`, the core's commit-point flag. `VersionSaved`, on `ok`, holds the fields 0.1.0's payload held and `published`, always true. `VersionSaveStopped`, on an `error` the save gives, holds only `published`: false for a refusal before the commit point, when no tag was made, and true for a save whose tag is published and whose settlement waits for the next open or benchhand write, which a retry with the same `op_id` finishes. An error before the save runs, such as `project.not_opened` or a busy project lock, carries no payload. The findings stay as the core gave them. `op_id` is now an `OperationId`, a ULID whose first character is at most 7, as `benchhand` makes one, so the schema refuses an ID above 128 bits at `/op_id`. The descriptor names `op_id` as its `idempotency_key`, so the audit and provenance digests of the arguments leave it out. Migration note: a consumer reads the payload's fields as before on `ok`, and `published` on `error`.
        """,
    },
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
  description: "Saves the open project as a named version, or with dry_run checks it without saving: captures the project folder, derives its entities, resolves its machines from the machine library and the project's machines.toml, runs the save checks, and publishes the version under the tag <prefix><semver>. Without a version it takes the suggested one, the previous version bumped by the largest change since; a chosen version must be a valid semver above the previous one. Refuses with save.no_change when the source and the machine snapshots equal the previous version's, and with save.checks_failed when a save check fails, followed by that check's error findings: fix what they name and save again with a new op_id; the capture is kept as a draft. Makes no version on any refusal. op_id is a ULID you make for each new save: a retry with the same op_id after a lost reply returns the first reply and makes no second version, and an op_id another call used is refused before any tag is made. On an error the save gives, the payload's published says whether the version's tag exists: false means no version was made; true means the version is saved and its settlement waits, and a retry with the same op_id finishes it. An error before the save runs, such as project.not_opened or a busy project lock, carries no payload. With [git] branch = \"always\" the branch, the managed files and the index move to the version too. Takes the project lock and HEAD.lock while it runs. With dry_run true it runs the same capture, record findings, machines, save checks and suggestion, and stops before the tag: no version, draft or stored reply is made, the op_id stays free, and the payload says which version and tag a save would take now; a dry run whose save check fails gives the save's save.checks_failed refusal instead, with no version or tag.",
  access: "write",
  stage_gate_class: "none",
  execution_mode: "sync",
  idempotency_key: "op_id",
  phase: 3,
  v8_layout: true,
  annotations: #{
    read_only: false,
    destructive: false,
    idempotent: false,
    open_world: false,
  },
};

/** Provisional: the arguments of version.save (design-v8.7 §5 Named save; bead bhn-gp6tx.12). The root carries the versionSaveTool descriptor, whose idempotency key field is op_id, and the payload is VersionSavePayload. A message past 64 KiB as UTF-8 is the tool's save.too_large, and nothing is written */
@summary("benchhand version.save arguments, provisional")
@id("${ID_PREFIX}version/save.schema.json")
@extension("x-version", "0.5.0")
@extension("x-status", "provisional")
@extension("x-tool", versionSaveTool)
@extension("x-tool-payload", VersionSavePayload)
model VersionSaveInput {
  /** What the version holds, in a line or a few: it goes into the manifest and the version commit's message */
  @minLength(1)
  @maxLength(65536)
  @pattern("[^ \\t\\n\\r]")
  message: string;

  /** The call's id, a ULID, optional. A retry with the op_id of a write that finished returns its stored first reply and writes nothing; a refusal stores none. To retry safely after a lost reply, give your own op_id before the first attempt: a call that leaves it out gets a new one, which only the result's op_id reports, so the same call sent again runs as a new write */
  op_id?: OperationId;

  /** The version to save as, over the suggestion: a valid semver above the previous version, of at most 32 characters, the most a sheet's revision and a document's version name hold */
  @maxLength(32)
  version?: Store.Manifest.ManifestSemver;

  /** Check without saving: run the save's capture, record findings, machines, save checks and suggestion, and make no version, draft or stored reply, so the op_id stays free. The payload is VersionSaveChecked */
  dry_run?: boolean;
}

/** A ULID as benchhand makes one for each new call: 26 characters of Crockford's base 32 whose first is at most 7, so its value fits in 128 bits, the ID a save or a restore takes. Make it at the call: a restore refuses an op_id made more than 30 days ago with no stored reply as op.expired */
@pattern("^[0-7][0-9A-HJKMNP-TV-Z]{25}$")
scalar OperationId extends string;

/** What version.save returns: VersionSaved on ok, a version saved or found again by its op_id, VersionSaveChecked on the ok of a dry run, and VersionSaveStopped on error, which says whether the version's tag is published */
union VersionSavePayload {
  VersionSaved,
  VersionSaveChecked,
  VersionSaveStopped,
}

/** A dry run of a save whose checks don't refuse it: dry_run, always true, the version and tag a save would take now, or null when the suggestion refuses, whose finding is among the envelope's, the save checks, the suggestion, or null, and published, always false, since no version was made. A dry run whose save check fails is the save's save.checks_failed error instead */
model VersionSaveChecked {
  /** The call was a dry run: no version was made */
  dry_run: true;

  version: Store.Manifest.ManifestSemver | null;
  tag: Store.PendingSave.TagName | null;
  checks: Process.CheckResult.CheckResult[];
  suggestion: Store.PendingSave.SaveSuggestion | null;

  /** No tag was published: always false for a dry run */
  published: false;
}

/** A version saved, or found again by its op_id: the version and its tag, the tag object and the version commit, base, the commit the version follows in git, or null in an unborn repository, the disposition of the branch, worktree-file and index update, the save checks, the suggestion, retried, true when the op_id found the reply of an earlier save, and published, always true */
model VersionSaved {
  version: Store.Manifest.ManifestSemver;
  tag: Store.PendingSave.TagName;
  tag_object: Store.Intent.ObjectId;
  version_commit: Store.Intent.ObjectId;
  base: Store.Intent.ObjectId | null;
  disposition: Store.PendingSave.SaveDisposition;
  checks: Process.CheckResult.CheckResult[];
  suggestion: Store.PendingSave.SaveSuggestion;
  retried: boolean;

  /** The version's tag is published: always true for a saved version */
  published: true;
}

/** A save that stopped, with the core's findings on the envelope: published is false when no version was made, before the commit point, and true when the version's tag is published and its settlement waits for the next open or benchhand write, which a retry with the same op_id finishes */
model VersionSaveStopped {
  /** Whether the version's tag is published: false, no version was made; true, the version is saved and its settlement waits */
  published: boolean;
}

@@example(
  VersionSaveInput,
  #{
    message: "Raise the knuckle radius to 9.5 mm",
    op_id: "01JH0000000000000000000002",
  }
);
@@example(
  VersionSaved,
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
    published: true,
  }
);
@@example(
  VersionSaveChecked,
  #{
    dry_run: true,
    version: "0.1.1",
    tag: "v0.1.1",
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
    published: false,
  }
);
@@example(VersionSaveStopped, #{ published: false });
@@example(VersionSaveStopped, #{ published: true });
