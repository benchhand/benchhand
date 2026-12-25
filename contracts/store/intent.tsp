// SPDX-FileCopyrightText: 2026 Sjors Robroek
//
// SPDX-License-Identifier: MPL-2.0

// The write plan's intent record, intent.json in the commit that <W>/intent names while a multi-file write plan
// runs (design-v8.7 §§3, 5 Write plans; bead bhn-gp6tx.2). The commit's parents are from and to, so both stay
// reachable. The format field is the record's format dispatch key [C-40].

import "@typespec/json-schema";

using TypeSpec.JsonSchema;

@jsonSchema
@baseUri("https://benchhand.dev/contracts/store/intent/")
@extension(
  "x-history",
  #[
    #{
      version: "0.3.0",
      note: """
        `store/intent.schema.json` 0.3.0 is additive (bead `bhn-hn71l`, M6.10b): `format` also takes `benchhand.intent/2`, which an `exploration.round` intent declares. Its resume links every file it installs to a witness, a rewritten round as well as a new file, so its abort moves the plan's bytes only out of a file the plan published. Its resume also refuses while a round of the exploration is numbered past the plan's latest round and that round is still to be written. A `benchhand.intent/1` intent is read and replayed as before. Every 0.2.0 intent stays valid, and at 0.x the minor version goes up. Migration note: none, because a 0.2.0 intent stays valid.
        """,
    },
    #{
      version: "0.2.0",
      note: """
        `store/intent.schema.json` 0.2.0 is additive (bead `bhn-bn3w.9.28`, M6.10b): `kind` also takes `exploration.round`, the write plan of `record.write_exploration` that adds a round and sets the fates of the previous round's open concepts, or updates the latest round, with the sketches it imports. Every 0.1.0 intent stays valid, and at 0.x the minor version goes up. Migration note: none, because a 0.1.0 intent stays valid.
        """,
    },
    #{
      version: "0.1.0",
      note: """
        `store/intent.schema.json` (version `0.1.0`) is provisional and new. Its root, `IntentRecord`, is `intent.json` in the commit that `<W>/intent` names while a multi-file write plan runs, a commit whose parents are the plan's `from` and `to` (design-v8.7 §§3, 5 Write plans; bead `bhn-gp6tx.2`). It holds `format` (`benchhand.intent/1`, the format dispatch key [C-40]), `kind`, `op_id`, `plan_id`, `project_path`, `from`, `to`, `git_head` and `plan`, each path once with its `expect` and `target` blob or `absent` and the mode each side installs. Migration note: none, because the contract is new.
        """,
    }
  ]
)
namespace Store.Intent;

/** Provisional: a running write plan, intent.json of the commit that <W>/intent names (design-v8.7 §5 Write plans). kind names the operation: a restore, a decision retitle, a flow loop back or an exploration round. op_id is the caller's id of the call, which keys its result; plan_id names the plan's folder of slots, .benchhand/recovered/<plan_id>/. from and to are the commits the plan runs between: resume goes from each path's expect to its target, abort back. git_head is what git's HEAD named when the intent was created. plan lists each path once, in the order the plan runs them. The object is closed */
@summary("IntentRecord")
@id("https://benchhand.dev/contracts/store/intent.schema.json")
@extension("x-version", "0.3.0")
@extension("x-status", "provisional")
model IntentRecord {
  format: IntentFormat;
  kind: PlanKind;
  op_id: Ulid;
  plan_id: Ulid;

  /** The project folder's path relative to the worktree root, with / separators, and "." for the root itself */
  project_path: ProjectFolderPath | ".";

  from: ObjectId;
  to: ObjectId;
  git_head: GitHead;

  @minItems(1)
  plan: PlanPath[];
}

/** The intent's format, its dispatch key [C-40]. benchhand.intent/1 witnesses only the files a resume creates where its plan expects none. benchhand.intent/2, which an exploration.round intent declares, witnesses every file its resume installs, so its abort moves the plan's bytes only out of a file the plan published, and its resume refuses while a round of the exploration is numbered past the plan's latest round and that round is still to be written */
union IntentFormat {
  "benchhand.intent/1",
  "benchhand.intent/2",
}

/** The operation a write plan belongs to: restore, version.restore; decision.rename, a decision retitle; flow.loop_back, a loop back that adds a decision and moves the stage; exploration.round, a round that record.write_exploration adds or updates with the files beside it */
union PlanKind {
  "restore",
  "decision.rename",
  "flow.loop_back",
  "exploration.round",
}

/** A folder's path relative to the worktree root, with / separators: not absolute, normalised, and no control character, as store/location's WorktreeRelativePath */
@pattern("^[^/\\u0000-\\u001f\\u007f]+(/[^/\\u0000-\\u001f\\u007f]+)*$")
@extension("not", #{ pattern: "(^|/)\\.{1,2}(/|$)" })
scalar ProjectFolderPath extends string;

/** A ULID, 26 characters of Crockford's base 32 */
@pattern("^[0-9A-HJKMNP-TV-Z]{26}$")
scalar Ulid extends string;

/** A git object id: 40 lowercase hex digits */
@pattern("^[0-9a-f]{40}$")
scalar ObjectId extends string;

/** One path of a plan and its two sides. expect is the blob the path holds before the plan (abort's goal), target the blob it holds after (resume's goal); absent means no file. expect_mode and target_mode are the permission bits an install of that side gives the file, null for an absent side. path is relative to the project folder, with / separators, normalised, and no control character */
model PlanPath {
  path: PlanFilePath;
  expect: Side;
  target: Side;
  expect_mode: Mode | null;
  target_mode: Mode | null;
}

/** A file's path relative to the project folder: / separators, not absolute, no empty, . or .. segment, no trailing /, and no control character (U+0000 to U+001F, U+007F) */
@pattern("^[^/\\u0000-\\u001f\\u007f]+(/[^/\\u0000-\\u001f\\u007f]+)*$")
@extension("not", #{ pattern: "(^|/)\\.{1,2}(/|$)" })
scalar PlanFilePath extends string;

/** One side of a plan path: the git blob id of the file's bytes, or absent */
union Side {
  ObjectId,
  "absent",
}

/** A file's permission bits, 0 to 0o7777 */
@minValue(0)
@maxValue(4095)
scalar Mode extends int32;

/** What git's HEAD named when the intent was created: a branch's full ref name, or null when HEAD was detached, and the commit id it resolved to, or null for an unborn branch */
model GitHead {
  ref: string | null;
  oid: ObjectId | null;
}

@@example(
  IntentRecord,
  #{
    format: "benchhand.intent/1",
    kind: "restore",
    op_id: "01JH0000000000000000000001",
    plan_id: "01JH0000000000000000000002",
    project_path: "hw/lamp",
    from: "1111111111111111111111111111111111111111",
    to: "2222222222222222222222222222222222222222",
    git_head: #{
      ref: "refs/heads/main",
      oid: "3333333333333333333333333333333333333333",
    },
    plan: #[
      #{
        path: "parts/base.toml",
        expect: "4444444444444444444444444444444444444444",
        target: "5555555555555555555555555555555555555555",
        expect_mode: 420,
        target_mode: 420,
      },
      #{
        path: "parts/new.toml",
        expect: "absent",
        target: "6666666666666666666666666666666666666666",
        expect_mode: null,
        target_mode: 493,
      }
    ],
  }
);
